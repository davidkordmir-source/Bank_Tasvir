"""RTL resolution workshop. Qt displays only a bounded view of the actual product."""
import base64
import math
from pathlib import Path
import re

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem,
    QPlainTextEdit, QProgressBar, QScrollArea, QSizePolicy, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

from . import safety, sr_model, sr_fusion
from .native_cartography import combo, field, text
from .native_gallery import fa, tooltip
from .native_ortho import Confirmation, LOCAL
from .native_ui import button
from .native_workspace import IMAGE_FILTER, flexible, label, page, row
from .resolution import FILES, SCIENCE

HELP = dict(ai=sr_model.DISPLAY_ONLY, science=SCIENCE,
            multi="۲ تا ۸ تصویر ثبت‌شده با جابه‌جایی زیرپیکسلی، حداقل ۵۰٪ هم‌پوشانی، شبکه و باندهای سازگار. محدوده از تصویر اول است.")
UNITS = {"degree": "درجه", "metre": "متر", "foot": "فوت", "US survey foot": "فوت نقشه‌برداری آمریکا"}


def values(raw, parser):
    try:
        numbers = [parser(n) for n in re.split(r"[,،\s]+", raw.replace("٫", ".").strip()) if n]
        if all(math.isfinite(n) for n in numbers):
            return numbers
    except (ValueError, OverflowError):
        pass
    raise ValueError("شمارهٔ باند یا دامنهٔ نمایش باید عددی باشد.")


def pair(numbers):
    return "‎" + fa(" × ".join(f"{n:.6g}" for n in numbers)) if numbers else "نامعلوم"


def quality(result):
    info = result["inputs"][0]
    unit = UNITS.get(result["units"], result["units"]) or ""
    scope = "کل تصویر" if result["scope"] == "full" else "برش پیش‌نمایش"
    detail = [f"گام شبکهٔ ورودی   {pair(result['source_step'])} {unit}   •   خروجی اسمی   {pair(result['nominal_step'])} {unit}",
              f"مرکز تصویر، تقریب زمینی ورودی   {pair(result['center_metres'])} متر   •   خروجی   {pair(result['nominal_center_metres'])} متر"
              if result["center_metres"] else "مقیاس زمینی مشخص نیست.",
              f"قدرت تفکیک واقعی نامعلوم است.   •   {result['crs'] or 'بدون زمین‌مرجع'}",
              fa(f"{scope}   •   پوشش {result['coverage']:.2f}٪   •   {result['count']} باند   •   ")+result["dtype"]]
    if result["model"]:
        model = result["model"]
        detail += [f"{model['model']}   •   {model['backend']}   •   "+fa(f"{result['modelled_pct']:.2f}٪ از پیکسل‌های معتبر با مدل")]
    if result["fusion"]:
        detail += [fa(f"مشارکت حداقل دو ورودی   {result['multiple_pct']:.2f}٪ از پیکسل‌های معتبر")]
        for i, frame in enumerate(result["fusion"]["frames"][1:], 2):
            detail += [fa(f"تصویر {i}   •   هم‌پوشانی {frame['overlap_pct']:.2f}٪   •   {frame['sample_check']['valid_pairs']:,} جفت نمونه")]
    error = result["downsample_rmse"]
    if error is not None:
        unit = "نمایش ۸ بیتی" if result["model"] else "مقادیر خام"
        detail += [f"اختلاف RMS پس از بازکاهش در {unit}   ‎"+fa("  /  ".join(f"{n:.4g}" for n in error))]
    detail += [fa("باندهای نمایش   ‎"+", ".join(map(str, result["display_bands"])))+
               "   •   دامنهٔ روشنایی   "+pair(result["display_limits"]),
               fa(f"فضای پیشنهادی   {result['required_bytes']/1024**2:,.0f} MiB   •   ورودی   {info['width']:,} × {info['height']:,}")]
    if result["extra"]:
        detail += [result["extra"]["file"] + ("   •   بدون اتلاف" if result["extra"]["lossless"] else "   •   با اتلاف")]
    return "\n".join([*detail, *result["warnings"]])


