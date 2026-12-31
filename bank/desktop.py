"""Persian native desktop front end to the existing Bank Tasvir catalog."""

import base64
import json
import sys
from pathlib import Path

import shapely as shp
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QTableWidgetItem,
)

from . import __version__, analysis, catalog, coverage, districts, observations, shapes
from . import facets, quality
from .geo import Atlas
from .native_archive import ArchiveActions
from .native_regions import RegionControls
from .native_sources import SourcesDialog
from .native_gallery import details, fa, key as image_key, tooltip
from .native_tools import Difference, History
from .native_ui import Worker, warn
from .native_view import Photo
from .native_workspace import IMAGE_FILTER, Workspace, style, file_filter
from .image_files import ARCHIVE_EXTENSIONS
from .safety import regular_file
from .scan import Scanner


def location(item):
    if item.get("hidden"):
        return "تصویر پنهان • بدون نمایش روی نقشه"
    if item.get("manual"):
        return "نقطهٔ دستی • فایل بدون مرجع"
    if not item.get("mappable"):
        return "موقعیت نامشخص"
    area = "، ".join(filter(None,(item.get("country"),item.get("region")))) or "منطقهٔ نامشخص"
    if item.get("nearby"):
        area += f"  ·  نزدیک {item['nearby']} ({item['distance_m']/1000:.2f} km)"
    return area + f"  ·  {item['lat']:.6f}, {item['lon']:.6f}"


