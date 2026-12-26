"""Qt layout for the map-first workspace. No catalog or raster writes."""

from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .geo import DATA
from .native_gallery import TEAL, Cards, Gallery, fa, icon
from .native_map import Map
from .native_theme import THEMES, apply
from .native_ui import button


class ActionButton(QPushButton):
    def initStyleOption(self, option):
        super().initStyleOption(option)
        if option.text:
            option.text = "\u200f\u00a0" + option.text


class Picker(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        icon("ChevronDown", "#aac0d5", 16).paint(painter, 6, 0, 16, self.height())
        painter.end()


def action(text, symbol, callback, tip=None, kind="", color="#deebf8"):
    btn = ActionButton(text)
    btn.symbol = symbol
    btn.colored = color == TEAL
    btn.clicked.connect(lambda: callback())
    btn.setObjectName(kind)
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


def style(app):
    app.setLayoutDirection(Qt.RightToLeft)
    app.setStyle("Fusion")
    font_id = QFontDatabase.addApplicationFont(str(DATA / "Vazirmatn.ttf"))
    families = QFontDatabase.applicationFontFamilies(font_id)
    font = QFont(families[0] if families else "Tahoma")
    font.setPixelSize(14)
    app.setFont(font)
    apply(app, THEMES["graphite"])


class Workspace:
    def build_workspace(self):
        self.analyzing = False
        self.settings = QSettings(str(self.db.parent / "workspace.ini"), QSettings.IniFormat)
        self.theme = THEMES["graphite"]
        self.setMinimumSize(800, 455)
        self.map = Map(self.db)
        self.setCentralWidget(self.map)
        self.map.area.connect(self.set_region)
        self.map.marked.connect(self.marker)
        self.map.picked.connect(self.pick)
        self.map.raster_status.connect(self.render_message)
        self.gallery = Gallery(self)

        self.header, head = self.floating(9)
        self.panel_button = action("", "Crosshair", self.toggle_panel, "آرشیو  •  Ctrl+B", "logo")
        self.panel_button.setFixedSize(40, 40)
        self.panel_button.setIconSize(QSize(22, 22))
        box, title = page(spacing=0)
        title.addWidget(label("بانک تصویر", "brand"))
        title.addWidget(label("فضای کار نقشه", "hint"))
        row(head, self.panel_button, box, spacing=12)

        self.modes, modes = self.floating(4)
        self.base_btn = button("نقشه", lambda: self.image_mode(False))
        self.image_btn = button("تصویر", lambda: self.image_mode(True))
        self.compare_btn = button("قبل و بعد", self.compare_flow)
        for btn in (self.base_btn, self.image_btn, self.compare_btn):
            btn.setObjectName("mode")
            btn.setFixedHeight(33)
        self.base_btn.setCheckable(True)
        self.image_btn.setCheckable(True)
        self.base_btn.setChecked(True)
        self.base_btn.setToolTip("نقشهٔ پایه")
        self.image_btn.setToolTip("نمایش TIFF انتخابی روی نقشه  •  Ctrl+I")
        row(modes, self.base_btn, self.image_btn, self.compare_btn, spacing=1)
        self.offline, offline = self.floating(3)
        self.guide = action("آفلاین", "CircleHelp", self.help, "راهنما  •  F1", "quiet", TEAL)
        self.guide.setFixedHeight(27)
        row(offline, self.guide)
        self.theme_btn = action(
            "ظاهر", "Blend", self.choose_theme, "ظاهر  •  Ctrl+T", "float", TEAL
        )
        self.theme_btn.setParent(self.map)

        self.panel, self.side = self.floating(12, "panel")
        self.stack = QStackedWidget()
        self.tabs = QButtonGroup(self)
        self.tabs.setExclusive(False)
        self.rail, rail = self.floating(5)
        rail.setSpacing(2)
        for i, (name, symbol) in enumerate(
            [
                ("آرشیو", "Archive"),
                ("لایه‌ها", "Layers"),
                ("تحلیل", "ChartNoAxesCombined"),
                ("عکس‌ها", "Image"),
            ]
        ):
            btn = QToolButton()
            btn.setText(name)
            btn.setAccessibleName(name)
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(18, 18))
            btn.symbol = symbol
            btn.setCheckable(True)
            btn.setFixedSize(52, 49)
            rail.addWidget(btn)
            if i == 3:
                self.film = btn
                btn.setToolTip("گالری عکس‌ها  •  Ctrl+G")
                btn.clicked.connect(self.toggle_gallery)
            else:
                self.tabs.addButton(btn, i)
                btn.setToolTip(name + f"  •  Alt+{i + 1}")
                btn.clicked.connect(lambda _, i=i: self.switch_tab(i))
        self.side.addWidget(self.stack, 1)
        self.archive_page()
        self.layer_page()
        self.analysis_page()
        self.map_controls()
        self.gallery_box, film = self.floating(5)
        film.addWidget(self.gallery)
        self.credit = label("آماده‌سازی نقشه…", "credit")
        self.credit.setParent(self.map)
        self.credit.setWordWrap(True)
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
        self.set_theme(self.settings.value("theme", "graphite"))
        self.sync_actions()

    def floating(self, margin, name="floatBox"):
        pane, layout = page(name, margin)
        pane.setParent(self.map)
        return pane, layout

    def choose_theme(self):
        menu = QMenu(self)
        for key, c in THEMES.items():
            choice = menu.addAction(
                icon("Check" if self.theme == c else "Blend", self.theme.accent), c.title
            )
            choice.triggered.connect(lambda _, key=key: self.set_theme(key))
        menu.exec(self.theme_btn.mapToGlobal(self.theme_btn.rect().bottomLeft()))
        menu.deleteLater()

    def set_theme(self, key):
        if key not in THEMES:
            key = "graphite"
        self.settings.setValue("theme", key)
        self.theme = c = THEMES[key]
        self.map.highlight, self.map.surface, self.map.ink = c.accent, c.surface, c.ink
        apply(QApplication.instance(), c)
        self.theme_btn.setText("ظاهر  ·  " + c.title)
        for btn in self.findChildren(ActionButton):
            color = (
                c.on_accent
                if btn.objectName() in ("primary", "logo")
                else c.accent
                if btn.colored
                else c.ink
            )
            btn.setIcon(icon(btn.symbol, color, btn.iconSize().width()))
        for btn in self.rail.findChildren(QToolButton):
            btn.setIcon(icon(btn.symbol, c.ink))
        self.badge.setPixmap(icon("Images", c.accent, 38).pixmap(38, 38))
        self.sync_actions()
        self.map.update()

    def switch_tab(self, index):
        if not self.panel.isHidden() and index == self.stack.currentIndex():
            self.toggle_panel()
        else:
            self.show_tab(index)

    def set_credit(self, text):
        self.credit.setText(
            "TIFF  •  WGS 84  •  رنگ خودکار"
            if self.map.source_row and "OpenStreetMap" not in text and "Natural Earth" not in text
            else text
        )
        self.credit.setToolTip(text)
        self.adapt()

    def render_message(self, text, busy):
        self.raster_label.setToolTip(text)
        if text.startswith("خطا"):
            self.feedback(text)
        self.raster_label.setText(
            self.raster_label.fontMetrics().elidedText(text, Qt.ElideRight, 295)
        )
        self.raster_label.setVisible(self.map.source_row is not None)
        self.raster_label.adjustSize()
        self.raster_label.resize(min(320, self.raster_label.sizeHint().width() + 5), 27)

    def inspect_selected(self):
        if self.items:
            self.open_image()
        else:
            self.show_tab(0)

    def image_mode(self, enabled):
        if enabled and not self.items:
            self.show_tab(0)
            self.feedback("برای نمایش روی نقشه، پوشهٔ TIFF را به آرشیو اضافه کنید.")
            enabled = False
        if enabled:
            item = self.row()
            if not item["crs"] or item["manual"] or item["error"] or self.focus is None:
                self.feedback("برای نمایش روی نقشه، تصویر با مرجع مکانی معتبر انتخاب کنید.")
                enabled = False
        self.image_btn.setChecked(enabled)
        self.base_btn.setChecked(not enabled)
        self.map.display_source(item if enabled else None)
        if enabled and self.region is None and self.focus.area:
            self.map.fit(self.focus.bounds)
        if not enabled:
            self.raster_label.hide()
        self.set_credit(self.credit.toolTip())
        self.overlay()

    def fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self.was_maximized else self.showNormal()
        else:
            self.was_maximized = self.isMaximized()
            self.showFullScreen()

    def archive_page(self):
        panel, layout = page()
        self.stack.addWidget(panel)
        row(
            layout,
            action("باز کردن TIFF", "FileImage", self.direct, "باز کردن تصویر اصلی • Ctrl+O"),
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
            action("", "RefreshCw", self.rescan, "بررسی مجدد پوشه", "quiet"),
        )
        self.filter = Picker()
        self.filter.addItems(["همهٔ تصاویر", "علاقه‌ها", "بدون موقعیت"])
        self.filter.activated.connect(lambda: self.query())
        self.groups = flexible(Picker())
        self.groups.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.groups.activated.connect(self.group)
        for widget, name in [(self.groups, "دسته"), (self.filter, "فیلتر")]:
            widget.setAccessibleName(name)
            widget.setFixedHeight(32)
        row(layout, self.groups, self.filter)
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
        row(info, self.title, self.locator, self.favorite)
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
        layout.addWidget(label("پروژه و نقشهٔ پایه", "heading"))
        layout.addWidget(
            action("محدودهٔ پروژه", "FileJson", self.geojson, "انتخاب GeoJSON", "tool", TEAL)
        )
        layout.addWidget(
            action("نقشهٔ جهانی", "Earth", self.planet, "انتخاب آرشیو محلی PMTiles", "tool", TEAL)
        )
        note = label(
            "نقشهٔ پایه آفلاین است. برای جزئیات خیابان‌ها در جهان، فایل محلی PMTiles را انتخاب کنید.",
            "hint",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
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
        self.zoom_box, layout = self.floating(4)
        layout.setSpacing(2)
        for symbol, callback, tip in [
            ("Plus", lambda: self.map.zoom(1.5), "بزرگ‌نمایی"),
            ("Minus", lambda: self.map.zoom(1 / 1.5), "کوچک‌نمایی"),
            ("Maximize2", self.fullscreen, "تمام‌صفحه  •  F11"),
            ("Earth", self.map.world_view, "جهان"),
            ("LocateFixed", self.locate, "موقعیت تصویر"),
        ]:
            self.map_locate = action("", symbol, callback, tip, "quiet")
            layout.addWidget(self.map_locate)
        self.area_box, layout = self.floating(4)
        self.draw = action("", "SquareDashed", lambda: None, "رسم کادر  •  Shift و کشیدن", "quiet")
        self.draw.setCheckable(True)
        self.draw.toggled.connect(lambda value: setattr(self.map, "box", value))
        self.clear_btn = action("", "X", lambda: self.set_region(None), "پاک کردن کادر", "quiet")
        layout.addWidget(self.draw)
        layout.addWidget(self.clear_btn)

    def context_menu(self, pos):
        i = self.table.rowAt(pos.y())
        if i < 0:
            return
        self.table.setCurrentCell(i, 0)
        menu = QMenu(self)
        for name, callback in [
            ("باز کردن تصویر", self.open_image),
            ("موقعیت", self.locate),
            ("تغییر علاقه", self.star),
            ("انتخاب برای مقایسه", self.add_pair),
            ("مشخصات و مسیر فایل", self.properties),
        ]:
            menu.addAction(name, callback)
        menu.exec(self.table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def shortcuts(self):
        for keys, fn in [
            ("Ctrl+O", self.direct),
            ("Ctrl+Shift+O", self.folder),
            ("Ctrl+F", self.find_image),
            ("Ctrl+B", self.toggle_panel),
            ("Ctrl+G", self.film.click),
            ("Ctrl+Return", self.compare_flow),
            ("F1", self.help),
            ("F11", self.fullscreen),
            ("Ctrl+T", self.choose_theme),
            ("Ctrl+I", lambda: self.image_mode(not self.image_btn.isChecked())),
            ("Esc", self.escape),
        ]:
            QShortcut(keys, self, activated=fn)
        for i in range(3):
            QShortcut(f"Alt+{i + 1}", self, activated=lambda i=i: self.show_tab(i))
        for keys, fn in [
            ("Ctrl+Space", self.add_pair),
            ("Ctrl+D", self.star),
            ("Ctrl+1", lambda: self.photo(self.row(), True)),
            ("Alt+Return", self.properties),
        ]:
            QShortcut(keys, self, activated=lambda fn=fn: fn() if self.items else None)
        for view in [self.gallery, self.table]:
            for key in ("Return", "Enter"):
                QShortcut(
                    key,
                    view,
                    activated=lambda: self.open_image() if self.items else None,
                    context=Qt.WidgetShortcut,
                )

    def escape(self):
        if self.cancel_btn.isVisible():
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

    def toggle_panel(self):
        self.panel.setVisible(self.panel.isHidden())
        self.adapt()
        self.panel_button.setFocus()

    def toggle_gallery(self):
        self.adapt()
        if not self.items and self.film.isChecked():
            self.feedback("گالری با اولین نتیجهٔ آرشیو باز می‌شود.")
        if self.film.isChecked() and self.items:
            self.gallery.setFocus()
            self.gallery.scrollToItem(self.gallery.currentItem())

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
        self.activity.setGeometry(
            (self.map.width() - width) // 2, self.map.height() - height - 90, width, height
        )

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
        self.visible.setEnabled(self.layer is not None)
        self.create_btn.setEnabled(bool(self.table_data))
        self.use_btn.setEnabled(self.polygon is not None)
        self.history_btn.setEnabled(bool(self.point))
        self.groups.setToolTip(self.groups.currentText())
        self.clear_btn.setVisible(self.region is not None)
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
        self.map_locate.setEnabled(bool(self.items))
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
            self.selected_meta.setText(
                fa(f"{item['width'] or '—'} × {item['height'] or '—'}   ·   TIFF")
            )
            self.inspect_btn.setText("بازرس تصویر")
        else:
            self.selected_name.setText("بانک تصویر")
            self.selected_meta.setText("انتخاب تصویر از آرشیو")
            self.inspect_btn.setText("باز کردن آرشیو")
        self.adapt()

    def adapt(self):
        if not hasattr(self, "compact"):
            return
        w, h = self.map.width(), self.map.height()
        compact = w < 1120 or h < 630
        if self.compact != compact:
            self.compact = compact
            self.side.setContentsMargins(*([7 if compact else 12] * 4))
            self.side.setSpacing(4 if compact else 10)
            self.table.verticalHeader().setDefaultSectionSize(53 if compact else 62)
            self.gallery.setFixedHeight(92 if compact else 126)
            self.inspector.layout().setContentsMargins(*([5 if compact else 9] * 4))
        gap = 10 if compact else 20
        top = 80 if compact else 114
        side = 318 if compact else 362
        self.header.setGeometry(w - gap - 174, gap, 174, 63)
        self.offline.setGeometry(gap, gap, 102, 35)
        self.modes.setGeometry((w - 222) // 2, gap, 222, 43)
        self.rail.setGeometry(w - gap - 64, top, 64, 214)
        self.panel.setGeometry(w - gap - 74 - side, top, side, h - top - gap)
        self.zoom_box.setGeometry(gap, top, 44, 188)
        self.area_box.setGeometry(gap, top + 198, 44, 85 if self.region is not None else 44)
        right = w - gap if self.panel.isHidden() else self.panel.x() - 10
        self.gallery_box.setVisible(self.film.isChecked() and bool(self.items))
        bottom = h - gap
        if not self.gallery_box.isHidden():
            gh = self.gallery.height() + 12
            self.gallery_box.setGeometry(gap, bottom - gh, right - gap, gh)
            bottom -= gh + 9
        self.summary.setVisible(self.panel.isHidden())
        self.summary.setGeometry(w - gap - 286, bottom - 64, 286, 64)
        if self.summary.isVisible() and self.rail.geometry().bottom() >= bottom - 64:
            self.summary.move(w - gap - 356, bottom - 64)
        center = w // 2 if self.panel.isHidden() else right // 2
        tw = self.theme_btn.sizeHint().width() + 6
        self.theme_btn.setGeometry(center - tw // 2, bottom - 34, tw, 34)
        cw = min(
            center - tw // 2 - gap - 10,
            max(130, self.credit.fontMetrics().horizontalAdvance(self.credit.text()) + 26),
        )
        ch = max(28, self.credit.heightForWidth(cw) + 3)
        self.credit.setGeometry(gap, bottom - ch, cw, ch)
        if bottom - ch < self.area_box.geometry().bottom() + 5:
            self.area_box.move(gap + 50, top)
        if self.zoom_box.geometry().bottom() > bottom - ch - 4:
            self.zoom_box.move(gap, max(60, bottom - ch - 193))
        self.raster_label.setGeometry(
            gap, gap + 41, min(320, self.raster_label.sizeHint().width() + 5), 27
        )
        for i, btn in enumerate(self.tabs.buttons()):
            btn.setChecked(not self.panel.isHidden() and i == self.stack.currentIndex())
        self.place_notice()
