r"""Smoke test the bundled Atlas Dream widgets with the shipped Windows Python.

Run from the extracted BankTasvir folder on a disposable Windows x64 machine.
runtime\python.exe -I -B path\to\tests\windows_atlas.py
"""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from windows_workshop import QApplication, Window, fields, digest, style, wait, ROOT
from bank.atlas_dream import DESIGN, defaults
from bank.native_dream import Appearance, Palette
from bank.native_gallery import ICONS
from PySide6.QtCore import Qt, QSettings
from PySide6.QtSvg import QSvgRenderer


def exercise(base):
    src=base/"نمونه"
    src.mkdir()
    original=fields(src/"بهار.tif")
    before=digest(original)
    prior=QSettings(str(base/"workspace.ini"),QSettings.IniFormat)
    prior.setValue("theme","ice")
    prior.setValue("reducedMotion",True)
    prior.sync()
    assert (ROOT/"bank"/"data"/"atlas-dream.json").is_file()
    for icon in DESIGN["icons"]:
        assert QSvgRenderer(ICONS[icon].encode()).isValid(),icon

    def settings():
        w.theme_btn.click()
        wait(lambda:isinstance(w.commands.dialog,Appearance),"settings")
        return w.commands.dialog

    w=Window(base)
    try:
        w.show()
        assert w.theme.key=="ice" and w.map.reduced_motion
        w.scan(str(src))
        wait(lambda:w.map.base and len(w.items)==1 and not w.poll.isActive(),"map+index")
        w.film.click()
        w.archive_btn.click()
        wait(lambda:w.gallery.isVisible() and len(w.gallery.cache)==1,"gallery")
        for key in DESIGN["themes"]:
            d=settings()
            d.themes[key].click()
            d.save.click()
            wait(lambda:w.commands.dialog is None and w.theme.key==key,"theme")
            if key=="ocean":
                assert w.settings.value("theme") in ("graphite","ice")
                assert w.settings.value("atlas/oceanBase")==w.settings.value("theme")
            else:
                assert not w.settings.contains("atlas/oceanBase")
            for width,height in ((800,455),(1280,720)):
                w.resize(width,height)
                QApplication.processEvents()
                assert not w.modes.geometry().intersects(w.offline.geometry())
                assert not w.modes.geometry().intersects(w.brand.geometry())
                assert all(x.isVisible() for x in (w.projects_btn,w.ortho_btn,w.resolution_btn,w.quick_btn))
            assert not w.grab().isNull()
        w.quick_btn.click()
        wait(lambda:isinstance(w.commands.dialog,Palette),"palette")
        d=w.commands.dialog
        d.query.setText("مدير پروژه")
        assert d.list.currentItem().data(Qt.UserRole)=="projects"
        d.execute()
        wait(lambda:w.projects_dialog and not w.projects_dialog.busy,"projects")
        p=w.projects_dialog
        p.title.setText("بهار")
        p.current_btn.click()
        assert p.items.count()==1,p.status.text()
        p.save_btn.click()
        wait(lambda:not p.busy,"save project")
        assert p.document and p.document.get("revision")==1,p.status.text()
        p.close()
        w.focus_btn.click()
        wait(lambda:w.focusing and w.focus_back.isVisible(),"focus")
        w.focus_back.click()
        assert not w.focusing and w.gallery.isVisible()
        d=settings()
        d.pages.setCurrentIndex(1)
        d.list.setCurrentRow(list(defaults("native")).index("projects"))
        d.capture.setText("Ctrl+K")
        d.assign.click()
        assert "تداخل" in d.message.text() and not d.draft
        d.capture.setText("Ctrl+Shift+Y")
        d.assign.click()
        d.economy.setChecked(True)
        d.save.click()
        wait(lambda:w.commands.dialog is None,"save preferences")
        w.close()
        QApplication.processEvents()
        w=Window(base)
        assert w.theme.key=="ice" and w.map.reduced_motion and w.economy
        assert w.commands.keys["projects"]=="Ctrl+Shift+Y"
        assert w.commands.shortcuts["projects"].key().toString()=="Ctrl+Shift+Y"
        assert before==digest(original)
        print("PASS Windows Atlas Dream: three themes, compact header, filmstrip, icons, Persian palette, "
              "project save, focus, reduced motion, shortcut conflicts, persistence and input hashes",flush=True)
    finally:
        if w.projects_dialog:
            # Keep failures in this disposable test out of the unsaved-changes dialog.
            w.projects_dialog.dirty=False
        w.close()
        QApplication.processEvents()


if __name__=="__main__":
    app=QApplication([])
    app.setQuitOnLastWindowClosed(False)
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect",side_effect=AssertionError("network")) as net:
        exercise(Path(tmp))
        net.assert_not_called()
