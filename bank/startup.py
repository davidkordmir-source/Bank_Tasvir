"""Early native startup. Keep the event loop responsive during catalog upgrades."""
import sys
from pathlib import Path
from threading import Thread
from queue import Empty, SimpleQueue

from PySide6.QtCore import (QEasingCurve, QParallelAnimationGroup, QPropertyAnimation,
                            QRectF, QSettings, QSize, Qt, QTimer)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QLinearGradient,
                           QPainter, QPen, QPixmap)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget

from . import __version__

DATA = Path(__file__).parent / "data"


def brand():
    renderer = QSvgRenderer(str(DATA / "brand.svg"))
    icon = QIcon()
    for edge in (16,24,32,40,48,64,96,128,256):
        pixmap = QPixmap(edge,edge)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def reduced(directory):
    from .safety import local_output
    settings = QSettings(str(local_output(directory / "workspace.ini")),QSettings.IniFormat)
    return (settings.value("reducedMotion",False,type=bool) or
            settings.value("atlas/economy",False,type=bool) or system_reduced())


def system_reduced():
    if sys.platform == "win32":
        import ctypes
        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042,0,ctypes.byref(enabled),0):
            return not enabled.value
    return False


class Splash(QWidget):
    def __init__(self):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(504,296)
        self.move(self.screen().availableGeometry().center()-self.rect().center())
        self.setWindowTitle("بانک تصویر")
        self.logo = QApplication.windowIcon().pixmap(QSize(96,96))
        self.stage(0,"آماده‌سازی ابزارهای نقشه")

    def stage(self,step,title):
        self.step,self.message = step,title
        self.setAccessibleName(title)
        self.repaint()

    def paintEvent(self,event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            sky = QLinearGradient(30,0,440,296)
            sky.setColorAt(0,QColor("#163959"))
            sky.setColorAt(1,QColor("#09162a"))
            p.setBrush(sky)
            p.setPen(QPen(QColor("#407088"),1))
            p.drawRoundedRect(QRectF(1,1,502,294),24,24)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#225a697e"),1))
            for k in range(4):
                p.drawArc(32-k*9,44+k*16,440+18*k,234,35*16,110*16)
            p.drawPixmap(204,29,96,96,self.logo)
            for y,size,color,text in ((137,27,"#f1f8ff","بانک تصویر"),(177,14,"#a6bfd7","آرشیو و تحلیل مکانی تصاویر ماهواره‌ای"),
                                       (221,14,"#6eeed2",self.message),(264,11,"#99b9d5","BANK TASVIR    /    "+__version__)):
                font = QFont(QApplication.font())
                font.setPixelSize(size)
                font.setBold(size>20)
                p.setFont(font)
                p.setPen(QColor(color))
                p.drawText(0,y,504,size+10,Qt.AlignCenter,text)
            for i in range(4):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#54e6c2" if i<=self.step else "#29435c"))
                p.drawRoundedRect(370-i*100,252,94,4,2,2)


def run(directory):
    app = QApplication(sys.argv)
    app.setApplicationName("BankTasvir")
    app.setWindowIcon(brand())
    font = QFontDatabase.addApplicationFont(str(DATA/"Vazirmatn.ttf"))
    if font>=0:
        app.setFont(QFont(QFontDatabase.applicationFontFamilies(font)[0]))
    splash = Splash()
    splash.show()
    app.processEvents()
    from .desktop import Window, style
    from .geo import Atlas
    from . import catalog
    from .native_ui import warn
    style(app)
    events = SimpleQueue()

    def prepare():
        try:
            events.put((1,"خواندن مرزها و نام‌های جغرافیایی"))
            atlas = Atlas()
            events.put((2,"آماده‌سازی فهرست محلی و نمایه‌ها"))
            catalog.initialize(directory / "catalog.sqlite",atlas)
            events.put(atlas)
        except Exception as error:
            events.put(error)

    def enter(atlas):
        splash.stage(3,"آماده‌سازی محیط کار")
        window = Window(directory,prepared=atlas)
        app.workspace = window
        sys.excepthook = lambda kind,value,tb: warn(window,value)
        if reduced(directory) or app.platformName() in ("offscreen","minimal"):
            window.show()
            splash.close()
            return
        window.setWindowOpacity(0)
        window.show()
        transition = QParallelAnimationGroup(window)
        for widget,first,last,duration in ((window,0.,1.,620),(splash,1.,0.,460)):
            anim = QPropertyAnimation(widget,b"windowOpacity")
            anim.setDuration(duration)
            anim.setStartValue(first)
            anim.setEndValue(last)
            anim.setEasingCurve(QEasingCurve.InOutCubic)
            transition.addAnimation(anim)
        transition.finished.connect(splash.close)
        transition.start()
        window.transition = transition

    def poll():
        try:
            item = events.get_nowait()
        except Empty:
            return
        if isinstance(item,tuple):
            splash.stage(*item)
            return
        timer.stop()
        try:
            if isinstance(item,Exception):
                raise item
            enter(item)
        except Exception as error:
            import traceback
            traceback.print_exc()
            warn(splash,error)
            app.exit(1)

    timer = QTimer(interval=24)
    timer.timeout.connect(poll)
    timer.start()
    Thread(target=prepare,daemon=True).start()
    return app.exec()
