"""Qt layout for the map-first workspace. No catalog or raster writes."""

from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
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
    QVBoxLayout,
    QWidget,
)

from .geo import DATA
from .native_gallery import GOLD, TEAL, Cards, Gallery, fa, icon
from .native_map import Map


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
    palette = app.palette()
    for role, color in [
        (QPalette.Window, "#101a29"),
        (QPalette.WindowText, "#eff6ff"),
        (QPalette.Base, "#162437"),
        (QPalette.Button, "#223349"),
        (QPalette.ButtonText, "#e4f2ff"),
        (QPalette.Text, "#deebf8"),
        (QPalette.Highlight, "#17655e"),
        (QPalette.HighlightedText, "#ffffff"),
        (QPalette.PlaceholderText, "#9eb1c8"),
    ]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet("""
    QWidget {color:#e9f1fa; selection-background-color:#20615b; selection-color:white}
    QWidget#header, QWidget#footer {background:#101a29}
    QWidget#panel {background:#0d1624; border-left:1px solid #2b394d}
    QWidget#inspector {background:#1a293d; border-radius:10px}
    QWidget#mapTools {background:#111e30; border-radius:10px}
    QLabel#brand {font-size:20px; font-weight:bold}
    QLabel#heading {font-weight:bold; color:#f4f8fd; font-size:15px}
    QLabel#hint {font-size:12px; color:#adbed4}
    QLabel#accent {font-weight:bold; color:#55dec8}
    QLabel#status {color:#a6f3e3; background:#163338; padding:4px 10px; border-radius:6px}
    QPushButton, QComboBox, QLineEdit, QSpinBox, QPlainTextEdit {
      border:1px solid #314158; border-radius:7px; background:#1c2a3e; padding:3px 8px}
    QPushButton#quiet {border:1px solid transparent; background:transparent; color:#c5d6e9}
    QPushButton#float {background:#111e30; border-color:#334962}
    QPushButton#primary {background:#55dfc6; color:#072d2b; font-weight:bold; border-color:#55dfc6}
    QPushButton#primary:hover {background:#86f0db}
    QPushButton#tool {text-align:left; padding:3px 13px}
    QPushButton:checked, QPushButton#quiet:checked {color:#6aefd7; background:#183d43; border:1px solid #286056}
    QPushButton:hover, QPushButton#quiet:hover, QPushButton#float:hover, QComboBox:hover {background:#2a4058; color:white}
    QPushButton:pressed {background:#275467}
    QPushButton:disabled,QComboBox:disabled {color:#99a9bf; background:#152132; border-color:#263349}
    QPushButton:focus, QPushButton#quiet:focus, QPushButton#primary:focus, QPushButton#float:focus,
    QComboBox:focus,QSpinBox:focus,QLineEdit:focus,QPlainTextEdit:focus {border:1px solid #ffc477}
    Picker::drop-down {border:0; width:22px}
    QTableWidget,QListWidget,QScrollArea {background:transparent; border:none; outline:none}
    QListWidget::item:selected {background:#1c5055}
    QScrollBar:vertical, QScrollBar:horizontal {background:transparent; border:0; width:8px; height:8px}
    QScrollBar::handle {background:#445773; border-radius:4px; min-width:32px; min-height:32px}
    QScrollBar::handle:hover {background:#77cbbe}
    QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0}
    QScrollBar::add-page,QScrollBar::sub-page {background:none}
    QToolTip {background:#223348; color:white; border:1px solid #547089; padding:4px}
    QMenu {background:#162437; border:1px solid #41546d; padding:6px}
    QMenu::item {padding:6px 20px}
    QMenu::item:selected {background:#245554}
    """)


