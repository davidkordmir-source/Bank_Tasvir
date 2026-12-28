"""Non-destructive virtual mosaic for the dockable desktop workbench."""
import base64
from datetime import date
from html import escape

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QListWidget, QListWidgetItem, QScrollArea,
    QSizePolicy, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from . import catalog, districts, mosaic
from .accelerate import DisplayEngine
from .facets import reliable
from .native_cartography import combo, field, limit, text
from .native_ui import Worker, bar, button, warn
from .native_gallery import fa


class Canvas(QWidget):
    moved = Signal()
    fit = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(142,120)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("موزاییک • حرکت با پیکان‌ها، بزرگ‌نمایی با + و −، بازگشت با Home")
        self.setToolTip(self.accessibleName())
        self.bounds = self.original = self.drag = None
        self.frame = QImage()

    def place(self,bounds):
        """Draw the last finished frame in the new viewport during drag/zoom."""
        w,s,e,n = self.bounds
        a,b,c,d = bounds
        scale = min(self.width()/(e-w),self.height()/(n-s))
        return QRectF(self.width()/2+(a-(w+e)/2)*scale,self.height()/2+((s+n)/2-d)*scale,
                      (c-a)*scale,(d-b)*scale)

    def paintEvent(self,_):
        p = QPainter(self)
        p.fillRect(self.rect(),QColor("#08131f"))
        if self.bounds:
            box = self.place(self.bounds)
            p.setClipRect(box)
            p.fillRect(box,QColor("#132638"))
            p.setPen(QPen(QColor("#1b3245"),1))
            for x in range(-self.height(),self.width(),14):
                p.drawLine(x,0,x+self.height(),self.height())
            if not self.frame.isNull():
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                p.drawImage(self.place(self.original),self.frame)
            p.setClipping(False)
            p.setPen(QPen(QColor("#70c9bd"),1))
            p.drawRect(box.adjusted(.5,.5,-.5,-.5))
        if self.frame.isNull():
            p.setPen(QColor("#b2cfdb"))
            p.drawText(self.rect(),Qt.AlignCenter,"موزاییک مجازی")
        p.end()

    def zoom(self,factor,pos=None):
        if not self.bounds:
            return
        box = self.place(self.bounds)
        pos = pos if pos is not None and box.contains(pos) else box.center()
        w,s,e,n = self.bounds
        factor = min(factor,360/(e-w),180/(n-s))
        if min(e-w,n-s)*factor < 1e-9:
            return
        x = w+(pos.x()-box.left())*(e-w)/box.width()
        y = n-(pos.y()-box.top())*(n-s)/box.height()
        self.bounds = limit(x+(w-x)*factor,y+(s-y)*factor,x+(e-x)*factor,y+(n-y)*factor)
        self.update()
        self.moved.emit()

    def shift(self,delta):
        box = self.place(self.bounds)
        w,s,e,n = self.bounds
        dx = delta.x()*(e-w)/box.width()
        dy = delta.y()*(n-s)/box.height()
        self.bounds = limit(w-dx,s+dy,e-dx,n+dy)
        self.update()
        self.moved.emit()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if event.oldSize().width()!=event.size().width() and self.bounds:
            self.moved.emit()

    def wheelEvent(self,event):
        self.zoom(.78**max(-4,min(4,event.angleDelta().y()/120)),event.position())
        event.accept()

    def mousePressEvent(self,event):
        if self.bounds and event.button()==Qt.LeftButton:
            self.drag = event.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self,event):
        if self.drag is not None and self.bounds:
            delta = event.position()-self.drag
            self.drag = event.position()
            self.shift(delta)

    def mouseReleaseEvent(self,_):
        self.drag = None
        self.setCursor(Qt.OpenHandCursor)

    def keyPressEvent(self,event):
        arrows = {Qt.Key_Left:(1,0),Qt.Key_Right:(-1,0),Qt.Key_Up:(0,1),Qt.Key_Down:(0,-1)}
        k = event.key()
        if k in arrows and self.bounds:
            self.shift(QPointF(*arrows[k])*48)
        elif k in (Qt.Key_Plus,Qt.Key_Equal,Qt.Key_Minus):
            self.zoom(1.5 if k==Qt.Key_Minus else 1/1.5)
        elif k==Qt.Key_Home:
            self.fit.emit()
        else:
            super().keyPressEvent(event)


