"""Linked raster calculator, raw point profile, and durable export queue."""
import base64

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QLineEdit, QProgressBar, QScrollArea, QSizePolicy,
    QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from . import calculator, catalog, studio
from .native_gallery import fa, tooltip
from .native_ui import Worker, button
from .native_workspace import Picker, action, label, page, row
from .safety import directory

PHASE = {"queued":"در صف", "running":"در حال پردازش", "paused":"مکث",
         "cancelled":"لغو شده", "done":"پایان", "failed":"پایان با خطا"}
SAMPLES = (
    ("استخراج باند","B1"),
    ("تفاضل نرمال","nd(B3,B1)"),
    ("میانگین","(B1+B2+B3)/3"),
    ("نسبت باند","B2/B1"),
    ("تحدید دامنه","clip(B1,0,255)"),
    ("ریشهٔ قدر مطلق","sqrt(abs(B2-B1))"),
    ("لگاریتم طبیعی","log(max(B1,1))"),
)


def picker(what):
    field = Picker()
    field.setAccessibleName(what)
    field.setMinimumContentsLength(5)
    field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    field.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    return field


def note(text="",kind="hint"):
    result = label(text,kind)
    result.setWordWrap(True)
    result.setMinimumWidth(40)
    result.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return result


def coordinate(name):
    spin = QSpinBox()
    spin.setPrefix(name+"  ")
    spin.setLayoutDirection(Qt.LeftToRight)
    spin.setAccessibleName(name)
    spin.setButtonSymbols(QSpinBox.NoButtons)
    spin.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    spin.setRange(0,0)
    return spin


def canvas(widget,title):
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#0c1e30"))
    p.setPen(QColor("#2b435b"))
    p.drawRoundedRect(QRectF(widget.rect()).adjusted(1,1,-1,-1),10,10)
    p.setPen(QColor("#d8e6f4"))
    p.drawText(QRectF(8,3,widget.width()-16,23),Qt.AlignCenter,title)
    return p


class Tile(QWidget):
    """The fit-to-card texture is only a locator. Picking reopens the raw pixel."""
    def __init__(self,parent,source):
        super().__init__(parent)
        self.calculator = parent
        self.source = source
        self.title = "نمای اطراف پیکسل" if source else "پیش‌نمایش فرمول"
        self.setAccessibleName(self.title)
        self.setMinimumSize(125,132)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("برای خواندن نمونهٔ اصلی روی تصویر کلیک کنید.")
        self.load(None)

    def load(self,data):
        self.data = data
        self.image = QImage()
        if data:
            field = "source" if self.source else "png"
            self.image = QImage.fromData(base64.b64decode(data[field]),"PNG")
            key = "source_" if self.source else "preview_"
            self.x0,self.y0,self.w,self.h = (data[key+k] for k in ("x","y","width","height"))
        self.update()

    def extent(self):
        scale = min((self.width()-18)/self.w,(self.height()-35)/self.h)
        width,height = self.w*scale,self.h*scale
        return QRectF((self.width()-width)/2,26+(self.height()-35-height)/2,width,height)

    def paintEvent(self,event):
        p = canvas(self,self.title)
        if self.data:
            area = self.extent()
            p.drawImage(area,self.image)
            x = area.x()+(self.data["x"]+.5-self.x0)*area.width()/self.w
            y = area.y()+(self.data["y"]+.5-self.y0)*area.height()/self.h
            for color,width in (("#071624",3),("#ffe393",1.3)):
                p.setPen(QPen(QColor(color),width))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(x,y),5,5)
                for a,b in ((1,0),(-1,0),(0,1),(0,-1)):
                    p.drawLine(QPointF(x+a*6,y+b*6),QPointF(x+a*11,y+b*11))
        p.end()

    def mousePressEvent(self,event):
        if not self.data or event.button()!=Qt.LeftButton:
            return
        pos,box = event.position(),self.extent()
        if box.contains(pos):
            x = min(self.w-1,int((pos.x()-box.x())*self.w/box.width()))
            y = min(self.h-1,int((pos.y()-box.y())*self.h/box.height()))
            self.calculator.sample(self.x0+x,self.y0+y)