class Workspace:
    def build_workspace(self):
        self.analyzing = False
        self.settings = QSettings(str(self.db.parent / "workspace.ini"), QSettings.IniFormat)
        self.home, outer = page(spacing=0)
        self.setCentralWidget(self.home)
        self.map = Map(self.db)
        self.map.area.connect(self.set_region)
        self.map.marked.connect(self.marker)
        self.map.picked.connect(self.pick)
        self.gallery = Gallery(self)
        self.header, head = page("header", 9)
        outer.addWidget(self.header)
        self.panel_button = action(
            "", "PanelRight", self.toggle_panel, "نمایش یا بستن پنل  •  Ctrl+B", "quiet", TEAL
        )
        logo = label()
        logo.setPixmap(icon("Layers", TEAL, 28).pixmap(28, 28))
        self.pair_count = label("۰ / ۲", "accent")
        self.compare_btn = action(
            "قبل و بعد و تغییرات",
            "SquareSplitHorizontal",
            self.compare_flow,
            "مقایسهٔ دو تصویر  •  Ctrl+Enter",
        )
        row(
            head,
            self.panel_button,
            logo,
            label("بانک تصویر", "brand"),
            None,
            action(
                "باز کردن TIFF",
                "FileImage",
                self.direct,
                "باز کردن تصویر اصلی  •  Ctrl+O",
                "primary",
                "#072d2b",
            ),
            action("افزودن پوشه", "FolderPlus", self.folder, "افزودن پوشه  •  Ctrl+Shift+O"),
            action("شیپ‌فایل", "Layers", self.shape),
            None,
            self.pair_count,
            self.compare_btn,
            action("", "CircleHelp", self.help, "راهنما  •  F1", "quiet"),
            spacing=9,
        )

        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)
        self.panel, self.side = page("panel", 12)
        body.addWidget(self.panel)
        self.tabs = QButtonGroup(self)
        self.stack = QStackedWidget()
        for index, (title, symbol) in enumerate(
            [("آرشیو", "Archive"), ("لایه‌ها", "Layers"), ("تحلیل", "ChartNoAxesCombined")]
        ):
            tab = action(title, symbol, lambda: None, title + f"  •  Alt+{index + 1}", "quiet")
            tab.setCheckable(True)
            self.tabs.addButton(tab, index)
        self.tabs.idToggled.connect(lambda i, on: self.stack.setCurrentIndex(i) if on else None)
        row(self.side, *self.tabs.buttons(), spacing=3)
        self.tabs.button(0).setChecked(True)
        self.side.addWidget(self.stack, 1)
        self.archive_page()
        self.layer_page()
        self.analysis_page()

        board, canvas = page(spacing=0)
        body.addWidget(board, 1)
        canvas.addWidget(self.map, 1)
        self.map_controls()
        self.footer, foot = page("footer", 6)
        canvas.addWidget(self.footer)
        self.film = action(
            "گالری تصاویر",
            "GalleryHorizontalEnd",
            self.toggle_gallery,
            "نمایش یا بستن گالری  •  Ctrl+G",
            "quiet",
            TEAL,
        )
        self.film.setCheckable(True)
        self.film.setFixedWidth(144)
        self.credit = flexible(label("آماده‌سازی نقشه…", "hint"))
        self.credit.setAlignment(Qt.AlignVCenter | Qt.AlignAbsolute | Qt.AlignLeft)
        self.credit.setWordWrap(True)
        self.map.status.connect(self.credit.setText)

        self.progress = flexible(label("", "status"))
        self.progress.hide()
        self.progress.setMaximumHeight(48)
        self.progress.setWordWrap(True)
        self.cancel_btn = action("توقف", "X", self.stop, "توقف تحلیل و بررسی  •  Esc")
        self.cancel_btn.hide()
        self.notice = QTimer(self, interval=3000, singleShot=True)
        self.notice.timeout.connect(self.progress.hide)
        row(foot, self.film, self.credit)
        self.activity, activity = page("footer", 4)
        row(activity, self.progress, self.cancel_btn)
        self.activity.hide()
        self.notice.timeout.connect(self.activity.hide)
        canvas.addWidget(self.gallery)
        self.activity.setParent(self.map)
        self.activity.setObjectName("mapTools")
        self.map.resized.connect(self.place_notice)
        self.panel.setVisible(self.settings.value("sidebar", True, type=bool))
        self.film.setChecked(self.settings.value("gallery", False, type=bool))
        self.gallery.setVisible(self.film.isChecked() and bool(self.items))
        self.compact = None
        self.adapt()
        self.shortcuts()
        self.sync_actions()

    def archive_page(self):
        panel, layout = page()
        self.stack.addWidget(panel)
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
        badge = label()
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
        layout.addWidget(action("افزودن شیپ‌فایل", "Layers", self.shape, kind="tool", color=TEAL))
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
        controls = QHBoxLayout(self.map)
        controls.setContentsMargins(14, 14, 14, 14)
        self.draw = action(
            "رسم کادر",
            "SquareDashed",
            lambda: None,
            "Shift و کشیدن برای انتخاب محدوده",
            "float",
            TEAL,
        )
        self.draw.setCheckable(True)
        self.draw.toggled.connect(lambda value: setattr(self.map, "box", value))
        self.draw.toggled.connect(
            lambda on: self.draw.setText("کشیدن روی نقشه" if on else "رسم کادر")
        )
        self.clear_btn = action(
            "پاک کردن کادر", "X", lambda: self.set_region(None), kind="float", color=GOLD
        )
        for btn in [self.draw, self.clear_btn]:
            controls.addWidget(btn, 0, Qt.AlignTop)
        controls.addStretch()
        tools, layout = page("mapTools", 4, 2)
        for symbol, callback, tip in [
            ("Plus", lambda: self.map.zoom(1.5), "بزرگ‌نمایی"),
            ("Minus", lambda: self.map.zoom(1 / 1.5), "کوچک‌نمایی"),
            ("Earth", self.map.world_view, "جهان"),
            ("LocateFixed", self.locate, "موقعیت تصویر"),
        ]:
            self.map_locate = action("", symbol, callback, tip, "quiet")
            layout.addWidget(self.map_locate)
        controls.addWidget(tools, 0, Qt.AlignTop)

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

    def search_changed(self):
        self.search_delay.start()

    def find_image(self):
        self.show_tab(0)
        self.search.setFocus()
        self.search.selectAll()

    def show_tab(self, index):
        self.panel.show()
        self.tabs.button(index).click()
        self.tabs.button(index).setFocus()

    def toggle_panel(self):
        self.panel.setVisible(self.panel.isHidden())
        self.panel_button.setFocus()

    def toggle_gallery(self):
        self.gallery.setVisible(self.film.isChecked() and bool(self.items))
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
            (self.map.width() - width) // 2, self.map.height() - height - 12, width, height
        )

    def feedback(self, text, busy=False):
        self.notice.stop()
        self.progress.setText(text)
        self.progress.setToolTip(text)
        self.progress.show()
        self.place_notice()
        self.activity.show()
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
        self.compare_tool.setEnabled(len(self.pair) == 2)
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
        self.pair_count.setText(fa(f"{len(self.pair)} / ۲"))
        names = "   ←   ".join(Path(self.row(i)["name"]).stem for i in self.pair)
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
            self.comparison.setIcon(icon("Check", TEAL) if added else icon("CopyPlus"))
            self.favorite.setIcon(icon("Star", GOLD if item["favorite"] else "#aebfd6"))

    def adapt(self):
        compact = self.width() < 1120 or self.height() < 625
        if compact == self.compact:
            return
        self.compact = compact
        self.panel.setFixedWidth(314 if compact else 364)
        self.side.setContentsMargins(*([7 if compact else 12] * 4))
        self.side.setSpacing(5 if compact else 10)
        self.table.verticalHeader().setDefaultSectionSize(53 if compact else 62)
        self.gallery.setFixedHeight(92 if compact else 126)
        self.inspector.layout().setContentsMargins(*([5 if compact else 9] * 4))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "compact"):
            self.adapt()