class Mosaic(QWidget):
    def __init__(self,host,parent=None):
        super().__init__(parent)
        self.host = host
        self.setLayoutDirection(Qt.RightToLeft)
        self.setWindowTitle("موزاییک مجازی")
        self.worker = Worker(self)
        self.engine = DisplayEngine()
        self.source = QImage()
        self.data = self.anchor = self.revision = None
        self.closed = self.busy = False
        self.redraw = QTimer(self,singleShot=True,interval=55)
        self.redraw.timeout.connect(self.enhance)
        self.delay = QTimer(self,singleShot=True,interval=150)
        self.delay.timeout.connect(self.request)
        self.live = QTimer(self,interval=1800)
        self.live.timeout.connect(self.refresh)
        self.canvas = Canvas()
        self.canvas.moved.connect(self.schedule)
        self.canvas.fit.connect(self.fit)
        self.area = combo("محدودهٔ موزاییک")
        self.folder = combo("پوشهٔ تصاویر")
        self.policy = combo("اولویت انتخاب تصویر",[
            ("متعادل","balanced"),("ابر کمتر","clear"),("تفکیک بهتر","detail"),
            ("تازه‌تر","latest"),("پوشش بیشتر","coverage")])
        self.reload_areas(self.host.project)
        self.policy.currentIndexChanged.connect(self.schedule)
        self.area.currentIndexChanged.connect(self.fit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6,6,6,6)
        self.side = QTabWidget()
        self.side.setFixedWidth(260)
        self.toggle = button("ابزارها",lambda: self.side.setVisible(self.toggle.isChecked()))
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        bar(layout,self.area,self.policy,button("کادر کامل",self.fit),self.toggle)
        middle = QHBoxLayout()
        layout.addLayout(middle,1)
        middle.addWidget(self.side)
        view = QVBoxLayout()
        middle.addLayout(view,1)
        view.addWidget(self.canvas,1)
        self.stats = text("","live")
        self.stats.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        closer = button("+",lambda:self.canvas.zoom(1/1.5))
        farther = button("−",lambda:self.canvas.zoom(1.5))
        for item,tip in ((closer,"بزرگ‌نمایی"),(farther,"کوچک‌نمایی")):
            item.setFixedWidth(40)
            item.setAccessibleName(tip)
            item.setToolTip(tip)
        bar(view,closer,farther,self.stats).setStretch(2,1)
        self.message = text("","reading")
        self.message.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.message.setMaximumHeight(58)
        layout.addWidget(self.message)
        self.ranking_panel()
        self.effects_panel()
        self.setMinimumSize(440,300)

    def ranking_panel(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.weights = text("","reading")
        layout.addWidget(self.weights)
        self.ranks = QListWidget()
        self.ranks.setAccessibleName("رتبه، نام و سهم هر تصویر در کادر")
        self.ranks.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ranks.setTextElideMode(Qt.ElideMiddle)
        self.ranks.setSpacing(3)
        self.ranks.setUniformItemSizes(True)
        self.ranks.itemDoubleClicked.connect(self.open_selected)
        self.ranks.currentItemChanged.connect(self.show_info)
        layout.addWidget(self.ranks,1)
        self.details = text("","hint")
        self.details.setMinimumHeight(55)
        layout.addWidget(self.details)
        self.open = button("اصل تصویر  ۱:۱",self.open_selected)
        self.open.setObjectName("primary")
        self.open.setEnabled(False)
        layout.addWidget(self.open)
        self.side.addTab(page,"رتبه‌بندی")

    def effects_panel(self):
        scroll = QScrollArea()
        page = QWidget()
        scroll.setWidget(page)
        scroll.setWidgetResizable(True)
        layout = QVBoxLayout(page)
        layout.addWidget(self.folder)
        layout.addWidget(text("تاریخ برداشت • میلادی","heading"))
        self.start = field("از YYYY-MM-DD",10)
        self.end = field("تا YYYY-MM-DD",10)
        for datebox in (self.start,self.end):
            datebox.setLayoutDirection(Qt.LeftToRight)
            datebox.returnPressed.connect(self.schedule)
            layout.addWidget(datebox)
        self.cloud = QSpinBox()
        self.cloud.setAccessibleName("بیشترین درصد ابر")
        self.cloud.setRange(-1,100)
        self.cloud.setSuffix(" ٪")
        self.cloud.setSpecialValueText("همه")
        self.cloud.setValue(-1)
        bar(layout,text("حداکثر ابر"),self.cloud)
        layout.addWidget(text("با تعیین هر فیلتر، مقدار نامعلوم همان ویژگی کنار گذاشته می‌شود.","reading"))
        bar(layout,button("اعمال",self.schedule),button("پاک‌کردن",self.reset))
        layout.addWidget(text("تنظیم نمایش","heading"))
        self.sliders = []
        for label,lo,hi,value in (("روشنایی",-50,50,0),("کنتراست",50,200,100),("وضوح",0,100,0)):
            slider = QSlider(Qt.Horizontal)
            slider.setLayoutDirection(Qt.LeftToRight)
            slider.setAccessibleName(label)
            slider.setRange(lo,hi)
            slider.setValue(value)
            read = text(str(value),"reading")
            read.setMinimumWidth(32)
            slider.valueChanged.connect(lambda v,d=read:d.setText(str(v)))
            slider.valueChanged.connect(lambda _:self.redraw.start())
            bar(layout,text(label),slider,read)
            self.sliders.append(slider)
        self.auto = QCheckBox("شتاب OpenGL در صورت پشتیبانی")
        self.auto.setChecked(True)
        self.auto.toggled.connect(self.enhance)
        layout.addWidget(self.auto)
        layout.addWidget(button("نمای اصلی",self.reset_effects))
        layout.addWidget(text("تنظیم‌ها فقط روی پیش‌نمایش اعمال می‌شوند.","reading"))
        layout.addStretch()
        self.side.addTab(scroll,"فیلتر و نمایش")

    def reset(self):
        self.folder.setCurrentIndex(0)
        self.start.clear()
        self.end.clear()
        self.cloud.setValue(-1)
        self.schedule()

    def reset_effects(self):
        for slider,v in zip(self.sliders,(0,100,0)):
            slider.setValue(v)

    def reload_areas(self,selected):
        with catalog.connection(self.host.db) as db:
            areas = districts.listing(db)
            roots = catalog.sources(db)
        folder = self.folder.currentData()
        self.folder.clear()
        self.folder.addItem("تمام پوشه‌های فعال",None)
        for root in roots:
            if root["enabled"]:
                self.folder.addItem(root["path"],root["id"])
        self.folder.setCurrentIndex(max(0,self.folder.findData(folder)))
        self.area.blockSignals(True)
        self.area.clear()
        self.area.addItem("محدودهٔ نما","")
        for area in areas:
            self.area.addItem(area["path"],area["key"])
        self.area.setCurrentIndex(max(0,self.area.findData(selected)))
        self.area.blockSignals(False)

    def select(self,item):
        if not reliable(item) and not self.area.currentData():
            self.anchor = item["id"]
            self.delay.stop()
            self.worker.cancel()
            self.canvas.bounds = self.canvas.original = None
            self.failed("این تصویر مرجع مکانی معتبر ندارد. برای موزاییک یک محدوده یا تصویر زمین‌مرجع انتخاب کنید.")
            return
        if self.anchor is None and self.area.currentData():
            self.anchor = item["id"]
            self.schedule()
            return
        self.anchor = item["id"]
        self.area.blockSignals(True)
        self.area.setCurrentIndex(0)
        self.area.blockSignals(False)
        self.fit()

    def fit(self):
        self.canvas.bounds = None
        self.canvas.frame = QImage()
        self.canvas.update()
        self.schedule()

    def showEvent(self,event):
        super().showEvent(event)
        if not self.closed:
            self.live.start()
            self.schedule()

    def hideEvent(self,event):
        super().hideEvent(event)
        self.live.stop()
        self.delay.stop()
        self.worker.cancel()
        self.busy = False

    def refresh(self):
        if self.busy or self.delay.isActive() or self.canvas.drag is not None:
            return
        state = self.host.scanner.snapshot()
        if self.revision!=(state["revision"],state["offline"]):
            self.reload_areas(self.area.currentData())
            self.schedule()

    def schedule(self):
        if self.closed or not self.isVisible():
            return
        self.worker.cancel()
        self.busy = True
        self.open.setEnabled(False)
        self.redraw.stop()
        self.message.setText("در حال انتخاب تصاویر و بازسازی کادر…")
        self.delay.start()

    def request(self):
        state = self.host.scanner.snapshot()
        self.revision = state["revision"],state["offline"]
        body = dict(project=self.area.currentData(),policy=self.policy.currentData(),
                    width=min(1536,max(320,round(self.canvas.width()*self.devicePixelRatioF()))),
                    bounds=self.canvas.bounds,id=self.anchor,root_id=self.folder.currentData())
        if self.cloud.value()>=0:
            body["max_cloud"] = self.cloud.value()
        for key,box in (("acquired_from",self.start),("acquired_to",self.end)):
            if box.text().strip():
                try:
                    body[key] = date.fromisoformat(box.text().strip()).isoformat()
                except ValueError:
                    self.failed("تاریخ میلادی را به شکل YYYY-MM-DD وارد کنید.")
                    return
        database = self.host.db

        def work(stop,send):
            with catalog.connection(database) as db:
                send(mosaic.render(db,body,state["offline"],stop))

        self.worker.start(work,self.display,self.failed)

    def failed(self,error):
        self.busy = False
        self.data = None
        self.source = self.canvas.frame = QImage()
        self.canvas.update()
        self.ranks.clear()
        self.weights.clear()
        self.stats.clear()
        self.message.setText(str(error))
        self.message.setToolTip(escape(str(error)))

    def display(self,data):
        self.busy = False
        self.data = data
        self.source = QImage.fromData(base64.b64decode(data.pop("png")),"PNG")
        if self.source.isNull():
            self.failed("ایجاد پیش‌نمایش ممکن نشد.")
            return
        self.canvas.original = self.canvas.bounds = data["bounds"]
        items = data["items"]
        self.ranks.clear()
        for i,row in enumerate(items,1):
            note = f'سهم {row["used"]:.1f}٪' if row["used"] else ("خطا" if row["error"] else "بدون سهم")
            title = row["name"].replace("\n"," ").replace("\r"," ")
            item = QListWidgetItem(f'{fa(i)}    {title}\n'+fa(f'امتیاز {row["score"]:.1f}    ·    {note}'))
            item.setData(Qt.UserRole,row)
            item.setToolTip(escape(row["name"]))
            self.ranks.addItem(item)
        self.ranks.setCurrentRow(next((i for i,r in enumerate(items) if r["used"]),0))
        v = mosaic.WEIGHTS[self.policy.currentData()]
        self.weights.setText(fa(f"وزن پوشش {v[0]}، صافی {v[1]}، تفکیک {v[2]}، تازگی {v[3]}"))
        self.weights.setToolTip("پوشش، هم‌پوشانی هندسی است. سهم، پیکسل‌های معتبر انتخاب‌شده است. ابر تخمینی با وزن کمتر و ابر نامعلوم با یک‌چهارم امتیاز صافی لحاظ می‌شود.")
        warning = " • ".join(data["warnings"])
        self.message.setText(warning or "جابه‌جایی با کشیدن • بزرگ‌نمایی با چرخ ماوس • هاشور یعنی بدون داده در این نما")
        self.message.setToolTip(escape(self.message.text()))
        self.enhance()

    def show_info(self):
        item = self.ranks.currentItem()
        self.open.setEnabled(bool(item) and not self.busy)
        if not item:
            self.details.clear()
            return
        row = item.data(Qt.UserRole)
        when = row["acquired"] or "تاریخ نامعلوم"
        res = f'{row["resolution"]:.2f} متر' if row["resolution"] else "تفکیک نامعلوم"
        cloud = "نامعلوم" if row["cloud_pct"] is None else f'{row["cloud_pct"]:g}٪'
        if row["cloud_source"]=="RGB":
            cloud += " تخمینی"
        self.details.setText(fa(f'{when}   ·   {res}\nپوشش هندسی {row["coverage"]:.1f}٪   ·   ابر {cloud}'))
        self.details.setToolTip(escape(row["error"] or row["cloud_source"] or ""))

    def open_selected(self):
        if self.open.isEnabled() and self.ranks.currentItem():
            try:
                self.host.photo(self.host.row(self.ranks.currentItem().data(Qt.UserRole)["id"]),True)
            except (OSError,ValueError) as error:
                warn(self,error)

    def enhance(self):
        if not self.closed and self.data and not self.source.isNull():
            frame = self.engine.apply(self.source,*(s.value() for s in self.sliders),auto=self.auto.isChecked())
            self.canvas.frame = frame
            self.canvas.update()
            self.stats.setText(fa(f'پوشش معتبر {self.data["valid"]:.1f}٪   ·   {self.data["pitch"]:.2f} متر/پیکسل   ·   {self.engine.status}'))
            self.stats.setToolTip("اندازهٔ تقریبی افقی در مرکز پیش‌نمایش • "+escape(self.engine.renderer or "CPU"))

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        for timer in (self.redraw,self.delay,self.live):
            timer.stop()
        self.worker.close()
        self.engine.close()
