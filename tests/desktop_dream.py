"""Atlas Dream through Qt UI events, a real profile restart and synthetic TIFFs."""
from hashlib import sha256
from pathlib import Path
import socket
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

from desktop_smoke import QApplication, style, Window, wait
from desktop_workspace import examples
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest

from bank import startup
from bank.atlas_dream import DESIGN
from bank.native_dream import Appearance, Palette, Trace, DEFAULTS
from bank.native_gallery import ICONS
from bank.native_view import Photo


def run(root, capture=None):
    if capture:
        capture.mkdir(exist_ok=True,parents=True)

    def shot(target, name):
        if capture:
            QTest.qWait(260)
            assert target.grab().save(str(capture/("qt-"+name+".jpg")), "JPEG", 92)

    for name in DESIGN["icons"]:
        assert QSvgRenderer(ICONS[name].encode()).isValid(), name
    # Keep settings written by 0.20 / 1.2.4, independent of the web preferences.
    old=QSettings(str(root/"workspace.ini"),QSettings.IniFormat)
    for k,v in (("theme","ice"),("reducedMotion",True),("sidebar",True),("gallery",False),("studio/custom","میز")):
        old.setValue(k,v)
    old.sync()
    assert startup.reduced(root)
    folder=root/"samples"
    examples(folder)
    def digest():
        return {p.name:sha256(p.read_bytes()).digest() for p in folder.iterdir()}
    originals=digest()
    w=Window(root)

    def activate():
        w.show()
        w.activateWindow()
        wait(w.isActiveWindow)

    def press(key, mods=Qt.ControlModifier):
        QTest.keyClick(w.focusWidget() or w,key,mods)
        QApplication.processEvents()

    def settings(keys=False):
        if keys:
            press(Qt.Key_K,Qt.ControlModifier|Qt.AltModifier)
        else:
            QTest.mouseClick(w.theme_btn,Qt.LeftButton)
        wait(lambda:isinstance(w.commands.dialog,Appearance))
        dialog=w.commands.dialog
        assert dialog.pages.currentIndex()==int(keys)
        return dialog

    def save(dialog):
        QTest.mouseClick(dialog.save,Qt.LeftButton)
        wait(lambda:not w.commands.dialog and w.isActiveWindow())

    def check_header():
        for widget in (w.offline,w.modes,w.brand):
            assert w.header.rect().contains(widget.geometry()), (widget.objectName(),widget.geometry(),w.header.size())
        assert not w.modes.geometry().intersects(w.offline.geometry())
        assert not w.modes.geometry().intersects(w.brand.geometry())
        for btn in (w.base_btn,w.archive_btn,w.projects_btn,w.ortho_btn,w.resolution_btn,w.studio_btn,
                    w.workbench_btn,w.quick_btn,w.focus_btn,w.theme_btn):
            assert btn.isVisible() and btn.accessibleName() and not btn.icon().isNull(),btn.toolTip()
            assert btn.parentWidget().rect().contains(btn.geometry()),(btn.toolTip(),btn.geometry(),btn.parentWidget().size())
            if btn.text():
                assert btn.width()>=btn.fontMetrics().horizontalAdvance(btn.text())+24,btn.text()

    def photo(animate):
        errors=[]
        def inspect():
            view=QApplication.activeModalWidget()
            try:
                assert isinstance(view,Photo),type(view)
                assert view.back_btn.isVisible()
                borders=[x for x in view.findChildren(Trace) if x.isVisible()]
                assert bool(borders)==animate,(animate,borders)
                assert all(x.animation.duration()<=200 and x.testAttribute(Qt.WA_TransparentForMouseEvents) for x in borders)
                wait(lambda:view.info and view.keys and all(k in view.cache for k in view.keys))
                assert (view.info["width"],view.info["height"])==(402,298)
                if animate:
                    shot(view,"viewer")
                QTest.mouseClick(view.back_btn,Qt.LeftButton)
            except BaseException:
                errors.append(traceback.format_exc())
                if view:
                    view.reject()
        QTimer.singleShot(15,inspect)
        QTest.keyClick(w.gallery,Qt.Key_Return)
        assert not errors,errors
        activate()

    try:
        w.resize(1440,900)
        activate()
        assert w.theme.key=="ice" and w.map.reduced_motion and w.panel.isVisible()
        assert w.settings.value("studio/custom")=="میز" and w.commands.keys==DEFAULTS
        w.scan(str(folder))
        wait(lambda:w.map.base and len(w.items)==12 and not w.poll.isActive() and not w.activity.isVisible())
        press(Qt.Key_G)
        wait(lambda:w.gallery.isVisible() and len(w.gallery.cache)>=3)
        photo(False)
        d=settings()
        d.reduced.click()
        d.themes["graphite"].click()
        save(d)
        assert not w.map.reduced_motion
        assert not startup.reduced(root)
        for key in ("graphite","ocean","ice"):
            d=settings()
            QTest.mouseClick(d.themes[key],Qt.LeftButton)
            save(d)
            assert w.theme.key==key and not w.map.reduced_motion
            for width,height in ((800,455),(959,600),(1040,650),(1160,720),(1366,768),(1440,900)):
                w.resize(width,height)
                QTest.qWait(18)
                assert (w.width(),w.height())==(width,height)
                check_header()
                assert not w.panel.geometry().intersects(w.gallery_box.geometry())
                assert w.map.rect().contains(w.panel.geometry())
                assert w.map.rect().contains(w.source_box.geometry())
                for btn in (w.file_actions,w.favorite,w.comparison):
                    assert btn.isVisible() and w.inspector.rect().contains(btn.geometry()),(width,btn.text(),btn.geometry(),w.inspector.size())
                for label in (w.title,w.place,w.meta):
                    if label.isVisible():
                        assert label.height()>=label.fontMetrics().height(),(width,label.text(),label.size())
                if width==800 and key=="ocean":
                    shot(w,"compact")
            wait(lambda:len(w.gallery.cache)>=3)
            shot(w,key)
        w.gallery.setFocus()
        photo(True)
        press(Qt.Key_K)
        wait(lambda:isinstance(w.commands.dialog,Palette))
        dialog=w.commands.dialog
        assert dialog.query.hasFocus()
        dialog.query.setText("پروژه")
        assert dialog.list.item(0).data(Qt.UserRole)=="projects"
        dialog.query.setText("ناموجود")
        assert dialog.list.count()==0
        dialog.query.setText("ميانبر")
        assert dialog.list.item(0).data(Qt.UserRole)=="keys"
        dialog.query.clear()
        QTest.keyClick(dialog.query,Qt.Key_Down)
        assert dialog.list.currentRow()==1
        shot(dialog,"commands")
        dialog.query.setText("شناسنامه پردازش")
        QTest.keyClick(dialog.query,Qt.Key_Return)
        wait(lambda:w.projects_dialog and not w.projects_dialog.busy)
        assert w.projects_dialog.tabs.currentIndex()==1
        w.projects_dialog.close()
        activate()
        d=settings(True)
        d.list.setCurrentRow(list(DEFAULTS).index("projects"))
        d.capture.setFocus()
        QTest.keyClick(d.capture,Qt.Key_F,Qt.ControlModifier)
        QTest.mouseClick(d.assign,Qt.LeftButton)
        assert d.message.isVisible() and "تداخل" in d.message.text() and not d.draft
        assert d.list.visualItemRect(d.list.currentItem()).height()>=40
        shot(d,"conflict")
        QTest.keyClick(d.capture,Qt.Key_C,Qt.ControlModifier)
        d.save.click()
        assert d.isVisible() and "رزرو" in d.message.text()
        QTest.keyClick(d.capture,Qt.Key_Y,Qt.ControlModifier|Qt.ShiftModifier)
        d.assign.click()
        assert d.draft=={"projects":"Ctrl+Shift+Y"},d.draft
        d.list.setCurrentRow(list(DEFAULTS).index("zoomIn"))
        d.clear.click()
        save(d)
        assert not w.commands.zoom_alias.isEnabled()
        assert "Ctrl+Shift+Y" in w.projects_btn.toolTip()
        press(Qt.Key_P,Qt.ControlModifier|Qt.ShiftModifier)
        assert w.projects_dialog is None
        press(Qt.Key_Y,Qt.ControlModifier|Qt.ShiftModifier)
        wait(lambda:w.projects_dialog and not w.projects_dialog.busy)
        assert w.projects_dialog.tabs.currentIndex()==0
        shot(w.projects_dialog,"project")
        w.projects_dialog.close()
        activate()
        # The actions are synchronous even while the short trace is still active.
        times=[]
        for _ in range(6):
            w.base_btn.click()
            assert w.panel.isHidden()
            then=time.perf_counter()
            w.archive_btn.click()
            times.append((time.perf_counter()-then)*1000)
            assert w.panel.isVisible()
            QApplication.processEvents()
        assert any(t.isVisible() for t in w.findChildren(Trace))
        w.reduce_motion(True)
        assert not any(t.isVisible() for t in w.findChildren(Trace))
        print("Qt panel dispatch ms", [round(x,2) for x in times],flush=True)
        assert max(times)<500
        press(Qt.Key_F,Qt.ControlModifier|Qt.ShiftModifier)
        wait(lambda:w.focusing and w.isFullScreen())
        assert w.focus_back.isVisible() and not w.header.isVisible() and not w.gallery_box.isVisible()
        shot(w,"focus")
        press(Qt.Key_Escape,Qt.NoModifier)
        wait(lambda:not w.focusing and w.panel.isVisible() and w.gallery.isVisible())
        assert not w.isFullScreen()
        w.focus_btn.click()
        w.focus_back.click()
        assert not w.focusing
        d=settings()
        d.economy.click()
        d.reduced.click()
        save(d)
        assert not w.motion_preference and w.economy and w.map.reduced_motion and startup.reduced(root)
        assert "qlineargradient" not in QApplication.instance().styleSheet()
        w.close()
        w=Window(root)
        activate()
        wait(lambda:w.map.base and w.items)
        assert w.theme.key=="ice" and w.economy and w.map.reduced_motion
        assert w.commands.keys["projects"]=="Ctrl+Shift+Y" and not w.commands.zoom_alias.isEnabled()
        d=settings(True)
        d.reset.click()
        d.reject()
        activate()
        assert w.commands.keys["projects"]=="Ctrl+Shift+Y"  # cancel keeps the edits out
        d=settings(True)
        d.reset.click()
        save(d)
        assert w.commands.keys==DEFAULTS and w.commands.zoom_alias.isEnabled()
        with patch("bank.startup.system_reduced",return_value=True):
            w.set_economy(False)
            assert w.map.reduced_motion and startup.reduced(root)
        w.close()
        old.sync()
        # Legacy builds only know graphite and ice and save that key when starting.
        w=Window(root)
        w.set_theme("ocean")
        assert w.theme.key=="ocean" and w.settings.value("theme")=="ice"
        w.close()
        old.sync()
        old.setValue("theme","ice")
        old.sync()
        w=Window(root)
        assert w.theme.key=="ocean"
        w.close()
        old.sync()
        old.setValue("theme","graphite")
        old.sync()
        w=Window(root)
        assert w.theme.key=="graphite" and not w.settings.contains("atlas/oceanBase")
        w.close()
        old.sync()
        old.setValue("theme",["ice","ocean"])
        old.setValue("atlas/keys",'{"projects":"Ctrl+K"}')
        old.sync()
        w=Window(root)
        assert w.theme.key=="graphite"
        assert w.commands.keys==DEFAULTS and w.settings.value("studio/custom")=="میز"
        assert digest()==originals
        print("PASS Qt",w.devicePixelRatioF(),"themes, icons, geometry, viewer, transition, focus, shortcuts, profiles and originals")
    finally:
        w.close()


if __name__=="__main__":
    app=QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp,patch.object(socket.socket,"connect",side_effect=AssertionError("network")) as net:
        run(Path(tmp),Path(sys.argv[1]) if len(sys.argv)>1 else None)
        net.assert_not_called()