class Window(RegionControls, Workspace, QMainWindow):
    def __init__(self, directory, *, prepared=None):
        super().__init__()
        self.setWindowTitle("بانک تصویر   •   " + __version__)
        screen = self.screen().availableGeometry()
        self.resize(min(1366, screen.width() - 24), min(820, screen.height() - 52))
        self.db = directory / "catalog.sqlite"
        self.atlas = prepared or Atlas()
        if prepared is None:
            catalog.initialize(self.db, self.atlas)
        self.scanner = Scanner(self.db, self.atlas)
        self.archive = ArchiveActions(self)
        self.poll = QTimer(self, interval=350)
        self.poll.timeout.connect(self.scanning)
        # Manual progress and cancellation are independent of silent folder checks.
        self.revision = 0
        self.unavailable = []
        self.live_poll = QTimer(self, interval=500)
        self.live_poll.timeout.connect(self.sync_folders)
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
        self.studio = None
        self.workbench = None
        self.projects_dialog = None
        self.ortho_dialog = self.resolution_dialog = None
        self.goto_dialog = None
        self.build_workspace()
        self.reload()
        self.scanner.watch()
        self.live_poll.start()
        QTimer.singleShot(0, self.map.fit_basemap)

    def properties(self):
        item = self.row()
        dialog = QMessageBox(self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(
            item["name"]
            + "\n"
            + details(item)
            + "\n"
            + location(item)
            + "\n"
            + quality.caption(item)
            + "\n"
            + item["path"]
            + "\n"
            + (item["error"] or "")
        )
        report = dialog.addButton("گزارش بررسی و خطا…", QMessageBox.ActionRole)
        dialog.setDefaultButton(dialog.addButton("بستن", QMessageBox.RejectRole))
        dialog.exec()
        if dialog.clickedButton() is report:
            self.archive.run(self, item, "report")
        dialog.deleteLater()

    def open_coordinates(self):
        from .native_goto import GoTo
        if self.goto_dialog is None:
            self.goto_dialog = GoTo(self)
        if self.goto_dialog.isMinimized():
            self.goto_dialog.showNormal()
        self.goto_dialog.show()
        self.goto_dialog.raise_()
        self.goto_dialog.activateWindow()

    def open_projects(self, history=False):
        from .native_projects import ProjectManager
        if self.projects_dialog is None:
            self.projects_dialog = ProjectManager(self, history)
            self.projects_dialog.finished.connect(lambda *_: setattr(self, "projects_dialog", None))
        dialog = self.projects_dialog
        if dialog.isMinimized():
            dialog.showNormal()
        if not dialog.busy:
            dialog.tabs.setCurrentIndex(int(history))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self.reveal(dialog)

    def open_workbench(self):
        from .native_workbench import Workbench
        if self.workbench is None:
            self.workbench = Workbench(self)
        self.workbench.present()

    def open_resolution(self):
        from .native_resolution import Resolution
        if self.resolution_dialog is None:
            self.resolution_dialog = Resolution(self)
        dialog = self.resolution_dialog
        if dialog.isMinimized():
            dialog.showNormal()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def open_ortho(self):
        from .native_ortho import Orthophoto
        if self.ortho_dialog is None:
            self.ortho_dialog = Orthophoto(self)
        if self.ortho_dialog.isMinimized():
            self.ortho_dialog.showNormal()
        self.ortho_dialog.show()
        self.ortho_dialog.raise_()
        self.ortho_dialog.activateWindow()

    def open_studio(self):
        from .native_studio import Studio
        if self.studio is None:
            self.studio = Studio(self)
            self.studio.finished.connect(self.studio_closed)
        if self.studio.isMinimized():
            self.studio.showNormal()
        self.studio.show()
        self.studio.raise_()
        self.studio.activateWindow()

    def studio_closed(self, *_):
        self.studio = None

    def open_globe(self):
        from .native_globe import show_globe
        show_globe(self)

    def open_cartography(self):
        from .native_cartography import show_cartography
        show_cartography(self)

    def help(self):
        from .native_dream import COMMANDS
        def display(*names):
            entries = []
            for name in names:
                value = self.commands.keys[name]
                suffix = ("  \u2066" + value + "\u2069") if value else ""
                entries.append(COMMANDS[name]["title"] + suffix)
            return "   •   ".join(entries)
        text = "\n".join(display(*names) for names in (
            ("palette", "appearance", "keys"), ("map","archive","gallery"), ("focus","fullscreen"),
            ("projects","history"), ("studio","workbench"), ("add","open","search"),
            ("image","native","compare"), ("region","layers","goto"), ("basemap","world","fit"),
        ))
        QMessageBox.information(self, "راهنمای بانک تصویر • Atlas Dream", text + "\n\n"
            "در «فرمان سریع» نام ابزار را بنویسید. کلیدهای جهت برای انتخاب، Enter برای اجرا و Esc برای بازگشت یا توقف هستند.\n"
            "تم، کاهش حرکت و حالت کم‌مصرف از «ظاهر و حرکت» تغییر می‌کنند. میان‌برهای این پنجره هم در همان بخش قابل ویرایش‌اند.\n"
            "برای حرکت، نقشه را بکشید و برای زوم زیر نشانگر از چرخ ماوس استفاده کنید.\n"
            "پوشهٔ محلی یا اشتراکی را یک بار اضافه کنید. تغییر فایل‌ها در آن و زیرپوشه‌ها خودکار در آرشیو دیده می‌شود.\n"
            "روی تصویر دوبار کلیک کنید و در نمایشگر «۱:۱ واقعی» را بزنید. کلیک روی تصویر مقدار خام پیکسل را نشان می‌دهد.\n"
            "نتیجهٔ جست‌وجوی محدوده به ترتیب پوشش هندسی، وضوح و تاریخ است. نقاط نقشه مرکز تصاویر آرشیو با فیلتر متن و دسته‌اند.\n"
            "راست‌کلیک روی تصویر برای نمایش در پوشه، گزارش بررسی، پنهان‌کردن و حذف • بازگردانی در فیلتر پنهان‌شده‌ها\n"
            "برای ابزارهای نسخهٔ کلاسیک مانند خروجی CSV، برنامه را ببندید و Start-BankTasvir.cmd را جدا اجرا کنید.",
        )

    def folder(self):
        path = QFileDialog.getExistingDirectory(self, "افزودن پوشهٔ تصاویر")
        if path:
            self.scan(path)

    def manage_sources(self):
        dialog = SourcesDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def scan(self, path):
        try:
            self.scanner.start(path)
            self.poll.start()
            self.sync_status()
            self.feedback("در حال بررسی…", True)
        except Exception as error:
            warn(self, error)

    def scanning(self):
        state = self.scanner.snapshot()
        running = state["phase"] == "running"
        if not running:
            self.poll.stop()
            # A live refresh may have shown the finished scan already. Keep
            # the user's selection when the progress timer catches up.
            index = self.table.currentRow()
            if 0 <= index < len(self.items):
                self.keep_selected = self.items[index]["id"]
            self.revision = state["revision"]
            self.reload()
        phase = {
            "running": "در حال بررسی",
            "done": "پایان بررسی",
            "failed": "بررسی ناموفق",
            "cancelled": "بررسی متوقف شد",
        }[state["phase"]]
        self.feedback(
            f"{phase}  •  {state['scanned']} فایل  •  خطا {state['errors']}  {state['warning']}",
            running,
        )

    def sync_folders(self):
        if self.search_delay.isActive():
            return
        # A burst of changes must not repeatedly cancel a long area query.
        if self.search_job.future and not self.search_job.future.done():
            return
        state = self.scanner.snapshot()
        offline = state["offline"]
        recovered = set(self.unavailable) - set(offline)
        if offline != self.unavailable:
            self.unavailable = offline
            self.sync_status()
            message = (
                f"{fa(len(offline))} پوشه در دسترس نیست. تلاش برای اتصال ادامه دارد."
                if offline
                else "اتصال به پوشه‌ها برقرار شد."
            )
            self.count.setToolTip("\n".join([message, *offline]))
            if not self.analyzing and not self.poll.isActive():
                self.feedback(message)
        if recovered:
            self.gallery.retry_failed()
            if self.map.source_row and not self.map.raster_ready:
                self.map.request.start()
        if recovered or self.revision != state["revision"]:
            self.revision = state["revision"]
            self.reload(live=True)

    def reload(self, live=False):
        with catalog.connection(self.db) as db:
            groups = districts.listing(db)
            self.has_roots = bool(db.execute("SELECT 1 FROM roots WHERE id>0 AND id NOT IN (SELECT root_id FROM paused_roots) LIMIT 1").fetchone())
        self.groups.clear()
        self.groups.addItem("همهٔ دسته‌ها", None)
        for item in groups:
            self.groups.addItem(item["path"] + "  (" + fa(item["count"]) + ")", item["id"])
            self.groups.setItemData(self.groups.count()-1, item["path"], Qt.UserRole + 1)
            self.groups.setItemData(self.groups.count()-1, item, Qt.UserRole + 2)
        if self.project:
            self.groups.setCurrentIndex(
                max(0, self.groups.findData(int(self.project.split(":")[1])))
            )
        self.query(self.page if live else 1, live=live)

    def params(self):
        return dict(
            q=self.search.text(),
            project=self.project,
            view=self.filter.currentData() or "all",
            sort="best" if self.region is not None else "recent",
        )

    def query(self, page=1, *, live=False):
        self.search_delay.stop()
        self.gallery.cancel()
        if not live:
            self.count.setText("در حال جست‌وجو…")
        params = dict(self.params(), page=page)
        self.map.params = params.copy()
        self.map.refresh(raster=False, catalog_only=True)
        region = self.region

        def work(stop, send):
            with catalog.connection(self.db) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 1000)
                if region is not None:
                    catalog.select_area(db, params, region)
                data = catalog.results(db, params)
                district = int(params["project"].split(":")[1]) if params["project"] else None
                data["counts"] = facets.counts(db, district)
                send(data)

        self.search_job.start(work, lambda result: self.display(result, live))

    def display(self, result, live=False):
        previous = self.table.currentRow()
        if live and 0 <= previous < len(self.items):
            # Keep the selected review item even when it has no map marker.
            self.keep_selected = self.items[previous]["id"]
            if self.map.source_row and not any(
                r["id"] == self.keep_selected for r in result["items"]
            ):
                # Never silently replace a displayed raster with a different image.
                self.image_mode(False)
        counts = result["counts"]
        for i, (key, title) in enumerate(quality.LABELS.items()):
            if key in ("cloudy", "estimated"):
                title += " ≥ " + fa(counts["threshold"]) + "٪"
            count = counts["total" if key=="all" else key]
            self.filter.setItemText(i, title + "  (" + fa(f"{count:,}") + ")")
        self.filter.setToolTip(self.filter.currentText())
        self.page = result["page"]
        self.count.setText(
            fa(f"{result['count']:,} تصویر   •   صفحهٔ {self.page} از {result['pages']}")
        )
        self.prev_btn.setEnabled(self.page > 1)
        self.next_btn.setEnabled(self.page < result["pages"])
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.items = result["items"]
        self.table.setRowCount(len(self.items))
        for i, row in enumerate(self.items):
            item = QTableWidgetItem(row["name"] + "  " + details(row))
            item.setToolTip(tooltip(row["path"] + "\n" + location(row) + "\n" + details(row) + "\n" + quality.caption(row)))
            self.table.setItem(i, 0, item)
        self.table.blockSignals(False)
        self.gallery.set_rows()
        self.adapt()
        self.table.setVisible(bool(self.items))
        self.empty_board.setVisible(not self.items)
        self.inspector.setVisible(bool(self.items))
        if self.items:
            index = next(
                (
                    i
                    for i, r in enumerate(self.items)
                    if r["id"] == getattr(self, "keep_selected", None)
                ),
                0,
            )
            self.table.setCurrentCell(index, 0)
        else:
            filtered = self.region is not None or self.search.text() or self.filter.currentIndex()
            self.start_folder.setVisible(not filtered)
            if filtered:
                self.empty.setText("تصویری پیدا نشد.\nفیلترها یا محدوده را تغییر دهید.")
            elif self.has_roots:
                self.empty.setText(
                    "آرشیو خالی است.\nتصاویر پشتیبانی‌شده در پوشه‌های متصل خودکار نمایش داده می‌شوند."
                )
            else:
                self.empty.setText(
                    "برای شروع، پوشهٔ محلی یا اشتراکی تصاویر را انتخاب کنید.\nآرشیو خودکار به‌روز می‌شود."
                )
            self.select()
        self.keep_selected = None

    def pair_rows(self):
        rows = []
        for identifier in self.pair:
            try:
                row = self.row(identifier)
                if facets.reliable(row):
                    rows.append(row)
            except ValueError:
                # A file can disappear between a user action and the next UI tick.
                continue
        self.pair = [row["id"] for row in rows]
        return rows

    def row(self, identifier=None):
        if identifier is None:
            i = self.table.currentRow()
            if i < 0 or i >= len(self.items):
                raise ValueError("تصویری انتخاب کنید.")
            identifier = self.items[i]["id"]
        with catalog.connection(self.db) as db:
            row = db.execute(
                "SELECT * FROM images WHERE id=? AND root_id>0 AND absent=0 AND root_id NOT IN (SELECT root_id FROM paused_roots)", (identifier,)
            ).fetchone()
            if not row:
                raise ValueError("تصویر دیگر در آرشیو وجود ندارد.")
            item = dict(row)
            item["mappable"] = facets.reliable(item)
            return item

    def select(self):
        self.focus = None
        i = self.table.currentRow()
        self.map.selected = None
        item = None
        if 0 <= i < len(self.items):
            try:
                item = self.row()
            except ValueError:
                # The file disappeared after the current page was queried.
                pass
        if item:
            if facets.reliable(item):
                self.focus = analysis.footprint(item)
                self.map.selected = item["id"], Path(item["name"]).stem
            self.gallery.setCurrentRow(i)
            self.title.setText(
                self.title.fontMetrics().elidedText(
                    Path(item["name"]).stem, Qt.ElideMiddle, self.panel.width() - 140
                )
            )
            self.title.setToolTip(tooltip(item["path"]))
            self.title.setAccessibleName(item["name"])
            info = f"{item['width'] or '—'} × {item['height'] or '—'}    •    {item['crs'] or 'بدون مرجع'}    •    {item['bands'] or '—'} باند"
            quality_note = fa(quality.caption(item))
            if item["geo_state"] == "failed":
                quality_note = "خطای خواندن  •  Alt+Enter برای جزئیات"
            elif not item["mappable"] and not item["hidden"]:
                quality_note = "بدون مختصات فایل  ·  " + quality_note
            self.place.setText(self.place.fontMetrics().elidedText(location(item), Qt.ElideRight, self.panel.width()-56))
            self.place.setToolTip(tooltip(location(item)))
            self.meta.setText(quality_note)
            self.meta.setToolTip(tooltip((item["error"] or info) + "\n" + quality_note))
        if self.image_btn.isChecked():
            if self.map.selected and facets.reliable(item):
                source = self.map.source_row
                if not source or image_key(source) != image_key(item):
                    self.map.display_source(item)
            else:
                self.image_mode(False)
                self.feedback("تصویر زمین‌مرجع در انتخاب فعلی موجود نیست.")
        self.sync_actions()
        self.overlay()

    def star(self):
        item = self.row()
        with catalog.connection(self.db) as db:
            db.execute(
                "UPDATE images SET favorite=1-favorite WHERE id=? AND absent=0 AND root_id NOT IN (SELECT root_id FROM paused_roots)", (item["id"],)
            )
        self.keep_selected = item["id"]
        self.query(self.page)

    def locate(self):
        row = self.row()
        if not facets.reliable(row):
            return warn(self, "تصویر فاقد موقعیت است.")
        self.map.fit(
            self.focus.bounds
            if self.focus is not None and self.focus.area
            else [row["lon"], row["lat"]] * 2
        )

    def direct(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "تصویر اصلی", "", file_filter("تصاویر آرشیو", ARCHIVE_EXTENSIONS) + ";;" + IMAGE_FILTER
            + ";;همهٔ فایل‌ها (*)", options=QFileDialog.DontResolveSymlinks
        )
        if path:
            self.photo(dict(path=path, name=Path(path).name))

    def photo(self, row, one_to_one=False):
        dialog = Photo(self, row, one_to_one)
        if (row.get("id") and self.gallery.isVisible() and self.gallery.currentItem()
                and self.items[self.gallery.currentRow()]["id"]==row["id"]):
            frame = self.gallery.visualItemRect(self.gallery.currentItem())
            if self.gallery.viewport().rect().intersects(frame):
                frame.moveTopLeft(self.gallery.viewport().mapToGlobal(frame.topLeft()))
                dialog.source_frame = frame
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
            self.toggle_vectors(True)

    def geojson(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "محدودهٔ پروژه", "", "GeoJSON (*.geojson *.json)"
        )
        if path:
            with regular_file(path, allow_share=True).open("rb") as stream:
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
            with regular_file(path, allow_share=True).open("rb") as stream:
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
        self.layer_info.setText(
            Path(paths[0]).stem + f"  •  {layer['count']} عارضه • {layer['crs']}"
        )
        self.sync_actions()
        self.show_tab(1)

    def use_layer(self):
        if self.polygon is None:
            raise ValueError("لایهٔ چندضلعی را اضافه کنید.")
        self.set_region(self.polygon, fit=True)

    def create(self):
        if not self.table_data:
            raise ValueError("شیپ‌فایل چندضلعی را اضافه کنید.")
        fields = [field["name"] for field in self.table_data[0][1].choices()]
        field, ok = QInputDialog.getItem(
            self, "ساخت دسته", "فیلد نام", ["نام دستی"] + fields, 0, False
        )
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

        self.analyzing = True
        self.feedback("در حال ساخت دسته…", True)
        self.job.start(work, lambda first: self.show_group(first, True), self.analysis_failed)

    def group(self, index):
        if index == 0:
            return self.set_region(None)
        with catalog.connection(self.db) as db:
            self.show_group(districts.project(db, self.groups.itemData(index)))

    def show_group(self, data, reload=False):
        self.filter.setCurrentIndex(0)
        self.search.clear()
        self.set_region(shp.geometry.shape(data["geometry"]), data["key"], True, query=not reload)
        if reload:
            self.reload()
            self.feedback("دسته در آرشیو ذخیره شد")
        self.show_tab(0)

    def set_region(self, region, key="", fit=False, *, query=True):
        self.job.cancel()
        self.analyzing = False
        if self.cancel_btn.isVisible() and not self.poll.isActive():
            self.feedback("محدوده تغییر کرد")
        self.report.clear()
        if self.image_btn.isChecked() and self.map.selected:
            self.keep_selected = self.map.selected[0]
        self.project = key
        if not key:
            self.groups.setCurrentIndex(0)
        self.draw.setChecked(False)
        self.region = region
        self.layers = []
        self.map.points = []
        self.sync_actions()
        self.overlay()
        if fit:
            self.map.fit(region.bounds)
        if query:
            self.query()

    def overlay(self):
        layers = self.layers.copy()
        for geom, color in (
            (self.layer if self.visible.isChecked() else None, "#863acc"),
            (self.focus if self.map.source_row is None else None, "#15CEBD"),
            (self.region, "#ca6205"),
        ):
            if geom is not None:
                layers.append((geom, color))
        self.map.aoi = self.region
        self.map.overlays = layers
        self.map.update()

    def pick(self, x, y):
        self.point = x, y
        self.position_hint.setText(f"طول {x:.7f}   •   عرض {y:.7f}   •   WGS 84")
        self.map.pin = self.point
        self.map.update()
        self.sync_actions()

    def timeline(self):
        if not self.point:
            raise ValueError("روی نقطهٔ دلخواه نقشه کلیک کنید.")
        dialog = History(self, self.point)
        dialog.exec()
        dialog.deleteLater()

    def add_pair(self):
        item = self.row()
        if not facets.reliable(item):
            return self.feedback("برای مقایسه، تصویر فعال با مرجع مکانی معتبر انتخاب کنید.")
        if item["id"] in self.pair:
            self.pair.remove(item["id"])
        else:
            self.pair = self.pair[-1:] + [item["id"]]
        self.sync_actions()
        self.feedback(
            "دو تصویر آماده‌اند. «قبل و بعد و تغییرات» را بزنید."
            if len(self.pair) == 2
            else "مقایسه  •  " + fa(len(self.pair)) + " از ۲ تصویر"
        )

    def changes(self):
        rows = self.pair_rows()
        if len(rows) != 2:
            raise ValueError("دو تصویر را به ترتیب به مقایسه اضافه کنید.")
        dialog = Difference(self, rows, self.region)
        dialog.exec()
        dialog.deleteLater()

    def analysis_failed(self, error):
        self.analyzing = False
        self.feedback(str(error))

    def area_job(self, task, done):
        if self.region is None:
            raise ValueError("کادر، دسته یا محدودهٔ پروژه را انتخاب کنید.")
        region, params = self.region, self.params()
        self.show_tab(2)
        self.analyzing = True
        self.feedback("محاسبه روی محدودهٔ انتخابی…", True)

        def work(stop, send):
            with catalog.connection(self.db) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 1000)
                result = task(db, params, region, stop)
            send(result)

        def finish(result):
            self.analyzing = False
            self.feedback("پایان تحلیل")
            self.map.points = []
            self.layers = []
            done(result)
            self.overlay()

        self.job.start(work, finish, self.analysis_failed)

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
        date, ok = QInputDialog.getText(
            self, "کمبود هندسی", "حداقل تاریخ میلادی", text="2020-01-01"
        )
        if not ok:
            return
        limit, ok = QInputDialog.getDouble(
            self, "وضوح", "حداکثر متر در پیکسل", 10, 0.001, 100000, 3
        )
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
                zip(
                    names,
                    ["#eb2525", "#ea8100", "#8536cf", "#8f143e", "#219052", "#1284bf", "#888888"],
                )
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
            text.extend(
                f"{v['name']} +{v['gain']:.2f}٪  ←  {v['total']:.2f}٪" for v in r["selected"]
            )
            self.report.setPlainText("\n".join(text))

        self.area_job(
            lambda db, p, r, s: observations.plan_cover(
                db, p, r, dict(target=target, limit=limit), observations.Budget(s)
            ),
            done,
        )

    def stop(self):
        self.job.cancel()
        self.analyzing = False
        self.scanner.stop.set()
        self.feedback("درخواست توقف ثبت شد")

    def closeEvent(self, event):
        if self.archive.pending and self.archive.pending[2] in ("hide", "restore", "recycle"):
            self.feedback("تا پایان عملیات فایل صبر کنید.")
            event.ignore()
            return
        if self.projects_dialog and not self.projects_dialog.close():
            event.ignore()
            return
        if self.studio and not self.studio.close():
            event.ignore()
            return
        if self.goto_dialog:
            self.goto_dialog.close()
        if self.workbench:
            self.workbench.close()
        if self.resolution_dialog:
            self.resolution_dialog.close()
        if self.ortho_dialog:
            self.ortho_dialog.close()
        self.settings.setValue("sidebar", self.focus_sidebar if self.focusing else not self.panel.isHidden())
        self.settings.setValue("gallery", self.film.isChecked())
        self.settings.sync()
        self.search_delay.stop()
        self.gallery.cancel()
        self.gallery.job.close()
        self.poll.stop()
        self.live_poll.stop()
        self.scanner.close()
        self.job.close()
        self.search_job.close()
        self.base_job.close()
        self.map.close_map()
        super().closeEvent(event)


def run(directory):
    from .startup import run as launch
    return launch(directory)