class Spectrum(QWidget):
    """Horizontal distance means band order, not calibrated wavelength."""
    def __init__(self,parent):
        super().__init__(parent)
        self.combo = parent.values
        self.setMinimumSize(230,136)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setAccessibleName("نمودار مقادیر خام بر حسب شمارهٔ باند")
        self.setCursor(Qt.PointingHandCursor)
        self.bands = []

    def x(self,index):
        return 81+(self.width()-111)*(index/(len(self.bands)-1) if len(self.bands)>1 else .5)

    def mousePressEvent(self,event):
        if self.bands and event.button()==Qt.LeftButton:
            i = min(range(len(self.bands)),key=lambda j: abs(self.x(j)-event.position().x()))
            self.combo.setCurrentIndex(i)

    def paintEvent(self,event):
        p = canvas(self,"پروفایل طیفی  •  نمونهٔ خام به ترتیب باند")
        p.setLayoutDirection(Qt.LeftToRight)
        vals = [d["value"] for d in self.bands if d["value"] is not None]
        if not vals:
            p.drawText(self.rect(),Qt.AlignCenter,"بدون نمونهٔ معتبر")
            p.end()
            return
        low,high = min(vals),max(vals)
        bottom = self.height()-30
        font = p.font()
        font.setPixelSize(12)
        p.setFont(font)
        for frac in ((.5,) if low==high else (0.,.5,1.)):
            y = bottom-(bottom-38)*frac
            number = low*(1-frac)+high*frac
            p.setPen(QColor("#a8bdd2"))
            p.drawText(QRectF(3,y-11,67,22),Qt.AlignRight|Qt.AlignVCenter,f"{number:.4g}")
            p.setPen(QColor("#29425a"))
            p.drawLine(QPointF(76,y),QPointF(self.width()-22,y))
        prev = None
        scale = max(abs(low),abs(high))
        spacing = max(1,round(46*len(self.bands)/(self.width()-111)))
        for i,band in enumerate(self.bands):
            x = self.x(i)
            selected = i==self.combo.currentIndex()
            if selected:
                p.setPen(QPen(QColor("#805f33"),1,Qt.DashLine))
                p.drawLine(QPointF(x,29),QPointF(x,bottom+4))
            if i%spacing==0:
                p.setPen(QColor("#c3d6e8"))
                p.drawText(QRectF(x-24,bottom+4,48,21),Qt.AlignCenter,"B"+str(i+1))
            v = band["value"]
            if v is None:
                prev = None
                continue
            frac = .5 if low==high else (v/scale-low/scale)/(high/scale-low/scale)
            pos = QPointF(x,bottom-(bottom-38)*frac)
            p.setPen(QPen(QColor("#54eac6"),2))
            if prev is not None:
                p.drawLine(prev,pos)
            radius = 5 if selected else (3 if len(self.bands)<36 else 1)
            p.setBrush(QColor("#ffd08c" if selected else "#13283f"))
            p.drawEllipse(pos,radius,radius)
            prev = pos
        p.end()


