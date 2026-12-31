"""Shared archive presentation and a cancellable, viewport-only filmstrip."""

from html import escape
import json
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from . import native_pixels as pixels
from .image_files import picture
from .geo import DATA
from .atlas_dream import DESIGN
from .native_ui import Worker, image

TEAL = "#54EAC6"
GOLD = "#ffbf60"
ICONS = json.loads((DATA / "lucide.json").read_text(encoding="utf8"))


# The same locally authored, path-only vector icons are used in both clients.
for symbol, path in DESIGN["icons"].items():
    ICONS[symbol] = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
                     'viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
                     f'stroke-linecap="round" stroke-linejoin="round"><path d="{path}"/></svg>')


@lru_cache(maxsize=256)
def icon(name, color="#deebf8", size=18):
    renderer = QSvgRenderer(ICONS[name].replace("currentColor", color).encode())
    result = QIcon()
    for ratio in (1, 2):
        pm = QPixmap(size * ratio, size * ratio)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        renderer.render(painter)
        painter.end()
        pm.setDevicePixelRatio(ratio)
        result.addPixmap(pm)
    return result


def fa(text):
    return str(text).translate(str.maketrans("0123456789,", "۰۱۲۳۴۵۶۷۸۹٬"))


def details(row):
    parts = [row["acquired"] or "تاریخ نامعلوم"]
    if row["resolution"]:
        parts.append(f"{row['resolution']:.3g} متر")
    if row.get("coverage") is not None:
        parts.append(f"{row['coverage']:.1f}٪ هندسی")
    return fa("   ·   ".join(parts))


def tooltip(text):
    # Qt auto-detects rich tooltip text. Keep file names and tags inert.
    return "<qt>" + escape(str(text)).replace("\n", "<br>") + "</qt>" if text else ""


def readable(row):
    # Missing or invalid geolocation is an error for maps only. Preserve
    # access to raw pixels for ordinary image inspection and annotation.
    return bool(row and row.get("geo_state") != "failed" and
                not (row.get("error") and not row.get("width")))


