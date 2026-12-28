"""Local basemap picker and explicit extent entry for unreferenced imagery."""

from pathlib import Path

from PySide6.QtCore import QLocale, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QLabel, QMenu, QVBoxLayout,
)

from .native_gallery import icon
from .native_ui import bar, button, warn


class BoundsDialog(QDialog):
    def __init__(self, parent, path):
        super().__init__(parent)
        self.setWindowTitle("محدودهٔ نقشهٔ پایه")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)
        name = QLabel()
        name.setTextFormat(Qt.PlainText)
        name.setWordWrap(True)
        name.setText(Path(path).name)
        name.setObjectName("heading")
        layout.addWidget(name)
        note = QLabel(
            "مختصات این تصویر مشخص نیست. مرز چهار لبه را با درجهٔ اعشاری در WGS 84 وارد کنید. "
            "تصویر باید شمال‌بالا و با شبکهٔ طول و عرض جغرافیایی باشد."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        grid = QGridLayout()
        layout.addLayout(grid)
        self.fields = []
        for i, (title, limit) in enumerate([
            ("غرب", 180), ("جنوب", 90), ("شرق", 180), ("شمال", 90)
        ]):
            field = QDoubleSpinBox()
            field.setAccessibleName(title)
            field.setLocale(QLocale.c())
            field.setLayoutDirection(Qt.LeftToRight)
            field.setDecimals(8)
            field.setRange(-limit, limit)
            field.setKeyboardTracking(False)
            field.setMinimumHeight(36)
            self.fields.append(field)
            caption = QLabel(title)
            caption.setBuddy(field)
            grid.addWidget(caption, i // 2, i % 2 * 2)
            grid.addWidget(field, i // 2, i % 2 * 2 + 1)
        self.set_bounds((-180, -90, 180, 90))
        bar(
            layout,
            button("تمام جهان", lambda: self.set_bounds((-180, -90, 180, 90))),
            button("کادر فعلی نقشه", lambda: self.set_bounds(parent.map.bounds())),
        )
        self.problem = QLabel("برای تصویر سراسری با نسبت ۲ به ۱، مرزها را بررسی کنید.")
        self.problem.setObjectName("hint")
        layout.addWidget(self.problem)
        confirm = button("نمایش نقشه", self.accept)
        confirm.setObjectName("primary")
        confirm.setDefault(True)
        bar(layout, confirm, button("انصراف", self.reject))

    def set_bounds(self, values):
        for field, value in zip(self.fields, values):
            field.setValue(value)

    def bounds(self):
        return [field.value() for field in self.fields]

    def accept(self):
        w, s, e, n = self.bounds()
        if w >= e or s >= n:
            self.problem.setText("غرب باید از شرق و جنوب باید از شمال کوچک‌تر باشد.")
            return
        super().accept()


class BasemapControls:
    boundary_options = (("countries", "مرز کشورها  ·  خط طلایی"),
                        ("provinces", "مرز استان‌ها  ·  خط‌چین آبی در نمای نزدیک"))

    def add_boundary_controls(self, layout):
        self.boundary_controls = {}
        for key, name in self.boundary_options:
            item = QCheckBox(name)
            item.setChecked(getattr(self.map, key))
            item.toggled.connect(lambda enabled, k=key: self.toggle_boundary(k, enabled))
            layout.addWidget(item)
            self.boundary_controls[key] = item
        note = QLabel("مرزهای تقریبی Natural Earth برای نمایش عمومی")
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)

    def basemap_menu(self):
        menu = QMenu(self)

        def choice(name, symbol, callback):
            item = menu.addAction(icon(symbol, self.theme.accent), name)
            item.triggered.connect(lambda: callback())
            return item

        choice("انتخاب نقشه از فایل…", "FolderOpen", self.choose_basemap)
        choice("ماهواره‌ای جهان  ·  NASA", "Earth", lambda: self.select_basemap(""))
        choice("نمای کامل نقشهٔ پایه  ·  Ctrl+9", "Maximize2", self.map.fit_basemap)
        menu.addSeparator()
        for key, name in self.boundary_options:
            item = menu.addAction(name)
            item.setCheckable(True)
            item.setChecked(getattr(self.map, key))
            item.toggled.connect(lambda enabled, k=key: self.toggle_boundary(k, enabled))
        menu.addSeparator()
        choice("نقشهٔ برداری  ·  PMTiles", "Map", self.planet)
        toggle = menu.addAction("نمایش خیابان‌های محلی در نمای نزدیک")
        toggle.setCheckable(True)
        toggle.setChecked(self.map.show_vectors)
        toggle.toggled.connect(self.toggle_vectors)
        self.run_menu(menu, self.source_btn.mapToGlobal(self.source_btn.rect().topLeft()))

    def toggle_boundary(self, key, enabled):
        self.settings.setValue("map/" + key, enabled)
        self.map.load_boundaries(self.settings)
        with QSignalBlocker(self.boundary_controls[key]):
            self.boundary_controls[key].setChecked(enabled)
        self.map.refresh(raster=False)

    def toggle_vectors(self, enabled):
        self.map.show_vectors = enabled
        self.settings.setValue("vectors", enabled)
        self.map.refresh(raster=False)

    def update_basemap(self, info):
        name = info["name"] if info["custom"] else "ماهواره‌ای جهان  ·  NASA"
        if info["error"]:
            name += "\n" + info["error"]
        self.source_note.setText(name)
        self.source_btn.setToolTip("نقشهٔ پایه و مرزهای تقریبی کشور و استان  •  Ctrl+M\n" + name)

    def choose_basemap(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "انتخاب فایل نقشهٔ پایه",
            "", "نقشه‌های تصویری (*.tif *.tiff *.btf *.tf8 *.geotiff *.jpg *.jpeg *.png *.webp *.jp2 *.j2k *.mbtiles);;"
            "GeoTIFF / COG (*.tif *.tiff *.btf *.tf8 *.geotiff);;JPEG 2000 (*.jp2 *.j2k);;"
            "JPEG / PNG / WebP (*.jpg *.jpeg *.png *.webp);;MBTiles (*.mbtiles)",
        )
        if path:
            self.select_basemap(path)

    def select_basemap(self, path, bounds=None):
        if not self.source_btn.isEnabled():
            return
        self.source_btn.setEnabled(False)
        self.source_note.setText("در حال بررسی نقشه…")
        self.feedback("در حال بررسی نقشهٔ پایه…")
        base = self.map.basemap

        def done(info):
            self.source_btn.setEnabled(True)
            self.update_basemap(info)
            self.map.fit_basemap()
            self.feedback(info["error"] or "نقشهٔ پایه آماده است.")

        def failed(error):
            self.source_btn.setEnabled(True)
            self.update_basemap(base.info())
            if path and bounds is None and isinstance(error, ValueError) and "مختصات" in str(error):
                dialog = BoundsDialog(self, path)
                if dialog.exec():
                    self.select_basemap(path, dialog.bounds())
                dialog.deleteLater()
            else:
                warn(self, error)

        self.base_job.start(lambda stop, send: send(base.select(path, bounds)), done, failed)