class Calculator(QWidget):
    def __init__(self,host,parent=None):
        super().__init__(parent)
        self.host = host
        self.path = host.db
        self.queue = host.scanner.batch
        self.worker,self.control = Worker(self),Worker(self)
        self.data = self.picked = None
        self.jobs = []
        self.pending = False
        self.polling = False
        self.timer = QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self.poll)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        panel,layout = page(margin=8,spacing=7)
        self.scroll.setWidget(panel)
        self.images = picker("تصویر ورودی")
        self.images.currentIndexChanged.connect(self.changed)
        line = row(layout,self.images,action("","RefreshCw",self.refresh,"تازه‌سازی فهرست تصاویر"))
        line.setStretch(0,1)
        self.formula = QLineEdit("B1")
        self.formula.setMaxLength(256)
        self.formula.setLayoutDirection(Qt.LeftToRight)
        self.formula.setAccessibleName("فرمول روی باندهای خام تصویر")
        self.formula.setToolTip("B1, B2, …   + − × ÷   nd(a,b) = (a-b)/(a+b)\n"
                                "min, max, abs, sqrt, log, clip(x,low,high)")
        self.formula.returnPressed.connect(self.calculate)
        self.formula.textChanged.connect(self.formula_changed)
        self.presets = picker("نمونهٔ فرمول")
        self.presets.setMaximumWidth(145)
        self.presets.addItem("نمونه‌ها")
        for text,expr in SAMPLES:
            self.presets.addItem(text,expr)
        self.presets.activated.connect(self.preset)
        self.run = action("محاسبه","ChartNoAxesCombined",self.calculate)
        line = row(layout,self.presets,self.formula,self.run)
        line.setStretch(1,1)
        self.tabs = QButtonGroup(self)
        self.stack = QStackedWidget()
        self.profiles,self.exports = (page(spacing=6) for _ in range(2))
        controls = []
        for i,(name,section) in enumerate((("پیکسل و طیف",self.profiles),("صف خروجی",self.exports))):
            self.stack.addWidget(section[0])
            entry = button(name,lambda n=i:self.switch(n))
            entry.setCheckable(True)
            entry.setObjectName("mode")
            self.tabs.addButton(entry,i)
            controls.append(entry)
        self.tabs.button(0).setChecked(True)
        row(layout,*controls)
        layout.addWidget(self.stack,1)
        self.build_profiles(self.profiles[1])
        self.build_queue(self.exports[1])
        self.refresh()

    def build_profiles(self,layout):
        self.x,self.y = coordinate("X"),coordinate("Y")
        for field in (self.x,self.y):
            field.editingFinished.connect(self.move_point)
        self.point = label("","accent")
        self.point.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.point.setLayoutDirection(Qt.LeftToRight)
        row(layout,self.x,self.y,self.point)
        self.source,self.preview = Tile(self,True),Tile(self,False)
        images = row(layout,self.source,self.preview)
        layout.setStretchFactor(images,1)
        self.info = note("تصویری از آرشیو انتخاب کنید.")
        layout.addWidget(self.info)
        self.values = picker("نمونهٔ خام هر باند")
        self.values.setLayoutDirection(Qt.LeftToRight)
        self.chart = Spectrum(self)
        self.values.currentIndexChanged.connect(lambda _: self.chart.update())
        layout.addWidget(self.chart)
        line = row(layout,self.values,action("درج باند","Plus",self.insert_band))
        line.setStretch(0,1)
        layout.addWidget(note("مبدأ (۰،۰) بالا چپ است. شمارهٔ باند را بر اساس حسگر انتخاب کنید. "
                              "مقیاس بازتاب و تصحیح جو اعمال نمی‌شود.","subtitle"))

    def build_queue(self,layout):
        self.scope = picker("انتخاب ورودی‌های صف")
        self.output = picker("نوع خروجی")
        self.output.addItem("GeoTIFF • Float32","tif")
        self.output.addItem("آمار • JSON","json")
        self.start = action("افزودن به صف","Plus",self.submit)
        row(layout,self.scope,self.output)
        row(layout,self.start,label("هر کار تا ۲۰۰۰ تصویر","subtitle"),None)
        layout.addWidget(note("خروجی مستقل برای هر تصویر در پوشهٔ Exports ساخته می‌شود. "
                              "GeoTIFF به مختصات معتبر نیاز دارد و پیکسل نامعتبر با NaN ذخیره می‌شود."))
        self.messages = note("","status")
        layout.addWidget(self.messages)
        self.listing = picker("کارهای صف")
        self.listing.currentIndexChanged.connect(self.detail)
        layout.addWidget(self.listing)
        self.progress = QProgressBar()
        self.progress.setRange(0,100)
        self.progress.setStyleSheet("QProgressBar {background:#13283f;border-radius:6px;"
                                     "color:#ecf6ff;text-align:center;padding:2px;}"
                                     "QProgressBar::chunk{background:#147c75;border-radius:5px;}")
        layout.addWidget(self.progress)
        self.summary = note()
        layout.addWidget(self.summary)
        self.resume = button("ادامه",lambda:self.request("resume"))
        self.pause = button("مکث",lambda:self.request("pause"))
        self.cancel = button("لغو کار",lambda:self.request("cancel"))
        row(layout,self.pause,self.resume,self.cancel)
        self.folder = action("پوشهٔ خروجی","FolderOpen",self.open_folder)
        self.clear = button("پاک کردن سابقه",lambda:self.request("clear"))
        self.clear.setToolTip("فقط سابقهٔ کارهای پایان‌یافته از فهرست حذف می‌شود.")
        row(layout,self.folder,self.clear)
        self.location = QLineEdit()
        self.location.setAccessibleName("نشانی پوشهٔ این کار")
        self.location.setReadOnly(True)
        self.location.setLayoutDirection(Qt.LeftToRight)
        layout.addWidget(self.location)
        layout.addWidget(note("مکث و لغو پس از خواندن قطعهٔ جاری انجام می‌شود. "
                              "ادامه، فایل ناتمام را از ابتدا می‌خواند. خروجی‌های کامل حفظ می‌شوند.","subtitle"))
        layout.addStretch()
        self.detail()

    def switch(self,index):
        self.tabs.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)
        if index:
            self.refresh_scope()
            self.poll()
            self.timer.start()
        else:
            self.timer.stop()

    def refresh_scope(self):
        previous = self.scope.currentData()
        self.scope.clear()
        if self.images.currentData() is not None:
            self.scope.addItem("تک تصویر",("one",None))
        ids = [r["id"] for r in self.host.items if r.get("root_id",1)>0]
        if ids:
            self.scope.addItem(fa(f"صفحهٔ آرشیو ({len(ids)})"),("page",ids))
        with catalog.connection(self.path) as db:
            ids = [r["id"] for r in studio.board(db) if r["available"]]
            if ids:
                self.scope.addItem(fa(f"میز کار ({len(ids)})"),("board",ids))
            for item in db.execute("SELECT id,name FROM smart_sets ORDER BY name"):
                self.scope.addItem("مجموعه • "+item["name"],("collection",item["id"]))
        for i in range(self.scope.count()):
            if previous and self.scope.itemData(i)[0]==previous[0] and (
                    previous[0]!="collection" or self.scope.itemData(i)==previous):
                self.scope.setCurrentIndex(i)
                break
        self.start.setEnabled(not self.pending and self.scope.count()>0)

    def refresh(self):
        wanted = self.images.currentData()
        rows = [r for r in self.host.items if r.get("root_id",1)>0]
        if self.picked and not any(r["id"]==self.picked["id"] for r in rows):
            rows.insert(0,self.picked)
        if not rows:
            with catalog.connection(self.path) as db:
                rows = catalog.results(db,{})["items"]
        self.images.blockSignals(True)
        self.images.clear()
        for item in rows:
            self.images.addItem(item["name"],item["id"])
        if wanted is not None:
            self.images.setCurrentIndex(max(0,self.images.findData(wanted)))
        self.images.blockSignals(False)
        self.changed()
        if self.stack.currentIndex():
            self.refresh_scope()

    def select(self,item):
        self.picked = dict(item)
        self.images.blockSignals(True)
        index = self.images.findData(item["id"])
        if index<0:
            self.images.insertItem(0,item["name"],item["id"])
            index = 0
            if self.images.count()>256:
                self.images.removeItem(self.images.count()-1)
        self.images.setCurrentIndex(index)
        self.images.blockSignals(False)
        self.changed()
        if self.stack.currentIndex():
            self.refresh_scope()

    def changed(self):
        self.x.setRange(0,0)
        self.y.setRange(0,0)
        self.sample()

    def formula_changed(self):
        # Keep the independent raw chart while editing a multi-band formula.
        self.worker.cancel()
        self.data = None
        self.preview.load(None)
        self.point.setText("—")
        self.info.setText("فرمول را با «محاسبه» بررسی کنید.")

    def invalidate(self):
        self.formula_changed()
        self.values.clear()
        self.chart.bands = []
        self.chart.update()
        self.source.load(None)

    def preset(self,index):
        if index:
            self.formula.setText(self.presets.itemData(index))
            self.presets.setCurrentIndex(0)
            self.calculate()

    def insert_band(self):
        index = self.values.currentIndex()
        if index>=0:
            self.formula.insert("B"+str(index+1))
            self.formula.setFocus()

    def move_point(self):
        if self.data and (self.x.value(),self.y.value())!=(self.data["x"],self.data["y"]):
            self.sample(self.x.value(),self.y.value())

    def calculate(self):
        self.switch(0)
        if self.x.maximum() or self.y.maximum():
            self.sample(self.x.value(),self.y.value())
        else:
            self.sample()

    def sample(self,x=None,y=None):
        self.invalidate()
        identifier = self.images.currentData()
        if identifier is None:
            self.info.setText("تصویری از آرشیو انتخاب کنید.")
            return
        args = dict(id=identifier,formula=self.formula.text())
        if x is not None:
            args.update(x=x,y=y)
        self.info.setText("در حال خواندن نمونه‌های اصلی…")

        def work(stop,send):
            with catalog.connection(self.path) as db:
                send(calculator.inspect(db,args,stop))
        self.worker.start(work,self.show_result,lambda exc:self.info.setText(str(exc)))

    def show_result(self,data):
        self.data = data
        self.x.setMaximum(data["width"]-1)
        self.y.setMaximum(data["height"]-1)
        self.x.setValue(data["x"])
        self.y.setValue(data["y"])
        self.point.setText("NoData" if data["value"] is None else f"f = {data['value']:.9g}")
        self.point.setToolTip(str(data["value"]) if data["value"] is not None else "نمونهٔ نامعتبر")
        self.source.load(data)
        self.preview.load(data)
        self.chart.bands = data["bands"]
        for b in self.chart.bands:
            v = "NoData" if b["value"] is None else str(b["value"])
            title = f"B{b['index']}  •  {v} {b['unit']}    {b['name']}"
            self.values.addItem(title)
            self.values.setItemData(self.values.count()-1,tooltip(title),Qt.ToolTipRole)
        self.chart.update()
        region = "محلی" if data["preview_width"]<data["width"] or data["preview_height"]<data["height"] else "کل تصویر"
        values = f"{data['min']:.5g} … {data['max']:.5g}" if data["valid"] else "بدون داده"
        self.info.setText(f"بازهٔ پیش‌نمایش {region}   ‎{values}   •   برای نمونه‌برداری روی تصویر کلیک کنید.")

    def poll(self):
        if self.isVisible() and not self.pending and not self.listing.view().isVisible():
            self.request("status")

    def submit(self):
        choice = self.scope.currentData()
        if not choice:
            return
        kind,value = choice
        body = {"formula":self.formula.text(),"format":self.output.currentData()}
        if kind=="collection":
            body["collection"] = value
        else:
            body["ids"] = [self.images.currentData()] if kind=="one" else value
        self.request("start",**body)

    def request(self,action,**args):
        if self.pending and not (self.polling and action!="status"):
            return
        if action in ("pause","resume","cancel"):
            args["id"] = self.listing.currentData()
        self.pending = True
        self.polling = action=="status"
        if action!="status":
            self.messages.setText("در حال ثبت درخواست…")
            self.start.setEnabled(False)
        def done(result):
            self.pending = self.polling = False
            self.start.setEnabled(self.scope.count()>0)
            if isinstance(result,Exception):
                self.messages.setText(str(result))
                return
            if action!="status" or result["error"]:
                self.messages.setText(result["error"])
            if action=="status" and self.jobs==result["jobs"]:
                return
            self.jobs = result["jobs"]
            previous = self.listing.currentData()
            self.listing.blockSignals(True)
            self.listing.clear()
            for job in self.jobs:
                title = f"#{job['id']} • {PHASE[job['phase']]} • {job['format']} • {job['formula']}"
                self.listing.addItem(title,job["id"])
            if previous and action!="start" and self.jobs:
                self.listing.setCurrentIndex(max(0,self.listing.findData(previous)))
            self.listing.blockSignals(False)
            self.detail()
        self.control.start(lambda stop,send:send(self.queue.request(dict(action=action,**args))),done,done)

    def detail(self):
        i = self.listing.currentIndex()
        job = self.jobs[i] if 0<=i<len(self.jobs) else None
        phase = job["phase"] if job else ""
        self.pause.setEnabled(phase in ("running","queued"))
        self.resume.setEnabled(phase=="paused")
        self.cancel.setEnabled(phase in ("paused","running","queued"))
        self.clear.setEnabled(any(j["phase"] in ("done","cancelled","failed") for j in self.jobs))
        self.folder.setEnabled(bool(job))
        self.location.setText(job["output"] if job else "")
        self.progress.setValue(int(job["progress"]) if job else 0)
        if not job:
            self.summary.setText("صف پردازش خالی است.")
            return
        text = fa(f"{job['done']} از {job['total']} خروجی  •  {job['failed']} خطا")
        self.summary.setText("\n".join(filter(None,[text,job["current"],job["error"]])))

    def open_folder(self):
        try:
            path = directory(self.location.text())
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self.messages.setText("نشانی پوشه را از کادر پایین کپی کنید.")
        except (OSError,ValueError) as exc:
            self.messages.setText(str(exc))

    def shutdown(self):
        self.timer.stop()
        self.worker.close()
        self.control.close()
