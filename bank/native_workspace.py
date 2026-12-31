"""Qt layout for the map-first workspace. No catalog or raster writes."""

import math
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QPainter, QPalette, QShortcut, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDial,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTableWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import quality
from .facets import reliable
from .geo import DATA
from .native_basemap import BasemapControls
from .native_gallery import TEAL, Cards, Gallery, fa, icon, tooltip
from .native_map import Map
from .atlas_dream import desktop_theme, theme_key
from .native_theme import THEMES, apply
from .native_ui import Worker
from .safety import IMAGE_EXTENSIONS, JP2_EXTENSIONS, TIFF_EXTENSIONS, local_output


def file_filter(title, extensions):
    return f"{title} ({' '.join('*'+ext for ext in sorted(extensions))})"


TIFF_FILTER = file_filter("GeoTIFF", TIFF_EXTENSIONS)
IMAGE_FILTER = ";;".join((file_filter("تصاویر", IMAGE_EXTENSIONS), TIFF_FILTER,
                         file_filter("JPEG 2000", JP2_EXTENSIONS), "ECW (*.ecw)"))


class ActionButton(QPushButton):
    def initStyleOption(self, option):
        super().initStyleOption(option)
        if option.text:
            option.text = "\u200f\u00a0" + option.text


class Picker(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        icon("ChevronDown", self.palette().color(QPalette.Text).name(), 16).paint(painter, 6, 0, 16, self.height())
        painter.end()


def action(text, symbol, callback, tip=None, kind="", color="#deebf8"):
    btn = ActionButton(text)
    btn.symbol = symbol
    btn.colored = color == TEAL
    btn.clicked.connect(lambda: callback())
    btn.setObjectName(kind)
    if color in ("#deebf8", TEAL):
        palette = QApplication.palette()
        role = QPalette.HighlightedText if kind=="primary" else QPalette.Highlight if btn.colored else QPalette.WindowText
        color = palette.color(role).name()
    btn.setIcon(icon(symbol, color))
    btn.setIconSize(QSize(18, 18))
    btn.setToolTip(tip or text)
    btn.setAccessibleName(tip or text)
    btn.setFixedHeight(34)
    if not text:
        btn.setFixedWidth(34)
    return btn


def label(text="", kind=""):
    out = QLabel(text)
    out.setTextFormat(Qt.PlainText)
    out.setObjectName(kind)
    return out


def row(layout, *controls, spacing=6):
    line = QHBoxLayout()
    line.setSpacing(spacing)
    layout.addLayout(line)
    for widget in controls:
        if widget is None:
            line.addStretch()
        else:
            line.addWidget(widget)
    return line


def page(name="", margin=0, spacing=8):
    widget = QWidget()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(spacing)
    return widget, layout


def flexible(widget):
    widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return widget


class ParameterWheel(QObject):
    """Scroll the enclosing form, never edit a value or zoom a map underneath it."""

    def eventFilter(self, widget, event):
        if event.type() != QEvent.Wheel:
            return False
        if isinstance(widget, QLineEdit):
            widget = widget.parentWidget()  # spin editor or editable combo
        if not isinstance(widget, (QAbstractSpinBox, QComboBox, QSlider, QDial)):
            # A combo popup's item view and scrollbars keep native navigation.
            return False

        event.accept()
        # Ignoring the wheel would bubble through non-scrollable overlays to
        # the map. Stop at a window boundary, including floating dialogs.
        while not widget.isWindow():
            widget = widget.parentWidget()
            if not isinstance(widget, QAbstractScrollArea):
                continue
            if event.angleDelta().isNull() and not event.pixelDelta().isNull():
                # Qt 6 scrollbars use angleDelta, which some trackpads omit.
                delta = event.pixelDelta()
                if abs(delta.x()) > abs(delta.y()):
                    bar = widget.horizontalScrollBar()
                    step = -delta.x() if widget.isRightToLeft() else delta.x()
                else:
                    bar, step = widget.verticalScrollBar(), delta.y()
                old = bar.value()
                if bar.isEnabled():
                    bar.setValue(old - step)
                if bar.value() != old:
                    break
            else:
                view = widget.viewport()
                pos = event.globalPosition()
                wheel = QWheelEvent(view.mapFromGlobal(pos), pos, event.pixelDelta(),
                                    event.angleDelta(), event.buttons(), event.modifiers(),
                                    event.phase(), event.inverted(), event.source(), event.pointingDevice())
                QApplication.sendEvent(view, wheel)
                if wheel.isAccepted():
                    break
        return True


def style(app):
    if not hasattr(app, "parameter_wheel"):
        app.parameter_wheel = ParameterWheel(app)
        app.installEventFilter(app.parameter_wheel)
    app.setLayoutDirection(Qt.RightToLeft)
    app.setStyle("Fusion")
    font_id = QFontDatabase.addApplicationFont(str(DATA / "Vazirmatn.ttf"))
    families = QFontDatabase.applicationFontFamilies(font_id)
    font = QFont(families[0] if families else "Tahoma")
    font.setPixelSize(14)
    app.setFont(font)
    apply(app, THEMES["graphite"])


class Workspace(BasemapControls):
    def build_workspace(self):
        self.analyzing = False
        settings_path = local_output(self.db.parent / "workspace.ini")
        self.settings = QSettings(str(settings_path), QSettings.IniFormat)
        self.theme = THEMES["graphite"]
        self.setMinimumSize(800, 455)
        self.map = Map(self.db)
        self.setCentralWidget(self.map)
        self.map.area.connect(self.set_region)
        self.map.marked.connect(self.marker)
        self.map.picked.connect(self.pick)
        self.map.raster_status.connect(self.render_message)
        self.gallery = Gallery(self)
        self.gallery.setContextMenuPolicy(Qt.CustomContextMenu)
        self.gallery.customContextMenuRequested.connect(lambda pos: self.context_menu(pos, self.gallery))

        self.base_job = Worker(self)
        self.map.show_vectors = self.settings.value("vectors", True, type=bool)
        self.map.load_boundaries(self.settings)
        self.focusing = False
        self.motion_preference = self.settings.value("reducedMotion", False, type=bool)
        self.economy = self.settings.value("atlas/economy", False, type=bool)
        self.update_motion()
        self.header = QWidget(self.map)
        self.header.setObjectName("deck")
        self.brand, head = page("atlasBrand", 6, 0)
        self.brand.setParent(self.header)
        self.panel_button = action("", "Compass", self.toggle_panel, "آرشیو  •  Ctrl+B", "logo")
        self.panel_button.setFixedSize(40, 40)
        self.panel_button.setIconSize(QSize(24, 24))
        box, title = page(spacing=0)
        title.addWidget(label("بانک تصویر", "brand"))
        self.subtitle = label("Atlas Dream", "atlasWord")
        title.addWidget(self.subtitle)
        row(head, self.panel_button, box, spacing=12)

        self.modes, modes = page("switch", 4, 0)
        self.modes.setParent(self.header)
        self.base_btn = action("نقشه", "AtlasMap", self.atlas_map, kind="mode")
        self.archive_btn = action("آرشیو", "AtlasArchive", lambda:self.switch_tab(0), "آرشیو تصاویر  •  Alt+1", "mode")
        self.archive_btn.setCheckable(True)
        self.projects_btn = action("پروژه‌ها", "AtlasProjects", self.open_projects,
                                   "مدیر پروژه‌ها  •  Ctrl+Shift+P", "mode")
        self.image_btn = action("تصویر", "Image", lambda: self.image_mode(True), kind="mode")
        self.compare_btn = action("قبل و بعد", "SquareSplitHorizontal", self.compare_flow, kind="mode")
        self.base_btn.setCheckable(True)
        self.image_btn.setCheckable(True)
        self.base_btn.setChecked(True)
        self.base_btn.setToolTip("نمای نقشه  •  Alt+0")
        self.image_btn.setToolTip("نمایش تصویر انتخابی روی نقشه  •  Ctrl+I")
        self.studio_btn = action("استودیو", "AtlasGallery", self.open_studio,
                                 "استودیوی آرشیو  •  Ctrl+Shift+G", "mode")
        self.workbench_btn = action("کارگاه", "AtlasWorkbench", self.open_workbench,
                                    "کارگاه پردازش و پشتیبان‌گیری  •  Ctrl+Shift+W", "mode")
        self.ortho_btn = action("ارتوفوتو", "Images", self.open_ortho,
                                "تولید ارتوفوتو و موزاییک  •  Ctrl+Shift+U", "mode")
        self.resolution_btn = action("افزایش وضوح", "Maximize2", self.open_resolution,
                                     "افزایش وضوح  •  Ctrl+Shift+R", "mode")
        self.globe_btn = action("کرهٔ سه‌بعدی", "Earth", self.open_globe, kind="mode")
        self.cartography_btn = action("کارتوگرافی", "Layers", self.open_cartography, kind="mode")
        self.mode_titles = {b: b.text() for b in (
            self.base_btn, self.archive_btn, self.projects_btn, self.studio_btn, self.workbench_btn,
            self.image_btn, self.compare_btn, self.ortho_btn,
            self.resolution_btn, self.globe_btn, self.cartography_btn)}
        row(modes, *self.mode_titles, spacing=3)
        self.offline, offline = page("atlasActions", 5, 0)
        self.offline.setParent(self.header)
        self.live_status = flexible(label("●  آفلاین", "live"))
        self.live_status.setAlignment(Qt.AlignAbsolute | Qt.AlignLeft | Qt.AlignVCenter)
        self.guide = action("", "AtlasHelp", self.help, "راهنما  •  F1", "quiet")
        self.theme_btn = action("", "AtlasStyle", self.choose_theme, "ظاهر و حرکت  •  Ctrl+T", "quiet")
        self.quick_btn = action("", "AtlasCommand", lambda:self.commands.open(palette=True),
                                "فرمان سریع  •  Ctrl+K", "atlasQuick", color=TEAL)
        self.focus_btn = action("", "AtlasFocus", self.toggle_focus, "حالت تمرکز  •  Ctrl+Shift+F", "quiet")
        row(offline, self.live_status, self.quick_btn, self.focus_btn, self.theme_btn, self.guide, spacing=3)
        self.focus_exit, exit_row = self.floating(4, "atlasFocusExit")
        self.focus_back = action("بازگشت   Esc", "AtlasBack", self.toggle_focus, "خروج از تمرکز", "quiet")
        exit_row.addWidget(self.focus_back)
        self.focus_exit.hide()

        self.panel, self.side = self.floating(12, "panel")
        self.stack = QStackedWidget()
        self.tabs = QButtonGroup(self)
        self.tabs.setExclusive(False)
        self.rail, rail = self.floating(5, "navigation")
        rail.setSpacing(2)
        for i, (name, symbol) in enumerate(
            [
                ("آرشیو", "AtlasArchive"),
                ("لایه‌ها", "Layers"),
                ("تحلیل", "ChartNoAxesCombined"),
                ("عکس‌ها", "AtlasGallery"),
            ]
        ):
            btn = QToolButton()
            btn.setText(name)
            btn.setAccessibleName(name)
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(21, 21))
            btn.symbol = symbol
            btn.setCheckable(True)
            btn.setFixedSize(56, 55)
            rail.addWidget(btn)
            if i == 3:
                self.film = btn
                btn.setToolTip("گالری عکس‌ها  •  Ctrl+G")
                btn.clicked.connect(self.toggle_gallery)
            else:
                self.tabs.addButton(btn, i)
                btn.setToolTip(name + f"  •  Alt+{i + 1}")
                btn.clicked.connect(lambda _, i=i: self.switch_tab(i))
        self.panel_heading = label("آرشیو تصاویر", "section")
        self.hide_panel = action("", "X", self.toggle_panel, "بستن پنل", "quiet")
        self.panel_title = QWidget()
        heading = QVBoxLayout(self.panel_title)
        heading.setContentsMargins(0, 0, 0, 0)
        row(heading, self.panel_heading, None, self.hide_panel)
        self.side.addWidget(self.panel_title)
        self.side.addWidget(self.stack, 1)
        self.archive_page()
        self.layer_page()
        self.analysis_page()
        self.map_controls()
        self.gallery_box, film = self.floating(5,"atlasFilm")
        film.addWidget(self.gallery)
        self.ribbon, status = self.floating(0, "ribbon")
        status.setContentsMargins(17, 0, 17, 0)
        self.credit = flexible(label("آماده‌سازی نقشه…", "credit"))
        self.credit.setLayoutDirection(Qt.LeftToRight)
        self.credit.setAlignment(Qt.AlignVCenter | Qt.AlignAbsolute | Qt.AlignLeft)
        self.coords = label("", "reading")
        self.coords.setLayoutDirection(Qt.LeftToRight)
        self.coords.setFixedWidth(198)
        self.level = label("", "reading")
        self.level.setFixedWidth(100)
        self.grid = label("WGS 84", "reading")
        self.grid.setFixedWidth(58)
        self.scale_text = label("", "reading")
        self.scale_text.setFixedWidth(150)
        self.scale_text.setToolTip("مقیاس تقریبی افقی در مرکز نقشه")
        for text in (self.coords, self.level, self.scale_text):
            text.setAlignment(Qt.AlignCenter)
        fields = row(status, self.grid, self.coords, self.level, self.scale_text, self.credit, spacing=12)
        fields.setStretch(4, 1)
        self.map.position.connect(self.readout)
        self.map.status.connect(self.set_credit)
        self.raster_label = label("", "render")
        self.raster_label.setParent(self.map)
        self.raster_label.hide()
        self.summary, summary = self.floating(10)
        desc, col = page(spacing=0)
        self.selected_name = flexible(label("", "heading"))
        self.selected_meta = flexible(label("", "hint"))
        col.addWidget(self.selected_name)
        col.addWidget(self.selected_meta)
        self.inspect_btn = action(
            "بازرس تصویر", "ScanSearch", self.inspect_selected, kind="primary"
        )
        row(summary, desc, self.inspect_btn)
        self.progress = flexible(label("", "status"))
        self.progress.setWordWrap(True)
        self.cancel_btn = action("توقف", "X", self.stop, "توقف تحلیل و بررسی  •  Esc")
        self.activity, activity = self.floating(4)
        row(activity, self.progress, self.cancel_btn)
        self.activity.hide()
        self.notice = QTimer(self, interval=3400, singleShot=True)
        self.notice.timeout.connect(self.activity.hide)
        self.map.resized.connect(self.adapt)
        self.panel.setVisible(self.settings.value("sidebar", False, type=bool))
        self.film.setChecked(self.settings.value("gallery", False, type=bool))
        self.compact = None
        self.shortcuts()
        self.update_basemap(self.map.basemap.info())
        self.set_theme(desktop_theme(self.settings.value("theme", "graphite"),
                                     self.settings.value("atlas/oceanBase")))
        self.sync_actions()

    def floating(self, margin, name="floatBox"):
        pane, layout = page(name, margin)
        pane.setParent(self.map)
        return pane, layout

    def run_menu(self, menu, position):
        menu.exec(position)
        # Some Qt backends keep the closed popup active and swallow shortcuts.
        if QApplication.activeWindow() is menu:
            self.activateWindow()
        menu.deleteLater()

    def choose_theme(self):
        self.commands.open()

    def update_motion(self):
        from .startup import system_reduced
        self.map.reduced_motion = self.motion_preference or self.economy or system_reduced()
        if self.map.reduced_motion:
            self.map.motion.stop()
            from .native_dream import Trace
            for transition in self.findChildren(Trace):
                transition.dismiss()

    def reduce_motion(self, enabled):
        self.motion_preference = bool(enabled)
        self.settings.setValue("reducedMotion", self.motion_preference)
        self.update_motion()

    def set_economy(self, enabled, refresh=True):
        self.economy = bool(enabled)
        self.settings.setValue("atlas/economy", self.economy)
        self.update_motion()
        if refresh:
            self.set_theme(self.theme.key)

    def toggle_preference(self, motion):
        if motion:
            self.reduce_motion(not self.motion_preference)
        else:
            self.set_economy(not self.economy)
        self.feedback(("کاهش حرکت" if motion else "حالت کم‌مصرف") +
                      (" فعال شد" if (self.motion_preference if motion else self.economy) else " غیرفعال شد"))

    def atlas_map(self):
        self.panel.hide()
        if self.image_btn.isChecked():
            self.image_mode(False)
        self.adapt()
        self.map.setFocus()
        self.reveal(self.modes)

    def reveal(self, surface):
        from .native_dream import reveal
        reveal(self, surface)

    def toggle_focus(self):
        if self.focusing:
            self.focusing = False
            for widget in self.focus_visible:
                widget.show()
            self.panel.setVisible(self.focus_sidebar)
            self.raster_label.setVisible(self.map.source_row is not None)
            self.focus_exit.hide()
            if not self.focus_was_fullscreen and self.isFullScreen():
                self.fullscreen()
            self.adapt()
            self.map.setFocus()
            self.reveal(self.modes)
            return
        self.focus_was_fullscreen = self.isFullScreen()
        self.focus_sidebar = not self.panel.isHidden()
        widgets = (self.header, self.rail, self.zoom_box, self.area_box, self.ribbon,
                   self.source_box, self.region_box, self.panel, self.gallery_box, self.summary, self.raster_label)
        self.focus_visible = [w for w in widgets if not w.isHidden()]
        self.focusing = True
        for widget in widgets:
            widget.hide()
        if not self.focus_was_fullscreen:
            self.fullscreen()
        self.focus_exit.show()
        self.focus_exit.raise_()
        self.map.setFocus()
        self.adapt()

    def set_theme(self, key):
        key = theme_key(key)
        if key == "ocean":
            # Keep the last compatible choice readable by the two-theme app.
            previous = "ice" if self.settings.value("theme") == "ice" else "graphite"
            self.settings.setValue("theme", previous)
            self.settings.setValue("atlas/oceanBase", previous)
        else:
            self.settings.remove("atlas/oceanBase")
            self.settings.setValue("theme", key)
        self.theme = c = THEMES[key]
        self.map.highlight, self.map.surface, self.map.ink = c.accent, c.surface, c.ink
        apply(QApplication.instance(), c, self.economy)
        self.compact = None
        self.commands.update_tips()
        for btn in self.findChildren(ActionButton):
            color = (
                c.on_accent
                if btn.objectName() in ("primary", "logo")
                else c.accent
                if btn.colored
                else c.ink
            )
            btn.setIcon(icon(btn.symbol, color, btn.iconSize().width()))
        from .startup import brand
        if self.windowIcon().isNull():
            self.setWindowIcon(brand())
        for tool in (self.projects_dialog, self.workbench, self.studio):
            if tool is not None:
                tool.restyle(c)
        self.panel_button.setIcon(self.windowIcon())
        self.panel_button.setIconSize(QSize(36,36))
        self.badge.setPixmap(self.windowIcon().pixmap(38,38))
        self.sync_actions()
        self.map.update()

    def switch_tab(self, index):
        if not self.panel.isHidden() and index == self.stack.currentIndex():
            self.toggle_panel()
        else:
            self.show_tab(index)

    def readout(self, x, y):
        if abs(x) <= 180 and abs(y) <= 90:
            lon, lat = ("E" if x >= 0 else "W"), ("N" if y >= 0 else "S")
            self.coords.setText(f"{abs(y):.5f}° {lat}    {abs(x):.5f}° {lon}")
        else:
            self.coords.setText("—")
        world = min(self.map.width() / 360, self.map.height() / 180)
        zoom = self.map.scale / max(world, 1e-6)
        self.level.setText("زوم  " + fa((f"{zoom:.1f}" if zoom < 100 else f"{zoom:,.0f}") + "×"))
        step = 111320 * math.cos(math.radians(self.map.center[1])) / self.map.scale
        resolution = f"{step / 1000:.2f} km/px" if step >= 1000 else f"{step:.3g} m/px"
        self.scale_text.setText("≈ " + resolution)

    def sync_status(self):
        alert = bool(self.unavailable)
        if alert:
            text = "قطع ارتباط  ·  " + fa(len(self.unavailable))
        elif self.poll.isActive():
            text = "در حال بررسی"
        elif getattr(self, "has_roots", False):
            text = "همگام‌سازی فعال"
        else:
            text = "آفلاین"
        self.live_status.setText("●  " + text)
        self.live_status.setToolTip(
            "نقشه و پردازش محلی" + ("\nپوشه‌های دور از دسترس\n" + "\n".join(self.unavailable) if alert else "")
        )
        if alert != self.live_status.property("alert"):
            self.live_status.setProperty("alert", alert)
            self.live_status.style().polish(self.live_status)

    def set_credit(self, text):
        self.credit.setText(text)
        self.credit.setToolTip(tooltip(text))

    def render_message(self, text, busy):
        self.raster_label.setToolTip(text)
        if text.startswith("خطا"):
            self.feedback(text)
        self.raster_label.setText(
            self.raster_label.fontMetrics().elidedText(text, Qt.ElideRight, 295)
        )
        self.raster_label.setVisible(self.map.source_row is not None and not self.focusing)
        self.raster_label.adjustSize()
        self.raster_label.resize(min(320, self.raster_label.sizeHint().width() + 5), 27)

    def inspect_selected(self):
        if self.items:
            self.open_image()
        elif self.has_roots:
            self.show_tab(0)
        else:
            self.folder()

    def image_mode(self, enabled):
        if enabled and not self.items:
            self.show_tab(0)
            self.feedback("برای نمایش روی نقشه، پوشهٔ تصاویر را به آرشیو اضافه کنید.")
            enabled = False
        if enabled:
            item = self.row()
            if not reliable(item) or self.focus is None:
                self.feedback("برای نمایش روی نقشه، تصویر با مرجع مکانی معتبر انتخاب کنید.")
                enabled = False
        self.image_btn.setChecked(enabled)
        self.base_btn.setChecked(not enabled)
        self.map.display_source(item if enabled else None)
        if enabled and self.region is None and self.focus.area:
            self.map.fit(self.focus.bounds)
        if not enabled:
            self.raster_label.hide()
        self.adapt()
        self.overlay()

    def fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self.was_maximized else self.showNormal()
        else:
            self.was_maximized = self.isMaximized()
            self.showFullScreen()

    def archive_page(self):
        panel, layout = page()
        self.archive_layout = layout
        self.stack.addWidget(panel)
        row(
            layout,
            action("باز کردن تصویر", "FileImage", self.direct, "باز کردن تصویر اصلی • Ctrl+O"),
            action(
                "افزودن پوشه",
                "FolderPlus",
                self.folder,
                "افزودن و همگام‌سازی خودکار پوشه • Ctrl+Shift+O",
                "primary",
            ),
        )
        self.search = QLineEdit()
        self.search.setPlaceholderText("جست‌وجوی تصویر، منطقه یا CRS")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.query)
        self.search.setFixedHeight(34)
        self.search.textChanged.connect(self.search_changed)
        self.search_delay = QTimer(self, singleShot=True, interval=360)
        self.search_delay.timeout.connect(self.query)
        row(
            layout,
            self.search,
            action("", "Search", self.query, "جست‌وجو  •  Ctrl+F"),
            action("پوشه‌ها", "FolderTree", self.manage_sources, "مدیریت پوشه‌ها  •  Ctrl+Shift+M", "quiet"),
        )
        self.filter = Picker()
        for key, title in quality.LABELS.items():
            self.filter.addItem(title, key)
        self.filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter.setMinimumContentsLength(9)
        self.filter.view().setMinimumWidth(265)
        self.filter.activated.connect(self.select_filter)
        self.groups = flexible(Picker())
        self.groups.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.groups.activated.connect(self.group)
        for widget, name in [(self.groups, "دسته"), (self.filter, "فیلتر")]:
            widget.setAccessibleName(name)
            widget.setFixedHeight(32)
        self.manage_btn = action("", "FolderTree", self.manage_region, "ذخیره یا مدیریت محدوده  •  Ctrl+S", "quiet")
        self.quality_btn = action("", "ChartPie", self.configure_quality, "تنظیم آستانهٔ ابر", "quiet")
        self.groups.view().setMinimumWidth(275)
        row(layout, self.groups, self.manage_btn)
        row(layout, self.filter, self.quality_btn)
        self.table = QTableWidget(0, 1)
        self.table.setAccessibleName("تصاویر آرشیو")
        self.table.setItemDelegate(Cards(self))
        self.table.setMouseTracking(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().hide()
        self.table.setTabKeyNavigation(False)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_image())
        self.table.itemSelectionChanged.connect(self.select)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.setMinimumHeight(58)
        layout.addWidget(self.table, 1)
        self.empty = label("بارگذاری آرشیو…", "hint")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty_board, empty = page("inspector", 12, 10)
        self.badge = badge = label()
        badge.setPixmap(icon("Images", TEAL, 38).pixmap(38, 38))
        badge.setAlignment(Qt.AlignCenter)
        empty.addStretch()
        empty.addWidget(badge)
        empty.addWidget(self.empty)
        self.start_folder = action("انتخاب پوشه", "FolderPlus", self.folder, color=TEAL)
        self.start_folder.hide()
        row(empty, None, self.start_folder, None)
        empty.addStretch()
        layout.addWidget(self.empty_board, 1)
        self.table.hide()
        self.count = flexible(label("", "hint"))
        self.count.setAlignment(Qt.AlignCenter)
        self.prev_btn = action(
            "", "ChevronRight", lambda: self.query(self.page - 1), "صفحهٔ قبل", "quiet"
        )
        self.next_btn = action(
            "", "ChevronLeft", lambda: self.query(self.page + 1), "صفحهٔ بعد", "quiet"
        )
        row(layout, self.prev_btn, self.count, self.next_btn)
        self.inspector, info = page("inspector", 9, 5)
        layout.addWidget(self.inspector)
        self.title = flexible(label("", "heading"))
        self.meta = flexible(label("", "hint"))
        self.favorite = action("", "Star", self.star, "تغییر علاقه  •  Ctrl+D", "quiet")
        self.locator = action("", "LocateFixed", self.locate, "موقعیت تصویر روی نقشه", "quiet")
        self.file_actions = action("", "FolderOpen", self.file_menu,
                                   "نمایش در پوشه، گزارش و مدیریت تصویر", "quiet")
        row(info, self.title, self.file_actions, self.locator, self.favorite)
        self.place = flexible(label("", "accent"))
        self.place.setTextFormat(Qt.PlainText)
        info.addWidget(self.place)
        info.addWidget(self.meta)
        self.comparison = action(
            "انتخاب برای مقایسه",
            "CopyPlus",
            self.add_pair,
            "انتخاب یا حذف از مقایسه  •  Ctrl+Space",
        )
        row(
            info,
            action(
                "نمای اصلی ۱:۱",
                "Maximize2",
                lambda: self.photo(self.row(), True),
                "نمای اصلی ۱:۱  •  Ctrl+1",
                "",
                TEAL,
            ),
            self.comparison,
        )
        self.inspector.hide()

    def scroll_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel, layout = page(margin=3)
        scroll.setWidget(panel)
        self.stack.addWidget(scroll)
        return layout

    def layer_page(self):
        layout = self.scroll_page()
        layout.addWidget(label("نقشهٔ پایه", "heading"))
        self.source_note = label("", "hint")
        self.source_note.setWordWrap(True)
        layout.addWidget(self.source_note)
        layout.addWidget(action("انتخاب نقشه از فایل", "FolderOpen", self.choose_basemap, kind="primary"))
        self.tile_folder_btn = action("پوشهٔ کاشی  ·  XYZ / TMS", "FolderTree", self.choose_tile_folder)
        layout.addWidget(self.tile_folder_btn)
        row(
            layout,
            action("ماهواره‌ای جهان", "Earth", lambda: self.select_basemap("")),
            action("نمای کامل", "Maximize2", self.map.fit_basemap),
        )
        layout.addWidget(action("نقشهٔ برداری  ·  PMTiles", "Map", self.planet, kind="tool", color=TEAL))
        self.add_boundary_controls(layout)
        layout.addSpacing(8)
        layout.addWidget(label("لایهٔ برداری", "heading"))
        self.layer_info = label("برای نمایش مرزها یک شیپ‌فایل اضافه کنید.", "hint")
        self.layer_info.setWordWrap(True)
        layout.addWidget(self.layer_info)
        self.visible = QCheckBox("نمایش شیپ روی نقشه")
        self.visible.setChecked(True)
        self.visible.toggled.connect(self.overlay)
        layout.addWidget(self.visible)
        layout.addWidget(action("شیپ‌فایل", "Layers", self.shape, kind="tool", color=TEAL))
        self.use_btn = action(
            "محدوده از شیپ", "SquareDashed", self.use_layer, kind="tool", color=TEAL
        )
        self.create_btn = action(
            "ساخت دسته از شیپ‌فایل", "FolderTree", self.create, kind="tool", color=TEAL
        )
        layout.addWidget(self.use_btn)
        layout.addWidget(self.create_btn)
        layout.addSpacing(8)
        layout.addWidget(label("پروژه", "heading"))
        layout.addWidget(
            action("محدودهٔ پروژه", "FileJson", self.geojson, "انتخاب GeoJSON", "tool", TEAL)
        )
        layout.addStretch()

    def analysis_page(self):
        layout = self.scroll_page()
        layout.addWidget(label("مقایسهٔ زمانی", "heading"))
        self.pair_names = label("", "hint")
        self.pair_names.setWordWrap(True)
        layout.addWidget(self.pair_names)
        self.compare_tool = action(
            "مقایسه و نقشهٔ تغییرات", "SquareSplitHorizontal", self.changes, kind="tool", color=TEAL
        )
        layout.addWidget(self.compare_tool)
        self.history_btn = action(
            "ماشین زمان نقطه", "History", self.timeline, kind="tool", color=TEAL
        )
        layout.addWidget(self.history_btn)
        self.position_hint = label("برای ماشین زمان روی نقشه کلیک کنید.", "hint")
        self.position_hint.setWordWrap(True)
        layout.addWidget(self.position_hint)
        layout.addSpacing(6)
        layout.addWidget(label("سنجش محدوده", "heading"))
        self.scope_hint = label("", "hint")
        self.scope_hint.setWordWrap(True)
        layout.addWidget(self.scope_hint)
        self.area_buttons = []
        for text, symbol, callback in [
            ("پوشش معتبر تصویر", "ScanSearch", self.measure),
            ("نقشهٔ کمبود", "Grid2X2", self.gaps),
            ("پوشش با عکس کمتر", "ChartPie", self.plan),
        ]:
            btn = action(text, symbol, callback, kind="tool", color=TEAL)
            self.area_buttons.append(btn)
            layout.addWidget(btn)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setLayoutDirection(Qt.RightToLeft)
        self.report.setPlaceholderText("نتیجهٔ تحلیل اینجا نمایش داده می‌شود.")
        self.report.setMinimumHeight(104)
        self.report.setTabChangesFocus(True)
        layout.addWidget(self.report, 1)
        layout.addStretch()

    def map_controls(self):
        self.source_box, source = self.floating(4)
        self.source_btn = action("نقشهٔ پایه", "Layers", self.basemap_menu, kind="quiet", color=TEAL)
        self.fit_btn = action("", "Maximize2", self.map.fit_basemap, "نمای کامل نقشهٔ پایه  •  Ctrl+9", "quiet")
        row(source, self.source_btn, self.fit_btn, spacing=2)
        self.zoom_box, layout = self.floating(4)
        layout.setSpacing(2)
        for symbol, callback, tip in [
            ("Plus", lambda: self.map.zoom_at(1.5), "بزرگ‌نمایی"),
            ("Minus", lambda: self.map.zoom_at(1 / 1.5), "کوچک‌نمایی"),
            ("Maximize2", self.fullscreen, "تمام‌صفحه  •  F11"),
            ("Earth", self.map.world_view, "جهان  •  Ctrl+0"),
            ("LocateFixed", self.locate, "موقعیت تصویر"),
        ]:
            self.map_locate = action("", symbol, callback, tip, "quiet")
            layout.addWidget(self.map_locate)
        self.goto_btn = action("", "MapPin", self.open_coordinates, "رفتن به مختصات  •  Ctrl+Shift+J", "quiet")
        layout.addWidget(self.goto_btn)
        self.area_box, layout = self.floating(4)
        self.draw = action("", "SquareDashed", lambda: None, "رسم کادر  •  Shift و کشیدن", "quiet")
        self.draw.setCheckable(True)
        self.draw.toggled.connect(self.map.set_box)
        self.clear_btn = action("", "X", lambda: self.set_region(None), "پاک کردن کادر", "quiet")
        layout.addWidget(self.draw)
        layout.addWidget(self.clear_btn)
        self.region_box, layout = self.floating(4)
        self.region_btn = action("ذخیرهٔ محدوده", "FolderPlus", self.manage_region,
                                 "مدیریت محدوده  •  Ctrl+S", "primary")
        layout.addWidget(self.region_btn)

    def select_filter(self):
        if self.region is not None and self.filter.currentData() in ("missing", "failed", "hidden"):
            # A spatial constraint would make the non-spatial review queues unreachable.
            self.set_region(None)
        else:
            self.query()

    def context_menu(self, pos, view=None):
        view = view or self.table
        i = view.indexAt(pos).row()
        if 0 <= i < len(self.items):
            self.table.setCurrentCell(i, 0)
            self.file_menu(view.viewport().mapToGlobal(pos))

    def file_menu(self, position=None):
        i = self.table.currentRow()
        if not 0 <= i < len(self.items):
            return
        item = self.items[i]
        menu = QMenu(self)
        for name, callback in [
            ("باز کردن تصویر", self.open_image),
            ("موقعیت", self.locate),
            ("تغییر علاقه", self.star),
            ("انتخاب برای مقایسه", self.add_pair),
            ("مشخصات و مسیر فایل", self.properties),
            ("مدیر پروژه‌ها", self.open_projects),
            ("شناسنامه پردازش تصاویر", lambda: self.open_projects(True)),
        ]:
            entry = menu.addAction(name, callback)
            if callback in (self.locate, self.add_pair):
                entry.setEnabled(reliable(item))
        self.archive.add_actions(menu, self, item)
        self.run_menu(menu, position or self.file_actions.mapToGlobal(self.file_actions.rect().bottomLeft()))

    def remove_selected(self):
        index = self.table.currentRow()
        if 0 <= index < len(self.items):
            self.archive.remove(self, self.items[index])

    def shortcuts(self):
        from .native_dream import CommandSet
        self.commands = CommandSet(self, dict(
            palette=lambda: self.commands.open(palette=True),
            map=self.atlas_map, archive=lambda: self.show_tab(0), projects=self.open_projects,
            history=lambda: self.open_projects(True), gallery=self.film.click, focus=self.toggle_focus,
            appearance=self.choose_theme, keys=lambda: self.commands.open(keys=True),
            search=self.find_image, panel=self.toggle_panel, add=self.folder, studio=self.open_studio,
            workbench=self.open_workbench, goto=self.open_coordinates, help=self.help, globe=self.open_globe,
            cartography=self.open_cartography,
            motion=lambda: self.toggle_preference(True), performance=lambda: self.toggle_preference(False),
            open=self.direct, region=self.manage_region, basemap=self.basemap_menu, world=self.map.world_view,
            fit=self.map.fit_basemap, zoomIn=lambda: self.map.zoom_at(1.5), zoomOut=lambda: self.map.zoom_at(1/1.5),
            sources=self.manage_sources, ortho=self.open_ortho, resolution=self.open_resolution,
            compare=self.compare_flow, fullscreen=lambda:self.toggle_focus() if self.focusing else self.fullscreen(),
            image=lambda:self.image_mode(not self.image_btn.isChecked()),
            layers=lambda:self.show_tab(1), analysis=lambda:self.show_tab(2),
            pair=self.add_pair, favorite=self.star, native=lambda:self.photo(self.row(),True), properties=self.properties,
        ))
        QShortcut("Esc", self, activated=self.escape)
        for view in [self.gallery, self.table]:
            QShortcut("Delete", view, activated=self.remove_selected, context=Qt.WidgetShortcut)
            for key in ("Return", "Enter"):
                QShortcut(
                    key,
                    view,
                    activated=lambda: self.open_image() if self.items else None,
                    context=Qt.WidgetShortcut,
                )

    def escape(self):
        if self.focusing:
            self.toggle_focus()
        elif self.cancel_btn.isVisible():
            self.stop()
        elif self.draw.isChecked():
            self.draw.setChecked(False)
        elif self.search.hasFocus():
            self.search.clear()
        elif self.map.request.isActive() or (
            self.map.raster.future and not self.map.raster.future.done()
        ):
            self.map.cancel_pixels()
        elif not self.panel.isHidden():
            self.toggle_panel()
        elif self.film.isChecked():
            self.film.click()
        elif self.isFullScreen():
            self.fullscreen()
        elif self.map.source_row:
            self.image_mode(False)

    def search_changed(self):
        self.search_delay.start()

    def find_image(self):
        self.show_tab(0)
        self.search.setFocus()
        self.search.selectAll()

    def show_tab(self, index):
        self.panel.show()
        self.stack.setCurrentIndex(index)
        self.adapt()
        self.tabs.button(index).setFocus()
        self.reveal(self.panel)

    def toggle_panel(self):
        self.panel.setVisible(self.panel.isHidden())
        self.adapt()
        self.panel_button.setFocus()
        self.reveal(self.modes if self.panel.isHidden() else self.panel)

    def toggle_gallery(self):
        self.adapt()
        if not self.items and self.film.isChecked():
            self.feedback("گالری با اولین نتیجهٔ آرشیو باز می‌شود.")
        if self.film.isChecked() and self.items:
            self.gallery.setFocus()
            self.gallery.scrollToItem(self.gallery.currentItem())
            self.reveal(self.gallery_box)

    def compare_flow(self):
        if len(self.pair) == 2:
            self.changes()
        else:
            self.show_tab(0)
            self.feedback("در آرشیو دو تصویر را به ترتیب به مقایسه اضافه کنید.")

    def place_notice(self):
        width = min(
            500,
            self.map.width() - 28,
            self.progress.fontMetrics().horizontalAdvance(self.progress.text()) + 115,
        )
        height = (
            52
            if self.progress.fontMetrics().horizontalAdvance(self.progress.text()) > width - 100
            else 42
        )
        # Keep progress clear of the filmstrip and of the active side panel.
        right = self.panel.x() - 8 if not self.panel.isHidden() else self.map.width() - 8
        bottom = self.gallery_box.y() - 12 if not self.gallery_box.isHidden() else self.map.height() - 114
        width = min(width, max(240, right-144))
        self.activity.setGeometry((right-width+64)//2, max(84,bottom-height), width, height)

    def feedback(self, text, busy=False):
        self.notice.stop()
        self.progress.setText(text)
        self.progress.setToolTip(text)
        self.progress.show()
        self.place_notice()
        self.activity.show()
        self.activity.raise_()
        self.cancel_btn.setVisible(busy or self.poll.isActive() or self.analyzing)
        if not self.analyzing and not busy and not self.poll.isActive():
            self.notice.start()

    def sync_actions(self):
        self.sync_status()
        self.visible.setEnabled(self.layer is not None)
        self.create_btn.setEnabled(bool(self.table_data))
        self.use_btn.setEnabled(self.polygon is not None)
        self.history_btn.setEnabled(bool(self.point))
        self.groups.setToolTip(self.groups.currentText())
        self.clear_btn.setVisible(self.region is not None)
        self.region_btn.setText("ویرایش محدوده" if self.project else "ذخیرهٔ محدوده")
        self.region_btn.setIcon(icon("FolderTree" if self.project else "FolderPlus", self.theme.on_accent))
        pair = self.pair_rows()
        self.compare_tool.setEnabled(len(pair) == 2)
        self.scope_hint.setText(
            (
                "دستهٔ فعال  ·  " + self.groups.currentText()
                if self.project
                else "محدودهٔ انتخابی روی نقشه"
            )
            if self.region is not None
            else "روی نقشه کادر بکشید یا یک دسته انتخاب کنید."
        )
        for i, btn in enumerate(self.area_buttons):
            btn.setEnabled(self.region is not None and (i != 0 or bool(self.items)))
        self.compare_btn.setText("قبل و بعد" + ("  " + fa(len(self.pair)) if self.pair else ""))
        names = "   ←   ".join(Path(row["name"]).stem for row in pair)
        self.pair_names.setText(names or "دو تصویر را در آرشیو به مقایسه اضافه کنید.")
        self.compare_btn.setToolTip(names or "انتخاب دو تصویر برای مقایسه")
        self.table.viewport().update()
        self.gallery.viewport().update()
        for control in (self.map_locate, self.locator, self.comparison):
            control.setEnabled(self.focus is not None)
        i = self.table.currentRow()
        if 0 <= i < len(self.items):
            item = self.items[i]
            added = item["id"] in self.pair
            self.comparison.setText("حذف از مقایسه" if added else "انتخاب برای مقایسه")
            self.comparison.setIcon(
                icon("Check", self.theme.accent) if added else icon("CopyPlus", self.theme.ink)
            )
            self.favorite.setIcon(
                icon("Star", self.theme.accent if item["favorite"] else self.theme.muted)
            )

            self.selected_name.setText(
                self.selected_name.fontMetrics().elidedText(
                    Path(item["name"]).stem, Qt.ElideMiddle, 144
                )
            )
            # A filename suffix need not describe the actual image format.
            size = item.get("size")
            self.selected_meta.setText(
                fa(f"{item['width'] or '—'} × {item['height'] or '—'}") +
                (f"   ·   {size/1_000_000:.2f} MB" if size is not None else "")
            )
            self.inspect_btn.setText("بازرس تصویر")
            self.inspect_btn.setIcon(icon("ScanSearch", self.theme.on_accent))
        else:
            initial = not getattr(self, "has_roots", False)
            self.selected_name.setText("اتصال به پوشه" if initial else "آرشیو تصاویر")
            self.selected_meta.setText("روی سیستم یا شبکه" if initial else "در انتظار تصویر")
            self.inspect_btn.setText("انتخاب پوشه" if initial else "باز کردن آرشیو")
            self.inspect_btn.setIcon(icon("FolderPlus" if initial else "Archive", self.theme.on_accent))
        self.adapt()

    def arrange_header(self, width, gap, height):
        """Allocate measured widths before revealing labels. Keep the primary routes in place."""
        margin = 6 if self.compact else 12
        bh = height - margin
        brand = 158
        status = width >= 1160
        self.live_status.setVisible(status)
        self.guide.setVisible(width >= 970)
        actions = 260 if status else 158 if width>=970 else 121
        self.header.setGeometry(0,0,width,height)
        self.brand.setGeometry(width-gap-brand,margin,brand,bh)
        self.subtitle.setVisible(not self.compact)
        self.offline.setGeometry(gap,margin,actions,bh)
        room = width - brand - actions - 4*gap
        main = [self.base_btn, self.archive_btn, self.projects_btn, self.workbench_btn, self.studio_btn]
        extra = []
        if self.items or self.image_btn.isChecked():
            extra.append(self.image_btn)
        if self.pair or (self.items and width>=1220):
            extra.append(self.compare_btn)
        extra.extend((self.ortho_btn,self.resolution_btn))
        if width >= 950:
            extra.extend((self.globe_btn,self.cartography_btn))
        active = main + extra
        frame = 10 + 3*(len(active)-1)
        widths = {btn:40 for btn in active}
        budget = room-frame-sum(widths.values())
        captions = {}
        for btn in active:
            title = self.mode_titles[btn]
            if btn is self.compare_btn and self.pair:
                title += "  " + fa(len(self.pair))
            amount = btn.fontMetrics().horizontalAdvance(title)+48
            if amount-40 <= budget and (btn in main or width>=1390):
                captions[btn] = title
                budget -= amount-40
                widths[btn] = amount
        for btn in self.mode_titles:
            btn.setVisible(btn in active)
            if btn in active:
                btn.setText(captions.get(btn,""))
                btn.setFixedWidth(widths[btn])
        total = frame+sum(widths.values())
        self.modes.setGeometry(gap*2+actions+(room-total)//2,margin,total,bh)
        self.archive_btn.setChecked(not self.panel.isHidden() and self.stack.currentIndex()==0)
        self.base_btn.setChecked(not self.image_btn.isChecked() and not self.archive_btn.isChecked())

    def adapt(self):
        if not hasattr(self, "compact"):
            return
        w, h = self.map.width(), self.map.height()
        self.focus_exit.setGeometry(w-174,16,158,44)
        if self.focusing:
            self.place_notice()
            return
        compact = w < 1120 or h < 645
        tight = h < 560
        if self.compact != compact:
            self.compact = compact
            self.side.setContentsMargins(*([8 if compact else self.theme.inset+8] * 4))
            self.side.setSpacing(4 if compact else 9)
            self.table.verticalHeader().setDefaultSectionSize(54 if compact else 70 if self.theme.key=="ocean" else 66)
            self.gallery.setFixedHeight(94 if compact else self.theme.shelf)
            self.gallery.size_cards()
            self.inspector.layout().setContentsMargins(*([5 if compact else 10] * 4))
        gap = 9 if compact else 16
        bar_h = 58 if compact else 70
        footer = 28 if compact else 32
        top = bar_h + gap
        side = 318 if compact else (384 if self.theme.key=="ocean" else 370)
        self.arrange_header(w, gap, bar_h)
        # Keep the actions and a full row usable at the 800x455 minimum.
        self.archive_layout.setSpacing(3 if tight else 8)
        self.inspector.layout().setSpacing(2 if tight else 5)
        self.meta.setVisible(not tight)
        self.place.setVisible(not tight)
        self.badge.setVisible(not tight)
        self.ribbon.setGeometry(0, h - footer, w, footer)
        self.scale_text.setVisible(w >= 980)
        self.grid.setVisible(w >= 900)
        self.rail.setGeometry(w - gap - 68, top, 68, 238)
        self.panel_title.setVisible(not tight)
        self.panel_heading.setText(("آرشیو تصاویر", "نقشه و لایه‌ها", "تحلیل مکانی")[self.stack.currentIndex()])
        self.panel.setGeometry(w - gap - 78 - side, top, side, h - top - gap - footer)
        self.zoom_box.setGeometry(gap, top, 44, 224)
        self.area_box.setGeometry(gap, top + 234, 44, 85 if self.region is not None else 44)
        right = w - gap if self.panel.isHidden() else self.panel.x() - 10
        self.gallery_box.setVisible(self.film.isChecked() and bool(self.items))
        bottom = h - gap - footer
        if not self.gallery_box.isHidden():
            gh = self.gallery.height() + 12
            self.gallery_box.setGeometry(gap, bottom - gh, right - gap, gh)
            bottom -= gh + 9
        self.summary.setVisible(self.panel.isHidden())
        self.summary.setGeometry(w - gap - 294, bottom - 64, 294, 64)
        if self.summary.isVisible() and self.rail.geometry().bottom() >= bottom - 64:
            self.summary.move(w - gap - 372, bottom - 64)
        # Keep the location button and basemap selector separate when a
        # filmstrip is open at minimum height.
        source_x = gap + (52 if self.zoom_box.geometry().bottom() >= bottom - 50 else 0)
        self.source_box.setGeometry(source_x, bottom - 44, 148, 44)
        self.region_box.setVisible(self.region is not None)
        self.region_box.setGeometry(source_x+156, bottom - 44, 166, 44)
        if self.area_box.geometry().bottom() >= self.source_box.y() - 6:
            self.area_box.move(gap + 52, top)
        self.raster_label.setGeometry(
            gap + (104 if compact else 54), top,
            min(310, self.raster_label.sizeHint().width() + 6), 28
        )
        for i, btn in enumerate(self.tabs.buttons()):
            btn.setChecked(not self.panel.isHidden() and i == self.stack.currentIndex())
        for btn in (*self.tabs.buttons(), self.film):
            color = self.theme.accent if btn.isChecked() else self.theme.muted
            btn.setIcon(icon(btn.symbol, color, 21))
        for btn in self.mode_titles:
            color = self.theme.on_accent if btn.isChecked() else self.theme.muted
            btn.setIcon(icon(btn.symbol, color, 17))
        self.place_notice()
