"""Bounded display previews, visual comparison and image-relative presentation marks."""
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import native_pixels as pixels
from .compare import common_view, dimensions
from .native_gallery import fa
from .native_raster import Frame, render
from .native_ui import Worker, image


def overview(row, stop):
    """Always fit the full source rectangle; marks refer to that whole rectangle."""
    with pixels.source(row["path"], row["mtime"]) as ds:
        bands = pixels.display_bands(ds)
        level = max([1] + [n for n in ds.overviews(bands[0]) if n <= max(ds.shape) / 640])
        if max(ds.shape) > level * 10240:
            raise ValueError("برای پیش‌نمایش به هرم تصویر نیاز است. نمایش ۱:۱ در گالری در دسترس است.")
        w, h = dimensions(ds.width, ds.height, min(1280, max(ds.shape)))
        ranges = pixels.levels(ds, bands, "auto", stop)
        if not stop.is_set():
            values, alpha = pixels.read(ds, bands, None, (h, w))
            return image(pixels.rgba(values, alpha, ranges))


class Stage(QWidget):
    marked = Signal(float, float)
    moved = Signal(int)
    ready = Signal(bool)

    def __init__(self, owner, annotations=False):
        super().__init__(owner)
        self.theme = owner.theme
        self.annotations = annotations
        self.job = Worker(self)
        self.photos = []
        self.marks = []
        self.split = 50
        self.message = "تصویری انتخاب کنید."
        self.setMinimumSize(150, 90)
        self.setAccessibleName("تصویر برای یادداشت" if annotations else "پیش‌نمایش خط زمان")

    def view(self, items, message="تصویری انتخاب کنید."):
        self.job.cancel()
        self.photos = []
        self.setCursor(Qt.ArrowCursor)
        self.message = message if not items else "آماده‌سازی تصویر…"
        self.ready.emit(False)
        self.update()
        if not items:
            return

        def load(stop, send):
            if len(items) == 1:
                photo = overview(items[0], stop)
                if photo is not None:
                    send([photo])
            else:
                bounds = common_view(items, 1, 0.5, 0.5)
                w, h = dimensions(bounds[2] - bounds[0], bounds[3] - bounds[1], 1280)
                photos, _, valid = render(items, Frame(bounds, w, h, 1.0), stop)
                if not valid.any():
                    raise ValueError("در این پیش‌نمایش، پیکسل معتبر مشترکی پیدا نشد.")
                send(photos)

        self.job.start(load, self.receive, lambda e: self.view([], str(e)))

    def receive(self, photos):
        self.photos = photos
        if len(photos) == 2:
            self.setCursor(Qt.SplitHCursor)
        elif self.annotations:
            self.setCursor(Qt.PointingHandCursor)
        self.ready.emit(len(photos) == 2)
        self.update()

    def target(self):
        if not self.photos:
            return QRect()
        rect = QRect(QPoint(), self.photos[0].size().scaled(self.size(), Qt.KeepAspectRatio))
        rect.moveCenter(self.rect().center())
        return rect

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            rect, pos = self.target(), event.position()
            if self.annotations and rect.contains(pos.toPoint()):
                self.marked.emit((pos.x() - rect.x()) / rect.width(), (pos.y() - rect.y()) / rect.height())
            else:
                self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if len(self.photos) == 2 and event.buttons() & Qt.LeftButton:
            rect = self.target()
            self.moved.emit(max(0, min(100, round(100 * (event.position().x() - rect.x()) / rect.width()))))

    def slide(self, value):
        self.split = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(self.theme.card))
            if not self.photos:
                painter.setPen(QColor(self.theme.muted))
                painter.drawText(self.rect().adjusted(14, 0, -14, 0),
                                 Qt.AlignCenter | Qt.TextWordWrap, self.message)
                return
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            frame = self.target()
            if len(self.photos) == 2:
                # Separate clips prevent a transparent pixel on one date from
                # showing data from the other date underneath.
                x = frame.x() + round(self.split * frame.width() / 100)
                for pic, left, right in ((self.photos[0], frame.x(), x),
                                         (self.photos[1], x, frame.right() + 1)):
                    painter.save()
                    painter.setClipRect(left, frame.y(), right - left, frame.height())
                    painter.drawImage(frame, pic)
                    painter.restore()
                painter.setPen(QPen(QColor("white"), 2))
                painter.drawLine(x, frame.top(), x, frame.bottom())
                painter.setBrush(QColor("#102842"))
                painter.drawEllipse(QPoint(x, frame.center().y()), 15, 15)
                painter.drawText(QRect(x - 14, frame.center().y() - 14, 28, 28), Qt.AlignCenter, "↔")
            else:
                painter.drawImage(frame, self.photos[0])
            for i, mark in enumerate(self.marks):
                point = QPoint(frame.x() + round(mark["x"] * (frame.width() - 1)),
                               frame.y() + round(mark["y"] * (frame.height() - 1)))
                painter.setPen(QPen(QColor("#102842"), 2))
                painter.setBrush(QColor("#54EAC6"))
                painter.drawEllipse(point, 12, 12)
                painter.drawText(QRect(point.x() - 12, point.y() - 12, 24, 24),
                                 Qt.AlignCenter, fa(i + 1))
        finally:
            painter.end()
