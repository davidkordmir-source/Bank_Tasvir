"""Interactive offline globe; source detail reuses the native pixel viewer."""
import math
from html import escape
import random

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QPainter, QColor, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QWidget, QComboBox, QLabel, QVBoxLayout, QFrame, QScrollArea,
)

from . import catalog, globe, studio
from .native_ui import Worker, button, image, bar, warn


def label(text, name=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


def bounds(row):
    return [row[k] for k in ("west","south","east","north")]


class Sky(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.setMinimumSize(195,195)
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("زمین سه‌بعدی، جهت‌ها برای چرخاندن و مثبت و منفی برای زوم")
        self.last = self.press = self.frame = None
        self.pins = []
        r = random.Random(43)
        self.stars = [(r.random(),r.random(),r.randrange(25,135)) for _ in range(166)]

    def side(self):
        return min(self.width(),self.height())*.9

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        center = QPointF(self.width()/2,self.height()/2)
        size = self.side()
        glow = QRadialGradient(center,size*.82)
        for stop,color in ((0,"#0b293e"),(.53,"#10375b"),(.61,"#195584"),(.63,"#0c2642"),(.77,"#08182e"),(1,"#050d1c")):
            glow.setColorAt(stop,QColor(color))
        p.fillRect(self.rect(), glow if self.dialog.camera[2] == 1 else QColor("#050d1c"))
        for x,y,a in self.stars:
            p.setPen(QPen(QColor(181,224,255,a),1.4))
            p.drawPoint(QPointF(x*self.width(),y*self.height()))
        self.pins = []
        if self.frame is None:
            return
        p.drawImage(QRectF(center.x()-size/2,center.y()-size/2,size,size),self.frame)
        if self.dialog.dem.currentIndex() or self.dialog.camera[2]>8:
            return
        lon,lat,scale = self.dialog.camera
        sin,cos = math.sin(math.radians(lat)),math.cos(math.radians(lat))
        selected = self.dialog.layer.currentIndex()
        for i,row in sorted(enumerate(self.dialog.rows,1),key=lambda pair: pair[0]==selected):
            delta,phi = math.radians(row["lon"]-lon),math.radians(row["lat"])
            x = math.cos(phi)*math.sin(delta)
            y = cos*math.sin(phi)-sin*math.cos(phi)*math.cos(delta)
            z = sin*math.sin(phi)+cos*math.cos(phi)*math.cos(delta)
            if z<=0 or max(abs(x),abs(y))*scale>=1:
                continue
            dot = center+QPointF(x,-y)*(size*.5*scale)
            self.pins.append((dot,i))
            p.setPen(QPen(QColor("#f2fff9"),1.6))
            p.setBrush(QColor("#ffbc51" if i==self.dialog.layer.currentIndex() else "#00b9b2"))
            p.drawEllipse(dot,4.6,4.6)

    def mousePressEvent(self, e):
        if e.button()==Qt.LeftButton:
            self.dialog.animation.stop()
            self.press = self.last = e.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self.last is not None:
            d = e.position()-self.last
            self.last = e.position()
            self.dialog.pan(d.x(),d.y())

    def mouseReleaseEvent(self, e):
        if self.press is not None and (self.press-e.position()).manhattanLength()<6:
            for dot,i in reversed(self.pins):
                if (e.position()-dot).manhattanLength()<15:
                    self.dialog.layer.setCurrentIndex(i)
                    self.dialog.focus_image()
                    break
        self.press = self.last = None
        self.setCursor(Qt.OpenHandCursor)

    def mouseDoubleClickEvent(self, e):
        self.dialog.zoom(2)

    def wheelEvent(self, e):
        self.dialog.zoom(1.32**max(-5,min(5,e.angleDelta().y()/120)))
        e.accept()

    def keyPressEvent(self, e):
        arrows = {Qt.Key_Up:(0,36),Qt.Key_Down:(0,-36),Qt.Key_Left:(36,0),Qt.Key_Right:(-36,0)}
        if e.key() in arrows:
            self.dialog.pan(*arrows[e.key()])
        elif e.key() in (Qt.Key_Plus,Qt.Key_Equal,Qt.Key_Minus):
            self.dialog.zoom(1/1.6 if e.key()==Qt.Key_Minus else 1.6)
        elif e.key()==Qt.Key_Home:
            self.dialog.home()
        else:
            super().keyPressEvent(e)


class GlobeDialog(QDialog):
    def __init__(self, window, row=None):
        super().__init__(window)
        self.setWindowTitle("کرهٔ سه‌بعدی  •  بانک تصویر")
        self.setLayoutDirection(Qt.RightToLeft)
        screen = self.screen().availableGeometry()
        self.resize(min(1240,screen.width()-36),min(800,screen.height()-58))
        self.setStyleSheet("""
            QDialog {background:#050d1c}
            QScrollArea {border:0;background:#050d1c}
            QFrame#rail {background:#0e2035;border-radius:16px;border:1px solid #20394f}
            QLabel {background:transparent;color:#e4f2ff;border:0}
            QLabel#heading {font-size:23px;font-weight:700}
            QLabel#muted {color:#aec6da;font-size:12px}
            QLabel#accent {color:#6ee6d6;font-weight:600}
            QPushButton,QComboBox {min-height:30px;color:#e2f1ff;background:#162f48;
                border:1px solid #2c4963;border-radius:8px;padding:2px 8px}
            QPushButton:hover,QComboBox:hover {background:#27455d}
            QPushButton#primary {background:#6ce3ce;color:#052834;border:0;font-weight:700}
            QPushButton:disabled {color:#7891a9;background:#172a3b}
            QPushButton:focus,QComboBox:focus {border:1px solid #64ddcf}
            QComboBox QAbstractItemView {background:#132c44;color:white;selection-background-color:#27666c}
        """)
        self.window = window
        self.base = window.map.basemap
        self.info = self.base.info()
        self.camera = (43.,28.,1.)
        self.bearing = 0
        self.ready = False
        self.target = None
        self.result_row = None
        if row is None and 0<=window.table.currentRow()<len(window.items):
            row = window.items[window.table.currentRow()]
        with catalog.connection(window.db) as db:
            board = [r for r in studio.board(db) if r["available"]]
        self.rows = list({r["id"]:r for r in [row,*window.items[:72],*board] if globe.eligible(r)}.values())
        root = QHBoxLayout(self)
        root.setContentsMargins(12,12,12,12)
        rail = QFrame()
        rail.setObjectName("rail")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(299)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(rail)
        root.addWidget(scroll)
        self.sky = Sky(self)
        root.addWidget(self.sky,1)
        panel = QVBoxLayout(rail)
        panel.setContentsMargins(18,15,18,15)
        panel.setSpacing(9)
        panel.addWidget(label("بانک تصویر    /    کاوش آفلاین","accent"))
        panel.addWidget(label("کرهٔ سه‌بعدی","heading"))
        self.state = label("آماده‌سازی نما…","muted")
        self.state.setMinimumHeight(40)
        panel.addWidget(self.state)
        panel.addSpacing(3)
        panel.addWidget(label("تصویر زمین‌مرجع  ·  صفحه و میز کار"))
        self.layer = self.selector("فقط نقشهٔ پایه",self.rows)
        self.layer.setAccessibleName("تصویر زمین‌مرجع")
        panel.addWidget(self.layer)
        if globe.eligible(row):
            self.layer.setCurrentIndex(1)
            self.camera = (row["lon"],row["lat"],1.)
        self.fit = button("نمای تصویر",self.focus_image)
        self.detail = button("اصل ۱:۱",self.original)
        self.detail.setObjectName("primary")
        bar(panel,self.fit,self.detail)
        self.layer.currentIndexChanged.connect(self.changed)
        panel.addSpacing(5)
        panel.addWidget(label("مدل ارتفاع محلی  ·  DEM"))
        self.dem = self.selector("خاموش  ·  سطح کروی",[r for r in self.rows if r["bands"]==1])
        self.dem.setAccessibleName("مدل ارتفاع تک‌باند با واحد متر")
        self.dem.currentIndexChanged.connect(self.terrain)
        panel.addWidget(self.dem)
        panel.addWidget(label("فقط فایل ارتفاع تک‌باند بر حسب متر را برگزینید. دید مایل ۳۵° با بزرگ‌نمایی عمودی ۲ برابر.","muted"))
        self.spin = button("چرخش زمین‌نما  ↻  ۴۵°",self.rotate)
        self.spin.setEnabled(False)
        panel.addWidget(self.spin)
        panel.addStretch(1)
        self.position = label("","accent")
        self.position.setLayoutDirection(Qt.LeftToRight)
        self.position.setAlignment(Qt.AlignCenter)
        panel.addWidget(self.position)
        bar(panel,button("＋",lambda:self.zoom(1.65)),button("−",lambda:self.zoom(1/1.65)),button("جهان",self.home))
        self.local = button("نمای نقشهٔ پایهٔ محلی",self.local_map)
        self.local.setVisible(self.info["custom"])
        panel.addWidget(self.local)
        panel.addWidget(label("برای چرخاندن بکشید و برای زوم از چرخ ماوس استفاده کنید.","muted"))
        credit = label("NASA Earth Observatory  ·  Blue Marble","muted")
        credit.setAlignment(Qt.AlignCenter)
        panel.addWidget(credit)
        panel.addWidget(button("بازگشت به آرشیو",self.reject))
        self.worker = Worker(self)
        self.preview = Worker(self)
        self.busy = False
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(260)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.valueChanged.connect(self.interpolate)
        self.idle = QTimer(self,singleShot=True,interval=155)
        self.idle.timeout.connect(self.full)
        self.finished.connect(self.cleanup)
        self.sky.setFocus()
        self.changed()

    @staticmethod
    def selector(title,rows):
        combo = QComboBox()
        combo.setMinimumContentsLength(8)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.addItem(title)
        for row in rows:
            combo.addItem(row["name"],row)
            combo.setItemData(combo.count()-1,escape(row["name"]),Qt.ToolTipRole)
        return combo

    def cleanup(self):
        self.animation.stop()
        self.idle.stop()
        self.preview.close()
        self.worker.close()

    def changed(self):
        active = bool(self.layer.currentData())
        self.fit.setEnabled(active)
        self.detail.setEnabled(active)
        self.redraw()

    def terrain(self):
        row = self.dem.currentData()
        self.spin.setEnabled(bool(row))
        self.bearing = 0
        if row:
            x,y,z = globe.fit(bounds(row))
            self.move_to(x,y,max(8,z))
        else:
            self.redraw()

    def rotate(self):
        self.bearing = (self.bearing+45)%360
        self.redraw()

    def original(self):
        self.result_row = self.layer.currentData()
        self.accept()

    def home(self):
        self.dem.setCurrentIndex(0)
        self.move_to(43.,28.,1.)

    def local_map(self):
        self.dem.setCurrentIndex(0)
        self.layer.setCurrentIndex(0)
        self.move_to(*globe.fit(self.info["bounds"]))

    def focus_image(self):
        if row:=self.layer.currentData():
            self.move_to(*globe.fit(bounds(row)))

    def pan(self,dx,dy):
        self.animation.stop()
        lon,lat,z = self.camera
        a = math.radians(self.bearing)
        dx,dy = dx*math.cos(a)-dy*math.sin(a),dy*math.cos(a)+dx*math.sin(a)
        step = math.degrees(2/(z*self.sky.side()))
        self.camera = ((lon-dx*step/max(.01,math.cos(math.radians(lat)))+180)%360-180,
                       min(90.,max(-90.,lat+dy*step)),z)
        self.redraw()

    def zoom(self,factor):
        x,y,z = self.target if self.animation.state()==QVariantAnimation.Running else self.camera
        self.move_to(x,y,z*factor)

    def move_to(self,x,y,z):
        self.animation.stop()
        self.origin = self.camera
        self.target = (x,y,min(globe.MAX_SCALE,max(8 if self.dem.currentIndex() else 1,z)))
        if self.window.map.reduced_motion or self.target==self.origin:
            self.interpolate(1.)
        else:
            self.animation.start()

    def interpolate(self,k):
        if k==1:
            self.camera = self.target
        else:
            a,b,c = self.origin
            x,y,z = self.target
            self.camera = ((a+k*((x-a+180)%360-180)+180)%360-180,b+(y-b)*k,c*(z/c)**k)
        self.redraw()

    def params(self):
        x,y,z = self.camera
        return dict(lon=x,lat=y,scale=z,bearing=self.bearing)

    def redraw(self):
        x,y,z = self.camera
        self.position.setText(f"{y:.4f}°  ·  {x:.4f}°  /  {z:,.1f}×")
        self.ready = False
        self.state.setText("در حال ترسیم لایه‌های محلی…")
        self.worker.cancel()
        self.idle.start()
        if not self.busy:
            self.busy = True
            params = self.params()
            def show(data):
                self.busy = False
                if self.ready:
                    return
                self.sky.frame = image(data)
                self.sky.update()
                if params != self.params() and self.idle.isActive():
                    self.redraw()
            self.preview.start(lambda stop,send:send(globe.render(None,params,preview=True,stop=stop)),show,self.failed)

    def failed(self,error):
        self.busy = self.ready = False
        self.sky.frame = None
        self.sky.update()
        self.state.setText(str(error)[:110])

    def full(self):
        params = self.params()
        row,dem = self.layer.currentData(),self.dem.currentData()
        def load(stop,send):
            # Revalidate active source membership and file version on every read.
            a = self.window.row(row["id"]) if row else None
            b = self.window.row(dem["id"]) if dem else None
            send(globe.render(self.base,params,a,b,stop=stop))
        def show(data):
            self.ready = True
            self.sky.frame = image(data)
            self.sky.update()
            self.state.setText(("زمین‌نما  ·  جهت "+str(self.bearing)+"°" if dem else
                               "نمای کروی  ·  "+self.info["name"][:36])+("\nزوم تا سطح پیکسل با «اصل ۱:۱»" if row else "\nنمای مرجع برای مرور آرشیو"))
        self.worker.start(load,show,self.failed)


def show_globe(window,row=None):
    dialog = GlobeDialog(window,row)
    dialog.exec()
    selected = dialog.result_row
    dialog.deleteLater()
    if selected:
        try:
            window.photo(window.row(selected["id"]),True)
        except (ValueError,OSError) as exc:
            warn(window,exc)
