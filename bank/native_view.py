"""Qt photo surface. All viewport arithmetic uses physical display pixels."""

import math
import os
import sys
from collections import OrderedDict

from PySide6.QtCore import Qt, QTimer, QRectF, QEvent
from PySide6.QtGui import QPainter, QColor, QOpenGLContext, QOffscreenSurface
from PySide6.QtWidgets import (
    QDialog,
    QWidget,
    QVBoxLayout,
    QLabel,
    QSpinBox,
    QComboBox,
    QLineEdit,
    QApplication,
)

from . import native_pixels as px
from . import catalog, originals, image_files
from .native_ui import Worker, image, button, bar, warn


class CanvasEvents:
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.view.refresh()

    def wheelEvent(self, e):
        self.view.zoom(2 ** (e.angleDelta().y() / 360), e.position())

    def mousePressEvent(self, e):
        if not self.view.info:
            return
        self.start = e.position()
        self.origin = self.view.center

    def mouseMoveEvent(self, e):
        if self.view.info and hasattr(self, "start") and e.buttons() & Qt.LeftButton:
            delta = (e.position() - self.start) * self.devicePixelRatioF() / self.view.scale
            self.view.center = self.origin[0] - delta.x(), self.origin[1] - delta.y()
            self.view.refresh()

    def mouseReleaseEvent(self, e):
        if self.view.info and hasattr(self, "start") and (e.position() - self.start).manhattanLength() < 3:
            self.view.inspect(e.position())


class Canvas(CanvasEvents, QWidget):
    def paintEvent(self, e):
        self.view.paint(self)


def surface(parent):
    if (
        sys.platform == "win32"
        and os.getenv("BANK_SOFTWARE") != "1"
        and QApplication.platformName() == "windows"
    ):
        try:
            from PySide6.QtOpenGLWidgets import QOpenGLWidget

            class GLCanvas(CanvasEvents, QOpenGLWidget):
                def paintGL(self):
                    self.view.paint(self)

            context = QOpenGLContext()
            if context.create() and context.format().majorVersion() >= 2:
                test = QOffscreenSurface()
                test.setFormat(context.format())
                test.create()
                if test.isValid() and context.makeCurrent(test):
                    context.doneCurrent()
                    return GLCanvas(parent)
        except (ImportError, RuntimeError):
            pass
    return Canvas(parent)


