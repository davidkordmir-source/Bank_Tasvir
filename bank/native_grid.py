"""Viewport-driven contact sheet and acquisition filmstrip.

Only a scrollbar range represents the catalogue. The UI never constructs a
model row, widget or pixmap per file, even at the end of a large archive.
"""
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QFrame

from . import catalog
from .native_gallery import fa, icon, key, preview, readable
from .native_ui import Worker


def draw_image(painter, rect, photo, radius=8, *, crop=True):
    target = QRect(rect.topLeft(), photo.size().scaled(
        rect.size(), Qt.KeepAspectRatioByExpanding if crop else Qt.KeepAspectRatio))
    target.moveCenter(rect.center())
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.save()
    painter.setClipPath(clip, Qt.IntersectClip)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(target, photo)
    painter.restore()
    return target


def remember(cache, identifier, value, limit):
    cache[identifier] = value
    cache.move_to_end(identifier)
    while len(cache) > limit:
        cache.popitem(last=False)


class ContactSheet(QAbstractScrollArea):
    selected = Signal(object)
    activated = Signal()
    counted = Signal(int)
    loaded = Signal()
    MAX_PAGES = 12
    MAX_THUMBS = 96

    def __init__(self, owner):
        super().__init__(owner)
        self.theme, self.db = owner.theme, owner.host.db
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("گالری تصاویر • حرکت با کلیدهای جهت، ورود برای اصل تصویر")
        self.setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.reader, self.loader = Worker(self), Worker(self)
        self.delay = QTimer(self, interval=42, singleShot=True)
        self.delay.timeout.connect(self.request)
        self.params = {}
        self.pages, self.thumbs = OrderedDict(), OrderedDict()
        self.offline = set()
        self.count = 0
        self.current, self.hover = 0, -1
        self.cols, self.w, self.h = 1, 220, 185
        self.strip = False
        self.empty = "در حال جست‌وجو…"
        self.reading = self.loading = ()
        self.layout_grid()

    def shutdown(self):
        self.delay.stop()
        self.reader.close()
        self.loader.close()

    def apply(self, params, *, keep=False):
        self.reader.cancel()
        self.loader.cancel()
        self.reading = self.loading = ()
        self.params = dict(params)
        self.pages.clear()
        self.empty = "در حال جست‌وجو…"
        if not keep:
            self.current = self.count = 0
            self.bar().setValue(0)
            self.layout_grid()
            self.selected.emit(None)
        self.viewport().update()
        self.delay.start()

    def bar(self):
        return self.horizontalScrollBar() if self.strip else self.verticalScrollBar()

    def timeline(self, value):
        self.strip = value
        self.setMaximumHeight(152 if value else 16777215)
        self.setMinimumHeight(140 if value else 98)
        self.layout_grid()
        self.ensure_visible()

    def layout_grid(self):
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff if self.strip else Qt.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn if self.strip else Qt.ScrollBarAlwaysOff)
        width, height = self.viewport().width(), self.viewport().height()
        # Ensure the visible set fits the LRU even on a very large canvas.
        self.cols = 1 if self.strip else min(10, max(1, width // 228))
        self.w = 184 if self.strip else max(1, width // self.cols)
        self.h = max(1, height) if self.strip else max((height + 7) // 8, min(350, round(0.64 * self.w) + 58))
        size = width if self.strip else height
        length = self.count * self.w if self.strip else (
            (self.count + self.cols - 1) // self.cols) * self.h
        self.bar().setPageStep(max(1, size))
        self.bar().setSingleStep(self.w if self.strip else self.h // 4)
        self.bar().setRange(0, max(0, length - size))

    def showEvent(self, event):
        super().showEvent(event)
        self.delay.start()

    def hideEvent(self, event):
        self.delay.stop()
        self.reader.cancel()
        self.loader.cancel()
        self.reading = self.loading = ()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_grid()
        self.delay.start()

    def scrollContentsBy(self, dx, dy):
        self.hover = -1
        self.delay.start()
        self.viewport().update()

    def wheelEvent(self, event):
        if not self.strip:
            return super().wheelEvent(event)
        delta = event.pixelDelta().y() or round(event.angleDelta().y() * self.w / 120)
        if not delta:
            return super().wheelEvent(event)
        self.bar().setValue(self.bar().value() - delta)
        event.accept()

    def visible(self):
        pos = self.bar().value()
        step = self.w if self.strip else self.h
        last = pos + (self.viewport().width() if self.strip else self.viewport().height())
        return range(pos // step * self.cols, min(self.count, ((last + step - 1) // step) * self.cols))

    def item(self, index):
        page, i = divmod(index, catalog.PAGE_SIZE)
        items = self.pages.get(page, ())
        return items[i] if i < len(items) else None

    def request(self):
        if not self.params or not self.isVisible():
            return
        visible = self.visible()
        needed = {self.current // catalog.PAGE_SIZE, *(i // catalog.PAGE_SIZE for i in visible)}
        for page in needed.intersection(self.pages):
            self.pages.move_to_end(page)
        pages = tuple(sorted(needed.difference(self.pages),
                             key=lambda p: (p != self.current // catalog.PAGE_SIZE, p)))
        if pages and pages != self.reading:
            params = dict(self.params)
            self.reading = pages

            def read(stop, send):
                with catalog.connection(self.db) as db:
                    db.set_progress_handler(lambda: int(stop.is_set()), 2000)
                    for page in pages:
                        if stop.is_set():
                            return
                        send(catalog.results(db, {**params, "page": page + 1}))

            self.reader.start(read, self.receive, self.failed)
        self.load_pictures()

    def failed(self, error):
        self.reading = ()
        self.empty = str(error)
        self.count = 0
        self.layout_grid()
        self.selected.emit(None)
        self.counted.emit(0)
        self.viewport().update()

    def receive(self, result):
        page = result["page"] - 1
        self.reading = tuple(p for p in self.reading if p != page)
        self.count = result["count"]
        self.empty = "تصویری پیدا نشد. فیلترها و پوشه‌های فعال را بررسی کنید."
        self.current = max(0, min(self.current, self.count - 1))
        remember(self.pages, page, result["items"], self.MAX_PAGES)
        self.layout_grid()
        self.counted.emit(self.count)
        if page == self.current // catalog.PAGE_SIZE:
            self.selected.emit(self.item(self.current))
        self.viewport().update()
        self.delay.start()

    def load_pictures(self):
        todo = {}
        for i in (self.current, *self.visible()):
            item = self.item(i)
            if not item:
                continue
            k = key(item)
            if k in self.thumbs:
                self.thumbs.move_to_end(k)
            elif item.get("root_id") in self.offline:
                remember(self.thumbs, k, "پوشه در دسترس نیست.", self.MAX_THUMBS)
            elif not readable(item):
                remember(self.thumbs, k, item["error"], self.MAX_THUMBS)
            else:
                todo[k] = item
        if not todo or self.loading == tuple(todo):
            return
        self.loading = tuple(todo)

        def read(stop, send):
            for k, item in todo.items():
                if stop.is_set():
                    return
                try:
                    pic = preview(item, stop)
                except Exception as exc:
                    pic = str(exc)
                if pic is not None:
                    send((k, pic))

        self.loader.start(read, self.receive_picture)

    def receive_picture(self, pair):
        k, pic = pair
        self.loading = tuple(other for other in self.loading if other != k)
        remember(self.thumbs, k, pic, self.MAX_THUMBS)
        self.viewport().update()
        if (item := self.item(self.current)) and key(item) == k:
            self.loaded.emit()

    def ensure_visible(self):
        step = self.w if self.strip else self.h
        offset = self.current // self.cols * step
        bar = self.bar()
        if offset < bar.value():
            bar.setValue(offset)
        elif offset + step > bar.value() + bar.pageStep():
            bar.setValue(offset + step - bar.pageStep())

    def choose(self, index):
        if not self.count:
            return
        self.current = min(self.count - 1, max(0, index))
        self.ensure_visible()
        self.selected.emit(self.item(self.current))
        self.viewport().update()
        self.delay.start()

    def keyPressEvent(self, event):
        step = self.w if self.strip else self.h
        jumps = max(1, self.bar().pageStep() // step) * self.cols
        offsets = {Qt.Key_Left: 1, Qt.Key_Right: -1, Qt.Key_Up: -self.cols,
                   Qt.Key_Down: self.cols, Qt.Key_PageDown: jumps, Qt.Key_PageUp: -jumps,
                   Qt.Key_Home: -self.current, Qt.Key_End: self.count}
        if event.key() in offsets:
            self.choose(self.current + offsets[event.key()])
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.activated.emit()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def at(self, point):
        x, y = self.viewport().width() - 1 - point.x(), point.y()
        if self.strip:
            return (x + self.bar().value()) // self.w
        if x // self.w >= self.cols:
            return -1
        return (y + self.bar().value()) // self.h * self.cols + x // self.w

    def mousePressEvent(self, event):
        index = self.at(event.position().toPoint())
        if event.button() == Qt.LeftButton and 0 <= index < self.count:
            self.choose(index)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and 0 <= self.at(event.position().toPoint()) < self.count:
            self.activated.emit()

    def mouseMoveEvent(self, event):
        index = self.at(event.position().toPoint())
        if self.hover != index:
            self.hover = index
            self.viewport().setCursor(Qt.PointingHandCursor if 0 <= index < self.count else Qt.ArrowCursor)
            self.viewport().update()

    def leaveEvent(self, event):
        self.hover = -1
        self.viewport().update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        t = self.theme
        p = QPainter(self.viewport())
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(self.viewport().rect(), QColor(t.surface))
            if not self.count:
                p.setPen(QColor(t.muted))
                p.drawText(self.viewport().rect().adjusted(16, 0, -16, 0),
                           Qt.AlignCenter | Qt.TextWordWrap, self.empty)
                return
            for i in self.visible():
                if self.strip:
                    x = self.viewport().width() - self.w * (i + 1) + self.bar().value()
                    y = 0
                else:
                    x = self.viewport().width() - self.w * (1 + i % self.cols)
                    y = self.h * (i // self.cols) - self.bar().value()
                self.paint_card(p, i, QRect(x + 5, y + 5, self.w - 10, self.h - 10))
        finally:
            p.end()

    def paint_card(self, p, i, card):
        item, t, active = self.item(i), self.theme, self.current == i
        p.setPen(QPen(QColor(t.accent), 2) if active else Qt.NoPen)
        p.setBrush(QColor(t.selected if active else t.hover if self.hover == i else t.card))
        p.drawRoundedRect(card, t.radius, t.radius)
        pad = min(6, t.inset) if self.strip else t.inset
        frame = card.adjusted(pad, pad, -pad, -31 if self.strip else -56)
        pic = self.thumbs.get(key(item)) if item else None
        if pic is None or isinstance(pic, str):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t.hover))
            p.drawRoundedRect(frame, 9, 9)
            icon("ImageOff" if isinstance(pic, str) else "Image", t.muted, 24).paint(p, frame)
        else:
            draw_image(p, frame, pic)
        if not item:
            return
        font = self.font()
        font.setPixelSize(14)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(t.accent if active else t.ink))
        line = QRect(card.left() + 12, frame.bottom() + 3, card.width() - 24, 25)
        date = fa(item.get("acquired") or "تاریخ نامشخص")
        if self.strip:
            p.drawText(line, Qt.AlignCenter, date)
            return
        align = Qt.AlignAbsolute | Qt.AlignRight | Qt.AlignVCenter
        p.drawText(line, align, p.fontMetrics().elidedText(Path(item["name"]).stem, Qt.ElideMiddle, line.width()))
        font.setPixelSize(12)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor(t.muted))
        line.translate(0, 22)
        p.drawText(line, align, date)
        place = item.get("region") or item.get("country") or "مکان نامشخص"
        p.drawText(line, Qt.AlignAbsolute | Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(place, Qt.ElideRight, max(1, line.width() - 96)))
        if item.get("reviewed") or item.get("favorite"):
            badge = QRect(frame.left() + 7, frame.top() + 7, 26, 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(7, 22, 40, 204))
            p.drawEllipse(badge)
            symbol = "Check" if item.get("reviewed") else "Star"
            icon(symbol, "#54EAC6" if symbol == "Check" else "#ffbf60", 16).paint(p, badge)
