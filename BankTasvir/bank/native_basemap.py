"""Local basemap picker and explicit extent entry for unreferenced imagery."""

from pathlib import Path

from PySide6.QtCore import QLocale, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QInputDialog, QMessageBox, QDoubleSpinBox, QFileDialog, QGridLayout, QLabel, QMenu, QVBoxLayout,
)

from .native_gallery import fa, icon, tooltip
from .tile_gpkg import CHOOSE
from .tiles import BAD_SCHEME
from .wavelet import formats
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


class TileOptions(QDialog):
    def __init__(self, parent, path, ambiguous=False):
        super().__init__(parent)
        self.setWindowTitle("شبکهٔ کاشی‌های محلی")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        title = QLabel(Path(path).name)
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setObjectName("heading")
        layout.addWidget(title)
        guide = QLabel(BAD_SCHEME if ambiguous else
                       "فقط شبکهٔ وب مرکاتور EPSG:3857 با چیدمان z/x/y. "
                       "حالت خودکار از فرادادهٔ محلی استفاده می‌کند. قرارداد پیش‌فرض MBTiles از جنوب است.")
        guide.setWordWrap(True)
        guide.setObjectName("hint")
        layout.addWidget(guide)
        self.scheme = QComboBox()
        self.scheme.setAccessibleName("ترتیب ردیف کاشی")
        self.scheme.addItem("انتخاب کنید…" if ambiguous else "خودکار از فراداده یا استاندارد بسته", "auto")
        self.scheme.addItem("XYZ   •   ردیف صفر از شمال", "xyz")
        self.scheme.addItem("TMS   •   ردیف صفر از جنوب", "tms")
        layout.addWidget(self.scheme)
        self.confirm = button("نمایش نقشه", self.accept)
        self.confirm.setObjectName("primary")
        self.confirm.setDefault(True)
        if ambiguous:
            self.confirm.setEnabled(False)
            self.scheme.currentIndexChanged.connect(lambda value: self.confirm.setEnabled(value > 0))
        bar(layout, self.confirm, button("انصراف", self.reject))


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
        choice("پوشهٔ کاشی  ·  XYZ / TMS…", "FolderTree", self.choose_tile_folder)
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
        if info.get("scheme"):
            title = info["kind"] + "  ·  " + info["scheme"].upper() + "  ·  " + info["crs"]
            if info.get("layer"):
                name += "  ·  " + info["layer"]
            levels = info["levels"]
            if info["coverage"] == "header":
                zoom = f"زوم اعلام‌شده {info['low']} تا {info['high']}"
            elif len(levels) == 1 or len(levels) != info["high"] - info["low"] + 1:
                zoom = "زوم " + "، ".join(map(str, levels))
            else:
                zoom = f"زوم {info['low']} تا {info['high']}"
            name += "\n‎" + title + "\n" + fa(f"{zoom}   •   کاشی {info['tile_size']} پیکسل")
            if info["coverage"] in ("world-fallback", "coarsest"):
                name += "\nمحدودهٔ نمایش اولیه تقریبی است."
            name += "\n‎" + ", ".join(f"{n:.6g}" for n in info["bounds"])
        elif info["custom"] and info.get("crs"):
            name += "\n‎" + info["kind"] + "  ·  " + info["crs"]
        if info["error"]:
            name += "\n" + info["error"]
        self.source_note.setText(name)
        self.source_btn.setToolTip(tooltip("نقشهٔ پایه و مرزهای تقریبی کشور و استان  •  Ctrl+M\n" + name))

    def tile_options(self, path, ambiguous=False):
        dialog = TileOptions(self, path, ambiguous)
        if dialog.exec():
            self.select_basemap(path, scheme=dialog.scheme.currentData())
        dialog.deleteLater()

    def choose_tile_folder(self):
        path = QFileDialog.getExistingDirectory(self, "پوشهٔ اصلی z/x/y", "",
                                                 QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks)
        if path:
            self.tile_options(path)

    def choose_basemap(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "انتخاب فایل نقشهٔ پایه",
            "", "نقشه‌های تصویری (*.tif *.tiff *.btf *.tf8 *.geotiff *.jpg *.jpeg *.png *.webp *.jp2 *.j2k *.jpc *.j2c *.ecw *.mbtiles *.gpkg *.pmtiles);;"
            "GeoTIFF / COG (*.tif *.tiff *.btf *.tf8 *.geotiff);;JPEG 2000 (*.jp2 *.j2k *.jpc *.j2c);;"
            "JPEG / PNG / WebP (*.jpg *.jpeg *.png *.webp);;MBTiles (*.mbtiles);;"
            "GeoPackage (*.gpkg);;Raster PMTiles v3 (*.pmtiles);;ECW (*.ecw)",
            options=QFileDialog.DontResolveSymlinks,
        )
        if not path:
            return
        suffix = Path(path).suffix.lower()
        if suffix == ".mbtiles":
            self.tile_options(path)
        elif suffix == ".ecw":
            caps = formats()
            if not caps["ecw"]:
                warn(self, caps["ecw_help"])
            elif QMessageBox.question(self, "مجوز ECW", "مجوز خواندن با درایور محلی ECW را تأیید می‌کنید؟",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.select_basemap(path, ecw_confirmed=True)
        else:
            self.select_basemap(path)

    def select_basemap(self, path, bounds=None, scheme="auto", layer=None, ecw_confirmed=False):
        if not self.source_btn.isEnabled():
            return
        self.source_btn.setEnabled(False)
        self.source_note.setText("در حال بررسی نقشه…")
        self.feedback("در حال بررسی نقشهٔ پایه…")
        base = self.map.basemap

        def done(info):
            self.source_btn.setEnabled(True)
            if "layers" in info:
                self.update_basemap(base.info())
                name, ok = QInputDialog.getItem(self, "GeoPackage", CHOOSE, info["layers"], 0, False)
                if ok:
                    self.select_basemap(path, layer=name)
                return
            self.update_basemap(info)
            self.map.fit_basemap()
            self.feedback(info["error"] or "نقشهٔ پایه آماده است.")

        def failed(error):
            self.source_btn.setEnabled(True)
            self.update_basemap(base.info())
            if str(error) == BAD_SCHEME:
                self.tile_options(path, True)
            elif path and bounds is None and isinstance(error, ValueError) and "مختصات" in str(error):
                dialog = BoundsDialog(self, path)
                if dialog.exec():
                    self.select_basemap(path, dialog.bounds(), ecw_confirmed=ecw_confirmed)
                dialog.deleteLater()
            else:
                warn(self, error)

        def work(stop, send):
            try:
                send(base.select(path, bounds, scheme, layer, ecw_confirmed))
            except ValueError as exc:
                if str(exc) != CHOOSE:
                    raise
                send(dict(layers=base.tile_layers(path)))
        self.base_job.start(work, done, failed)
