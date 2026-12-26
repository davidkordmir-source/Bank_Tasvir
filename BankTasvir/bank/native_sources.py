"""Manage local sources separately from temporary network outages."""
from threading import Thread

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHeaderView, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
)
from . import catalog
from .native_gallery import fa
from .native_regions import note
from .native_ui import bar, button


class SourcesDialog(QDialog):
    finished_action = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.window = parent
        self.scanner = parent.scanner
        self.setWindowTitle("مدیریت پوشه‌ها")
        self.resize(690,515)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(20,18,20,18)
        note(layout, "پوشه‌های آرشیو", "heading")
        note(layout, "قطع اتصال، تصاویر آن پوشه را از نتایج پنهان می‌کند. فایل‌ها، نام‌ها و علاقه‌ها حفظ می‌شوند. هنگام قطعی شبکه اتصال دوباره خودکار است.")
        self.table = QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(["مسیر", "تصاویر ثبت‌شده", "وضعیت", "اتصال"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        for i,width in enumerate((110,145,112),1):
            self.table.setColumnWidth(i,width)
        layout.addWidget(self.table,1)
        note(layout, "افزودن هم‌زمان چند پوشه • هر مسیر در یک سطر", "accent")
        self.paths = QPlainTextEdit()
        self.paths.setAccessibleName("مسیر پوشه‌ها")
        self.paths.setLayoutDirection(Qt.LeftToRight)
        self.paths.setPlaceholderText("D:\\Images\n\\\\server\\share\\Images")
        self.paths.setFixedHeight(75)
        layout.addWidget(self.paths)
        self.status = note(layout, "")
        self.add = button("اتصال پوشه‌ها",self.connect_all)
        self.add.setObjectName("primary")
        self.choose = button("انتخاب مسیر",self.pick)
        self.rescan = button("بررسی مجدد",self.check)
        bar(layout,self.add,self.choose,self.rescan,button("بستن",self.accept))
        self.finished_action.connect(self.done_action)
        self.busy = False
        self.snapshot = None
        self.refresh()
        self.timer = QTimer(self,interval=950)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def pick(self):
        path = QFileDialog.getExistingDirectory(self,"انتخاب پوشه")
        if path:
            self.paths.appendPlainText(path)

    def check(self):
        row = self.table.currentRow()
        if row<0 or not self.rows[row]["enabled"]:
            self.status.setText("یک پوشهٔ متصل را از فهرست انتخاب کنید.")
            return
        self.window.scan(self.rows[row]["path"])
        self.accept()

    def connect_all(self):
        paths = [p.strip() for p in self.paths.toPlainText().splitlines() if p.strip()]
        self.act(lambda:self.scanner.connect_many(paths), adding=True)

    def act(self,callback,adding=False):
        if self.busy:
            return
        self.busy = True
        self.adding = adding
        self.status.setText("در حال بررسی مسیرها…" if adding else "در حال تغییر اتصال…")
        for control in (self.add,self.choose,self.paths,self.table,self.rescan):
            control.setEnabled(False)
        def work():
            error = ""
            try:
                callback()
            except Exception as exc:
                error = str(exc)
            try:
                self.finished_action.emit(error)
            except RuntimeError:
                pass  # The dialog was closed during a blocked share check.
        Thread(target=work,daemon=True).start()

    def done_action(self,error):
        self.busy = False
        for control in (self.add,self.choose,self.paths,self.table,self.rescan):
            control.setEnabled(True)
        if not error:
            if self.adding:
                self.paths.clear()
            self.window.sync_folders()
        self.status.setText(error or "اتصال به‌روز شد. بررسی فایل‌ها در پس‌زمینه ادامه دارد.")
        self.refresh()

    def refresh(self):
        state = self.scanner.snapshot()
        snapshot = (state["revision"],state["checking"],state["offline"])
        if self.snapshot == snapshot:
            return
        self.snapshot = snapshot
        with catalog.connection(self.window.db) as db:
            self.rows = catalog.sources(db)
        self.table.setRowCount(len(self.rows))
        for i,root in enumerate(self.rows):
            active,identifier = bool(root["enabled"]),root["id"]
            status = ("قطع‌شده" if not active else "دسترسی ناقص" if root["path"] in state["offline"]
                      else "در حال بررسی" if identifier in state["checking"] else "همگام‌سازی فعال")
            for index,value in enumerate((root["path"],fa(f"{root['count']:,}"),status)):
                cell = QTableWidgetItem("\u2066"+value+"\u2069" if index==0 else value)
                cell.setToolTip(value)
                self.table.setItem(i,index,cell)
            toggle = button("قطع اتصال" if active else "اتصال دوباره",
                            lambda _=False,k=identifier,e=active:self.act(lambda:self.scanner.enable(k,not e)))
            self.table.setCellWidget(i,3,toggle)