class Wipe(QWidget):
    """The same crop and range on both sides, with an accessible external slider."""
    def __init__(self, slider):
        super().__init__()
        self.slider = slider
        self.before = self.after = QImage()
        self.target = QRectF()
        self.setMinimumHeight(114)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("مقایسهٔ کشویی، چپ ورودی، راست خروجی، شطرنجی بدون داده")
        slider.valueChanged.connect(self.update)

    def set_result(self, result):
        def decode(key):
            return QImage.fromData(base64.b64decode(result[key].split(",")[-1]), "PNG") if result else QImage()
        self.before, self.after = decode("before"), decode("after")
        self.setCursor(Qt.SplitHCursor if result else Qt.ArrowCursor)
        self.slider.setEnabled(bool(result))
        self.update()

    def move_handle(self, event):
        if self.target.width() and not self.after.isNull():
            self.slider.setValue(round(100*(event.position().x()-self.target.left())/self.target.width()))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.move_handle(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.move_handle(event)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), 12, 12)
        p.setClipPath(outline)
        p.fillRect(self.rect(), QColor("#081726"))
        w, h = self.width(), self.height()
        if self.after.isNull():
            p.save()
            p.translate(w/2, h/2-13)
            unit = min(w/18, h/8, 24)
            for x in range(-4, 4):
                for y in range(-2, 2):
                    cells = 1 if x < 0 else 3
                    for i in range(cells):
                        for j in range(cells):
                            tone = int(145+60*math.cos(x+y+i+j))
                            p.fillRect(QRectF((x+i/cells)*unit, (y+j/cells)*unit, unit/cells-1, unit/cells-1),
                                       QColor(37, tone, 155, 176))
            p.restore()
            p.setPen(QColor("#c1d9e7"))
            p.drawText(0, h-33, w, 28, Qt.AlignCenter, "برای مقایسه، پیش‌نمایش بگیرید")
        else:
            size = self.after.size().scaled(self.size(), Qt.KeepAspectRatio)
            box = QRectF((w-size.width())/2, (h-size.height())/2, size.width(), size.height())
            self.target = box
            split = box.left()+self.slider.value()/100*box.width()
            p.setClipRect(box, Qt.IntersectClip)
            for y in range(0, h, 16):
                for x in range(16*(y//16 % 2), w, 32):
                    p.fillRect(x, y, 16, 16, QColor("#20384d"))
            for image, left, right in ((self.before, 0, split), (self.after, split, w)):
                p.save()
                p.setClipRect(QRectF(left, 0, right-left, h), Qt.IntersectClip)
                p.setRenderHint(QPainter.SmoothPixmapTransform, box.width() < image.width())
                p.drawImage(box, image)
                p.restore()
            p.setPen(QPen(QColor("#e4fff9"), 2))
            p.drawLine(QPointF(split, box.top()), QPointF(split, box.bottom()))
            p.setBrush(QColor("#0d5048"))
            p.drawEllipse(QPointF(split, h/2), 14, 14)
            p.drawText(QRectF(split-14, h/2-14, 28, 28), Qt.AlignCenter, "‹ ›")
        p.end()


class Resolution(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.service = host.scanner.resolution
        self.formats = self.service.request({"action":"formats"})
        self.entries = []
        self.job = self.preview_job = self.directory = ""
        self.running = False
        self.result = None
        self.setLayoutDirection(Qt.RightToLeft)
        self.setObjectName("resolution")
        self.setWindowTitle("افزایش وضوح   •   بانک تصویر")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)
        screen = host.screen().availableGeometry()
        self.setMinimumSize(740, 448)
        self.resize(min(1180, screen.width()-24), min(810, screen.height()-60))
        self.timer = QTimer(self, interval=200)
        self.timer.timeout.connect(self.poll)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 11, 15, 11)
        layout.setSpacing(9)
        row(layout, label("افزایش وضوح", "brand"), label("  /  کارگاه تصویر", "hint"), None,
            label("پردازش محلی   •   اصل فایل محفوظ است", "live"))
        body = QHBoxLayout()
        body.setSpacing(12)
        layout.addLayout(body, 1)
        self.controls, side = page("panel", margin=9)
        body.addWidget(self.controls, 4)
        self.controls.setMinimumWidth(350)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        form, col = page(margin=4, spacing=8)
        self.scroll.setWidget(form)
        side.addWidget(self.scroll)
        self.mode = combo("روش افزایش وضوح", [
            ("علمی  •  حفظ مقدار نمونه‌ها", "science"),
            ("تک‌تصویری  •  هوش مصنوعی FSRCNN", "ai"),
            ("چندتصویری  •  ترکیب Drizzle", "multi")])
        self.mode.setMinimumHeight(36)
        col.addWidget(label("۱   روش و بزرگ‌نمایی", "heading"))
        col.addWidget(self.mode)
        self.guide = text("", "hint")
        col.addWidget(self.guide)
        self.factor = QButtonGroup(self)
        factors = []
        for n in (2, 4):
            item = button(fa(str(n)+"×"), self.invalidate)
            item.setCheckable(True)
            item.setMinimumHeight(32)
            item.setObjectName("mode")
            self.factor.addButton(item, n)
            factors.append(item)
        self.factor.button(2).setChecked(True)
        row(col, *factors)
        self.gpu = Confirmation("تلاش با OpenCL و بازگشت خودکار به CPU")
        col.addWidget(self.gpu)
        col.addWidget(label("۲   تصاویر محلی", "heading"))
        self.browse = button("انتخاب فایل", self.pick)
        self.archive = button("انتخاب فعلی آرشیو", self.current)
        row(col, self.browse, self.archive)
        self.files = QListWidget()
        self.files.setObjectName("resolutionSources")
        self.files.setAccessibleName("فایل‌ها به ترتیب، نخستین تصویر مرجع است")
        self.files.setTextElideMode(Qt.ElideMiddle)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.files.setFixedHeight(68)
        col.addWidget(self.files)
        self.empty = text("GeoTIFF، TIFF، JP2 و در صورت مجوز ECW", "hint")
        col.addWidget(self.empty)
        self.remove = button("حذف از فهرست", lambda: self.change(True))
        self.first = button("انتخاب به‌عنوان مرجع", lambda: self.change(False))
        row(col, self.first, self.remove)
        self.confirm = Confirmation("ثبت، کالیبراسیون و ثبات صحنه را بررسی کردم")
        self.confirm.setToolTip(sr_fusion.SCENE)
        col.addWidget(self.confirm)
        self.licence = Confirmation("مجوز محلی خواندن ECW را تأیید می‌کنم")
        col.addWidget(self.licence)
        col.addWidget(label("۳   پیش‌نمایش و خروجی", "heading"))
        self.x, self.y = QSpinBox(), QSpinBox()
        for item, name in [(self.x, "افقی از چپ"), (self.y, "عمودی از بالا")]:
            item.setAccessibleName(name)
            item.setToolTip(name+"، درصد جابه‌جایی کادر در محدودهٔ تصویر")
            item.setRange(0, 100)
            item.setSuffix(" ٪")
            item.setValue(50)
            item.valueChanged.connect(self.invalidate)
        row(col, label("از چپ", "hint"), self.x, label("از بالا", "hint"), self.y)
        self.advanced = button("تنظیم باند و روشنایی", lambda: self.params.setVisible(self.advanced.isChecked()))
        self.advanced.setCheckable(True)
        col.addWidget(self.advanced)
        self.params, params = page()
        self.params.hide()
        col.addWidget(self.params)
        self.bands = field("باندها، مثال ۳، ۲، ۱", 36)
        self.limits = field("حد پایین و بالا، مثال ۰، ۴۰۹۵", 70)
        for option in (self.bands, self.limits):
            option.textChanged.connect(self.invalidate)
            params.addWidget(option)
        params.addWidget(text("خالی یعنی خودکار. یک باند یا سه باند RGB. تنظیم‌ها در حالت علمی و ترکیبی فقط روی نمایش اثر دارند.", "hint"))
        self.delivery = combo("قالب خروجی", [("GeoTIFF  •  فایل اصلی", "tif"),
                                             ("GeoTIFF  +  JP2 بدون اتلاف", "jp2"),
                                             ("GeoTIFF  +  ECW با اتلاف", "ecw")])
        col.addWidget(self.delivery)
        self.authorized = Confirmation("مجوز نوشتن و افت کیفیت ECW را می‌پذیرم")
        col.addWidget(self.authorized)
        self.help = text("", "hint")
        col.addWidget(self.help)
        col.addStretch()
        self.results(body)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(6)
        self.progress.setAccessibleName("پیشرفت افزایش وضوح")
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        self.message = flexible(text("", "hint"))
        self.message.setMinimumHeight(38)
        self.message.setMaximumHeight(65)
        self.preview = button("پیش‌نمایش", lambda: self.submit("preview"))
        self.generate = button("تولید خروجی", lambda: self.submit("start"))
        self.generate.setObjectName("primary")
        self.stop = button("توقف پردازش", self.cancel)
        for btn in (self.preview, self.generate, self.stop):
            btn.setMinimumHeight(38)
        row(layout, self.preview, self.generate, self.stop, self.message).setStretch(3, 1)
        self.mode.currentIndexChanged.connect(self.switch)
        self.delivery.currentIndexChanged.connect(self.invalidate)
        for item in (self.gpu, self.authorized, self.confirm, self.licence):
            item.toggled.connect(self.invalidate)
        self.switch()

    def results(self, layout):
        panel, view = page("panel", 12)
        layout.addWidget(panel, 7)
        self.title = label("مقایسهٔ قبل و بعد", "section")
        self.coverage = label("", "live")
        row(view, self.title, None, self.coverage)
        self.wipe = QSlider(Qt.Horizontal)
        self.wipe.setLayoutDirection(Qt.LeftToRight)
        self.wipe.setRange(0, 100)
        self.wipe.setValue(50)
        self.wipe.setAccessibleName("مرز مقایسهٔ قبل و بعد")
        self.canvas = Wipe(self.wipe)
        view.addWidget(self.canvas, 1)
        row(view, label("خروجی", "live"), self.wipe, label("ورودی", "hint")).setStretch(1, 1)
        self.stats = []
        line = QHBoxLayout()
        view.addLayout(line)
        for heading in ("ورودی", "شبکهٔ خروجی", "تفکیک واقعی"):
            card, group = page("inspector", 6, 2)
            line.addWidget(card, 1)
            key = label(heading, "hint")
            value = flexible(label("—", "accent"))
            value.setLayoutDirection(Qt.LeftToRight)
            for item in (key, value):
                item.setAlignment(Qt.AlignCenter)
                group.addWidget(item)
            self.stats.append(value)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setAccessibleName("کنترل کیفیت و محدودیت‌ها")
        self.report.setMinimumHeight(62)
        self.report.setMaximumHeight(144)
        self.report.setPlaceholderText("اندازهٔ پیکسل از اطلاعات داخل تصویر خوانده می‌شود.\nاگر واحد مکانی موجود نباشد، برنامه آن را حدس نمی‌زند.")
        view.addWidget(self.report)
        self.output, output = page()
        self.path = flexible(label("", "hint"))
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        row(output, button("باز کردن پوشه", self.open_folder), self.path).setStretch(1, 1)
        view.addWidget(self.output)

    def pick(self):
        if self.mode.currentData() == "multi":
            paths, _ = QFileDialog.getOpenFileNames(self, "تصاویر هم‌پوشان", "", IMAGE_FILTER, options=LOCAL)
        else:
            path, _ = QFileDialog.getOpenFileName(self, "انتخاب تصویر", "", IMAGE_FILTER, options=LOCAL)
            paths = [path] if path else []
        if paths:
            self.add([("paths", path, path) for path in paths])

    def current(self):
        try:
            item = self.host.row()
            if not item.get("path") or item.get("sample") is not None:
                raise ValueError("یک تصویر واقعی در آرشیو انتخاب کنید.")
            self.add([("ids", item["id"], item["path"])])
        except ValueError as exc:
            self.notify(str(exc), True)

    def add(self, items):
        entries = self.entries + items if self.mode.currentData() == "multi" else items
        if len(entries) > 8 or len({p[2] for p in entries}) != len(entries):
            self.notify(FILES, True)
            return
        if len({p[0] for p in entries}) > 1:
            self.notify("همهٔ ورودی‌ها را از آرشیو یا همه را از انتخاب فایل اضافه کنید.", True)
            return
        self.entries = entries
        self.refresh()

    def change(self, remove):
        i = self.files.currentRow()
        if i >= 0:
            entry = self.entries.pop(i)
            if not remove:
                self.entries.insert(0, entry)
            self.refresh()

    def switch(self):
        mode = self.mode.currentData()
        self.guide.setText(HELP[mode])
        self.gpu.setVisible(mode == "ai")
        self.first.setVisible(mode == "multi")
        self.confirm.setVisible(mode == "multi")
        if mode != "multi":
            self.entries = self.entries[:1]
        self.refresh()

    def refresh(self):
        self.files.clear()
        for n, (_, _, name) in enumerate(self.entries, 1):
            item = QListWidgetItem(f"{fa(n)}   ·   "+Path(name).name)
            item.setToolTip(tooltip(name))
            self.files.addItem(item)
        self.files.setVisible(bool(self.entries))
        self.empty.setVisible(not self.entries)
        self.remove.setEnabled(bool(self.entries))
        self.first.setEnabled(len(self.entries) > 1)
        self.files.setCurrentRow(len(self.entries)-1)
        self.confirm.setChecked(False)
        self.licence.setChecked(False)
        self.licence.setVisible(any(Path(p[2]).suffix.lower() == ".ecw" for p in self.entries))
        self.invalidate()

    def notify(self, message, error=False):
        self.message.setText(message)
        self.message.setToolTip(tooltip(message))
        self.message.setObjectName("live" if error else "hint")
        self.message.setProperty("alert", error)
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)

    def invalidate(self):
        if self.running:
            return
        self.preview_job = self.directory = ""
        self.result = None
        self.output.hide()
        self.report.clear()
        self.canvas.set_result(None)
        self.title.setText("مقایسهٔ قبل و بعد")
        self.coverage.clear()
        for item in self.stats:
            item.setText("—")
        self.notify("ابتدا برش مورد نظر را بررسی کنید. تولید خروجی روی کل تصویر انجام می‌شود.")
        self.buttons()

    def buttons(self):
        self.progress.setVisible(self.running)
        self.controls.setEnabled(not self.running)
        self.stop.setVisible(self.running)
        output = self.delivery.currentData()
        self.authorized.setVisible(output == "ecw")
        available = output == "tif" or self.formats[output+"_write"]
        guide = "همراه فایل اصلی، گزارش کیفیت و هر دو پیش‌نمایش ذخیره می‌شوند." if output == "tif" else self.formats[output+"_write_help"]
        if self.mode.currentData() == "ai" and not self.formats["models"][str(self.factor.checkedId())]:
            available = False
            guide = self.formats["model_help"]
        if not self.licence.isHidden() and not self.formats["ecw"]:
            available = False
            guide = self.formats["ecw_help"]
        self.help.setText(guide)
        self.preview.setEnabled(not self.running and available)
        self.generate.setEnabled(not self.running and available and bool(self.preview_job))

    def submit(self, action):
        try:
            if not self.entries or (self.mode.currentData() == "multi" and len(self.entries) < 2):
                raise ValueError(FILES)
            body = {self.entries[0][0]: [item[1] for item in self.entries]}
            body.update(action=action, scale=self.factor.checkedId(), mode=self.mode.currentData(),
                        scene_confirmed=self.confirm.isChecked(), gpu=self.gpu.isChecked(),
                        output=self.delivery.currentData(), focus=[self.x.value(), self.y.value()],
                        limits=values(self.limits.text(), float), bands=values(self.bands.text(), int),
                        ecw_confirmed=self.licence.isChecked(), ecw_write_confirmed=self.authorized.isChecked())
            if action == "start":
                body.update(preview_job=self.preview_job)
            state = self.service.request(body)
            self.job = state["job"]
            self.render(state)
        except ValueError as exc:
            self.notify(str(exc), True)

    def cancel(self):
        self.render(self.service.request(dict(action="cancel", job=self.job)))

    def poll(self):
        state = self.service.request(dict(action="status"))
        if self.job != state["job"]:
            self.timer.stop()
            self.running = False
            self.invalidate()
            self.notify("کار دیگری آغاز شد. پیش‌نمایش تازه بگیرید.", True)
        else:
            self.render(state)

    def render(self, state):
        self.running = state["phase"] == "running"
        self.notify(state["message"], state["phase"] == "failed")
        self.progress.setValue(state["progress"])
        if self.running:
            self.timer.start()
        else:
            self.timer.stop()
            self.preview_job = ""
            if state["phase"] == "done":
                if state["task"] == "preview":
                    self.preview_job = state["job"]
                self.show_result(state["result"])
            else:
                self.report.setPlainText(state["message"])
        self.buttons()

    def show_result(self, result):
        self.result = result
        preview = result["scope"] == "preview"
        self.title.setText("برش پیش‌نمایش" if preview else "خروجی بازخوانی‌شده")
        self.coverage.setText(fa(f"پوشش {result['coverage']:.1f}٪"))
        self.canvas.set_result(result)
        src = result["inputs"][0]
        self.stats[0].setText(fa(f"{src['width']:,} × {src['height']:,}"))
        self.stats[1].setText(fa(f"{result['width']:,} × {result['height']:,}"))
        self.stats[2].setText("نامعلوم")
        self.report.setPlainText(quality(result))
        self.directory = result["path"]
        self.path.setText(self.directory)
        self.path.setToolTip(tooltip(self.directory))
        self.output.setVisible(bool(self.directory))
        self.notify("نتیجهٔ این برش را بررسی کنید. خروجی روی کل تصویر ساخته می‌شود." if preview else
                    "خروجی و گزارش کیفیت در پوشه‌ای تازه ذخیره شد.")

    def open_folder(self):
        try:
            path = safety.directory(self.directory)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise ValueError("باز کردن پوشه ممکن نشد. مسیر را کپی کنید.")
        except (OSError, ValueError) as exc:
            self.notify(str(exc), True)
