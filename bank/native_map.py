"""Native EPSG:4326 map with separate base, visible raster and overlay passes."""

import io
import math
from zipfile import ZipFile

import shapely as shp
from PIL import Image
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from . import catalog, facets, native_boundaries
from .basemap import Basemap
from .geo import DATA
from .native_gallery import fa
from .native_raster import Frame, render
from .native_ui import Worker
from .planet import Planet
from .streets import Streets


def geometry(path, geom, xy):
    if geom.is_empty:
        return
    if hasattr(geom, "geoms"):
        for part in geom.geoms:
            geometry(path, part, xy)
    elif geom.geom_type == "Point":
        path.addEllipse(xy(geom.x, geom.y), 4, 4)
    elif geom.geom_type == "Polygon":
        geometry(path, geom.exterior, xy)
        for ring in geom.interiors:
            geometry(path, ring, xy)
    else:
        path.moveTo(xy(*geom.coords[0]))
        for x, y in list(geom.coords)[1:]:
            path.lineTo(xy(x, y))


def indices(lo, hi, n):
    return range(max(0, int(lo)), min(n, math.ceil(hi)))


def atlas(p, bounds, xy, z):
    w, s, e, n = bounds
    extent = 2**z
    step = 180 / extent
    with ZipFile(DATA / "atlas.zip") as archive:
        for x in indices((w + 180) / step, (e + 180) / step, 2 * extent):
            for y in indices((90 - n) / step, (90 - s) / step, extent):
                name = f"r/{z}/{x}/{y}.webp"
                tile = Image.open(io.BytesIO(archive.read(name))).convert("RGBA")
                im = QImage(tile.tobytes(), *tile.size, QImage.Format_RGBA8888)
                p.drawImage(
                    QRectF(
                        xy(x * step - 180, 90 - y * step),
                        xy((x + 1) * step - 180, 90 - (y + 1) * step),
                    ),
                    im,
                )


def world(archive, bounds, xy, z, stop):
    import mapbox_vector_tile

    w, s, e, n = bounds
    z = min(z, archive.header["max_zoom"])
    count = 2**z

    def row(lat):
        return (
            count
            * (
                1
                - math.asinh(math.tan(math.radians(min(85.051129, max(-85.051129, lat))))) / math.pi
            )
            / 2
        )

    for x in indices(count * (w + 180) / 360, count * (e + 180) / 360, count):
        for y in indices(row(n), row(s), count):
            if stop.is_set():
                return
            raw = archive.tile(z, x, y)
            if not raw:
                continue
            data = mapbox_vector_tile.decode(raw, default_options={"y_coord_down": True})
            for layer, kind in (
                ("landuse", 0),
                ("water", 3),
                ("buildings", 1),
                ("roads", 7),
                ("places", 14),
            ):
                if layer not in data:
                    continue
                extent = data[layer]["extent"]

                def project(u, v):
                    a = (x + u / extent) / count * 360 - 180
                    b = math.degrees(
                        math.atan(math.sinh(math.pi * (1 - 2 * (y + v / extent) / count)))
                    )
                    return xy(a, b)

                for feature in data[layer]["features"]:
                    props = feature["properties"]
                    name = props.get("name:fa") or props.get("name") or props.get("name:en") or ""
                    path = QPainterPath()
                    geometry(path, shp.geometry.shape(feature["geometry"]), project)
                    major = layer == "roads" and props.get("kind") in ("highway", "major_road")
                    yield 10 if major else kind, name, path


def streets(packs, bounds, xy, zoom, stop):
    z = 8 if zoom < 10 else 10 if zoom < 12 else 12
    step = 180 / 2**z
    for key, (_, geom) in packs.packs.items():
        area = geom.intersection(shp.box(*bounds))
        if not area.area:
            continue
        w, s, e, n = area.bounds
        for x in indices((w + 180) / step, (e + 180) / step, 2 ** (z + 1)):
            for y in indices((90 - n) / step, (90 - s) / step, 2**z):
                if stop.is_set():
                    return
                for kind, name, rings in packs.tile(key, f"{z}/{x}/{y}.json", decoded=True):
                    path = QPainterPath()
                    for ring in rings:
                        a = b = 0
                        for i in range(0, len(ring), 2):
                            a += ring[i]
                            b += ring[i + 1]
                            q = xy(a / 1e6, b / 1e6)
                            if kind >= 13:
                                path.addEllipse(q, 1, 1)
                                break
                            (path.moveTo if i == 0 else path.lineTo)(q)
                    yield kind, name, path


