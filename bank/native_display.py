"""Non-modal archive windows. Restore only on screens that still exist."""
from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QStackedWidget, QVBoxLayout

from . import analysis
from .facets import reliable
from .native_gallery import readable
from .native_map import Map
from .native_stage import Stage
from .native_ui import warn
from .native_workspace import action, flexible, label, row


def safe_rect(rect, screen):
    area = screen.availableGeometry().adjusted(8, 32, -8, -12)
    width = min(area.width(), max(650, rect.width()))
    height = min(area.height(), max(430, rect.height()))
    x = min(max(area.left(), rect.left()), area.right() - width + 1)
    y = min(max(area.top(), rect.top()), area.bottom() - height + 1)
    return QRect(x, y, width, height)


class Detached(QDialog):
    def __init__(self, host, key, secondary=False):
        super().__init__(host, Qt.Window)
        self.host, self.theme, self.geom_key = host, host.theme, "studio/" + key
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowIcon(host.windowIcon())
        self.secondary = secondary

    def position_window(self):
        saved = self.host.settings.value(self.geom_key)
        app = QApplication.instance()
        screens = app.screens()
        other = next((s for s in screens if s != self.host.screen()), None)
        screen = (other if self.secondary else self.host.screen()) or app.primaryScreen()
        if isinstance(saved, QRect) and saved.isValid():
            previous = app.screenAt(saved.center())
            if previous in screens:
                screen = previous
        else:
            saved = QRect(0, 0, 1120 if self.secondary else 1510, 800 if self.secondary else 930)
            saved.moveCenter(screen.availableGeometry().center())
        self.setGeometry(safe_rect(saved, screen))
        # Some platforms migrate windows *after* screenRemoved. Check again
        # on the event loop once native window positions have settled.
        self.recover = QTimer(self, singleShot=True, interval=200)
        self.recover.timeout.connect(self.relocate)
        app.screenRemoved.connect(self.on_removed)
        self.finished.connect(self.remember)

    def on_removed(self, screen):
        if screen.geometry().contains(self.geometry().center()):
            self.recover.start()

    def relocate(self):
        primary = QApplication.primaryScreen()
        if primary:
            self.showNormal()
            self.setGeometry(safe_rect(self.geometry(), primary))

    def remember(self, *_):
        self.recover.stop()
        self.host.settings.setValue(self.geom_key, self.normalGeometry())
        self.host.settings.sync()


class LinkedView(Detached):
    """Follow the studio selection without moving or filtering the main map."""
    def __init__(self, studio):
        super().__init__(studio.host, "detail", secondary=True)
        self.studio = studio
        self.setWindowTitle("نمای همگام  •  بانک تصویر")
        layout = QVBoxLayout(self)
        self.title = flexible(label("", "heading"))
        self.projected = QCheckBox("تصویر روی نقشه")
        self.projected.setChecked(True)
        self.original = action("۱:۱ واقعی", "Maximize2", self.open_original)
        row(layout, self.title, self.projected, self.original,
            action("", "X", self.close, "بستن نمای همگام", "quiet"))
        self.pages = QStackedWidget()
        self.map = Map(self.host.db)
        self.map.highlight = self.theme.accent
        self.map.surface, self.map.ink = self.theme.surface, self.theme.ink
        self.map.show_vectors = self.host.map.show_vectors
        self.map.load_boundaries(self.host.settings)
        self.map.reduced_motion = self.host.map.reduced_motion
        self.preview = Stage(self)
        self.pages.addWidget(self.map)
        self.pages.addWidget(self.preview)
        layout.addWidget(self.pages, 1)
        self.status = flexible(label("", "hint"))
        self.credit = flexible(label("", "hint"))
        self.map.raster_status.connect(self.render_status)
        self.map.status.connect(self.credit.setText)
        row(layout, self.status, self.credit,
            action("", "ChevronRight", lambda: studio.step(-1), "تصویر قبلی"),
            action("", "ChevronLeft", lambda: studio.step(1), "تصویر بعدی"))
        self.current = None
        self.projected.toggled.connect(self.refresh)
        self.delay = QTimer(self, singleShot=True, interval=115)
        self.delay.timeout.connect(self.refresh)
        self.finished.connect(self.shutdown)
        self.position_window()

    def render_status(self, message, running):
        if self.map.source_row:
            self.status.setText(message)

    def open_original(self):
        if self.current:
            try:
                self.host.photo(self.host.row(self.current["id"]), True)
            except ValueError as exc:
                warn(self, exc)

    def follow(self, item):
        self.current = item
        self.map.selected = None
        self.map.display_source(None)
        self.pages.setCurrentWidget(self.preview)
        self.preview.view([], "در حال بارگذاری…" if item else "تصویری انتخاب کنید.")
        self.title.setText(item["name"] if item else "")
        self.status.clear()
        self.credit.clear()
        self.original.setEnabled(readable(item))
        self.delay.start()

    def refresh(self):
        if not self.current:
            return
        try:
            item = self.host.row(self.current["id"])
            geom = analysis.footprint(item) if reliable(item) else None
        except ValueError as exc:
            self.follow(None)
            self.status.setText(str(exc))
            return
        on_map = bool(geom is not None and geom.area)
        self.projected.setEnabled(on_map)
        if on_map and self.projected.isChecked():
            self.preview.view([])
            self.pages.setCurrentWidget(self.map)
            self.map.selected = item["id"], item["name"]
            self.map.fit(geom.bounds)
            self.map.display_source(item)
        else:
            self.map.display_source(None)
            self.pages.setCurrentWidget(self.preview)
            self.preview.view([item] if readable(item) else [], item["error"])
            self.status.setText("پیش‌نمایش تصویر" if on_map else "نمایش فایل • مرجع مکانی قابل استفاده نیست")
            self.credit.clear()

    def shutdown(self, *_):
        self.delay.stop()
        self.preview.job.close()
        self.map.close_map()