def preview(row, stop):
    with picture(row, sidecars=True) as ds:
        bands = pixels.display_bands(ds)
        step = max(1, (max(ds.width, ds.height) + pixels.TILE - 1) // pixels.TILE)
        # Skip costly sparse decodes on giant rasters without useful pyramids.
        level = max([1] + [n for n in ds.overviews(bands[0]) if n <= step])
        if step > level * 24:
            raise ValueError("برای پیش‌نمایش سریع به هرم تصویر نیاز است. تصویر اصلی را باز کنید.")
        ranges = pixels.levels(ds, bands, "auto", stop)
        if not stop.is_set():
            data = pixels.tile(ds, bands, ranges, (step, 0, 0), stop)
            if data is not None:
                return image(data)


class Cards(QStyledItemDelegate):
    def __init__(self, window, strip=False):
        super().__init__(window)
        self.window = window
        self.strip = strip

    def paint(self, p, opt, idx):
        if idx.row() >= len(self.window.items):
            return
        row = self.window.items[idx.row()]
        active = opt.state & QStyle.State_Selected
        hover = opt.state & QStyle.State_MouseOver
        focus = opt.state & QStyle.State_HasFocus
        theme = self.window.theme
        color = theme.accent if active else theme.muted
        box = opt.rect.adjusted(3, 2, -3, -2)
        p.save()
        try:
            # Remove the platform's square selection highlight behind rounded cards.
            if not self.strip:
                p.fillRect(opt.rect, QColor(theme.surface))
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(
                QPen(QColor(theme.ink if focus else theme.accent), 1.5) if active else Qt.NoPen
            )
            p.setBrush(QColor(theme.selected if active else theme.hover if hover else theme.card))
            p.drawRoundedRect(box, theme.radius, theme.radius)
            pic = self.window.gallery.cache.get(key(row))
            if self.strip:
                inset = theme.inset
                frame = box.adjusted(inset, inset, -inset, -29)
                if theme.key == "ocean":
                    p.setPen(QPen(QColor(theme.accent if active else theme.blue), 2))
                    p.drawLine(box.left()+16,box.bottom()-3,box.left()+43,box.bottom()-3)
            else:
                side = min(48, box.height() - 10)
                frame = QRect(box.right() - side - 8, box.center().y() - side // 2, side, side)
            path = QPainterPath()
            path.addRoundedRect(frame, min(theme.radius-2,14), min(theme.radius-2,14))
            p.fillPath(path, QColor(theme.hover))
            if pic is not None and not isinstance(pic, str):
                p.save()
                p.setClipPath(path)
                size = pic.size().scaled(frame.size(), Qt.KeepAspectRatioByExpanding)
                target = QRect(frame.topLeft(), size)
                target.moveCenter(frame.center())
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                p.drawImage(target, pic)
                p.restore()
            else:
                name = "ImageOff" if isinstance(pic, str) or row["error"] else "Image"
                if self.strip:
                    p.setPen(QColor(theme.muted))
                    p.drawText(
                        frame,
                        Qt.AlignCenter,
                        "در دسترس نیست" if isinstance(pic, str) else "بارگذاری…",
                    )
                else:
                    icon(name, color, 22).paint(p, frame)
            font = opt.font
            font.setPixelSize(13 if self.strip else 15)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(theme.accent if active else theme.ink))
            text = box.adjusted(8, 0, -8, 0)
            if self.strip:
                text.setTop(box.bottom() - 27)
                font.setBold(False)
                font.setPixelSize(11)
                p.setFont(font)
                p.setPen(QColor(theme.accent if active else theme.muted))
                number = QRect(text.left(), text.top(), 22, text.height())
                p.drawText(number, Qt.AlignCenter, fa(f"{idx.row()+1:02d}"))
                text.setLeft(text.left()+27)
                font.setBold(True)
                font.setPixelSize(13)
                p.setFont(font)
                p.setPen(QColor(theme.ink))
            else:
                text.setRight(frame.left() - 9)
                text.setTop(box.center().y() - 21)
                text.setHeight(23)
            if row["favorite"]:
                icon("Star", GOLD, 15).paint(p, QRect(text.left(), text.center().y() - 7, 15, 15))
                text.setLeft(text.left() + 21)
            if row["id"] in self.window.pair:
                slot = self.window.pair.index(row["id"]) + 1
                badge = QRect(text.left(), text.center().y() - 9, 18, 18)
                p.setBrush(QColor(theme.accent))
                p.setPen(Qt.NoPen)
                p.drawEllipse(badge)
                p.setPen(QColor(theme.on_accent))
                p.drawText(badge, Qt.AlignCenter, fa(slot))
                p.setPen(QColor(theme.ink))
                text.setLeft(text.left() + 22)
            name = Path(row["name"]).stem
            align = Qt.AlignAbsolute | Qt.AlignRight | Qt.AlignVCenter
            p.drawText(text, align, p.fontMetrics().elidedText(name, Qt.ElideMiddle, text.width()))
            if not self.strip:
                font.setBold(False)
                font.setPixelSize(12)
                p.setFont(font)
                p.setPen(QColor(theme.muted))
                meta = QRect(
                    box.left() + 6, box.center().y() + 1, frame.left() - box.left() - 15, 22
                )
                p.drawText(
                    meta,
                    align,
                    p.fontMetrics().elidedText(details(row), Qt.ElideLeft, meta.width()),
                )
        finally:
            p.restore()


def key(row):
    return row["id"], row["path"], row["mtime"], row["size"], row.get("seen")


class Gallery(QListWidget):
    def __init__(self, window):
        super().__init__()
        self.host = window
        self.job = Worker(self)
        self.cache = OrderedDict()
        self.timer = QTimer(self, singleShot=True, interval=105)
        self.timer.timeout.connect(self.load_visible)
        self.setFlow(QListWidget.LeftToRight)
        self.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setMouseTracking(True)
        self.setItemDelegate(Cards(window, True))
        self.horizontalScrollBar().valueChanged.connect(self.schedule)
        self.currentRowChanged.connect(self.choose)
        self.itemDoubleClicked.connect(lambda *_: window.open_image())
        self.setAccessibleName("گالری بندانگشتی")
        self.setFixedHeight(118)

    def choose(self, i):
        if i >= 0 and self.host.table.currentRow() != i:
            self.host.table.setCurrentCell(i, 0)

    def set_rows(self):
        self.clear()
        for row in self.host.items:
            item = QListWidgetItem(row["name"])
            item.setToolTip(tooltip(row["name"] + "\n" + details(row)))
            item.setSizeHint(self.card_size())
            self.addItem(item)
        self.schedule()

    def card_size(self):
        theme = self.host.theme
        height = self.height()-14
        return QSize(max(143, round((height-34-theme.inset)*theme.ratio)+2*theme.inset+6),height)

    def size_cards(self):
        size = self.card_size()
        for i in range(self.count()):
            self.item(i).setSizeHint(size)
        self.schedule()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.size_cards()

    def showEvent(self, event):
        super().showEvent(event)
        self.schedule()

    def hideEvent(self, event):
        self.cancel()
        super().hideEvent(event)

    def cancel(self):
        self.timer.stop()
        self.job.cancel()

    def retry_failed(self):
        for stamp, pic in list(self.cache.items()):
            if isinstance(pic, str):
                del self.cache[stamp]

    def schedule(self):
        self.cancel()
        if self.isVisible():
            self.timer.start()

    def load_visible(self):
        if not self.isVisible():
            return
        todo = []
        for i, row in enumerate(self.host.items):
            if self.viewport().rect().intersects(self.visualItemRect(self.item(i))):
                if key(row) in self.cache:
                    self.cache.move_to_end(key(row))
                else:
                    todo.append((i, row))

        def work(stop, send):
            for i, row in todo:
                if stop.is_set():
                    break
                try:
                    pic = preview(row, stop)
                except Exception as exc:
                    pic = str(exc)
                if not stop.is_set():
                    send((i, key(row), pic))

        if todo:
            self.job.start(work, self.receive)

    def receive(self, data):
        i, stamp, pic = data
        self.cache[stamp] = pic
        if len(self.cache) > 48:
            self.cache.popitem(last=False)
        if isinstance(pic, str):
            self.item(i).setToolTip(tooltip(pic))
        self.viewport().update()
        self.host.table.viewport().update()

    def wheelEvent(self, e):
        if e.angleDelta().y():
            scroll = self.horizontalScrollBar()
            scroll.setValue(scroll.value() - e.angleDelta().y())
        else:
            super().wheelEvent(e)

    def keyPressEvent(self, event):
        # QListView's horizontal list still follows LTR cursor order on some Qt platforms.
        if event.key() in (Qt.Key_Left, Qt.Key_Right) and self.count():
            step = 1 if event.key() == Qt.Key_Left else -1
            self.setCurrentRow(min(self.count() - 1, max(0, self.currentRow() + step)))
            event.accept()
            return
        super().keyPressEvent(event)
