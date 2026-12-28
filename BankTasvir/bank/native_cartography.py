"""Read-only raster cartography workspace. Only explicit exports create files."""
import base64
from html import escape
import math
from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QScrollArea,
    QSizePolicy, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from . import cartography as cart, catalog, studio
from .facets import reliable
from .native_ui import Worker, button, bar, warn
from .safety import local_output


def save_map(database, destination, body):
    path = local_output(Path(destination))
    fmt = body["format"]
    if fmt not in ("html","tif","jpg","png") or path.suffix.lower()!="."+fmt:
        raise ValueError("پسوند باید با قالب خروجی یکسان باشد.")
    if path.exists():
        raise ValueError("برای حفظ فایل قبلی، نام دیگری انتخاب کنید.")
    from .provenance import Receipt
    from hashlib import sha256
    receipt = Receipt(database, "map", body)
    try:
        with catalog.connection(database) as db:
            data = cart.layout(db,body) if fmt=="html" else cart.export(db,body)
        with path.open("xb") as stream:
            stream.write(data)
    except Exception as exc:
        receipt.finish("failed")
        if isinstance(exc, FileExistsError):
            raise ValueError("فایلی با این نام وجود دارد. برای حفظ فایل قبلی، نام دیگری انتخاب کنید.") from exc
        raise
    receipt.output(path.name, sha256(data).hexdigest())
    receipt.finish("done")
    return path


def text(value, kind=""):
    item = QLabel(value)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    item.setObjectName(kind)
    return item


def field(name, length=120):
    widget = QLineEdit()
    widget.setMaxLength(length)
    widget.setAccessibleName(name)
    widget.setPlaceholderText(name)
    return widget


def combo(name, values=()):
    widget = QComboBox()
    widget.setAccessibleName(name)
    widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(5)
    widget.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    for title,value in values:
        widget.addItem(title,value)
    return widget


def limit(w,s,e,n):
    dx = max(-180-w,min(180-e,0))
    dy = max(-90-s,min(90-n,0))
    return [max(-180,w+dx),max(-90,s+dy),min(180,e+dx),min(90,n+dy)]


class Histogram(QWidget):
    def __init__(self):
        super().__init__()
        self.values = []
        self.setFixedHeight(72)
        self.setAccessibleName("هیستوگرام روشنایی ترکیب نهایی بدون پیکسل‌های نامعتبر")

    def paintEvent(self,_):
        p = QPainter(self)
        p.fillRect(self.rect(),QColor("#081625"))
        if self.values:
            peak = math.log1p(max(self.values)) or 1
            w = self.width()/len(self.values)
            p.setPen(QPen(QColor("#54d9c0"),max(1.,w)))
            for i,v in enumerate(self.values):
                if v:
                    x = (i+.5)*w
                    p.drawLine(QPointF(x,self.height()),QPointF(x,self.height()*(1-math.log1p(v)/peak)))


