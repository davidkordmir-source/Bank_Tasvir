"""Read-only, aggregate seasonal screening from the current work table."""
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox,QDialog,QFormLayout,QLabel,QTextBrowser,QVBoxLayout
from . import catalog, landscape, studio
from .native_ui import Worker, bar, button


def summary(result):
    parts = [f"""<p>{result['valid']:,} از {result['samples']:,} نمونهٔ معتبر مشترک</p>"""]
    colors = ("#287bbb","#268b68","#ad7532","#66758c")
    for date,row in zip(result["dates"],result["shares"]):
        parts.append(f'<h3>{escape(date)}</h3><table width="100%" cellspacing="3">')
        for label,percent,color in zip(result["labels"],row,colors):
            blocks = "█"*round(percent/5)
            parts.append(f'<tr><td width="29%">{label}</td><td width="16%">{percent:.2f}٪</td>'
                         f'<td dir="ltr" style="color:{color};font-size:10pt">{blocks}</td></tr>')
        parts.append("</table>")
    if result["changed"] is not None:
        parts.append(f"""<h3>تفاوت رده‌های معین در {result["changed"]}٪ از نمونه‌های معتبر مشترک</h3>""")
        for t in result["transitions"]:
            parts.append(f"""<p>{t['from']} به {t['to']} • {t['percent']}٪</p>""")
    return "".join(parts)+"".join(f"<p>• {escape(w)}</p>" for w in result["warnings"])


class Landscape(QDialog):
    def __init__(self,parent,path):
        super().__init__(parent)
        self.path = path
        self.worker = Worker(self)
        self.setWindowTitle("پوشش زمین و تفاوت فصلی")
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(630,650)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        info = QLabel("بازتاب سطحی چندطیفی و ماسک کیفیت در یک GeoTIFF لازم است. "
                      "دو برداشت باید شبکه و سنجندهٔ یکسان داشته باشند.")
        info.setWordWrap(True)
        layout.addWidget(info)
        form = QFormLayout()
        layout.addLayout(form)
        self.first,self.second = QComboBox(),QComboBox()
        self.second.addItem("فقط طبقه‌بندی",None)
        with catalog.connection(path) as db:
            for item in studio.board(db):
                if item["available"] and not item["manual"] and item["geo_state"]=="native":
                    label = (item["acquired"] or "بدون تاریخ")+"   •   "+item["name"]
                    for widget in (self.first,self.second):
                        widget.addItem(label,item["id"])
        form.addRow("برداشت اول",self.first)
        form.addRow("برداشت دوم",self.second)
        self.output = QTextBrowser()
        self.output.setOpenLinks(False)
        self.output.setOpenExternalLinks(False)
        layout.addWidget(self.output)
        self.run_button = button("تحلیل پهنه",self.analyse)
        bar(layout,self.run_button,button("بستن",self.reject))
        if not self.first.count():
            self.output.setPlainText("تصاویر دارای مرجع مکانی را از گالری به میز کار اضافه کنید.")
            self.run_button.setEnabled(False)
        for widget in (self.first,self.second):
            widget.currentIndexChanged.connect(self.output.clear)
        self.finished.connect(self.worker.close)

    def analyse(self):
        ids = [w.currentData() for w in (self.first,self.second) if w.currentData()]
        if len(set(ids))!=len(ids):
            self.output.setPlainText("دو تصویر متفاوت انتخاب کنید.")
            return
        self.output.setPlainText("در حال بررسی باندها و نمونه‌برداری…")
        self.lock(True)
        def work(stop,send):
            with catalog.connection(self.path) as db:
                send(landscape.analyse(db,{"ids":ids},stop))
        def done(value):
            self.lock(False)
            if isinstance(value,Exception):
                self.output.setPlainText(str(value))
            else:
                self.output.setHtml(summary(value))
        self.worker.start(work,done,done)

    def lock(self,busy):
        for widget in (self.first,self.second,self.run_button):
            widget.setEnabled(not busy)


def show_landscape(parent,path):
    dialog = Landscape(parent,path)
    dialog.exec()
    dialog.deleteLater()