class Photo(QDialog):
    def __init__(self, parent, row, one_to_one=False):
        super().__init__(parent)
        self.setWindowTitle(row["name"] + "  |  بانک تصویر")
        screen = self.screen().availableGeometry()
        self.resize(min(1120, screen.width() - 20), min(750, screen.height() - 50))
        self.one_to_one = one_to_one
        self.row = row
        self.info = None
        self.cache = OrderedDict()
        self.tiles = Worker(self)
        self.reader = Worker(self)
        self.timer = QTimer(self, singleShot=True, interval=65)
        self.timer.timeout.connect(self.load)
        self.layout_box = QVBoxLayout(self)
        self.details = QLabel("در حال خواندن سرآیند تصویر…")
        self.details.setTextFormat(Qt.PlainText)
        self.details.setWordWrap(True)
        self.source_frame = None
        self.back_btn = button("بازگشت   Esc", self.reject)
        self.back_btn.setAccessibleName("بازگشت از نمایشگر")
        bar(self.layout_box, self.details, self.back_btn).setStretch(0,1)
        self.files = []
        self.file_choice = QComboBox()
        self.file_choice.setMinimumWidth(180)
        self.file_choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.file_choice.setPlaceholderText("فایل اصلی را انتخاب کنید")
        self.file_choice.setAccessibleName("انتخاب فایل اصلی")
        self.file_choice.activated.connect(self.choose_file)
        self.threshold = QSpinBox()
        self.threshold.setRange(0, 10000)
        self.threshold.setValue(originals.DEFAULT_MB)
        self.threshold.setSuffix(" MB")
        self.threshold.setSpecialValueText("خاموش")
        self.threshold.setAccessibleName("سقف احتمالی حجم پیش‌نمایش")
        self.threshold.setToolTip("هر MB یک میلیون بایت است. صفر یعنی خاموش. فایل کوچک هم می‌تواند اصل باشد.")
        self.threshold.valueChanged.connect(self.list_choices)
        bar(self.layout_box, self.file_choice, QLabel("سقف احتمالی پیش‌نمایش"), self.threshold).setStretch(0, 1)
        self.reason = QLabel()
        self.reason.setTextFormat(Qt.PlainText)
        self.reason.setWordWrap(True)
        self.reason.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.layout_box.addWidget(self.reason)
        self.controls = QWidget()
        self.layout_box.addWidget(self.controls)
        self.controls.setEnabled(False)
        control = QVBoxLayout(self.controls)
        control.setContentsMargins(0, 0, 0, 0)
        self.selectors = [QSpinBox() for _ in range(3)]
        self.combo = QComboBox()
        self.combo.addItems(["خودکار", "مستقیم ۰ تا ۲۵۵", "صدک ۲ تا ۹۸", "دستی"])
        self.low, self.high = QLineEdit("0"), QLineEdit("255")
        for field in (self.low, self.high):
            field.setFixedWidth(70)
        bar(
            control,
            QLabel("باند قرمز"),
            self.selectors[0],
            QLabel("سبز"),
            self.selectors[1],
            QLabel("آبی"),
            self.selectors[2],
            QLabel("کنتراست"),
            self.combo,
            self.low,
            self.high,
            button("اعمال", self.apply),
        )
        self.status = QLabel()
        self.status.setMinimumWidth(220)
        self.status.setWordWrap(True)
        bar(
            control,
            button("کل تصویر", self.fit),
            button("۱:۱ واقعی", self.native),
            button("−", lambda: self.zoom(0.5)),
            button("+", lambda: self.zoom(2)),
            self.status,
            button("توقف", self.cancel),
        )
        self.canvas = surface(self)
        self.canvas.view = self
        self.layout_box.addWidget(self.canvas, 1)
        self.values = QLabel("برای خواندن پیکسل اصلی کلیک کنید • برای جابه‌جایی بکشید")
        self.values.setTextFormat(Qt.PlainText)
        self.values.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.values.setWordWrap(True)
        self.layout_box.addWidget(self.values)
        self.finished.connect(self.shutdown)
        self.database = getattr(parent, "db", None) if row.get("id") else None
        self.reader.start(self.find_files, self.found_files, self.fail)

    def find_files(self, stop, send):
        if self.database:
            with catalog.connection(self.database) as db:
                files = originals.choices(db, self.row)
        else:
            # A direct file picker grants access only to the chosen path.
            row = dict(self.row)
            stat = image_files.checked(row).stat()
            row.setdefault("id", 0)
            row.setdefault("size", stat.st_size)
            row.setdefault("mtime", stat.st_mtime_ns)
            row.setdefault("file_key", f"{stat.st_dev}:{stat.st_ino}" if stat.st_ino else "")
            files = originals.choices(None, row)
        send(files)

    def found_files(self, files):
        self.files = files
        self.selected_id = None
        self.manual = False
        self.list_choices()
        if self.file_choice.currentIndex() >= 0:
            self.choose_file(self.file_choice.currentIndex(), manual=False)
        else:
            self.details.setText(self.row["name"])
            self.values.setText("برای نمایش، یک فایل اصلی خوانا انتخاب کنید.")

    def list_choices(self):
        if not self.files:
            return
        mb = self.threshold.value()
        result = originals.decide(self.files, mb)
        self.files = result["files"]
        self.recommendation = result["reason"]
        self.file_choice.clear()
        roles = {"original": "اصل", "preview": "پیش‌نمایش", "unknown": "بدون برچسب", "conflict": "برچسب ناسازگار"}
        selected = self.selected_id if self.manual else result["selected"]
        current = -1
        for index, entry in enumerate(self.files):
            item = entry["photo"]
            size = item["size"] / originals.MB
            label = (f'{item["name"]} • {entry["format"]} • {roles[entry["role"]]} • '
                     f'{item.get("width") or "—"} × {item.get("height") or "—"} • {size:.6f} MB')
            if mb and size <= mb:
                label += " • در بازهٔ پیش‌نمایش"
            if entry.get("error"):
                label += " • " + entry["error"]
            self.file_choice.addItem(label, item["id"])
            option = self.file_choice.model().item(index)
            option.setEnabled(not entry.get("error") and entry["role"] != "preview")
            if selected == item["id"] and option.isEnabled():
                current = index
        self.file_choice.setCurrentIndex(current)
        self.explain(current)

    def explain(self, index):
        reason = "انتخاب دستی برای این نمایش" if self.manual else self.recommendation
        if index >= 0:
            item = self.files[index]["photo"]
            reason += "  •  " + item["path"]
        self.reason.setText(reason)

    def choose_file(self, index, manual=True):
        if index < 0:
            return
        entry = self.files[index]
        if entry.get("error") or entry["role"] == "preview":
            return
        self.cancel()
        self.info = None
        self.cache.clear()
        self.canvas.update()
        self.controls.setEnabled(False)
        self.details.setText("در حال خواندن فایل اصلی…")
        self.values.setText("برای جابه‌جایی تصویر بکشید")
        self.row = entry["photo"]
        self.selected_id = self.row["id"]
        self.manual = manual
        self.explain(index)
        self.setWindowTitle(self.row["name"] + "  |  بانک تصویر")
        self.reader.start(self.open_source, self.ready, self.fail)

    def showEvent(self, event):
        super().showEvent(event)
        if self.source_frame is not None:
            from .native_dream import reveal
            reveal(self.parentWidget(), self, self.source_frame)
            self.source_frame = None

    def shutdown(self, *args):
        self.timer.stop()
        self.tiles.close()
        self.reader.close()
        self.cache.clear()
        self.info = None

    def open_source(self, stop, send):
        with self.source() as ds:
            send(px.metadata(ds))

    def source(self):
        return image_files.picture(self.row, sidecars=True)

    def fail(self, error):
        if not self.info:
            self.details.setText(self.row["name"])
        self.values.setText("خواندن تصویر ممکن نشد • " + str(error))

    def ready(self, info):
        self.info = info
        self.combo.setItemText(0, "خودکار • " + ("مستقیم" if info["dtype"] == "uint8" else "صدک"))
        self.controls.setEnabled(True)
        for field, band in zip(self.selectors, (info["bands"] * 3)[:3]):
            field.setRange(1, info["count"])
            field.setValue(band)
        self.details.setText(
            f"{info['width']} × {info['height']}  •  {info['dtype']}  •  {info['crs']}"
            f"  •  گام پیکسل در واحد مرجع  {info['res'][0]:.8g} × {info['res'][1]:.8g}"
            f"  •  {len(info['overviews'])} سطح هرم  •  شبکهٔ اصلی"
        )
        self.center = info["width"] / 2, info["height"] / 2
        if self.one_to_one:
            self.native()
        else:
            self.fit()
        self.apply()

    def apply(self):
        mode = ["auto", "direct", "stretch", "manual"][self.combo.currentIndex()]
        if mode == "manual":
            try:
                mode = float(self.low.text()), float(self.high.text())
                if not all(map(math.isfinite, mode)) or mode[1] <= mode[0]:
                    raise ValueError
            except ValueError:
                return warn(self, "بازهٔ کنتراست معتبر نیست.")
        self.mode = mode
        self.bands = [field.value() for field in self.selectors]
        if len(set(self.bands)) == 1:
            self.bands = self.bands[:1]
        self.ranges = None
        self.reader.cancel()
        self.cache.clear()
        self.refresh()

    def size_px(self):
        d = self.canvas.devicePixelRatioF()
        return round(self.canvas.width() * d), round(self.canvas.height() * d)

    def fit(self):
        w, h = self.size_px()
        self.center = self.info["width"] / 2, self.info["height"] / 2
        self.scale = min(1, w / self.info["width"], h / self.info["height"])
        self.refresh()

    def native(self):
        self.scale = 1.0
        self.refresh()

    def offset(self):
        w, h = self.size_px()
        return round(w / 2 - self.scale * self.center[0]), round(
            h / 2 - self.scale * self.center[1]
        )

    def locate(self, point):
        a, b = self.offset()
        p = point * self.canvas.devicePixelRatioF()
        return (p.x() - a) / self.scale, (p.y() - b) / self.scale

    def zoom(self, factor, point=None):
        if not self.info:
            return
        if point is not None:
            x, y = self.locate(point)
        self.scale = max(
            min(1, 64 / max(self.info["width"], self.info["height"])), min(64, self.scale * factor)
        )
        if point is not None:
            u, v = self.locate(point)
            self.center = self.center[0] + x - u, self.center[1] + y - v
        self.refresh()

    def inspect(self, point):
        if not self.info:
            return
        x, y = map(math.floor, self.locate(point))
        bands = self.bands

        def work(stop, send):
            with self.source() as ds:
                values, alpha, pos = px.probe(ds, bands, x, y)
                coords = f" • طول و عرض مرکز  {pos[0]:.8f}, {pos[1]:.8f}" if pos else ""
                state = f"آلفا {alpha}" if alpha else "نامعتبر / شفاف"
                send(f"ستون {x} • سطر {y} (از صفر) • مقدار خام {values} • {state}{coords}")

        self.reader.start(work, self.values.setText, self.fail)

    def event(self, e):
        result = super().event(e)
        if e.type() == QEvent.DevicePixelRatioChange and getattr(self, "info", None):
            self.refresh()
        return result

    def cancel(self):
        self.tiles.cancel()
        self.timer.stop()
        self.status.setText("متوقف شد • با زوم یا جابه‌جایی ادامه دهید")

    def refresh(self):
        if not self.info:
            return
        self.tiles.cancel()
        self.center = tuple(
            max(0, min(self.info[k], v)) for k, v in zip(("width", "height"), self.center)
        )
        step = 2 ** max(0, math.floor(math.log2(1 / self.scale)))
        a, b = self.offset()
        w, h = self.size_px()

        def starts(offset, length, maximum):
            span = px.TILE * step
            return range(
                max(0, math.floor(-offset / self.scale / span) * span),
                min(maximum, math.ceil((length - offset) / self.scale)),
                span,
            )

        # Preserve visible cells even on 4K/8K displays. Downsample only
        # previews and never substitute another level at native zoom.
        while True:
            self.keys = [
                (step, x, y)
                for y in starts(b, h, self.info["height"])
                for x in starts(a, w, self.info["width"])
            ]
            if len(self.keys) <= 256 or step * self.scale >= 1:
                break
            step *= 2
        self.capacity = min(640, max(256, len(self.keys)))
        for key in self.keys:
            if key in self.cache:
                self.cache.move_to_end(key)
        while len(self.cache) > self.capacity:
            self.cache.popitem(last=False)
        self.step = step
        self.keys.sort(
            key=lambda k: math.hypot(
                k[1] + 128 * step - self.center[0], k[2] + 128 * step - self.center[1]
            )
        )
        self.timer.start()
        self.canvas.update()
        self.caption()

    def caption(self):
        ratio = f"{100 * self.scale:.5g}٪"
        how = "پیکسل اصلی" if self.scale >= 1 else f"پیش‌نمایش ۱/{self.step}"
        count = sum(k in self.cache for k in self.keys)
        renderer = "Qt CPU" if isinstance(self.canvas, Canvas) else "Qt OpenGL"
        self.status.setText(f"{ratio} • {how} • {count}/{len(self.keys)} کاشی • {renderer}")

    def load(self):
        missing = [key for key in self.keys if key not in self.cache]
        if not missing:
            return
        bands, mode, ranges = self.bands, self.mode, self.ranges

        def work(stop, send):
            with self.source() as ds:
                levels = ranges if ranges is not None else px.levels(ds, bands, mode, stop)
                send((None, levels))
                for key in missing:
                    if stop.is_set():
                        return
                    raw = px.tile(ds, bands, levels, key, stop)
                    if raw is not None:
                        send((key, image(raw)))

        self.tiles.start(work, self.receive, self.fail)

    def receive(self, pair):
        key, value = pair
        if key is None:
            self.ranges = value
            self.combo.setToolTip(str(value) if isinstance(value, list) else "جدول رنگ فایل")
        else:
            self.cache[key] = value
            while len(self.cache) > self.capacity:
                self.cache.popitem(last=False)
            self.caption()
            self.canvas.update()

    def paint(self, canvas):
        p = QPainter(canvas)
        try:
            p.fillRect(canvas.rect(), QColor("#172435"))
            if not self.info:
                return
            p.setRenderHint(QPainter.SmoothPixmapTransform, False)
            p.scale(1 / canvas.devicePixelRatioF(), 1 / canvas.devicePixelRatioF())
            a, b = self.offset()
            for key in self.keys:
                if key not in self.cache:
                    continue
                self.cache.move_to_end(key)
                step, x, y = key
                right = min(x + step * px.TILE, self.info["width"])
                bottom = min(y + step * px.TILE, self.info["height"])
                l, t, r, u = [round(v * self.scale) for v in (x, y, right, bottom)]
                p.drawImage(QRectF(a + l, b + t, r - l, u - t), self.cache[key])
        finally:
            p.end()