def vector(p, features, stop):
    labels = {}
    seen = False
    for kind, name, path in features:
        if stop.is_set():
            return False
        seen = True
        if kind < 4:
            p.fillPath(path, QColor(["#e7e7dc", "#d0c1b6", "#c0deb8", "#8ccce3"][kind]))
        elif kind < 13:
            color = "#80bcdf" if kind < 6 else "#ffffff" if kind < 9 else "#efac57"
            p.strokePath(path, QPen(QColor(color), 1.6 if kind < 9 else 3))
        if name and kind >= 7 and (kind >= 13 or path.boundingRect().width() > 90):
            pos = path.boundingRect().center()
            cell = int(pos.x() / 110), int(pos.y() / 30)
            if cell not in labels or kind >= 13:
                labels[cell] = pos, name
    for pos, name in labels.values():
        rect = QRectF(pos.x() - 65, pos.y() - 12, 130, 24)
        p.setPen(QColor("#081728"))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            p.drawText(rect.translated(dx, dy), Qt.AlignCenter, str(name)[:40])
        p.setPen(QColor("#FAFDFF"))
        p.drawText(rect, Qt.AlignCenter, str(name)[:40])
    return seen


class Map(QWidget):
    resized = Signal()
    raster_status = Signal(str, bool)
    area = Signal(object)
    picked = Signal(float, float)
    marked = Signal(int)
    status = Signal(str)
    position = Signal(float, float)
    MAX_SCALE = 2 ** 25

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.basemap = Basemap(db.parent)
        self.show_vectors = True
        self.countries = self.provinces = True
        self.reduced_motion = False
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(160)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        self.motion.valueChanged.connect(self._step)
        self.planet = Planet(db.parent)
        self.streets = Streets(db.parent)
        self.worker = Worker(self)
        self.raster = Worker(self)
        self.request = QTimer(self, singleShot=True, interval=125)
        self.request.timeout.connect(self.load_pixels)
        self.source_row = self.raster_image = None
        self.raster_ready = False
        self.highlight = "#54EAC6"
        self.aoi = None
        self.surface = "#171a1c"
        self.ink = "#f4f4ee"
        self.timer = QTimer(self, singleShot=True, interval=85)
        self.timer.timeout.connect(self.load)
        self.center = 0, 0
        self.scale = 2
        self.params = {}
        self.overlays = []
        self.points = []
        self.markers = []
        self.base = None
        self.catalog_only = False
        self.drag = None
        self.box = False
        self.selected = self.pin = None
        self.destination = None
        self.setMinimumSize(320, 190)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("نقشهٔ آفلاین")
        self.setCursor(Qt.OpenHandCursor)

    def load_boundaries(self, settings):
        self.countries = settings.value("map/countries", True, type=bool)
        self.provinces = settings.value("map/provinces", True, type=bool)

    def close_map(self):
        self.motion.stop()
        self.timer.stop()
        self.request.stop()
        self.raster.close()
        self.worker.close()
        self.streets.close()

    def go_to(self, lon, lat, *, keep_scale=False):
        # A temporary navigation pin has no relationship to image geotags,
        # time-machine clicks, the active selection or any saved region.
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("مختصات خارج از گسترهٔ زمین است.")
        self.motion.stop()
        self.destination = self.center = (lon, lat)
        if not keep_scale:
            self.scale = max(self.scale, min(self.width()/2.6, self.height()/1.4))
        self.refresh()

    def clear_destination(self):
        self.destination = None
        self.update()

    def draw_destination(self, p):
        pos = self.xy(*self.destination)
        if not QRectF(self.rect()).contains(pos):
            return
        p.save()
        p.translate(pos)
        # Keep the tip on the exact point while staying readable at the top.
        if pos.y() < 42:
            p.rotate(180)
        drop = QPainterPath(QPointF(0, 0))
        drop.cubicTo(-3, -6, -13, -13, -13, -23)
        drop.cubicTo(-13, -40, 13, -40, 13, -23)
        drop.cubicTo(13, -13, 3, -6, 0, 0)
        p.setBrush(QColor("#ffbc57"))
        for color, width in (("#fff5df", 4), ("#142033", 2)):
            p.setPen(QPen(QColor(color), width))
            p.drawPath(drop)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#142033"))
        p.drawEllipse(QPointF(0, -23), 5, 5)
        p.restore()

    def world_view(self):
        self.motion.stop()
        self.center = (0, 0)
        self.scale = min(self.width() / 360, self.height() / 180)
        self.refresh()

    def zoom(self, factor):
        self.motion.stop()
        self.scale *= factor
        self.refresh()

    def fit_basemap(self):
        info = self.basemap.info()
        if info["custom"] and info["available"]:
            self.fit(info["bounds"])
        else:
            self.world_view()

    def limit(self, scale):
        return min(self.MAX_SCALE, max(min(self.width() / 360, self.height() / 180), scale))

    def zoom_at(self, factor, position=None):
        # Keep a burst of wheel events cumulative and anchored under the pointer.
        running = self.motion.state() == QAbstractAnimation.Running
        target = self.limit((self.motion.endValue() if running else self.scale) * factor)
        self.motion.stop()
        self.pivot = position if position is not None else QPointF(self.width()/2, self.height()/2)
        self.fixed = self.point(self.pivot)
        if self.reduced_motion or target == self.scale:
            self._step(target)
            return
        self.motion.setStartValue(float(self.scale))
        self.motion.setEndValue(float(target))
        self.motion.start()

    def _step(self, scale):
        self.scale = scale
        x, y = self.fixed
        self.center = (x - (self.pivot.x() - self.width()/2) / scale,
                       y + (self.pivot.y() - self.height()/2) / scale)
        self.refresh()
        self.position.emit(*self.fixed)

    def fit(self, bounds):
        self.motion.stop()
        w, s, e, n = bounds
        self.center = (w + e) / 2, (n + s) / 2
        self.scale = (
            min(self.width() / max(0.0001, e - w), self.height() / max(0.0001, n - s)) * 0.88
        )
        self.refresh()

    def xy(self, x, y):
        a, b = self.center
        return QPointF(
            self.width() / 2 + (x - a) * self.scale, self.height() / 2 + (b - y) * self.scale
        )

    def point(self, pos):
        a, b = self.center
        return a + (pos.x() - self.width() / 2) / self.scale, b - (
            pos.y() - self.height() / 2
        ) / self.scale

    def bounds(self):
        w, n = self.point(QPointF())
        e, s = self.point(QPointF(self.width(), self.height()))
        return max(-180, w), max(-90, s), min(180, e), min(90, n)

    def display_source(self, row):
        self.cancel_pixels()
        self.source_row = row if row and facets.reliable(row) else None
        self.raster_image = None
        self.update()
        if self.source_row:
            self.request.start()
            self.raster_status.emit("خواندن تصویر…", True)

    def cancel_pixels(self):
        self.raster.cancel()
        self.request.stop()
        self.raster_ready = False
        if self.source_row:
            self.raster_status.emit("نمایش متوقف شد • برای ادامه زوم کنید", False)

    def load_pixels(self):
        row = self.source_row
        if row is None:
            return
        dpr = self.devicePixelRatioF()
        w, h = round(self.width() * dpr), round(self.height() * dpr)
        a, b = self.center
        scale = self.scale * dpr
        left = a - self.width() / 2 / self.scale
        top = b + self.height() / 2 / self.scale
        frame = Frame((left, top - h / scale, left + w / scale, top), w, h, dpr)
        self.raster_status.emit("خواندن تصویر…", True)

        def work(stop, send):
            send(render([row], frame, stop, progress=send))

        def receive(result):
            if isinstance(result, int):
                self.raster_status.emit(f"خواندن تصویر  {result}٪", True)
                return
            (im,), (step,), _ = result
            self.raster_image = im, frame
            self.raster_ready = True
            detail = "شبکهٔ اصلی" if step == 1 else f"سطح ۱/{step}"
            self.raster_status.emit(f"\u200e{w} × {h}  •  {detail}", False)
            self.update()

        def fail(error):
            self.raster_image = None
            self.raster_status.emit("خطای خواندن تصویر • " + str(error), False)
            self.update()

        self.raster.start(work, receive, fail)

    def refresh(self, *, raster=True, catalog_only=False):
        if not catalog_only:
            self.catalog_only = False
        elif not self.timer.isActive() and (not self.worker.future or self.worker.future.done()):
            self.catalog_only = bool(self.base)
        self.scale = self.limit(self.scale)
        self.center = max(-180, min(180, self.center[0])), max(-90, min(90, self.center[1]))
        self.position.emit(*self.center)
        if raster and self.source_row:
            self.raster.cancel()
            self.raster_ready = False
            self.raster_status.emit("پیش‌نمایش موقت…", True)
            self.request.start()
        self.worker.cancel()
        self.timer.start()
        self.update()

    def event(self, e):
        result = super().event(e)
        if e.type() == QEvent.DevicePixelRatioChange and hasattr(self, "request"):
            self.refresh()
        return result

    def resizeEvent(self, e):
        self.resized.emit()
        self.refresh()

    def wheelEvent(self, e):
        delta = e.angleDelta().y() or e.pixelDelta().y()
        if delta:
            self.zoom_at(2 ** max(-4, min(4, delta / 300)), e.position())
            e.accept()

    def keyPressEvent(self, e):
        steps = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}
        if e.key() in steps:
            self.motion.stop()
            x, y = steps[e.key()]
            distance = (180 if e.modifiers() & Qt.ShiftModifier else 72) / self.scale
            self.center = self.center[0] + distance * x, self.center[1] + distance * y
            self.refresh()
        elif (e.key() in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus)
              and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)):
            self.zoom_at(1 / 1.5 if e.key() == Qt.Key_Minus else 1.5)
        elif e.key() == Qt.Key_Home:
            self.world_view()
        else:
            super().keyPressEvent(e)

    def set_box(self, enabled):
        self.box = enabled
        self.setCursor(Qt.CrossCursor if enabled else Qt.OpenHandCursor)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.motion.stop()
        self.drag = e.position()
        self.press = e.position()
        self.anchor = self.point(e.position())
        self.selecting = self.box or bool(e.modifiers() & Qt.ShiftModifier)
        self.setCursor(Qt.CrossCursor if self.selecting else Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        self.position.emit(*self.point(e.position()))
        if self.drag is None:
            return
        self.drag = e.position()
        if self.selecting:
            self.update()
        else:
            x, y = self.point(self.drag)
            self.center = self.center[0] + self.anchor[0] - x, self.center[1] + self.anchor[1] - y
            self.refresh()

    def mouseReleaseEvent(self, e):
        if self.drag is None:
            return
        self.drag = None
        self.setCursor(Qt.CrossCursor if self.box else Qt.OpenHandCursor)
        self.update()
        x, y = self.point(e.position())
        a, b = self.anchor
        if self.selecting:
            box = shp.box(min(a, x), min(b, y), max(a, x), max(b, y)).intersection(
                shp.box(-180, -90, 180, 90)
            )
            if box.area:
                self.area.emit(box)
        elif (e.position() - self.press).manhattanLength() < 4 and abs(x) <= 180 and abs(y) <= 90:
            self.picked.emit(x, y)
            for marker in [] if self.source_row else self.markers:
                if (self.xy(marker["lon"], marker["lat"]) - e.position()).manhattanLength() < 14:
                    if marker["count"] == 1:
                        self.marked.emit(marker["id"])
                    else:
                        self.fit([marker[k] for k in ("min_lon", "min_lat", "max_lon", "max_lat")])
                    break

    def load(self):
        bounds = self.bounds()
        w, h = self.width(), self.height()
        a, b = self.center
        scale = self.scale
        z = max(0, round(math.log2(scale * 180 / 256)))
        params = dict(self.params, step=40 / scale, viewport=",".join(map(str, bounds)))
        reuse = self.base if self.catalog_only else None
        self.catalog_only = False
        archive = self.planet.archive
        vectors = self.show_vectors and z >= 7
        countries, provinces = self.countries, self.provinces
        blocked = tuple(QRectF(child.geometry()).adjusted(-3, -3, 3, 3) for child in self.children()
                        if isinstance(child, QWidget) and child.isVisible())
        basemap = self.basemap
        # Input is the clipped WGS84 viewport; don't stretch polar letterboxes.
        left, south, right, north = bounds
        ratio = min(self.devicePixelRatioF(), 4096 / max(w, h), math.sqrt(8_000_000 / (w*h)))
        # Keep the physical samples on high-DPI screens all the way to
        # paintEvent, under the same bounded frame budget as the raster.
        canvas = round(w * ratio), round(h * ratio)
        size = (max(1, int((right - left) * scale * ratio)),
                max(1, int((north - south) * scale * ratio)))

        def xy(x, y):
            return QPointF(w / 2 + (x - a) * scale, h / 2 + (b - y) * scale)

        def work(stop, send):
            def finish(im, title):
                if not stop.is_set():
                    with catalog.connection(self.db) as db:
                        db.set_progress_handler(lambda: int(stop.is_set()), 1000)
                        send((im, (a, b), scale, catalog.markers(db, params), title))

            # A change in the catalog or filters doesn't require another map decode.
            if reuse and reuse[1:] == ((a, b), scale) and reuse[0].size().toTuple() == canvas:
                return finish(reuse[0], self.base_title)
            info = basemap.info()
            warning = info["error"]
            try:
                background = basemap.render(bounds, *size, stop)
            except (ValueError, OSError, RuntimeError) as exc:
                warning, background = str(exc), None
            if stop.is_set():
                return
            im = QImage(*canvas, QImage.Format_RGB32)
            im.setDevicePixelRatio(ratio)
            im.fill(QColor("#071525"))
            p = QPainter(im)
            try:
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                if background is None or info["custom"]:
                    atlas(p, bounds, xy, min(z, 5))
                title = "Natural Earth"
                if background is not None:
                    data = background.tobytes()
                    pixels = QImage(data, *background.size, QImage.Format_RGBA8888)
                    p.drawImage(QRectF(xy(left, north), xy(right, south)), pixels)
                    title = info["attribution"] or info["name"]
                if vectors:
                    p.setRenderHint(QPainter.Antialiasing)
                    features = (
                        world(archive, bounds, xy, z, stop)
                        if archive
                        else streets(self.streets, bounds, xy, z, stop)
                    )
                    if vector(p, features, stop):
                        title = "© OpenStreetMap contributors • ODbL  ·  " + title
                        if archive:
                            title = "Protomaps  ·  " + title
                if countries or provinces:
                    try:
                        native_boundaries.draw(p, bounds, xy, scale, countries, provinces, stop, blocked)
                    except (OSError, KeyError, ValueError):
                        warning = warning or "مرزهای محلی بارگذاری نشد"
                    if "Natural Earth" not in title:
                        title += "  ·  Natural Earth"
                if warning:
                    title = "نقشهٔ جایگزین  ·  " + title + "  ·  " + warning
            finally:
                p.end()
            finish(im, title)

        self.worker.start(work, self.received, lambda error: self.status.emit(str(error)))

    def received(self, result):
        im, center, scale, self.markers, title = result
        self.base = im, center, scale
        self.base_title = title
        self.status.emit(title)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#071525"))
            if self.base:
                im, (a, b), s = self.base
                size = im.deviceIndependentSize()
                pos = self.xy(a - size.width() / 2 / s, b + size.height() / 2 / s)
                if 0.1 < self.scale / s < 12:
                    p.setRenderHint(QPainter.SmoothPixmapTransform, s != self.scale)
                    p.drawImage(
                        QRectF(
                            pos.x(),
                            pos.y(),
                            size.width() * self.scale / s,
                            size.height() * self.scale / s,
                        ),
                        im,
                    )
            p.setRenderHint(QPainter.Antialiasing)
            if self.raster_image:
                p.setRenderHint(QPainter.SmoothPixmapTransform, False)
                raster, frame = self.raster_image
                l, b, r, t = frame.bounds
                p.drawImage(QRectF(self.xy(l, t), self.xy(r, b)), raster)
            viewport = shp.box(*self.bounds())
            for geom, color in self.overlays:
                path = QPainterPath()
                geometry(path, geom.intersection(viewport), self.xy)
                if geom is self.aoi:
                    p.strokePath(
                        path,
                        QPen(QColor("#f6fff5" if self.highlight == "#2857DD" else "#24331a"), 3),
                    )
                    p.strokePath(path, QPen(QColor(self.highlight), 2.5, Qt.DashLine))
                    p.fillPath(path, QColor("#18" + self.highlight[1:]))
                    continue
                p.strokePath(path, QPen(QColor(color), 2))
                p.fillPath(path, QColor("#32" + color[1:]))
            caption = None
            for item in [] if self.source_row else self.markers:
                pos = self.xy(item["lon"], item["lat"])
                selected = self.selected and item["count"] == 1 and item["id"] == self.selected[0]
                grouped = item["count"] > 1
                r = max(16, 5 + len(str(item["count"])) * 4) if grouped else 9 if selected else 6
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#56091A29"))
                p.drawEllipse(pos, r + 5, r + 5)
                color = QColor("#FFD086" if selected else "#5AF5CF")
                p.setPen(QPen(color if grouped else QColor("#0A2A35"), 2))
                p.setBrush(QColor("#092538") if grouped else color)
                p.drawEllipse(pos, r, r)
                if grouped:
                    p.setPen(QColor("#E2FFFA"))
                    p.drawText(
                        QRectF(pos.x() - 32, pos.y() - 14, 64, 28),
                        Qt.AlignCenter,
                        fa(item["count"]),
                    )
                if selected:
                    caption = pos
            if caption is not None:
                title = p.fontMetrics().elidedText(self.selected[1], Qt.ElideMiddle, 154)
                width = p.fontMetrics().horizontalAdvance(title) + 26
                rect = QRectF(caption.x() - width / 2, caption.y() - 48, width, 30)
                if rect.top() < 0:
                    rect.moveTop(caption.y() + 16)
                rect.moveLeft(max(0, min(rect.left(), self.width() - width)))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(self.surface))
                p.drawRoundedRect(rect, 7, 7)
                p.setPen(QColor(self.ink))
                p.drawText(rect, Qt.AlignCenter, title)
            if self.pin:
                pos = self.xy(*self.pin)
                p.setPen(QPen(QColor(self.surface), 2))
                p.setBrush(QColor(self.highlight))
                p.drawEllipse(pos, 7, 7)
                if self.aoi is not None and self.aoi.covers(shp.Point(*self.pin)):
                    tag = QRectF(pos.x() + 14, pos.y() - 14, 100, 28)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(self.surface))
                    p.drawRoundedRect(tag, 7, 7)
                    p.setPen(QColor(self.ink))
                    p.drawText(tag, Qt.AlignCenter, "محدودهٔ انتخابی")
            p.setPen(Qt.NoPen)
            for y, x, k in self.points:
                p.setBrush(QColor(["#168570", "#2173cf", "#686878", "#e34829"][k]))
                p.drawEllipse(self.xy(x, y), 3, 3)
            if self.destination is not None:
                self.draw_destination(p)
            if self.drag is not None and self.selecting:
                p.setPen(QPen(QColor("#ef8224"), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(self.xy(*self.anchor), self.drag).normalized())
        finally:
            p.end()
