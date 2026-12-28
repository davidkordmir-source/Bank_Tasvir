"""Non-persistent offline coordinate entry for the main map."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QGridLayout, QLineEdit, QSizePolicy, QVBoxLayout,
)

from . import coordinates
from .native_gallery import icon
from .native_ui import button
from .native_workspace import Picker, action, label, page, row


EXAMPLES = {
    "auto": "46.25 N, 10.5 E",
    "geo": "46°15′00″N 10°30′00″E",
    "utm": "32N 500000 5100000",
    "epsg": "500000 5100000",
}
HINTS = {
    "auto": "برای دو عدد بدون جهت، ترتیب عرض و طول را مشخص کنید.",
    "geo": "درجهٔ اعشاری، درجه و دقیقه یا درجه، دقیقه و ثانیه با جهت‌های N، S، E و W.",
    "utm": "به‌ترتیب زون و نیمکره، شرقی و شمالی بر حسب متر در WGS 84.",
    "epsg": "کد مرجع را مشخص کنید و مقدارهای X و سپس Y را وارد کنید.",
}


def field(name, placeholder):
    edit = QLineEdit()
    edit.setAccessibleName(name)
    edit.setPlaceholderText(placeholder)
    edit.setLayoutDirection(Qt.LeftToRight)
    edit.setAlignment(Qt.AlignLeft | Qt.AlignAbsolute)
    edit.setMinimumHeight(34)
    return edit


class GoTo(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.setWindowTitle("رفتن به مختصات")
        self.setWindowIcon(icon("MapPin", host.theme.accent, 24))
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(550, 392)
        col = QVBoxLayout(self)
        col.setContentsMargins(17, 15, 17, 15)
        col.setSpacing(8)
        row(col, label("رفتن به مختصات", "section"), None,
            action("مرکز نقشه", "MapPin", self.use_center, "خواندن مرکز فعلی نقشه"),
            button("نمونه", self.example))
        self.format = Picker()
        self.format.setAccessibleName("قالب مختصات")
        for title, key in (("تشخیص خودکار", "auto"), ("جغرافیایی WGS 84", "geo"),
                           ("UTM • WGS 84", "utm"), ("کد EPSG", "epsg")):
            self.format.addItem(title, key)
        self.order = Picker()
        self.order.setAccessibleName("ترتیب مختصات جغرافیایی")
        for title, key in (("ترتیب از روی جهت‌ها", "auto"), ("اول عرض، سپس طول", "latlon"),
                           ("اول طول، سپس عرض", "lonlat")):
            self.order.addItem(title, key)
        self.crs = field("کد مرجع مختصات", "EPSG:32632")
        row(col, self.format, self.order, self.crs)
        self.text = field("مختصات مقصد", EXAMPLES["auto"])
        self.text.setClearButtonEnabled(True)
        self.text.setMinimumHeight(40)
        col.addWidget(self.text)
        self.message = label("", "hint")
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(38)
        col.addWidget(self.message)
        panel, content = page("inspector", margin=10, spacing=4)
        col.addWidget(panel)
        self.origin = label("", "accent")
        row(content, label("تبدیل آفلاین به WGS 84", "heading"), None, self.origin)
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(14)
        content.addLayout(grid)
        self.values = {}
        for i, (key, title) in enumerate((
            ("decimal", "درجهٔ اعشاری"), ("dm", "درجه و دقیقه"),
            ("dms", "درجه، دقیقه، ثانیه"), ("utm", "UTM"),
        )):
            grid.addWidget(label(title, "hint"), i, 0)
            value = self.values[key] = label("—")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            value.setAccessibleName(title)
            value.setLayoutDirection(Qt.LeftToRight)
            value.setAlignment(Qt.AlignLeft | Qt.AlignAbsolute | Qt.AlignVCenter)
            value.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            grid.addWidget(value, i, 1)
        self.keep = QCheckBox("حفظ بزرگ‌نمایی فعلی")
        self.clear = button("حذف نشان موقت", self.remove_marker)
        row(col, self.keep, None, self.clear)
        self.go = action("نمایش روی نقشه", "MapPin", self.navigate,
                         "نمایش موقعیت با نشان موقت", "primary", host.theme.on_accent)
        self.go.setAutoDefault(True)
        self.go.setDefault(True)
        row(col, self.go, button("انصراف", self.reject))
        self.delay = QTimer(self, singleShot=True, interval=200)
        self.delay.timeout.connect(self.preview)
        self.text.textChanged.connect(self.edited)
        self.crs.textChanged.connect(self.edited)
        self.format.currentIndexChanged.connect(self.edited)
        self.order.currentIndexChanged.connect(self.edited)
        self.edited()

    def showEvent(self, event):
        super().showEvent(event)
        self.clear.setEnabled(self.host.map.destination is not None)
        self.text.setFocus()
        self.text.selectAll()
        self.preview()

    def hideEvent(self, event):
        self.delay.stop()
        super().hideEvent(event)

    def use_center(self):
        lon, lat = self.host.map.center
        self.format.setCurrentIndex(self.format.findData("geo"))
        self.order.setCurrentIndex(self.order.findData("latlon"))
        self.text.setText(f"{lat:.10f}, {lon:.10f}")
        self.preview()

    def example(self):
        mode = self.format.currentData()
        self.order.setCurrentIndex(0)
        if mode=="epsg":
            self.crs.setText("EPSG:32632")
        self.text.setText(EXAMPLES[mode])
        self.preview()
        self.text.setFocus()
        self.text.selectAll()

    def needs_order(self):
        mode = self.format.currentData()
        if mode!="epsg":
            return mode in ("auto", "geo")
        try:
            code = coordinates.normalize(self.crs.text() or self.text.text())
        except ValueError:
            return False
        return code.replace(" ", "").startswith("EPSG:4326")

    def edited(self):
        mode = self.format.currentData()
        geographic = self.needs_order()
        self.order.setVisible(geographic)
        self.crs.setVisible(mode=="epsg")
        hint = "geo" if geographic and mode=="epsg" else mode
        self.text.setPlaceholderText(EXAMPLES[hint])
        self.message.setText(HINTS[hint])
        self.message.setStyleSheet("")
        self.origin.clear()
        for value in self.values.values():
            value.setText("—")
        self.delay.stop()
        if self.text.text().strip():
            self.delay.start()

    def preview(self):
        self.delay.stop()
        text = self.text.text().strip()
        if not text:
            return
        mode = self.format.currentData()
        args = {
            "text": text, "format": mode,
            "order": self.order.currentData() if self.needs_order() else "auto",
            "crs": self.crs.text().strip() if mode=="epsg" else "",
        }
        try:
            result = coordinates.convert(args)
        except ValueError as exc:
            self.message.setText(str(exc))
            color = "#ffbf78" if self.host.theme.on_accent!="#FFFFFF" else "#8e3d02"
            self.message.setStyleSheet(f"color:{color}")
            return
        self.message.setText("مختصات تأیید شد. نمایش روی نقشه، اطلاعات تصویر و محدودهٔ انتخابی را تغییر نمی‌دهد.")
        self.message.setStyleSheet("")
        self.origin.setText(result["crs"])
        for key, value in self.values.items():
            value.setText(result[key] or "خارج از پوشش UTM")
        return result

    def navigate(self):
        result = self.preview()
        if not result:
            if not self.text.text().strip():
                self.message.setText("مختصات مقصد را وارد کنید.")
            self.text.setFocus()
            return
        self.host.map.go_to(result["lon"], result["lat"], keep_scale=self.keep.isChecked())
        # On the smallest supported window a dock may cover the map center.
        panel = self.host.panel
        if panel.isVisible() and panel.x() < self.host.map.width()/2 + 20:
            self.host.toggle_panel()
        self.accept()
        self.host.map.setFocus()

    def remove_marker(self):
        self.host.map.clear_destination()
        self.clear.setEnabled(False)
