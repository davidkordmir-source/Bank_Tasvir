"""Archive filters, quick inspector and folder health for the native Studio."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit,
    QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import quality
from .facets import reliable
from .native_gallery import fa, icon, readable, tooltip
from .native_workspace import Picker, action, flexible, label, page, row


def size_text(value):
    if value is None:
        return "نامشخص"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if value < 1024 or unit == "PiB":
            return fa(f"{value:.3g} {unit}")
        value /= 1024


def picker(title, choices, width=140):
    box = Picker()
    box.setAccessibleName(title)
    box.setMinimumWidth(width)
    box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    box.setFixedHeight(35)
    for key, text in choices.items():
        box.addItem(text, key)
    return box


def set_choice(box, value):
    index = box.findData(value)
    if value and index < 0:
        box.addItem("دیگر در دسترس نیست", value)
        index = box.count() - 1
    box.setCurrentIndex(max(0, index))
    box.setToolTip(tooltip(box.currentText()))


class SearchOptions(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("جست‌وجوی دقیق")
        self.setMinimumWidth(464)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 18, 21, 18)
        layout.addWidget(label("جست‌وجوی دقیق", "section"))
        layout.addWidget(label("تاریخ‌ها میلادی هستند. مقادیر نامعلوم در شرط عددی وارد نمی‌شوند.", "hint"))
        form = QFormLayout()
        layout.addLayout(form)
        self.fields = {}
        sources = owner.state.get("sources", [])
        self.source = picker("پوشه", {"": "همهٔ پوشه‌ها", **{
            str(s["id"]): s["path"] for s in sources}}, 245)
        self.bands = picker("باند", {"": "همه", "single": "تک‌باند", "multi": "چندباند"})
        for key, text, hint in (
            ("root_id", "پوشهٔ منبع", self.source), ("country", "کشور", "نام ثبت‌شده"),
            ("region", "استان یا ناحیه", "نام ثبت‌شده"),
            ("sensor", "حسگر", "مثلاً MODIS"), ("bands", "باند", self.bands),
            ("acquired_from", "برداشت از", "2020-01-01"), ("acquired_to", "تا تاریخ", "2026-12-31"),
            ("max_cloud", "حداکثر ابر (٪)", "0 … 100"), ("max_resolution", "حداکثر متر بر پیکسل", "10"),
        ):
            value = owner.extra.get(key, "")
            if isinstance(hint, str):
                field = QLineEdit(value)
                field.setMaxLength(120)
                field.setMinimumHeight(32)
                field.setPlaceholderText(hint)
                if key not in ("country", "region"):
                    field.setLayoutDirection(Qt.LeftToRight)
            else:
                field = hint
                set_choice(field, value)
            field.setAccessibleName(text)
            form.addRow(text, field)
            self.fields[key] = field
        row(layout, action("اعمال", "Search", self.accept, kind="primary", color=owner.theme.on_accent),
            action("پاک کردن", "X", self.clear), None, action("انصراف", "ChevronLeft", self.reject))

    def clear(self):
        for field in self.fields.values():
            if isinstance(field, QLineEdit):
                field.clear()
            else:
                field.setCurrentIndex(0)

    def values(self):
        values = {}
        for key, field in self.fields.items():
            value = field.text().strip() if isinstance(field, QLineEdit) else field.currentData()
            if value:
                values[key] = value
        return values


class Inspector(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("inspector")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedWidth(298)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(7)
        self.name = flexible(label("تصویری انتخاب کنید", "heading"))
        self.globe = action("", "Earth", owner.globe, "روی کرهٔ سه‌بعدی", "quiet")
        self.file_actions = action("", "FolderOpen", owner.file_menu, "نمایش در پوشه، گزارش و مدیریت تصویر", "quiet")
        row(layout, self.name, self.file_actions, self.globe)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(scroll, 1)
        body, info = page(spacing=7)
        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self.photo = label()
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setFixedHeight(142)
        info.addWidget(self.photo)
        self.values = {}
        for field, text in (
            ("acquired", "تاریخ برداشت"), ("sensor", "حسگر"), ("resolution", "تفکیک مکانی"),
            ("region", "منطقه"), ("grid", "ابعاد"), ("bands", "باند"), ("crs", "مرجع"),
            ("size", "حجم"), ("copies", "نسخه‌های همسان"),
        ):
            detail = flexible(label("نامشخص"))
            detail.setAlignment(Qt.AlignAbsolute | Qt.AlignVCenter | Qt.AlignLeft)
            detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.values[field] = detail
            row(info, label(text, "hint"), detail)
        self.quality = label("", "accent")
        self.quality.setWordWrap(True)
        self.quality.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.quality)
        self.path = flexible(label("", "hint"))
        self.path.setLayoutDirection(Qt.LeftToRight)
        self.path.setAlignment(Qt.AlignAbsolute | Qt.AlignVCenter | Qt.AlignLeft)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.path)
        info.addStretch()
        self.native = action("۱:۱ واقعی", "Maximize2", owner.open_photo,
                             "نمایش اصل تصویر با پیکسل‌های فیزیکی", "primary", owner.theme.on_accent)
        self.pin = action("افزودن به میز", "CopyPlus", owner.pin)
        row(layout, self.native, self.pin)
        self.review = action("بازبینی شد", "Check", owner.review)
        layout.addWidget(self.review)
        self.show_item(None)

    def photo_ready(self, pic=None):
        self.photo.clear()
        self.photo.setToolTip(tooltip(pic) if isinstance(pic, str) else "")
        if isinstance(pic, str) or pic is None:
            self.photo.setPixmap(icon("ImageOff" if pic else "Image", self.owner.theme.muted, 32).pixmap(32, 32))
        else:
            self.photo.setPixmap(QPixmap.fromImage(pic).scaled(
                self.width() - 34, 142, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def show_item(self, item):
        self.setEnabled(bool(item))
        self.photo_ready()
        self.name.setText(Path(item["name"]).stem if item else "تصویری انتخاب کنید")
        self.name.setToolTip(tooltip(self.name.text()))
        self.path.setText(item["path"] if item else "")
        self.path.setToolTip(tooltip(self.path.text()))
        self.native.setEnabled(readable(item))
        self.globe.setEnabled(reliable(item))
        for control in (self.pin, self.review):
            control.setEnabled(bool(item and not item.get("hidden")))
        self.review.setText("بازگشت به صف بازبینی" if item and item.get("reviewed") else "بازبینی شد")
        if not item:
            self.quality.clear()
            for value in self.values.values():
                value.setText("—")
            return
        missing = "نامشخص"
        place = "، ".join(filter(None, [item.get("country"), item.get("region")])) if reliable(item) else missing
        res, copies = item.get("resolution"), item.get("copies", 0)
        fields = dict(
            acquired=fa(item.get("acquired") or missing), sensor=item.get("sensor"),
            resolution=fa(f"{res:.4g} متر") if res else missing, region=place,
            grid=fa(f"{item['width']} × {item['height']}") if item.get("width") else missing,
            bands=fa(item["bands"]) + "  ·  " + str(item["dtype"]) if item.get("bands") else missing,
            crs=item.get("crs"), size=size_text(item.get("size")),
            copies=fa(copies) if copies else "تأیید نشده",
        )
        for name, value in fields.items():
            self.values[name].setText(value or missing)
            self.values[name].setToolTip(tooltip(value or missing))
        status = fa(quality.caption(item))
        if item.get("hidden"):
            status = "پنهان • بدون نمایش روی نقشه\n" + status
        elif item.get("manual"):
            status = "نقطهٔ دستی • فایل بدون مرجع\n" + status
        elif item.get("geo_state") in ("missing", "invalid"):
            status = "فاقد مختصات معتبر\n" + status
        elif item.get("error"):
            status = "خطای خواندن • " + item["error"]
        self.quality.setText(status)


class Health(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner, self.values = owner, {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 0, 3, 3)
        cards = QHBoxLayout()
        layout.addLayout(cards)
        for field, caption in (("total", "تصویر فعال"), ("size", "حجم فایل‌های فعال"),
                               ("new", "تازه در ۷ روز"), ("reviewed", "بازبینی شده")):
            card, detail = page("inspector", 15, 2)
            self.values[field] = label("—", "brand")
            detail.addWidget(label(caption, "hint"))
            detail.addWidget(self.values[field])
            cards.addWidget(card)
        self.views = {}
        for group in (("duplicates", "failed", "missing"), ("cloudy", "estimated", "unknown")):
            controls = []
            for view in group:
                btn = action("", "ChevronLeft", lambda v=view: owner.queue(v))
                btn.setMinimumWidth(0)
                btn.setMaximumWidth(16777215)
                btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                self.views[view] = btn
                controls.append(btn)
            row(layout, *controls)
        self.hash_status = flexible(label("", "hint"))
        self.hash_button = action("بررسی همسانی", "ScanSearch", owner.hash_files)
        row(layout, self.hash_button, self.hash_status)
        row(layout, label("وضعیت پوشه‌ها", "section"), None,
            action("مدیریت پوشه‌ها", "FolderOpen", owner.sources))
        self.sources = QTableWidget(0, 5)
        self.sources.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.sources.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.sources.setHorizontalHeaderLabels(["پوشه", "وضعیت", "تصویر", "آزاد / کل دیسک", "آخرین بررسی"])
        self.sources.verticalHeader().hide()
        self.sources.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.sources.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.sources.verticalHeader().setDefaultSectionSize(40)
        layout.addWidget(self.sources, 1)
        layout.addWidget(label("صف‌ها می‌توانند هم‌پوشانی داشته باشند. بازبینی و تشخیص همسانی فایل‌ها را تغییر نمی‌دهند.", "hint"))

    def display(self, state):
        counts = state["counts"]
        for field, value in self.values.items():
            value.setText(size_text(counts[field]) if field == "size" else fa(f"{counts[field]:,}"))
        for view, btn in self.views.items():
            text = quality.LABELS.get(view, "نسخه‌های همسان")
            if view in ("cloudy", "estimated"):
                text += " ≥ " + fa(counts["threshold"]) + "٪"
            btn.setText(text + "   " + fa(f"{counts[view]:,}"))
            btn.setAccessibleName(btn.text())
            btn.setToolTip("نمایش صف • " + btn.text())
        h = state["hashing"]
        self.hash_button.setText("توقف بررسی" if h["running"] else "بررسی همسانی")
        self.hash_status.setText(fa(f"بررسی شده {h['checked']:,}  ·  خطا {h['errors']:,}  •  خواندن محتوای فایل‌های هم‌اندازه ممکن است زمان‌بر باشد."))
        self.sources.setRowCount(len(state["sources"]))
        for i, src in enumerate(state["sources"]):
            status = ("غیرفعال" if not src["enabled"] else "قطع ارتباط" if src["offline"]
                      else "در حال بررسی" if src["checking"] else "فعال")
            volume = size_text(src["free"]) + "  /  " + size_text(src["capacity"]) if src["capacity"] else "نامشخص"
            for j, text in enumerate((src["path"], status, fa(f"{src['count']:,}"), volume, src["last_scan"] or "—")):
                cell = QTableWidgetItem(str(text))
                cell.setToolTip(tooltip(text))
                self.sources.setItem(i, j, cell)
