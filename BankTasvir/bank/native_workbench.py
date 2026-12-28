"""Dockable local processing workspace, sharing the live scanner and active catalog."""
import base64

from PySide6.QtCore import QByteArray, QRect, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDockWidget, QInputDialog, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar, QToolBar,
    QVBoxLayout, QWidget,
)

from . import catalog, recovery
from .native_display import safe_rect
from .native_gallery import fa
from .native_ui import Worker, bar, button, warn
from .native_workspace import action, flexible, label


TITLES = {"catalog":"آرشیو", "mosaic":"موزاییک مجازی", "calculator":"ماشین‌حساب و صف", "backup":"نگهداری کاتالوگ"}
PHASES = {"idle":"آماده", "listing":"پیمایش", "indexing":"فهرست‌سازی", "paused":"قطع شده",
          "offline":"خارج از دسترس", "done":"به‌روز", "interrupted":"ناتمام"}


class MaintenancePanel(QWidget):
    def __init__(self,host):
        super().__init__()
        self.service = host.scanner.maintenance
        self.job = Worker(self)
        self.timer = QTimer(self,interval=1250)
        self.timer.timeout.connect(self.refresh)
        self.busy = False
        self.data = {}
        col = QVBoxLayout(self)
        self.toggle = button("قطع پوشه",self.toggle_source)
        self.toggle.setEnabled(False)
        bar(col, flexible(label("پوشه‌ها و ادامهٔ فهرست‌سازی", "title")), self.toggle,
            action("", "FolderTree", host.manage_sources, "مدیریت پوشه‌ها و برداشتن از فهرست"))
        self.roots = QListWidget()
        self.roots.setMinimumHeight(64)
        self.roots.currentItemChanged.connect(self.toggle_title)
        self.roots.setAccessibleName("وضعیت فهرست‌سازی هر پوشه")
        col.addWidget(self.roots,2)
        col.addWidget(label("پشتیبان محلی کاتالوگ","title"))
        helptext = label("شامل برچسب‌ها، منطقه‌ها، اندازه‌گیری‌ها، یادداشت‌ها و چیدمان‌های ذخیره‌شده است. "
                         "فایل‌های اصلی، نقشهٔ پایه و صف پردازش جدا هستند. برای انتقال، فایل btcatalog را در پوشهٔ زیر قرار دهید.")
        helptext.setWordWrap(True)
        col.addWidget(helptext)
        self.folder = QLineEdit(readOnly=True)
        self.folder.setLayoutDirection(Qt.LeftToRight)
        col.addWidget(self.folder)
        self.copies = QListWidget()
        self.copies.setMinimumHeight(70)
        self.copies.setAccessibleName("پشتیبان‌های کاتالوگ")
        col.addWidget(self.copies,3)
        self.create = button("پشتیبان جدید",self.backup)
        self.recover = button("بازیابی انتخاب",self.restore)
        self.undo = button("لغو بازیابی",lambda:self.request(action="undo"))
        self.cancel = button("توقف",lambda:self.request(action="cancel"))
        self.recover.setEnabled(False)
        bar(col,self.create,self.recover,self.undo,self.cancel)
        self.bar = QProgressBar()
        self.message = label()
        self.message.setWordWrap(True)
        col.addWidget(self.bar)
        col.addWidget(self.message)
        self.copies.currentRowChanged.connect(self.buttons)
        self.setMinimumSize(385,315)

    def showEvent(self,event):
        super().showEvent(event)
        self.timer.start()
        self.refresh()

    def hideEvent(self,event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if not self.busy:
            self.busy = True
            self.job.start(lambda stop,send:send(self.service.state()),self.render,self.failed)

    def failed(self,error):
        self.busy = False
        self.message.setText(str(error))

    def toggle_title(self,item,*_):
        self.toggle.setEnabled(bool(item))
        if item:
            self.toggle.setText("قطع پوشه" if item.data(Qt.UserRole)["enabled"] else "اتصال دوباره")

    def toggle_source(self):
        item = self.roots.currentItem()
        if not item:
            return
        entry = item.data(Qt.UserRole)
        if entry["enabled"] and QMessageBox.question(self,"قطع پوشه",
                "تصاویر تا اتصال دوباره از نتایج پنهان می‌شوند. فایل اصلی و اطلاعات ثبت‌شده حفظ می‌شوند. ادامه می‌دهید؟",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        try:
            self.service.scanner.enable(entry["id"],not entry["enabled"])
            self.refresh()
        except Exception as exc:
            warn(self,exc)

    def render(self,data):
        self.busy = False
        if data==self.data:
            return
        if data["scans"]!=self.data.get("scans"):
            current = self.roots.currentItem()
            previous = current.data(Qt.UserRole)["id"] if current else None
            self.roots.clear()
            for item in data["scans"]:
                resume = "  •  ادامه از ذخیره" if item["resumed"] else ""
                quantity = fa(f'{item["completed"]:,} / {item["total"]:,}')
                line = f'{PHASES[item["phase"]]}   {quantity}{resume}     ‎{item["path"]}'
                source = QListWidgetItem(line)
                source.setData(Qt.UserRole,item)
                self.roots.addItem(source)
                if item["id"]==previous:
                    self.roots.setCurrentItem(source)
            if self.roots.currentRow()<0 and self.roots.count():
                self.roots.setCurrentRow(0)
        if data["backups"]!=self.data.get("backups"):
            selected = self.copies.currentItem()
            previous = selected.data(Qt.UserRole) if selected else None
            self.copies.clear()
            for entry in data["backups"]:
                item = QListWidgetItem(f'{entry["name"]}    •    {fa(entry["date"].replace("T","   "))}    •    '
                                       +fa(f'{entry["size"]/1024**2:,.2f} مگابایت'))
                item.setData(Qt.UserRole,entry["id"])
                self.copies.addItem(item)
                if previous==entry["id"]:
                    self.copies.setCurrentItem(item)
            if self.copies.currentRow()<0 and self.copies.count():
                self.copies.setCurrentRow(0)
        self.folder.setText(data["directory"])
        self.data = data
        self.buttons()
        self.bar.setValue(data["job"]["progress"])
        text = data["job"]["message"]
        if data["pending"]:
            text = "بازیابی برای اجرای بعدی ثبت شد. برنامه و سرور محلی را ببندید و دوباره باز کنید."
        if data["invalid"]:
            text += fa(f'   •   {data["invalid"]} پشتیبان نامعتبر')
        self.message.setText(text)

    def buttons(self,*_):
        active = self.data.get("job",{}).get("phase")=="running"
        self.create.setEnabled(not active)
        self.cancel.setEnabled(active)
        self.undo.setEnabled(not active and bool(self.data.get("pending")))
        self.recover.setEnabled(not active and not self.data.get("pending") and self.copies.currentRow()>=0)

    def request(self,**body):
        try:
            self.service.request(body)
            self.refresh()
        except Exception as exc:
            warn(self,exc)

    def backup(self):
        title,ok = QInputDialog.getText(self,"پشتیبان کاتالوگ","نام نسخهٔ پشتیبان")
        if ok:
            self.request(action="backup",name=title)

    def restore(self):
        selected = self.copies.currentItem()
        if selected and QMessageBox.question(self,"بازیابی کاتالوگ",
                "در اجرای بعدی، کاتالوگ با نسخهٔ انتخابی جایگزین می‌شود. از کاتالوگ فعلی نسخهٔ ایمنی تهیه خواهد شد. "
                "پس از بازیابی، پوشه‌های مورد اعتماد را دوباره وصل کنید. ادامه می‌دهید؟",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            self.request(action="restore",id=selected.data(Qt.UserRole),confirm=True)


class Workbench(QMainWindow):
    def __init__(self,host):
        from .native_mosaic import Mosaic
        from .native_calculator import Calculator
        super().__init__(host,Qt.Window)
        self.host = host
        self.setWindowIcon(host.windowIcon())
        self.setWindowTitle("کارگاه پردازش  •  بانک تصویر")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setDockOptions(QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks)
        self.restyle(host.theme)
        self.search_job = Worker(self)
        self.page = 1
        self.selected = None
        self.opening = True
        self.rev = -1
        self.saved = {}
        self.docks = {}
        self.mosaic = Mosaic(host,self)
        self.calculator = Calculator(host,self)
        self.backup = MaintenancePanel(host)
        for key,panel in zip(TITLES,(self.sidebar(),self.mosaic,self.calculator,self.backup)):
            dock = self.docks[key] = QDockWidget(TITLES[key],self)
            dock.setObjectName("bank-"+key)
            dock.setAllowedAreas(Qt.AllDockWidgetAreas)
            dock.setWidget(panel)
        self.toolbar()
        self.reset()
        self.reload_layouts()
        self.timer = QTimer(self,interval=2200)
        self.timer.timeout.connect(self.sync)
        self.timer.start()
        app = QApplication.instance()
        app.screenRemoved.connect(self.relocate)
        rect = host.settings.value("workbench/geometry")
        if not isinstance(rect,QRect) or not rect.isValid():
            rect = QRect(0,0,1510,900)
            rect.moveCenter(host.screen().availableGeometry().center())
        self.setGeometry(safe_rect(rect,app.screenAt(rect.center()) or host.screen()))
        self.sync()

    def restyle(self, t):
        self.setStyleSheet(f"""
            QDockWidget::title {{background:{t.card}; color:{t.ink}; padding:7px;}}
            QMainWindow::separator {{background:{t.line};width:5px;height:5px;}}
            QMainWindow::separator:hover {{background:{t.accent};}}
            QToolBar {{background:{t.surface};border:0;spacing:5px;padding:7px;}}
            QTabBar::tab {{background:{t.card};color:{t.muted};padding:8px 14px;}}
            QTabBar::tab:selected {{color:{t.accent};background:{t.selected};}}
            QListWidget::item {{padding:6px;border-bottom:1px solid {t.line};}}
            QListWidget::item:selected {{background:{t.selected};color:{t.accent};}}
            QProgressBar::chunk {{background:{t.accent};}}""")

    def present(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def sidebar(self):
        panel = QWidget()
        col = QVBoxLayout(panel)
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("نام تصویر، منطقه یا سنجنده")
        self.delay = QTimer(self,singleShot=True,interval=320)
        self.delay.timeout.connect(lambda:self.load(1))
        self.query.textChanged.connect(lambda *_: self.delay.start())
        col.addWidget(self.query)
        self.readout = flexible(label("خواندن آرشیو…","reading"))
        col.addWidget(self.readout)
        self.results = QListWidget()
        self.results.setAccessibleName("انتخاب تصویر برای ابزارها")
        self.results.setContextMenuPolicy(Qt.CustomContextMenu)
        self.results.customContextMenuRequested.connect(self.context_menu)
        self.results.currentItemChanged.connect(self.changed)
        self.results.itemDoubleClicked.connect(lambda *_:self.open_native())
        col.addWidget(self.results,1)
        self.prev = action("","ChevronRight",lambda:self.load(self.page-1),"صفحهٔ پیشین")
        self.next = action("","ChevronLeft",lambda:self.load(self.page+1),"صفحهٔ بعد")
        self.indicator = flexible(label())
        self.indicator.setAlignment(Qt.AlignCenter)
        bar(col,self.prev,self.indicator,self.next)
        col.addWidget(action("نمای اصلی ۱:۱","ScanSearch",self.open_native))
        panel.setMinimumWidth(210)
        return panel

    def context_menu(self, pos):
        entry = self.results.itemAt(pos)
        if entry:
            self.results.setCurrentItem(entry)
            menu = QMenu(self)
            menu.addAction("نمای اصلی ۱:۱", self.open_native)
            self.host.archive.add_actions(menu, self, entry.data(Qt.UserRole))
            menu.exec(self.results.viewport().mapToGlobal(pos))
            menu.deleteLater()

    def sync(self):
        revision = self.host.scanner.snapshot()["revision"]
        if revision!=self.rev and not self.delay.isActive() and (
                self.search_job.future is None or self.search_job.future.done()):
            self.rev = revision
            self.load(self.page)

    def load(self,page):
        params = dict(sort="newest",q=self.query.text().strip(),page=page)
        database = self.host.db

        def work(stop,send):
            with catalog.connection(database) as db:
                db.set_progress_handler(stop.is_set,2000)
                db.execute("BEGIN")
                send(catalog.results(db,params))

        self.search_job.start(work,self.populate,lambda exc:self.readout.setText(str(exc)))

    def populate(self,data):
        self.page = data["page"]
        current = self.selected
        external = False
        if self.opening and self.host.table.currentRow() in range(len(self.host.items)):
            chosen = self.host.items[self.host.table.currentRow()]
            if chosen.get("root_id",0)>0 and not chosen.get("hidden"):
                current = chosen
                if all(row["id"]!=current["id"] for row in data["items"]):
                    self.choose(current)
                    external = True
        self.opening = False
        self.results.blockSignals(True)
        self.results.clear()
        target = 0
        for i,item in enumerate(data["items"]):
            line = item["name"]+"\n"+fa(item["acquired"] or "تاریخ نامعلوم")+"   •   "+(item["sensor"] or "—")
            listing = QListWidgetItem(line)
            listing.setData(Qt.UserRole,item)
            self.results.addItem(listing)
            if current and current["id"]==item["id"]:
                target = i
        self.results.blockSignals(False)
        self.readout.setText(fa(f'{data["count"]:,} تصویر فعال'))
        self.indicator.setText(fa(f'{self.page:,} / {data["pages"]:,}'))
        self.prev.setEnabled(self.page>1)
        self.next.setEnabled(self.page<data["pages"])
        self.results.setCurrentRow(target if data["items"] and not external else -1)
        if not data["items"]:
            self.selected = None

    def changed(self,current,_):
        if current:
            item = current.data(Qt.UserRole)
            if not self.selected or (item["id"],item["seen"])!=(self.selected["id"],self.selected["seen"]):
                self.choose(item)

    def choose(self,item):
        self.selected = item
        self.mosaic.select(item)
        self.calculator.select(item)

    def open_native(self):
        try:
            if self.selected:
                self.host.photo(self.host.row(self.selected["id"]),True)
        except Exception as exc:
            warn(self,exc)

    def toolbar(self):
        bar = QToolBar("ابزارهای کارگاه",self)
        bar.setObjectName("workbench-tools")
        bar.setMovable(False)
        self.addToolBar(bar)
        self.shortcuts = {}
        for key,symbol,title in zip(TITLES,("Archive","Layers","ChartNoAxesCombined","History"),
                                    ("آرشیو","موزاییک","محاسبات و صف","پشتیبان")):
            btn = action(title,symbol,lambda k=key:self.show_panel(k),TITLES[key])
            bar.addWidget(btn)
            self.shortcuts[key] = btn
        self.projects_btn = action("پروژه‌ها", "FolderTree", self.host.open_projects, "مدیر پروژه‌ها")
        self.provenance_btn = action("شناسنامه", "History", lambda: self.host.open_projects(True),
                                     "شناسنامه پردازش تصاویر")
        for item in (self.projects_btn, self.provenance_btn):
            bar.addWidget(item)
        self.layouts = QComboBox()
        self.layouts.setMinimumWidth(145)
        self.layouts.setMaximumWidth(195)
        self.layouts.setAccessibleName("انتخاب چیدمان")
        self.layouts.activated.connect(self.restore_layout)
        bar.addWidget(self.layouts)
        bar.addWidget(action("","Plus",self.save_layout,"ذخیرهٔ چیدمان با نام"))
        bar.addWidget(action("","X",self.delete_layout,"حذف چیدمان انتخابی"))
        bar.addWidget(action("","RefreshCw",self.reset,"بازنشانی چیدمان"))
        panels = action("","PanelRight",lambda:None,"پنل‌ها • برای شناور کردن، روی عنوان دوبار کلیک کنید")
        menu = QMenu(panels)
        for dock in self.docks.values():
            menu.addAction(dock.toggleViewAction())
        panels.setMenu(menu)
        bar.addWidget(panels)

    def show_panel(self,key):
        dock = self.docks[key]
        dock.show()
        dock.raise_()
        if dock.isFloating():
            dock.activateWindow()

    def reset(self,split=False):
        for dock in self.docks.values():
            dock.setFloating(False)
            self.removeDockWidget(dock)
        for key,dock in self.docks.items():
            self.addDockWidget(Qt.RightDockWidgetArea if key=="catalog" else Qt.LeftDockWidgetArea,dock)
            dock.show()
        m,c,b = [self.docks[key] for key in ("mosaic","calculator","backup")]
        if split:
            self.splitDockWidget(m,c,Qt.Horizontal)
            self.docks["catalog"].hide()
        else:
            self.tabifyDockWidget(m,c)
        self.tabifyDockWidget(c,b)
        self.resizeDocks([self.docks["catalog"],m],[270,950],Qt.Horizontal)
        c.raise_()
        m.raise_()
        self.layouts.setCurrentIndex(1 if split else 0)

    def reload_layouts(self,chosen=None):
        with catalog.connection(self.host.db) as db:
            self.saved = {entry["name"]:entry["config"] for entry in recovery.layouts(db,"native")["layouts"]}
        self.layouts.clear()
        self.layouts.addItems(["چیدمان اصلی","نمای کنار هم"])
        for name in self.saved:
            self.layouts.addItem(name,name)
        if chosen:
            self.layouts.setCurrentIndex(self.layouts.findData(chosen))

    def store(self,entries,chosen=None):
        try:
            with catalog.connection(self.host.db) as db:
                recovery.layouts(db,"native",dict(layouts=[dict(name=k,config=v) for k,v in entries.items()]))
            self.reload_layouts(chosen)
        except Exception as exc:
            warn(self,exc)

    def save_layout(self):
        name,ok = QInputDialog.getText(self,"ذخیرهٔ چیدمان","نام چیدمان جدید")
        name = name.strip()
        if ok and name:
            if name in self.saved and QMessageBox.question(self,"جایگزینی چیدمان","چیدمان موجود جایگزین شود؟",
                    QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
            data = bytes(self.saveState(16).toBase64()).decode()
            self.store({**self.saved,name:data},name)

    def delete_layout(self):
        name = self.layouts.currentData()
        if name and QMessageBox.question(self,"حذف چیدمان","چیدمان ذخیره‌شده حذف شود؟",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            self.store({key:value for key,value in self.saved.items() if key!=name})

    def restore_layout(self,index):
        if index<2:
            self.reset(index==1)
            return
        try:
            state = base64.b64decode(self.saved[self.layouts.itemData(index)],validate=True)
            if not self.restoreState(QByteArray(state),16):
                raise ValueError("خواندن چیدمان ممکن نشد.")
            self.relocate()
        except Exception as exc:
            self.reset()
            warn(self,exc)

    def relocate(self,*_):
        for panel in [self]+[d for d in self.docks.values() if d.isFloating()]:
            if not QApplication.screenAt(panel.geometry().center()):
                panel.setGeometry(safe_rect(panel.geometry(),QApplication.primaryScreen()))

    def closeEvent(self,event):
        self.timer.stop()
        self.delay.stop()
        self.backup.timer.stop()
        self.host.settings.setValue("workbench/geometry",self.normalGeometry())
        self.host.workbench = None
        self.mosaic.shutdown()
        self.calculator.shutdown()
        self.search_job.close()
        self.backup.job.close()
        super().closeEvent(event)
