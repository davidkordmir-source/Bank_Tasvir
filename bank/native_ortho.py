"""Native, non-modal orthophoto workflow. All raster work runs in the shared service."""
import base64
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDialog, QFileDialog, QHBoxLayout,
    QListWidget, QListWidgetItem, QPlainTextEdit, QProgressBar, QScrollArea,
    QSizePolicy, QStackedWidget, QStyle, QStyleOptionButton, QVBoxLayout, QWidget,
)

from . import safety
from .native_cartography import combo, field, text
from .native_gallery import fa, icon, tooltip
from .native_ui import button
from .native_workspace import IMAGE_FILTER, TIFF_FILTER, flexible, label, page, row


LOCAL = QFileDialog.DontResolveSymlinks
TIFF_HELP = "فایل اصلی GeoTIFF، پیش‌نمایش و گزارش در یک پوشهٔ تازه ذخیره می‌شوند."


class Confirmation(QCheckBox):
    """Qt style-sheet overrides suppress the native tick on a custom indicator."""
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            opt = QStyleOptionButton()
            self.initStyleOption(opt)
            rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, opt, self)
            painter = QPainter(self)
            icon("Check", self.palette().highlight().color().name(), 14).paint(painter, rect)
            painter.end()


class Preview(QWidget):
    """Keep the aspect ratio of the preview and distinguish transparent pixels."""
    def __init__(self):
        super().__init__()
        self.frame = QImage()
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("پیش‌نمایش محصول؛ خانه‌های شطرنجی یعنی دادهٔ نامعتبر یا خارج از پوشش")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), 12, 12)
        p.setClipPath(outline)
        p.fillRect(self.rect(), QColor("#081a2a"))
        w, h = self.width(), self.height()
        if self.frame.isNull():
            # A schematic wireframe, never a simulated image or coverage result.
            scale = min(w / 295, (h - 26) / 150)
            p.save()
            p.translate(w / 2, (h - 26) / 2)
            p.scale(scale, scale)
            for axis in range(2):
                for index in range(-10, 11):
                    line = QPainterPath()
                    for k in range(-50, 51):
                        x, y = (index / 10, k / 50) if axis else (k / 50, index / 10)
                        z = 54 * math.exp(-3 * (x*x + 2*y*y)) + 8 * math.sin(3*x - y)
                        point = QPointF(62 * (x-y), 27 * (x+y) - z + 8)
                        if k == -50:
                            line.moveTo(point)
                        else:
                            line.lineTo(point)
                    p.setPen(QPen(QColor("#49cfb7" if axis else "#24607a"), .8))
                    p.drawPath(line)
            p.restore()
            p.setPen(QColor("#d3e7f4"))
            p.drawText(0, h-34, w, 30, Qt.AlignCenter, "پیش‌نمایش پس از بررسی ورودی‌ها")
        else:
            size = self.frame.size().scaled(self.size(), Qt.KeepAspectRatio)
            box = QRectF((w-size.width()) / 2, (h-size.height()) / 2, size.width(), size.height())
            p.setClipRect(box, Qt.IntersectClip)
            for y in range(0, h, 16):
                for x in range(16 * (y // 16 % 2), w, 32):
                    p.fillRect(x, y, 16, 16, QColor("#203549"))
            p.drawImage(box, self.frame)
        p.end()


class Notes(QPlainTextEdit):
    """Paste as bounded plain text. Never truncate coefficients or checkpoints."""
    def __init__(self, owner, name, limit):
        super().__init__()
        self.owner = owner
        self.limit = limit
        self.setAccessibleName(name)
        self.setPlaceholderText(name)
        self.setLayoutDirection(Qt.LeftToRight)
        self.setTabChangesFocus(True)
        self.setAcceptDrops(False)
        self.setFixedHeight(94)

    def insertFromMimeData(self, data):
        incoming = data.text()
        cursor = self.textCursor()
        if len(incoming) + len(self.toPlainText()) - len(cursor.selectedText()) > self.limit:
            self.owner.notify(fa(f"حداکثر {self.limit:,} نویسه مجاز است."), True)
            return
        self.insertPlainText(incoming)

    def load(self, extension):
        if extension == "rpc":
            file_filter = "RPC00B (*.json *.xml *.rpb *.txt)"
            suffixes = {".json", ".xml", ".rpb", ".txt"}
        else:
            file_filter = "CSV (*.csv)"
            suffixes = {".csv"}
        name, _ = QFileDialog.getOpenFileName(
            self, self.accessibleName(), "", file_filter, options=LOCAL)
        if not name:
            return
        try:
            path = safety.regular_file(name, suffixes=suffixes)
            with path.open("rb") as f:
                data = f.read(self.limit * 4 + 4)
            content = data.decode("utf-8-sig")
            if len(content) > self.limit or "\0" in content or not content.strip():
                raise ValueError(fa(f"متن UTF-8 معتبر تا {self.limit:,} نویسه لازم است."))
            self.setPlainText(content)
        except (OSError, UnicodeError, ValueError) as exc:
            self.owner.notify("خواندن فایل ممکن نشد. " + str(exc), True)


class Orthophoto(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.service = host.scanner.ortho
        self.formats = self.service.request({"action": "formats"})
        self.setObjectName("orthophoto")
        self.setWindowTitle("کارگاه ارتوفوتو   •   بانک تصویر")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)
        self.setLayoutDirection(Qt.RightToLeft)
        screen = host.screen().availableGeometry()
        self.resize(min(1152, screen.width()-24), min(776, screen.height()-58))
        self.setMinimumSize(720, 430)
        self.sources = {"rpc": [], "ortho": []}
        self.dem = None
        self.job = self.preview_job = self.product_job = ""
        self.directory = ""
        self.running = False
        self.unchecked_report = ""
        self.timer = QTimer(self, interval=220)
        self.timer.timeout.connect(self.poll)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        row(layout, label("کارگاه ارتوفوتو", "brand"), None,
            label("پردازش محلی   •   فایل‌های اصلی حفظ می‌شوند", "live"))
        middle = QHBoxLayout()
        middle.setSpacing(14)
        layout.addLayout(middle, 1)
        controls, editor = page("panel", 10)
        middle.addWidget(controls, 4)
        controls.setMinimumWidth(364)
        self.steps = QButtonGroup(self)
        self.pages = QStackedWidget()
        tabs = []
        for i, title in enumerate(("۱   منابع", "۲   شبکهٔ خروجی", "۳   دقت")):
            tab = button(title, lambda i=i: self.step(i))
            tab.setObjectName("mode")
            tab.setCheckable(True)
            tab.setMinimumHeight(34)
            self.steps.addButton(tab, i)
            tabs.append(tab)
        row(editor, *tabs)
        editor.addWidget(self.pages, 1)
        self.sources_page()
        self.grid_page()
        self.check_page()
        self.next = button("ادامه", lambda: self.step(self.pages.currentIndex() + 1))
        editor.addWidget(self.next)
        self.results_panel(middle)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("پیشرفت پردازش")
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.message = text("", "hint")
        self.message.setMinimumHeight(38)
        self.message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.message.setMaximumHeight(62)
        self.preview = button("پیش‌نمایش", lambda: self.submit("preview"))
        self.generate = button("تولید GeoTIFF", lambda: self.submit("start"))
        self.stop = button("توقف پردازش", self.cancel)
        self.stop.hide()
        for btn in (self.preview, self.generate, self.stop):
            btn.setMinimumHeight(38)
        row(layout, self.generate, self.preview, self.stop, self.message).setStretch(3, 1)
        self.step(0)
        self.switch_mode()

    def scroll_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content, layout = page(margin=4, spacing=9)
        scroll.setWidget(content)
        self.pages.addWidget(scroll)
        return layout

    def sources_page(self):
        col = self.scroll_page()
        self.mode = combo("نوع محصول", [
            ("تصحیح سنجنده و ارتفاع  •  RPC + DEM", "rpc"),
            ("ارتوفوتوی آماده  •  تبدیل یا موزاییک", "ortho")])
        self.mode.setMinimumHeight(36)
        self.mode.currentIndexChanged.connect(self.switch_mode)
        col.addWidget(self.mode)
        self.guide = text("", "hint")
        col.addWidget(self.guide)

        def driver(name):
            available = self.formats[name]
            status = "فعال" if available else "غیرفعال"
            badge = label(f"‎{name.upper()}   ·   {status}", "live")
            badge.setProperty("alert", not available)
            badge.setToolTip(tooltip(self.formats[name + "_help"]))
            return badge

        self.format_help = button("راهنمای قالب‌ها", self.toggle_help)
        self.format_help.setCheckable(True)
        self.format_help.setObjectName("quiet")
        row(col, driver("jp2"), None, driver("ecw"), None, self.format_help)
        self.format_info = text(
            self.formats["jp2_help"] + "\n" + self.formats["ecw_help"] +
            "\nبرای تبدیل محلی، GeoTIFF تازه بسازید و مختصات، باندها، ماسک و مدل سنجنده را بررسی کنید. "
            "زمین‌مرجع بودن تصویر به‌تنهایی نشان نمی‌دهد که ارتوتصحیح شده است.", "hint")
        self.format_info.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.format_info.hide()
        col.addWidget(self.format_info)
        self.browse = button("انتخاب فایل تصویر", self.pick)
        self.browse.setToolTip("TIFF، JPEG 2000 یا ECW با درایور محلی دارای مجوز")
        self.archive = button("انتخاب فعلی آرشیو", self.current)
        self.archive.setToolTip("در پنجرهٔ اصلی تصویر را انتخاب کنید و سپس این دکمه را بزنید.")
        row(col, self.browse, self.archive)
        self.files = QListWidget()
        self.files.setObjectName("orthoSources")
        self.files.setAccessibleName("تصویرها به ترتیب اولویت")
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.files.setTextElideMode(Qt.ElideMiddle)
        self.files.setSpacing(3)
        self.files.currentRowChanged.connect(self.order_buttons)
        col.addWidget(self.files)
        self.empty = text("هنوز تصویری انتخاب نشده است.", "hint")
        col.addWidget(self.empty)
        self.up = button("بالاتر", lambda: self.move(-1))
        self.down = button("پایین‌تر", lambda: self.move(1))
        self.remove = button("حذف از فهرست", lambda: self.move(0))
        row(col, self.up, self.down, self.remove)
        self.ecw_license = Confirmation("مجوز استفاده از درایور محلی ECW را دارم.")
        self.ecw_license.toggled.connect(self.changed)
        col.addWidget(self.ecw_license)
        self.sensor, meta = page()
        col.addWidget(self.sensor)
        self.dem_button = button("انتخاب DEM", lambda: self.pick(True))
        self.dem_button.setToolTip("مدل ارتفاعی تک‌باند GeoTIFF")
        row(meta, label("ارتفاع زمین", "heading"), self.dem_button,
            button("از آرشیو", lambda: self.current(True)))
        self.dem_title = flexible(label("", "hint"))
        meta.addWidget(self.dem_title)
        self.heights = Confirmation("ارتفاع بیضوی WGS 84 بر حسب متر را تأیید می‌کنم.")
        self.heights.toggled.connect(self.changed)
        meta.addWidget(self.heights)
        meta.addWidget(text("ارتفاع از سطح دریا را ابتدا به ارتفاع بیضوی تبدیل کنید.", "hint"))
        self.external = Confirmation("ورود دستی یا انتخاب فایل RPC00B")
        meta.addWidget(self.external)
        self.rpc = Notes(self, "RPC00B  •  GDAL JSON, XML, RPB, _RPC.TXT", 65536)
        self.rpc.textChanged.connect(self.changed)
        self.rpc_box, box = page()
        box.addWidget(self.rpc)
        self.load_rpc = button("انتخاب فایل RPC  •  JSON، XML، RPB، TXT", lambda: self.rpc.load("rpc"))
        box.addWidget(self.load_rpc)
        self.rpc_box.hide()
        self.external.toggled.connect(self.rpc_box.setVisible)
        self.external.toggled.connect(self.changed)
        meta.addWidget(self.rpc_box)
        meta.addWidget(text("اگر RPC داخلی وجود ندارد، مدل همان تصویر را وارد کنید. عکس خام هوایی و پهپادی پشتیبانی نمی‌شود.", "hint"))
        self.confirm = Confirmation("ورودی‌ها قبلاً تصحیح ارتفاعی شده‌اند.")
        self.confirm.toggled.connect(self.changed)
        col.addWidget(self.confirm)
        self.order_info = text(
            "در هم‌پوشانی اولین پیکسل معتبر از بالای فهرست انتخاب می‌شود. ۱ تا ۱۶ باند با نوع داده، ترتیب و معنای یکسان لازم است. دستگاه ورودی باید WGS 84 جغرافیایی، UTM روی WGS 84 یا EPSG:3857 باشد.", "hint")
        col.addWidget(self.order_info)
        col.addStretch()

    def grid_page(self):
        col = self.scroll_page()
        col.addWidget(label("دستگاه مختصات خروجی", "heading"))
        self.epsg = field("EPSG  •  UTM خودکار", 7)
        self.epsg.setAccessibleName("کد زون UTM روی WGS 84 یا ۳۸۵۷، خالی برای UTM خودکار")
        col.addWidget(self.epsg)
        col.addWidget(text("برای UTM خودکار خالی بگذارید. کدهای UTM روی WGS 84 از ۳۲۶۰۱ تا ۳۲۶۶۰ و ۳۲۷۰۱ تا ۳۲۷۶۰ مجازند. مقیاس ۳۸۵۷ با عرض جغرافیایی تغییر می‌کند.", "hint"))
        col.addWidget(label("اندازهٔ پیکسل  •  متر", "heading"))
        self.pixel = field("خودکار", 16)
        self.pixel.setAccessibleName("اندازهٔ پیکسل بر حسب متر، خالی برای انتخاب خودکار")
        col.addWidget(self.pixel)
        for item in (self.epsg, self.pixel):
            item.setLayoutDirection(Qt.LeftToRight)
            item.textChanged.connect(self.changed)
        col.addWidget(text("بازهٔ دستی ۰٫۰۱ تا ۱۰٬۰۰۰ متر است. پیکسل کوچک‌تر حجم و زمان تولید را افزایش می‌دهد و جزئیات تازه‌ای ایجاد نمی‌کند.", "hint"))
        col.addWidget(label("بازنمونه‌گیری", "heading"))
        self.method = combo("بازنمونه‌گیری", [
            ("دوخطی  •  تصاویر پیوسته", "bilinear"), ("نزدیک‌ترین همسایه  •  کلاس‌ها", "nearest")])
        self.method.currentIndexChanged.connect(self.changed)
        col.addWidget(self.method)
        col.addWidget(label("قالب محصول", "heading"))
        options = [("فقط GeoTIFF", "tif")]
        for name in ("jp2", "ecw"):
            status = "" if self.formats[name + "_write"] else "    ·    غیرفعال"
            options.append(("GeoTIFF  +  " + name.upper() + status, name))
        self.delivery = combo("قالب محصول", options)
        col.addWidget(self.delivery)
        self.write_help = text(TIFF_HELP, "hint")
        col.addWidget(self.write_help)
        self.write_license = Confirmation("مجوز نوشتن ECW را دارم و افت کیفیت را می‌پذیرم.")
        self.write_license.hide()
        self.write_license.toggled.connect(self.changed)
        col.addWidget(self.write_license)
        self.delivery.currentIndexChanged.connect(self.output_changed)
        col.addStretch()

    def output_changed(self):
        name = self.delivery.currentData()
        self.write_license.setChecked(False)
        self.write_license.setVisible(name == "ecw" and self.formats["ecw_write"])
        if name == "tif":
            message = TIFF_HELP
        else:
            message = self.formats[name + "_write_help"]
            if self.formats[name + "_write"]:
                message += " فایل اصلی GeoTIFF نیز ذخیره می‌شود. هنگام فشرده‌سازی، توقف ممکن است زمان ببرد."
        self.write_help.setText(message)
        self.generate.setText("تولید GeoTIFF" if name == "tif" else "تولید هر دو فایل")
        self.changed()

    def check_page(self):
        col = self.scroll_page()
        col.addWidget(label("کنترل مستقل محصول  •  اختیاری", "heading"))
        col.addWidget(text(
            "پس از تولید، نقاطی با مختصات مرجع مستقل را در GeoTIFF نهایی بخوانید. "
            "طول و عرض جغرافیایی مرجع بر حسب درجه در WGS 84 است. "
            "ستون و سطر از مرکز اولین پیکسل بالا سمت چپ با صفر شروع می‌شوند.", "hint"))
        self.checkpoints = Notes(self, "id,lon,lat,column,row", 32768)
        self.checkpoints.setFixedHeight(146)
        self.checkpoints.textChanged.connect(self.reset_check)
        guide = label("id,lon,lat,column,row", "live")
        guide.setLayoutDirection(Qt.LeftToRight)
        guide.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(guide)
        col.addWidget(self.checkpoints)
        self.check = button("محاسبهٔ خطای RMSE", lambda: self.submit("check"))
        self.load_csv = button("خواندن CSV", lambda: self.checkpoints.load("csv"))
        row(col, self.load_csv, self.check)
        col.addWidget(text(
            "سطر عنوان بالا الزامی است. حداکثر ۲۵۶ نقطه. خطای گزارش‌شده فقط به همین نقاط و اعتبار مرجع بستگی دارد. "
            "نقاط را از خود پیش‌نمایش استخراج نکنید.", "hint"))
        col.addStretch()

    def results_panel(self, middle):
        results, col = page()
        middle.addWidget(results, 6)
        self.result_title = label("نمای محصول", "section")
        self.coverage = label("", "live")
        row(col, self.result_title, None, self.coverage)
        self.canvas = Preview()
        col.addWidget(self.canvas, 4)
        self.stats = []
        strip = QHBoxLayout()
        strip.setSpacing(6)
        col.addLayout(strip)
        for name in ("ابعاد  •  پیکسل", "متر بر پیکسل", "EPSG"):
            card, layout = page("inspector", 6, 2)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            strip.addWidget(card, 1)
            title = label(name, "reading")
            value = label("—", "heading")
            value.setLayoutDirection(Qt.LeftToRight)
            for item in (title, value):
                item.setAlignment(Qt.AlignCenter)
                layout.addWidget(item)
            self.stats.append(value)
        self.report = QPlainTextEdit(readOnly=True)
        self.report.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.report.setMinimumHeight(65)
        self.report.setAccessibleName("گزارش پوشش، سهم تصاویر، کیفیت و هشدارها")
        self.report.setTabChangesFocus(True)
        col.addWidget(self.report, 1)
        self.output, out = page()
        self.path = flexible(label("", "hint"))
        self.path.setLayoutDirection(Qt.LeftToRight)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row(out, button("پوشهٔ محصول", self.open_folder),
            button("کپی مسیر", lambda: QApplication.clipboard().setText(self.directory)), self.path).setStretch(2, 1)
        self.output.hide()
        col.addWidget(self.output)

    def step(self, index):
        self.pages.setCurrentIndex(index)
        self.steps.button(index).setChecked(True)
        self.next.setVisible(index == 0)
        self.next.setText("ادامه   •   تنظیم شبکهٔ خروجی")

    def toggle_help(self):
        self.format_info.setVisible(self.format_help.isChecked())
        if self.format_help.isChecked():
            self.pages.widget(0).ensureWidgetVisible(self.format_info)

    def switch_mode(self):
        self.raw = self.mode.currentData() == "rpc"
        self.entries = self.sources[self.mode.currentData()]
        self.guide.setText(
            "یک تصویر ماهواره‌ای با مدل RPC و یک فایل ارتفاعی GeoTIFF انتخاب کنید."
            if self.raw else "۱ تا ۸ ارتوفوتوی زمین‌مرجع را به ترتیب اولویت اضافه کنید. این روش فقط بازفرافکنی می‌کند.")
        self.sensor.setVisible(self.raw)
        self.order_info.setVisible(not self.raw)
        self.confirm.setVisible(not self.raw)
        self.refresh_list()

    def current(self, dem=False):
        try:
            selected = self.host.row()
        except ValueError as exc:
            self.notify(str(exc) + " انتخاب را در پنجرهٔ اصلی انجام دهید.", True)
            return
        self.add([("id", selected["id"], selected["path"])], dem)

    def pick(self, dem=False):
        if dem or self.raw:
            path, _ = QFileDialog.getOpenFileName(
                self, "انتخاب مدل ارتفاعی" if dem else "تصویر ماهواره‌ای", "",
                TIFF_FILTER if dem else IMAGE_FILTER, options=LOCAL)
            paths = [path] if path else []
        else:
            paths, _ = QFileDialog.getOpenFileNames(self, "انتخاب ارتوفوتو", "", IMAGE_FILTER, options=LOCAL)
        if paths:
            self.add([("path", path, path) for path in paths], dem)

    def add(self, items, dem):
        # The service re-checks the actual path and driver in its worker.
        # This early check gives guidance without opening an unsupported file.
        suffixes = {Path(item[2]).suffix.lower() for item in items}
        if dem and not suffixes <= safety.TIFF_EXTENSIONS:
            self.notify("برای مدل ارتفاعی، GeoTIFF تک‌باند انتخاب کنید.", True)
            return
        if not suffixes <= safety.IMAGE_EXTENSIONS:
            self.notify("قالب تصویر پشتیبانی نمی‌شود. راهنمای قالب‌ها را ببینید.", True)
            return
        for key, extensions in (("jp2", safety.JP2_EXTENSIONS), ("ecw", {".ecw"})):
            if suffixes & extensions and not self.formats[key]:
                self.format_help.setChecked(True)
                self.toggle_help()
                self.notify(self.formats[key + "_help"], True)
                return
        self.format_help.setChecked(False)
        self.toggle_help()
        if dem:
            self.dem = items[0]
            self.heights.setChecked(False)
        elif self.raw:
            self.entries[:] = items
            self.rpc.clear()
            self.external.setChecked(False)
        else:
            if self.entries and self.entries[0][0] != items[0][0]:
                self.notify("در یک موزاییک از آرشیو یا فایل‌های محلی استفاده کنید. ابتدا فهرست فعلی را خالی کنید.", True)
                return
            paths = [Path(entry[2]) for entry in self.entries + items]
            if len(set(paths)) != len(paths) or len(paths) > 8:
                self.notify("تا ۸ تصویر متفاوت قابل انتخاب است.", True)
                return
            self.entries.extend(items)
            self.confirm.setChecked(False)
        self.refresh_list(len(self.entries)-1)

    def refresh_list(self, selected=0):
        self.has_ecw = any(Path(path).suffix.lower() == ".ecw" for _, _, path in self.entries)
        self.ecw_license.setVisible(self.has_ecw)
        self.ecw_license.setChecked(False)
        self.files.clear()
        for i, (kind, _, path) in enumerate(self.entries, 1):
            item = QListWidgetItem(f"{fa(i)}   {'آرشیو' if kind == 'id' else 'فایل'}   ·   ‎{Path(path).name}")
            item.setToolTip(tooltip(path))
            self.files.addItem(item)
        self.files.setFixedHeight(42 if self.raw else 128)
        self.files.setVisible(bool(self.entries))
        self.empty.setVisible(not self.entries)
        self.files.setCurrentRow(max(0, min(selected, len(self.entries)-1)))
        self.order_buttons()
        self.dem_title.setText("‎" + Path(self.dem[2]).name if self.dem else "مدل ارتفاعی انتخاب نشده است.")
        self.dem_title.setToolTip(tooltip(self.dem[2] if self.dem else ""))
        self.changed()

    def order_buttons(self):
        index = self.files.currentRow()
        for btn in (self.up, self.down):
            btn.setVisible(not self.raw and bool(self.entries))
        self.up.setEnabled(index > 0)
        self.down.setEnabled(0 <= index < len(self.entries)-1)
        self.remove.setVisible(bool(self.entries))
        self.remove.setEnabled(index >= 0)

    def move(self, offset):
        index = self.files.currentRow()
        item = self.entries.pop(index)
        if offset:
            self.entries.insert(index+offset, item)
        else:
            self.confirm.setChecked(False)
        self.refresh_list(index+offset)

    def notify(self, message, error=False):
        self.message.setText(message)
        self.message.setToolTip(tooltip(message))
        self.message.setObjectName("live" if error else "hint")
        self.message.setProperty("alert", error)
        self.message.style().polish(self.message)

    def changed(self):
        self.preview_job = ""
        self.unchecked_report = ""
        self.canvas.frame = QImage()
        self.canvas.update()
        self.result_title.setText("نمای محصول")
        self.coverage.clear()
        for item in self.stats:
            item.setText("—")
        self.report.setPlainText("پوشش، سهم تصویرها و هشدارها پس از پردازش نشان داده می‌شوند.\n"
                                 "بدون نقاط مرجع مستقل، دقت مکانی سنجیده نمی‌شود.")
        self.product_job = ""
        self.output.hide()
        self.buttons()
        if self.output_supported():
            self.notify("بعد از انتخاب منابع و شبکه، پیش‌نمایش را بررسی کنید.")
        else:
            self.notify("این قالب خروجی غیرفعال است. در گام دوم قالب دیگری انتخاب کنید.", True)

    def output_supported(self):
        output = self.delivery.currentData()
        return output == "tif" or self.formats[output + "_write"]

    def buttons(self):
        self.pages.setEnabled(not self.running)
        self.stop.setVisible(self.running)
        self.progress.setVisible(self.running)
        for control in (self.check, self.checkpoints, self.load_csv):
            control.setEnabled(bool(self.product_job) and not self.running)
        supported = self.output_supported()
        self.preview.setEnabled(supported and not self.running)
        self.generate.setEnabled(supported and bool(self.preview_job) and not self.running)
        for btn in (self.preview, self.generate):
            primary = (self.generate if self.preview_job else self.preview)
            btn.setObjectName("primary" if btn is primary and not self.running else "")
            btn.style().polish(btn)

    def arguments(self):
        if not self.entries:
            self.step(0)
            raise ValueError("ابتدا تصویر ورودی را انتخاب کنید.")
        output = self.delivery.currentData()
        args = {"mode": self.mode.currentData(), "method": self.method.currentData(), "output": output}
        if not self.output_supported():
            self.step(1)
            raise ValueError(self.formats[output + "_write_help"])
        if output == "ecw":
            if not self.write_license.isChecked():
                self.step(1)
                self.pages.widget(1).ensureWidgetVisible(self.write_license)
                raise ValueError("مجوز تولید فایل ECW را تأیید کنید.")
            args["ecw_write_confirmed"] = True
        if self.has_ecw:
            if not self.ecw_license.isChecked():
                self.step(0)
                self.pages.widget(0).ensureWidgetVisible(self.ecw_license)
                raise ValueError("مجوز استفاده از درایور ECW را تأیید کنید.")
            args["ecw_confirmed"] = True
        args["ids" if self.entries[0][0] == "id" else "paths"] = [entry[1] for entry in self.entries]
        if self.raw:
            if not self.dem or not self.heights.isChecked():
                self.step(0)
                raise ValueError("مدل ارتفاعی را انتخاب و مرجع ارتفاع بیضوی متری آن را تأیید کنید.")
            args["dem_" + self.dem[0]] = self.dem[1]
            args["heights_confirmed"] = True
            if self.external.isChecked():
                args["rpc_json"] = self.rpc.toPlainText().strip()
                if not args["rpc_json"]:
                    self.step(0)
                    raise ValueError("ضرایب RPC00B را وارد یا گزینهٔ ورود دستی را غیرفعال کنید.")
        elif not self.confirm.isChecked():
            self.step(0)
            raise ValueError("باید از تصحیح ارتفاعی قبلی تصویرها اطمینان داشته باشید.")
        else:
            args["ortho_confirmed"] = True
        try:
            epsg = self.epsg.text().strip()
            pixel = self.pixel.text().strip().replace("٫", ".")
            args["epsg"] = int(epsg or 0)
            args["pixel"] = float(pixel or 0)
            if (epsg and not epsg.isdecimal()) or args["epsg"] < 0 or not math.isfinite(args["pixel"]) or args["pixel"] < 0:
                raise ValueError
        except ValueError as exc:
            self.step(1)
            raise ValueError("کد EPSG و اندازهٔ پیکسل باید عددی و نامنفی باشند. برای حالت خودکار خالی بگذارید.") from exc
        return args

    def reset_check(self):
        # A previous residual must never be presented as the result of a new CSV.
        if self.unchecked_report:
            self.report.setPlainText(self.unchecked_report)
            self.unchecked_report = ""
            self.notify("برای این جدول هنوز خطایی محاسبه نشده است.")

    def submit(self, task):
        try:
            if task == "check":
                self.reset_check()
                points = self.checkpoints.toPlainText().strip()
                if not points:
                    raise ValueError("ابتدا جدول نقطه‌های مرجع مستقل را وارد کنید.")
                params = dict(action=task, job=self.product_job, checkpoints=points)
            else:
                params = self.arguments()
                params["action"] = task
                if task == "start":
                    params["preview_job"] = self.preview_job
            status = self.service.request(params)
            self.job = status["job"]
            if task == "preview":
                self.changed()
                self.checkpoints.clear()
            self.render(status)
        except (OSError, ValueError, RuntimeError) as exc:
            self.notify(str(exc), True)

    def cancel(self):
        try:
            self.render(self.service.request(dict(action="cancel", job=self.job)))
        except (OSError, ValueError, RuntimeError) as exc:
            self.notify(str(exc), True)

    def poll(self):
        try:
            status = self.service.request(dict(action="status", job=self.job))
            if status["job"] != self.job:
                raise ValueError("کار دیگری آغاز شده است. پیش‌نمایش تازه بگیرید.")
            self.render(status)
        except (OSError, ValueError, RuntimeError) as exc:
            self.timer.stop()
            self.running = False
            self.preview_job = self.product_job = ""
            self.buttons()
            self.notify(str(exc), True)

    def render(self, status):
        self.running = status["phase"] == "running"
        self.notify(status["message"], status["phase"] == "failed")
        if status["phase"] == "failed" and status["task"] != "check":
            self.report.setPlainText(status["message"])
        self.progress.setValue(int(status["progress"]))
        if self.running:
            self.timer.start()
            self.buttons()
            return
        self.timer.stop()
        task = status["task"]
        if task == "start":
            self.preview_job = ""
        if status["phase"] == "done":
            if task == "preview":
                self.preview_job = self.job
                self.notify(f"پوشش پیش‌نمایش تقریبی است. برای ساخت محصول، «{self.generate.text()}» را بزنید.")
            else:
                self.product_job = self.job
                self.step(2)
            self.show_result(status["result"], task == "preview")
        self.buttons()

    def show_result(self, result, preview):
        self.result_title.setText("پیش‌نمایش" if preview else "محصول نهایی")
        self.coverage.setText(fa(f"پوشش {'تقریبی' if preview else 'معتبر'}   {result['coverage']:.2f}٪"))
        self.canvas.frame = QImage.fromData(base64.b64decode(result["preview"].split(",")[-1]), "PNG")
        self.canvas.update()
        self.stats[0].setText(fa(f"{result['width']:,} × {result['height']:,}"))
        self.stats[1].setText(fa(f"{result['pixel']:.6g}"))
        self.stats[2].setText(str(result["epsg"]))
        accuracy = result.get("accuracy")
        details = []
        extra = result.get("extra")
        if extra:
            quality = "بدون افت" if extra["lossless"] else "با افت کیفیت"
            details.append(f"فایل اصلی ortho.tif   ·   فایل دوم {extra['file']}   ·   {quality}")
        if len(result["inputs"]) > 1:
            details.append(fa(f"هم‌پوشانی معتبر   ·   {result['overlap']:.2f}٪ از کل شبکه"))
        details.extend(result["warnings"])
        for i, item in enumerate(result["inputs"], 1):
            contribution = fa(f"{item['contribution']:.2f}")
            details.append(f"{fa(i)}   ·   ‎{item['name']}   ·   سهم {contribution}٪")
        details.append("خانه‌های شطرنجی فاقد داده‌اند. کشش رنگ فقط برای نمایش اعمال شده است.")
        if accuracy:
            self.unchecked_report = "\n".join(["دقت برای نقاط فعلی سنجیده نشده است.", *details])
            details[:0] = [
                fa(f"خطای RMSE در {accuracy['count']} نقطهٔ مرجع   ·   {accuracy['rmse']:.3f} متر در شبکهٔ تصویرشده"),
                fa(f"بیشینهٔ خطا {accuracy['max_error']:.3f} متر   ·   میانگین اختلاف شرقی "
                   f"{accuracy['east_bias']:+.3f} و شمالی {accuracy['north_bias']:+.3f} متر"),
                "گزارش مستقل   ·   ‎" + result["check_file"],
            ]
        self.report.setPlainText("\n".join(details))
        self.directory = result["path"]
        self.output.setVisible(bool(self.directory))
        self.path.setText(Path(self.directory).name if self.directory else "")
        self.path.setToolTip(tooltip(self.directory))
        self.path.setAccessibleName(self.directory)

    def open_folder(self):
        try:
            path = safety.directory(self.directory)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self.notify("باز کردن پوشه ممکن نشد. مسیر را کپی کنید.", True)
        except (OSError, ValueError) as exc:
            self.notify(str(exc), True)
