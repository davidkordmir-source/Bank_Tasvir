"""Persian native desktop front end to the existing Bank Tasvir catalog."""

import base64
import json
from pathlib import Path
import sys

import shapely as shp
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QSplitter,
    QVBoxLayout,
    QLabel,
    QLineEdit,
    QComboBox,
    QCheckBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
)

from . import __version__, analysis, catalog, coverage, districts, shapes, observations
from .geo import Atlas
from .scan import Scanner
from .native_map import Map
from .native_ui import Worker, bar, button, warn
from .native_view import Photo
from .native_tools import Difference, History


class Window(QMainWindow):
    def __init__(self, directory):
        super().__init__()
        self.setWindowTitle("بانک تصویر   •   " + __version__)
        self.resize(1280, 810)
        self.db = directory / "catalog.sqlite"
        self.atlas = Atlas()
        catalog.initialize(self.db, self.atlas)
        self.scanner = Scanner(self.db, self.atlas)
        self.poll = QTimer(self, interval=350)
        self.poll.timeout.connect(self.scanning)
        self.search_job = Worker(self)
        self.job = Worker(self)
        self.region = self.layer = self.polygon = self.focus = None
        self.table_data = []
        self.layers = []
        self.project = ""
        self.page = 1
        self.point = None
        self.pair = []
        self.items = []
        main = QWidget()
        self.setCentralWidget(main)
        layout = QVBoxLayout(main)
        title = QLabel("بانک تصویر")
        title.setStyleSheet("font-weight:bold; font-size:21px; color:#006465")
        self.progress = QLabel()
        self.progress.setTextFormat(Qt.PlainText)
        self.progress.setWordWrap(True)
        bar(
            layout,
            title,
            button("افزودن پوشه", self.folder),
            button("بررسی مجدد", self.rescan),
            button("باز کردن TIFF", self.direct),
            button("شیپ‌فایل", self.shape),
            button("محدودهٔ پروژه", self.geojson),
            button("نقشهٔ جهانی", self.planet),
            button("راهنما", self.help),
        )
        split = QSplitter()
        layout.addWidget(split, 1)
        archive = QWidget()
        split.addWidget(archive)
        right = QVBoxLayout(archive)
        self.search = QLineEdit()
        self.search.setPlaceholderText("نام، مسیر، منطقه یا CRS و سپس Enter")
        self.search.returnPressed.connect(self.query)
        self.filter = QComboBox()
        self.filter.addItems(["همه", "★ علاقه‌ها", "بدون موقعیت"])
        self.filter.activated.connect(lambda: self.query())
        bar(right, self.search, self.filter, button("جست‌وجو", self.query))
        self.groups = QComboBox()
        self.groups.setMinimumWidth(120)
        self.groups.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.groups.activated.connect(self.group)
        bar(right, QLabel("دسته"), self.groups, button("ساخت دسته از شیپ‌فایل", self.create))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["نام تصویر", "تاریخ اخذ", "متر", "هندسی"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i, size in enumerate([100, 64, 70], 1):
            self.table.setColumnWidth(i, size)
        self.table.verticalHeader().hide()
        self.table.cellDoubleClicked.connect(lambda *_: self.open_image())
        self.table.itemSelectionChanged.connect(self.select)
        right.addWidget(self.table, 1)
        self.count = QLabel()
        bar(
            right,
            button("قبلی", lambda: self.query(self.page - 1)),
            self.count,
            button("بعدی", lambda: self.query(self.page + 1)),
        )
        bar(
            right,
            button("نمای اصلی ۱:۱", lambda: self.photo(self.row(), True)),
            button("★ علاقه", self.star),
            button("موقعیت", self.locate),
            button("پوشش معتبر", self.measure),
        )
        self.comparison = button("انتخاب برای مقایسه  ۰/۲", self.add_pair)
        bar(right, self.comparison, button("قبل و بعد و تغییرات", self.changes))
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(142)
        right.addWidget(self.report)
        frame = QWidget()
        split.addWidget(frame)
        left = QVBoxLayout(frame)
        self.map = Map(self.db)
        self.map.area.connect(self.set_region)
        self.map.marked.connect(self.marker)
        self.map.picked.connect(self.pick)
        self.draw = QCheckBox("رسم کادر")
        self.draw.toggled.connect(lambda value: setattr(self.map, "box", value))
        self.visible = QCheckBox("شیپ")
        self.visible.setChecked(True)
        self.visible.toggled.connect(self.overlay)
        bar(
            left,
            button("جهان", lambda: self.map.fit((-180, -90, 180, 90))),
            self.draw,
            button("پاک کردن کادر", lambda: self.set_region(None)),
            self.visible,
            button("محدوده از شیپ", self.use_layer),
        )
        left.addWidget(self.map, 1)
        self.credit = QLabel()
        self.map.status.connect(self.credit.setText)
        self.credit.setWordWrap(True)
        self.credit.setTextFormat(Qt.PlainText)
        left.addWidget(self.credit)
        self.position = QLabel("با چرخ ماوس زوم کنید • کلیک برای انتخاب نقطه • Shift و کشیدن برای کادر")
        left.addWidget(self.position)
        bar(
            left,
            button("ماشین زمان نقطه", self.timeline),
            button("نقشهٔ کمبود", self.gaps),
            button("پوشش با عکس کمتر", self.plan),
        )
        split.setSizes([525, 735])
        bar(layout, self.progress, button("توقف تحلیل و بررسی", self.stop))
        self.reload()
        QTimer.singleShot(0, lambda: self.map.fit((-180, -90, 180, 90)))

    def help(self):
        QMessageBox.information(
            self,
            "راهنما",
            "روی تصویر دوبار کلیک کنید و در نمایشگر «۱:۱ واقعی» را بزنید. کلیک روی تصویر مقدار خام پیکسل را نشان می‌دهد.\n"
            "نتیجهٔ جست‌وجوی محدوده به ترتیب پوشش هندسی، وضوح و تاریخ است. نقاط نقشه مرکز تصاویر آرشیو با فیلتر متن و دسته‌اند.\n"
            "برای ابزارهای کامل نسخهٔ کلاسیک مانند خروجی CSV، اصلاح دستی موقعیت و مدیریت چند لایه، برنامه را ببندید و Start-BankTasvir.cmd را جدا اجرا کنید.",
        )

    def folder(self):
        path = QFileDialog.getExistingDirectory(self, "افزودن پوشهٔ تصاویر")
        if path:
            self.scan(path)

    def rescan(self):
        with catalog.connection(self.db) as db:
            roots = [r[0] for r in db.execute("SELECT path FROM roots WHERE id>0")]
        if not roots:
            return self.folder()
        path, ok = QInputDialog.getItem(self, "بررسی مجدد", "پوشه", roots, 0, False)
        if ok:
            self.scan(path)

    def scan(self, path):
        try:
            self.scanner.start(path)
            self.poll.start()
            self.progress.setText("در حال بررسی…")
        except Exception as error:
            warn(self, error)

    def scanning(self):
        state = self.scanner.snapshot()
        self.progress.setText(
            f"بررسی {state['scanned']} فایل • خطا {state['errors']} • {state['warning']}"
        )
        if state["phase"] != "running":
            self.poll.stop()
            self.reload()

    def reload(self):
        with catalog.connection(self.db) as db:
            groups = districts.listing(db)
        self.groups.clear()
        self.groups.addItem("همهٔ دسته‌ها", None)
        for item in groups:
            self.groups.addItem(f"{item['path']}  ({item['count']})", item["id"])
        if self.project:
            self.groups.setCurrentIndex(max(0, self.groups.findData(int(self.project.split(":")[1]))))
        self.query()

    def params(self):
        return dict(
            q=self.search.text(),
            project=self.project,
            view=["", "favorites", "missing"][self.filter.currentIndex()],
            sort="best" if self.region is not None else "recent",
        )

    def query(self, page=1):
        params = dict(self.params(), page=page)
        self.map.params = params.copy()
        self.map.refresh()
        region = self.region

        def work(stop, send):
            with catalog.connection(self.db) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 1000)
                if region is not None:
                    catalog.select_area(db, params, region)
                send(catalog.results(db, params))

        self.search_job.start(work, self.display)

    def display(self, result):
        self.page = result["page"]
        self.count.setText(f"{result['count']:,} تصویر • صفحهٔ {self.page} از {result['pages']}")
        self.table.setRowCount(0)
        self.items = result["items"]
        self.table.setRowCount(len(self.items))
        for i, row in enumerate(self.items):
            data = [
                ("★ " if row["favorite"] else "") + row["name"],
                row["acquired"] or "نامعلوم",
                f"{row['resolution']:.3g}" if row["resolution"] else "—",
                f"{row['coverage']:.1f}٪" if row.get("coverage") is not None else "—",
            ]
            for j, value in enumerate(data):
                item = QTableWidgetItem(value)
                item.setToolTip(row["path"])
                self.table.setItem(i, j, item)
        if self.items:
            self.table.setCurrentCell(0, 0)
        else:
            self.report.setPlainText(
                "برای شروع «افزودن پوشه» یا «باز کردن TIFF» را انتخاب کنید."
                if not self.region
                else "تصویری در محدوده پیدا نشد."
            )

    def row(self, identifier=None):
        if identifier is None:
            i = self.table.currentRow()
            if i < 0 or i >= len(self.items):
                raise ValueError("تصویری انتخاب کنید.")
            identifier = self.items[i]["id"]
        with catalog.connection(self.db) as db:
            row = db.execute("SELECT * FROM images WHERE id=? AND root_id>0", (identifier,)).fetchone()
            if not row:
                raise ValueError("تصویر دیگر در آرشیو وجود ندارد.")
            return dict(row)

    def select(self):
        self.focus = None
        if self.table.currentRow() >= 0:
            try:
                item = self.row()
                self.focus = analysis.footprint(item)
                self.report.setPlainText(
                    f"{item['path']}\n{item['width']} × {item['height']}  •  {item['crs'] or 'بدون مرجع'}  •  {item['error'] or ''}"
                )
            except ValueError:
                pass
        self.overlay()

    def star(self):
        item = self.row()
        with catalog.connection(self.db) as db:
            db.execute("UPDATE images SET favorite=1-favorite WHERE id=?", (item["id"],))
        self.query(self.page)

    def locate(self):
        row = self.row()
        if row["lon"] is None:
            return warn(self, "تصویر فاقد موقعیت است.")
        self.map.fit(
            self.focus.bounds
            if self.focus is not None and self.focus.area
            else [row["lon"], row["lat"]] * 2
        )

    def direct(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "تصویر اصلی", "", "TIFF (*.tif *.tiff *.btf *.tf8 *.geotiff)"
        )
        if path:
            self.photo(dict(path=path, name=Path(path).name))

    def photo(self, row, one_to_one=False):
        dialog = Photo(self, row, one_to_one)
        dialog.exec()
        dialog.deleteLater()

    def open_image(self):
        self.photo(self.row())

    def marker(self, identifier):
        self.photo(self.row(identifier))

    def planet(self):
        if self.map.planet.archive:
            choice = QMessageBox.question(
                self,
                "نقشهٔ جهانی",
                "نقشهٔ جهانی فعال است. غیرفعال شود؟ برای انتخاب فایل دیگر «خیر» را بزنید.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if choice == QMessageBox.Yes:
                self.map.planet.select("")
                self.map.refresh()
                return
            if choice != QMessageBox.No:
                return
        path, _ = QFileDialog.getOpenFileName(
            self, "انتخاب نقشهٔ جهانی محلی", "", "Protomaps (*.pmtiles)"
        )
        if path:
            self.map.planet.select(path)
            self.map.refresh()

    def geojson(self):
        path, _ = QFileDialog.getOpenFileName(self, "محدودهٔ پروژه", "", "GeoJSON (*.geojson *.json)")
        if path:
            with open(path, "rb") as stream:
                data = stream.read(2**20 + 1)
            if len(data) > 2**20:
                raise ValueError("حد GeoJSON یک مگابایت است.")
            self.set_region(analysis.project(json.loads(data)), fit=True)

    def shape(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "شیپ و اجزای هم‌نام یا ZIP", "", "Shape (*.shp *.shx *.dbf *.prj *.cpg *.zip)"
        )
        if paths:
            self.import_shape(paths)

    def import_shape(self, paths):
        files = []
        left = shapes.MAX_UPLOAD
        for path in paths:
            with open(path, "rb") as stream:
                raw = stream.read(left + 1)
            left -= len(raw)
            if left < 0 or len(paths) > 5:
                raise ValueError("حد شیپ‌فایل ۸ مگابایت و پنج جزء است.")
            files.append(dict(name=Path(path).name, data=base64.b64encode(raw)))
        table = []
        layer, self.polygon = shapes.read_layer(files, table)
        self.layer = shp.geometry.shape(layer["geometry"])
        self.table_data = table
        self.visible.setChecked(True)
        self.overlay()
        self.map.fit(self.layer.bounds)
        self.progress.setText(f"{layer['count']} عارضه • {layer['crs']}")

    def use_layer(self):
        if self.polygon is None:
            raise ValueError("لایهٔ چندضلعی را اضافه کنید.")
        self.set_region(self.polygon, fit=True)

    def create(self):
        if not self.table_data:
            raise ValueError("شیپ‌فایل چندضلعی را اضافه کنید.")
        fields = [field["name"] for field in self.table_data[0][1].choices()]
        field, ok = QInputDialog.getItem(self, "ساخت دسته", "فیلد نام", ["نام دستی"] + fields, 0, False)
        if not ok:
            return
        name = ""
        if field == "نام دستی":
            name, ok = QInputDialog.getText(self, "دسته", "نام دسته")
            if not ok:
                return
            field = ""
        parent, ok = QInputDialog.getText(self, "دسته", "مسیر والد اختیاری با /")
        if ok:
            self.save_group(dict(parent=parent, field=field, name=name))

    def save_group(self, params):
        layer = self.table_data[0]

        def work(stop, send):
            with catalog.connection(self.db) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 500)
                result = districts.create(db, layer, params)
                coverage.check_cancelled(stop)
            send(result["first"])

        self.job.start(work, lambda first: self.show_group(first, True))

    def group(self, index):
        if index == 0:
            return self.set_region(None)
        with catalog.connection(self.db) as db:
            self.show_group(districts.project(db, self.groups.itemData(index)))

    def show_group(self, data, reload=False):
        self.set_region(shp.geometry.shape(data["geometry"]), data["key"], True)
        if reload:
            self.reload()

    def set_region(self, region, key="", fit=False):
        self.job.cancel()
        self.project = key
        if not key:
            self.groups.setCurrentIndex(0)
        self.draw.setChecked(False)
        self.region = region
        self.layers = []
        self.map.points = []
        self.overlay()
        if fit:
            self.map.fit(region.bounds)
        self.query()

    def overlay(self):
        layers = self.layers.copy()
        for geom, color in (
            (self.layer if self.visible.isChecked() else None, "#863acc"),
            (self.focus, "#067985"),
            (self.region, "#ca6205"),
        ):
            if geom is not None:
                layers.append((geom, color))
        self.map.overlays = layers
        self.map.update()

    def pick(self, x, y):
        self.point = x, y
        self.position.setText(f"طول {x:.7f}   •   عرض {y:.7f}   •   WGS 84")

    def timeline(self):
        if not self.point:
            raise ValueError("روی نقطهٔ دلخواه نقشه کلیک کنید.")
        dialog = History(self, self.point)
        dialog.exec()
        dialog.deleteLater()

    def add_pair(self):
        item = self.row()
        if item["id"] in self.pair:
            self.pair.remove(item["id"])
        else:
            self.pair = self.pair[-1:] + [item["id"]]
        self.comparison.setText(f"انتخاب برای مقایسه  {len(self.pair)}/۲")
        self.comparison.setToolTip("\n".join(self.row(i)["name"] for i in self.pair))

    def changes(self):
        if len(self.pair) != 2:
            raise ValueError("دو تصویر را به ترتیب به مقایسه اضافه کنید.")
        dialog = Difference(self, [self.row(i) for i in self.pair], self.region)
        dialog.exec()
        dialog.deleteLater()

    def area_job(self, task, done):
        if self.region is None:
            raise ValueError("کادر، دسته یا محدودهٔ پروژه را انتخاب کنید.")
        region, params = self.region, self.params()
        self.progress.setText("محاسبه روی محدودهٔ انتخابی…")

        def work(stop, send):
            with catalog.connection(self.db) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 1000)
                result = task(db, params, region, stop)
            send(result)

        def finish(result):
            self.progress.setText("پایان تحلیل")
            self.map.points = []
            self.layers = []
            done(result)
            self.overlay()

        self.job.start(work, finish, lambda exc: self.progress.setText(str(exc)))

    def measure(self):
        item = self.row()

        def task(db, params, region, stop):
            result = coverage.estimate(item, region, stop)
            districts.remember(db, item, region, result)
            return result

        def done(r):
            note = (
                "ماسک، آلفا یا NoData"
                if r["mask"] or r["alpha"] or r["nodata"]
                else "بدون ماسک، طبق دادهٔ ثبت‌شده"
            )
            self.report.setPlainText(
                f"{item['name']}\nهندسی {r['geometric']:.2f}٪ • معتبر برآوردی {r['valid']:.2f}٪ از کل محدوده\n{r['samples']} نمونهٔ هم‌مساحت • {note} • بدون تشخیص ابر"
            )

        self.area_job(task, done)

    def gaps(self):
        date, ok = QInputDialog.getText(self, "کمبود هندسی", "حداقل تاریخ میلادی", text="2020-01-01")
        if not ok:
            return
        limit, ok = QInputDialog.getDouble(self, "وضوح", "حداکثر متر در پیکسل", 10, 0.001, 100000, 3)
        if not ok:
            return

        def done(r):
            names = dict(
                empty="قرمز، خالی",
                old="نارنجی، قدیمی",
                coarse="بنفش، کم‌وضوح",
                both="زرشکی، هر دو",
                good="سبز، مناسب",
                mixed="آبی، جداگانه",
                unknown="خاکستری، نامعلوم",
            )
            colors = dict(
                zip(names, ["#eb2525", "#ea8100", "#8536cf", "#8f143e", "#219052", "#1284bf", "#888888"])
            )
            self.layers = [
                (shp.geometry.shape(v["geometry"]), colors[v["kind"]])
                for v in r["sections"]
                if v["geometry"]
            ]
            self.report.setPlainText(
                "کمبود هندسی • "
                + "  |  ".join(f"{names[v['kind']]} {v['percent']:.1f}٪" for v in r["sections"])
            )

        self.area_job(
            lambda db, p, r, s: analysis.gaps(catalog.candidates(db, p, r), r, date, limit), done
        )

    def plan(self):
        target, ok = QInputDialog.getInt(self, "پوشش بیشتر", "هدف درصدی", 95, 1, 100)
        if not ok:
            return
        limit, ok = QInputDialog.getInt(self, "پوشش بیشتر", "حداکثر تصاویر", 5, 1, 32)
        if not ok:
            return

        def done(r):
            self.map.points = r["points"]
            text = [
                f"برآورد حریصانه • سبز {r['total']:.1f}٪ • باقی {r['remaining']:.1f}٪",
                f"{r['samples']} نمونه • حداکثر ۳۲ از ۵۱۲ نامزد • بررسی {r['tested']} • خطا {len(r['problems'])}",
                "آبی موجود • خاکستری نامعلوم یا بی‌ماسک • قرمز فاقد نمونهٔ معتبر",
            ]
            text.extend(f"{v['name']} +{v['gain']:.2f}٪  ←  {v['total']:.2f}٪" for v in r["selected"])
            self.report.setPlainText("\n".join(text))

        self.area_job(
            lambda db, p, r, s: observations.plan_cover(
                db, p, r, dict(target=target, limit=limit), observations.Budget(s)
            ),
            done,
        )

    def stop(self):
        self.job.cancel()
        self.scanner.stop.set()
        self.progress.setText("درخواست توقف ثبت شد")

    def closeEvent(self, event):
        self.poll.stop()
        self.scanner.stop.set()
        self.job.close()
        self.search_job.close()
        self.map.close_map()
        if self.scanner.worker:
            self.scanner.worker.join()
        super().closeEvent(event)


def style(app):
    app.setLayoutDirection(Qt.RightToLeft)
    app.setStyle("Fusion")
    app.setFont(QFont("Tahoma", 10))
    app.setStyleSheet("""
        QWidget {color:#19364b; background:#f3f7fa}
        QPushButton,QComboBox,QLineEdit,QSpinBox,QPlainTextEdit,QTableWidget {
          background:white; border:1px solid #cbdce4; border-radius:5px; padding:6px}
        QPushButton:hover {color:white; background:#006c70}
        QHeaderView::section {background:#dbecee; padding:6px; border:none}
        QTableWidget::item:selected {background:#006c70; color:white}
        QToolTip {background:white; color:#17394d}
    """)


def run(directory):
    app = QApplication(sys.argv)
    style(app)
    window = Window(directory)
    sys.excepthook = lambda kind, value, tb: warn(window, value)
    window.show()
    return app.exec()