class Canvas(QWidget):
    """One exact display rectangle for pointer sampling, crop, scale and pan."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setMouseTracking(True)
        self.setMinimumSize(220,180)
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("نمای نقشهٔ ترکیبی، برای بزرگ‌نمایی از چرخ ماوس استفاده کنید.")
        self.anchor = self.drag = self.data = self.image = None
        self.points = []

    def view(self):
        if self.image is None:
            return QRectF()
        ratio = min((self.width()-32)/self.image.width(),(self.height()-45)/self.image.height())
        w,h = self.image.width()*ratio,self.image.height()*ratio
        return QRectF((self.width()-w)/2,(self.height()-h)/2,w,h)

    def lonlat(self,p):
        r = self.view()
        w,s,e,n = self.data["bounds"]
        u,v = (p.x()-r.x())/r.width(),(p.y()-r.y())/r.height()
        return [w+min(1,max(0,u))*(e-w),n-min(1,max(0,v))*(n-s)]

    def position(self,lon,lat):
        r = self.view()
        w,s,e,n = self.data["bounds"]
        return QPointF(r.x()+(lon-w)*r.width()/(e-w),r.y()+(n-lat)*r.height()/(n-s))

    def paintEvent(self,_):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(),QColor("#07121e"))
        if self.image is None:
            p.setPen(QColor("#b8cadd"))
            p.drawText(self.rect(), Qt.AlignCenter|Qt.TextWordWrap,
                       "یک تصویر زمین‌مرجع از فهرست یا میز کار\nبه لایه‌های نقشه اضافه کنید.")
            return
        r = self.view()
        p.save()
        p.setClipRect(r)
        p.fillRect(r,QColor("#182b3c"))
        p.setPen(QPen(QColor("#203748"),1))
        for i in range(1,12):
            x,y = r.x()+i*r.width()/12,r.y()+i*r.height()/12
            p.drawLine(QPointF(x,r.top()),QPointF(x,r.bottom()))
            p.drawLine(QPointF(r.left(),y),QPointF(r.right(),y))
        moving = self.anchor is not None and self.drag is not None
        delta = self.drag-self.anchor if moving and self.owner.mode()=="pan" else QPointF()
        p.translate(delta)
        p.drawImage(r,self.image)
        p.setPen(QPen(QColor("#5efaec"),2))
        if self.points:
            points = QPolygonF([self.position(*point) for point in self.points])
            if len(points)>2:
                p.setBrush(QColor(31,209,198,50))
                p.drawPolygon(points)
            else:
                p.drawPolyline(points)
            p.setBrush(QColor("#081827"))
            for point in points:
                p.drawEllipse(point,4,4)
        if moving and self.owner.mode()=="crop":
            p.setBrush(QColor(63,213,205,45))
            p.drawRect(QRectF(self.anchor,self.drag).normalized())
        p.restore()
        p.setPen(QPen(QColor("#32536c"),1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        size = self.data["scale_px"]*r.width()/self.data["width"]
        metres = self.data["scale_m"]
        name = f"{metres/1000:g} km" if metres>=1000 else f"{metres:g} m"
        p.setLayoutDirection(Qt.LeftToRight)
        p.setPen(QPen(QColor("#ceebef"),2))
        y = r.bottom()+11
        p.drawLine(QPointF(r.x(),y),QPointF(r.x()+size,y))
        p.drawText(QPointF(r.x()+size+8,y+4),name)
        p.drawText(QPointF(r.right()-27,r.top()-7),"N ↑")

    def mousePressEvent(self,event):
        if (event.button()!=Qt.LeftButton or not self.data or not self.view().contains(event.position())
                or self.owner.pending):
            return
        if self.owner.mode()=="measure":
            if len(self.points)<512:
                self.points.append(self.lonlat(event.position()))
                self.owner.measure()
            return
        self.anchor = event.position()
        self.setCursor(Qt.ClosedHandCursor if self.owner.mode()=="pan" else Qt.CrossCursor)

    def mouseMoveEvent(self,event):
        if self.data and self.view().contains(event.position()):
            lon,lat = self.lonlat(event.position())
            self.owner.coords.setText(f"WGS 84    •    {abs(lon):.6f}° {'E' if lon>=0 else 'W'}    /    {abs(lat):.6f}° {'N' if lat>=0 else 'S'}")
        if self.anchor is not None:
            self.drag = event.position()
            self.update()

    def mouseReleaseEvent(self,event):
        anchor = self.anchor
        self.anchor = self.drag = None
        self.owner.cursor_mode()
        self.update()
        if anchor is None or not self.data or self.owner.pending:
            return
        a,b = self.lonlat(anchor)
        c,d = self.lonlat(event.position())
        if self.owner.mode()=="crop":
            delta = event.position()-anchor
            if abs(delta.x())>=6 and abs(delta.y())>=6:
                self.owner.set_bounds([min(a,c),min(b,d),max(a,c),max(b,d)])
                self.owner.mode_select.setCurrentIndex(0)
        elif self.owner.mode()=="pan" and (anchor-event.position()).manhattanLength()>3:
            w,s,e,n = self.data["bounds"]
            self.owner.set_bounds(limit(w+a-c,s+b-d,e+a-c,n+b-d))

    def wheelEvent(self,event):
        if self.data and self.view().contains(event.position()):
            self.owner.zoom(1.28**max(-5,min(5,event.angleDelta().y()/120)),self.lonlat(event.position()))
            event.accept()


class CartographyDialog(QDialog):
    def __init__(self, window, row=None, *, project=None):
        super().__init__(window)
        self.setWindowTitle("کارتوگرافی  •  بانک تصویر")
        self.setLayoutDirection(Qt.RightToLeft)
        screen = self.screen().availableGeometry()
        self.resize(min(1320,screen.width()-38),min(810,screen.height()-55))
        self.setStyleSheet("""
            QDialog{background:#0a1726}
            QFrame#panel,QTabWidget::pane {background:#102337;border:1px solid #244157;border-radius:12px}
            QLabel,QCheckBox {color:#d7ebfc;background:transparent;border:0}
            QLabel#heading {font-size:20px;font-weight:700;color:white}
            QLabel#accent {font-weight:600;color:#70e4cc}
            QLabel#muted {color:#afc7da;font-size:12px}
            QTabBar::tab {background:#162e43;color:#d3e9fd;padding:9px 12px}
            QTabBar::tab:selected {color:#6fe7d2;border-bottom:2px solid #51ddc4}
            QScrollArea,QWidget#body {border:0;background:transparent}
            QLineEdit,QSpinBox,QComboBox,QListWidget,QComboBox QAbstractItemView {color:#e3f1ff;
                background:#0a1929;border:1px solid #29475f;border-radius:7px;
                min-height:28px;padding:2px 6px;selection-background-color:#22555e}
            QListWidget::item {padding:6px;border-radius:4px}
            QListWidget::item:selected {background:#1a4e58;color:#9ff6de}
            QPushButton {color:#e4f2ff;background:#172f47;border:1px solid #2c4a66;
                border-radius:8px;min-height:28px;padding:2px 8px}
            QPushButton:hover {background:#244661}
            QPushButton#primary {background:#64e4ca;color:#062329;font-weight:700}
            QPushButton:disabled {color:#73869b}
            QPushButton:focus,QComboBox:focus,QLineEdit:focus {border:1px solid #6fe3d0}
            QSlider::groove:horizontal {height:5px;background:#294359;border-radius:2px}
            QSlider::sub-page:horizontal {background:#53ccb9;border-radius:2px}
            QSlider::handle:horizontal {width:13px;margin:-4px 0;background:#bdf9e2;border-radius:6px}
        """)
        self.db = window.db
        self.job, self.writer = Worker(self),Worker(self)
        self.pending = self.saving = self.loading = False
        self.timer = QTimer(self,singleShot=True,interval=190)
        self.timer.timeout.connect(self.render)
        self.layers = []
        self.bounds = None
        if row is None and 0<=window.table.currentRow()<len(window.items):
            row = window.items[window.table.currentRow()]
        with catalog.connection(self.db) as db:
            board = [r for r in studio.board(db) if r["available"]]
            marks = cart.bookmarks(db)
        self.project = project
        candidates = project["photos"] if project else [row, *board, *window.items[:72]]
        self.sources = {r["id"]:r for r in candidates if reliable(r)}
        root = QVBoxLayout(self)
        root.setContentsMargins(15,12,15,12)
        top = bar(root,text("کارتوگرافی","heading"))
        top.addStretch()
        self.status = text("نمایش و خروجی روی نسخهٔ جداگانه","accent")
        self.status.setWordWrap(False)
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        top.addWidget(self.status,4)
        top.addSpacing(12)
        if project:
            self.apply_btn = button("اعمال در پروژه", self.accept)
            self.apply_btn.setObjectName("primary")
            top.addWidget(self.apply_btn)
        top.addWidget(button("بازگشت",self.reject))
        body = QHBoxLayout()
        root.addLayout(body,1)
        self.panel = QTabWidget()
        self.panel.setFixedWidth(342)
        body.addWidget(self.panel)
        center = QVBoxLayout()
        body.addLayout(center,1)
        self.mode_select = combo("ابزار نقشه",[("جابجایی","pan"),("اندازه‌گیری","measure"),("برش با کادر","crop")])
        self.mode_select.currentIndexChanged.connect(self.cursor_mode)
        self.canvas = Canvas(self)
        self.clear = button("پاک‌کردن",self.clear_points)
        self.undo = button("برگشت نقطه",self.undo_point)
        self.zoom_all = button("همهٔ لایه‌ها",lambda:self.set_bounds(None))
        bar(center,self.mode_select,self.undo,self.clear,self.zoom_all,
            button("＋",lambda:self.zoom(1.6)),button("−",lambda:self.zoom(1/1.6)))
        center.addWidget(self.canvas,1)
        self.result = text("","accent")
        self.coords = text("WGS 84","muted")
        self.coords.setLayoutDirection(Qt.LeftToRight)
        center.addWidget(self.result)
        center.addWidget(self.coords)
        self.build_layers()
        self.build_style()
        self.build_output()
        self.load_marks(marks)
        self.cursor_mode()
        self.finished.connect(self.cleanup)
        if project:
            self.layers = project["layers"]
            self.bounds = project["settings"]["bounds"]
            for widget, key in ((self.format, "format"), (self.crs, "crs")):
                widget.setCurrentIndex(widget.findData(project["settings"][key]))
            self.pixels.setValue(project["settings"]["width"])
            self.refresh(0)
            self.schedule()
        elif self.sources:
            self.add()
        else:
            self.select_layer(-1)
            self.status.setText("در فهرست فعلی تصویر زمین‌مرجع فعال وجود ندارد.")

    def tab(self,name):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("body")
        scroll.setWidget(content)
        self.panel.addTab(scroll,name)
        box = QVBoxLayout(content)
        box.setSpacing(8)
        box.setContentsMargins(13,12,13,12)
        return box

    def build_layers(self):
        box = self.tab("لایه‌ها")
        box.addWidget(text("لایه‌های پروژه" if self.project else "از میز کار و صفحهٔ فعلی","accent"))
        self.source = combo("تصویر برای افزودن",[(r["name"],i) for i,r in self.sources.items()])
        self.add_btn = button("＋ افزودن",self.add)
        self.add_btn.setEnabled(bool(self.sources))
        bar(box,self.source,self.add_btn)
        box.addWidget(text("لایهٔ اول روی بقیه قرار می‌گیرد. حداکثر ۸ لایه.","muted"))
        self.list = QListWidget()
        self.list.setAccessibleName("ترتیب لایه‌های نقشه")
        self.list.setMinimumHeight(104)
        self.list.setMaximumHeight(187)
        self.list.currentRowChanged.connect(self.select_layer)
        box.addWidget(self.list,1)
        self.up = button("بالا ↑",lambda:self.reorder(-1))
        self.down = button("پایین ↓",lambda:self.reorder(1))
        self.remove = button("حذف از نما",self.remove_layer)
        bar(box,self.up,self.down,self.remove)
        self.visible = QCheckBox("نمایان")
        self.visible.toggled.connect(lambda active:self.edit("hidden",not active))
        self.focus = button("نمای لایه",self.focus_layer)
        bar(box,self.visible,self.focus)
        self.group = field("نام گروه لایه‌ها")
        self.group.editingFinished.connect(self.group_changed)
        self.group_btn = button("خاموش / روشن",self.toggle_group)
        self.group_btn.setToolTip("لایه‌های هم‌گروه را پنهان یا نمایان می‌کند")
        bar(box,self.group,self.group_btn)
        self.opacity = self.slider(box,"کدری","opacity",0,100,100)
        box.addWidget(text("نشانک محدوده","accent"))
        self.mark = combo("نمای ذخیره‌شده")
        self.jump = button("برو",self.goto_mark)
        bar(box,self.mark,self.jump)
        self.save_mark = button("ذخیرهٔ نما",self.bookmark)
        self.delete_mark = button("حذف نشانک",self.forget)
        bar(box,self.save_mark,self.delete_mark)

    def slider(self,box,name,key,low,high,value):
        slider = QSlider(Qt.Horizontal)
        slider.setLayoutDirection(Qt.LeftToRight)
        slider.setAccessibleName(name)
        slider.setRange(low,high)
        slider.setValue(value)
        current = text(str(value),"accent")
        current.setMinimumWidth(36)
        def update(v):
            current.setText(str(v))
            self.edit(key,v/100 if key=="opacity" else v)
        slider.valueChanged.connect(update)
        bar(box,text(name),slider,current)
        return slider

    def build_style(self):
        box = self.tab("رنگ و باند")
        self.active_name = text("","accent")
        box.addWidget(self.active_name)
        self.band_mode = combo("حالت باند",[("رنگ خودکار",0),("خاکستری",1),("ترکیب RGB",3)])
        box.addWidget(self.band_mode)
        self.bands = [QSpinBox() for _ in range(3)]
        strip = QHBoxLayout()
        strip.setDirection(QHBoxLayout.LeftToRight)
        box.addLayout(strip)
        for widget,key in zip(self.bands,"RGB"):
            widget.setPrefix(key+" ")
            widget.setAccessibleName("شمارهٔ باند "+key)
            widget.valueChanged.connect(self.set_bands)
            strip.addWidget(widget)
        self.band_mode.currentIndexChanged.connect(self.set_bands)
        self.brightness = self.slider(box,"روشنایی","brightness",-100,100,0)
        self.contrast = self.slider(box,"کنتراست","contrast",0,200,100)
        self.reset_btn = button("بازنشانی تنظیمات لایه",self.reset)
        box.addWidget(self.reset_btn)
        box.addSpacing(18)
        box.addWidget(text("هیستوگرام روشنایی ترکیب نمایان","accent"))
        self.hist = Histogram()
        box.addWidget(self.hist)
        box.addWidget(text("۰   ←   مقدار روشنایی   →   ۲۵۵   •   فراوانی لگاریتمی","muted"))
        box.addWidget(text("تنظیمات نمایش مقدار باندهای اصلی را تغییر نمی‌دهد.","muted"))
        box.addStretch()

    def build_output(self):
        box = self.tab("خروجی")
        box.addWidget(text("خروجی از محدودهٔ جاری","accent"))
        box.addWidget(text("ابزار «برش با کادر» را انتخاب کنید و کادر دلخواه را روی تصویر بکشید."))
        self.bounds_text = text("","muted")
        self.bounds_text.setLayoutDirection(Qt.LeftToRight)
        box.addWidget(self.bounds_text)
        self.format = combo("قالب خروجی",[("GeoTIFF  ·  مقادیر باندها","tif"),("PNG  ·  ترکیب نمایشی","png"),("JPEG  ·  ترکیب نمایشی","jpg")])
        self.crs = combo("دستگاه مختصات خروجی",[("WGS 84  ·  EPSG:4326",cart.WGS),("Web Mercator  ·  EPSG:3857",cart.WEB)])
        self.pixels = QSpinBox()
        self.pixels.setAccessibleName("عرض خروجی")
        self.pixels.setRange(64,4096)
        self.pixels.setValue(1024)
        self.pixels.setSuffix(" px")
        box.addWidget(self.format)
        box.addWidget(self.crs)
        bar(box,text("عرض"),self.pixels)
        self.format.currentIndexChanged.connect(self.change_format)
        self.explanation = text("","muted")
        box.addWidget(self.explanation)
        self.change_format()
        self.raster_save = button("ذخیرهٔ فایل جدید",self.export)
        self.raster_save.setObjectName("primary")
        box.addWidget(self.raster_save)
        box.addSpacing(13)
        box.addWidget(text("چیدمان چاپی","accent"))
        self.title = field("عنوان نقشه")
        box.addWidget(self.title)
        self.print_save = button("ذخیرهٔ برگهٔ چاپی HTML",lambda:self.export(True))
        box.addWidget(self.print_save)
        box.addWidget(text("نقشه، مقیاس و راهنمای لایه‌ها در فایل مستقل ذخیره می‌شوند. برای چاپ آن را در مرورگر باز کنید.","muted"))
        box.addStretch()

    def change_format(self):
        tiff = self.format.currentData()=="tif"
        self.crs.setEnabled(tiff)
        if not tiff:
            self.crs.setCurrentIndex(0)
        self.explanation.setText(("فقط باندهای انتخابی نخستین لایهٔ نمایان، با روش نزدیک‌ترین همسایه و بدون تنظیم رنگ. "
                                  if tiff else "ترکیب نمایشی لایه‌ها در مختصات جغرافیایی، بدون مرجع مکانی در فایل. ")
                                 +"سقف ۴ مگاپیکسل و ۴۰۹۶ پیکسل در هر ضلع.")

    def mode(self):
        return self.mode_select.currentData()

    def cursor_mode(self):
        mode = self.mode()
        self.canvas.setCursor(Qt.OpenHandCursor if mode=="pan" else Qt.CrossCursor)
        self.clear.setEnabled(bool(self.canvas.points))
        self.undo.setEnabled(bool(self.canvas.points))
        if not self.canvas.points:
            self.result.setText({"pan":"برای جابجایی بکشید و برای بزرگ‌نمایی از چرخ ماوس استفاده کنید.",
                                 "measure":"روی دو یا چند نقطه کلیک کنید. با سه نقطه مساحت نیز محاسبه می‌شود.",
                                 "crop":"یک کادر روی نقشه بکشید تا محدودهٔ خروجی تعیین شود."}[mode])

    def measure(self):
        self.cursor_mode()
        points = self.canvas.points
        self.canvas.update()
        if len(points)==1:
            self.result.setText("نقطهٔ بعدی را روی نقشه انتخاب کنید.")
        if len(points)>=2:
            try:
                values = cart.measure(points)
                d,a = values["length_m"],values["area_m2"]
                length = f"{d:,.1f} متر" if d<1000 else f"{d/1000:,.3f} کیلومتر"
                area = f"{a:,.1f} متر مربع" if a<1e6 else f"{a/1e6:,.3f} کیلومتر مربع"
                self.result.setText("طول مسیر باز ≈ "+length+("   •   مساحت ≈ "+area if len(points)>2 else ""))
            except ValueError as exc:
                self.result.setText(str(exc))

    def clear_points(self):
        self.canvas.points.clear()
        self.measure()

    def undo_point(self):
        if self.canvas.points:
            self.canvas.points.pop()
        self.measure()

    def set_bounds(self, bounds):
        try:
            self.bounds = cart.extent(bounds) if bounds is not None else None
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.schedule()

    def zoom(self,factor,focus=None):
        bounds = self.bounds or (self.canvas.data or {}).get("bounds")
        if not bounds:
            return
        w,s,e,n = bounds
        x,y = focus or ((w+e)/2,(s+n)/2)
        self.set_bounds(limit(x+(w-x)/factor,y+(s-y)/factor,x+(e-x)/factor,y+(n-y)/factor))

    def focus_layer(self):
        row = self.sources[self.active()["id"]]
        self.set_bounds([row[k] for k in ("west","south","east","north")])

    def load_marks(self,marks):
        self.mark.clear()
        for m in marks:
            self.mark.addItem(m["name"],m)
        self.jump.setEnabled(bool(marks))
        self.delete_mark.setEnabled(bool(marks))

    def goto_mark(self):
        if mark:=self.mark.currentData():
            self.set_bounds(mark["bounds"])

    def change_mark(self,body):
        try:
            with catalog.connection(self.db) as db:
                cart.bookmark(db,body)
                marks = cart.bookmarks(db)
            self.load_marks(marks)
            if body.get("name"):
                self.mark.setCurrentText(body["name"])
        except (ValueError,OSError) as exc:
            warn(self,exc)

    def bookmark(self):
        if not self.canvas.data:
            return
        name,ok = QInputDialog.getText(self,"ذخیرهٔ نشانک","نام نمای جغرافیایی")
        name = name.strip()
        if not ok:
            return
        if self.mark.findText(name)>=0 and QMessageBox.question(
                self,"نشانک هم‌نام","محدودهٔ نشانک قبلی جایگزین شود؟")!=QMessageBox.Yes:
            return
        self.change_mark(dict(name=name,bounds=self.canvas.data["bounds"]))

    def forget(self):
        if mark:=self.mark.currentData():
            if QMessageBox.question(self,"حذف نشانک","این نشانک حذف شود؟") == QMessageBox.Yes:
                self.change_mark(dict(id=mark["id"],delete=True))

    def active(self):
        index = self.list.currentRow()
        return self.layers[index] if 0<=index<len(self.layers) else None

    def add(self):
        if len(self.layers)>=8 or self.source.currentData() is None:
            return
        key = self.source.currentData()
        for i,x in enumerate(self.layers):
            if x["id"]==key:
                self.list.setCurrentRow(i)
                self.status.setText("این تصویر در لایه‌ها وجود دارد.")
                return
        self.layers.insert(0,dict(id=key,label=self.sources[key]["name"],hidden=False,group="",bands=[],
                                  opacity=1,brightness=0,contrast=100))
        if self.source.count()>1:
            self.source.setCurrentIndex((self.source.currentIndex()+1)%self.source.count())
        self.bounds = None
        self.refresh(0)
        self.schedule()

    def caption(self,layer):
        state = "○" if layer["hidden"] else "●"
        group = "["+layer["group"]+"]  " if layer["group"] else ""
        return f'{state}  {group}{layer["label"]}'

    def refresh(self,index):
        self.list.blockSignals(True)
        self.list.clear()
        for layer in self.layers:
            item = QListWidgetItem(self.caption(layer))
            item.setToolTip(escape(layer["label"]))
            self.list.addItem(item)
        self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self.add_btn.setEnabled(len(self.layers)<8 and bool(self.sources))
        self.select_layer(index)

    def remove_layer(self):
        i = self.list.currentRow()
        if self.active():
            self.layers.pop(i)
            self.refresh(min(i,len(self.layers)-1))
            self.schedule()

    def reorder(self,step):
        i = self.list.currentRow()
        if 0<=i+step<len(self.layers):
            self.layers.insert(i+step,self.layers.pop(i))
            self.refresh(i+step)
            self.schedule()

    def select_layer(self,index):
        self.loading = True
        self.up.setEnabled(index>0)
        self.down.setEnabled(0<=index<len(self.layers)-1)
        layer = self.active()
        for w in (self.remove,self.visible,self.focus,self.group,self.opacity,self.brightness,
                  self.contrast,self.reset_btn,self.band_mode):
            w.setEnabled(bool(layer))
        self.group_btn.setEnabled(bool(layer and layer["group"]))
        self.group.setText(layer["group"] if layer else "")
        self.active_name.setText(layer["label"][:110] if layer else "لایه‌ای انتخاب نشده است.")
        if layer:
            self.visible.setChecked(not layer["hidden"])
            self.opacity.setValue(round(100*layer["opacity"]))
            self.brightness.setValue(layer["brightness"])
            self.contrast.setValue(layer["contrast"])
            self.band_mode.setCurrentIndex(self.band_mode.findData(len(layer["bands"])))
            count = self.sources[layer["id"]]["bands"]
            for i,spin in enumerate(self.bands):
                spin.setRange(1,count)
                spin.setValue(layer["bands"][i] if i<len(layer["bands"]) else min(count,i+1))
        self.set_bands()
        self.loading = False
        self.output_state()

    def set_bands(self):
        count = self.band_mode.currentData()
        for i,w in enumerate(self.bands):
            w.setEnabled(bool(self.active()) and i<count)
        self.edit("bands",[w.value() for w in self.bands[:count]])

    def edit(self,key,value):
        layer = self.active()
        if self.loading or not layer or layer[key]==value:
            return
        layer[key] = value
        self.list.currentItem().setText(self.caption(layer))
        if key!="group":
            self.schedule()

    def group_changed(self):
        name = self.group.text().strip()
        self.edit("group",name)
        self.group_btn.setEnabled(bool(name))

    def toggle_group(self):
        layer = self.active()
        if layer and layer["group"]:
            same = [x for x in self.layers if x["group"]==layer["group"]]
            hide = any(not x["hidden"] for x in same)
            for x in same:
                x["hidden"] = hide
            self.refresh(self.list.currentRow())
            self.schedule()

    def reset(self):
        if layer:=self.active():
            layer.update(opacity=1,brightness=0,contrast=100,bands=[])
            self.select_layer(self.list.currentRow())
            self.schedule()

    def output_state(self):
        ready = bool(self.canvas.data) and not self.pending and not self.saving
        for btn in (self.raster_save,self.print_save,self.save_mark):
            btn.setEnabled(ready)

    def schedule(self):
        self.pending = True
        self.status.setText("ترسیم لایه‌ها…")
        self.output_state()
        self.job.cancel()
        self.timer.start()

    def body(self):
        return dict(layers=[x.copy() for x in self.layers],bounds=self.bounds,title=self.title.text().strip())

    def render(self):
        body = self.body()
        if not any(not x["hidden"] and x["opacity"]>0 for x in self.layers):
            self.error("یک لایهٔ قابل مشاهده لازم است.")
            return
        def work(stop,send):
            with catalog.connection(self.db) as db:
                data = cart.render(db,body)
            if not stop.is_set():
                data["image"] = QImage.fromData(base64.b64decode(data.pop("png")),"PNG")
                send(data)
        self.job.start(work,self.rendered,self.error)

    def error(self,exc):
        self.status.setText(str(exc)[:130])
        self.status.setToolTip(escape(str(exc)[:300]))
        self.canvas.data = self.canvas.image = None
        self.canvas.update()
        self.bounds_text.clear()
        self.hist.values = []
        self.hist.update()
        self.pending = False
        self.output_state()

    def rendered(self,data):
        self.pending = False
        self.canvas.image = data.pop("image")
        self.canvas.data = data
        self.canvas.update()
        self.hist.values = data["histogram"]
        self.hist.update()
        self.bounds_text.setText("W, S, E, N   ·   WGS 84\n"+", ".join(f"{x:.6f}°" for x in data["bounds"]))
        self.status.setText("مقیاس تقریبی در عرض میانی نقشه  •  WGS 84" if any(self.hist.values)
                            else "محدودهٔ جاری دادهٔ نمایان ندارد.")
        self.output_state()

    def export(self,printable=False):
        fmt = "html" if printable else self.format.currentData()
        value = QFileDialog.getSaveFileName(self,"ذخیره به نام جدید",f"BankTasvir-map.{fmt}",
                                            f"{fmt.upper()} (*.{fmt})",options=QFileDialog.DontConfirmOverwrite)[0]
        if not value:
            return
        path = Path(value)
        if not path.suffix:
            path = path.with_suffix("."+fmt)
        body = dict(self.body(),format=fmt,crs=self.crs.currentData(),width=self.pixels.value())
        self.saving = True
        self.output_state()
        self.status.setText("ذخیرهٔ خروجی…")
        def done(result):
            self.saving = False
            self.output_state()
            self.status.setText("ذخیره شد  •  "+result.name[:70])
        def failed(exc):
            self.saving = False
            self.output_state()
            self.status.setText("خروجی ذخیره نشد.")
            warn(self,exc)
        self.writer.start(lambda stop,send:send(save_map(self.db,path,body)),done,failed)

    def cleanup(self):
        self.timer.stop()
        self.job.close()
        self.writer.close()


def show_cartography(window,row=None):
    dialog = CartographyDialog(window,row)
    dialog.exec()
    dialog.deleteLater()
