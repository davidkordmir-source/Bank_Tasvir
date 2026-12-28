"""Run desktop.main, its splash, real Qt controls, dialogs and real workers in a disposable profile."""
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

from desktop_smoke import QApplication, QFileDialog, wait
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton, QPlainTextEdit

import desktop
from bank import startup
from bank.native_cartography import CartographyDialog
from resolution_fixtures import fields, digest


def exercise(window, root, capture, errors):
    folder = root/"آرشیو خصوصی"
    folder.mkdir()
    original = fields(folder/"دشت بهار.tif")
    extra = fields(folder/"دشت پاییز.tif", invert=True)
    before = {p:digest(p) for p in (original, extra)}
    window.show()
    window.resize(1150, 770)
    window.scan(str(folder))
    wait(lambda:len(window.items)==2)
    window.table.setCurrentCell(next(i for i,item in enumerate(window.items) if item["name"]==original.name),0)
    window.projects_btn.click()
    p = window.projects_dialog
    def idle():
        wait(lambda:not p.busy or errors)
        assert not errors, errors
    def on_modal(action, expected=QDialog):
        def do():
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(20, do)
                return
            try:
                assert isinstance(dialog, expected), type(dialog)
                action(dialog)
            except BaseException:
                errors.append(traceback.format_exc())
                dialog.reject()
        QTimer.singleShot(25, do)
    def accept(box):
        next(b for b in box.findChildren(QPushButton) if b.text()=="تأیید").click()
    def preview(dialog):
        assert original.name in dialog.findChild(QPlainTextEdit).toPlainText()
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith("تأیید")).click()
    idle()
    p.resize(1130, 765)
    p.title.setText("بهار • مرور نمونه‌ها")
    p.note.setPlainText("مرور و نمونه‌سازی آفلاین")
    p.side.setCurrentIndex(1)
    p.current_btn.click()
    assert p.items.count()==1 and p.current()["name"]==original.name, p.status.text()
    p.layer.click()
    p.image_note.setPlainText("نسخهٔ مستقل پروژه")
    def style_map(dialog):
        dialog.opacity.setValue(62)
        dialog.group.setText("صبح")
        dialog.group_changed()
        dialog.pixels.setValue(1728)
        dialog.apply_btn.click()
    on_modal(style_map, CartographyDialog)
    p.map_btn.click()
    idle()
    assert p.document["items"][0]["layer"]["opacity"] == .62
    assert p.document["settings"]["width"] == 1728
    p.save_btn.click()
    idle()
    assert p.document.get("revision")==1, p.status.text()
    project_id = p.document["id"]
    p.side.setCurrentIndex(2)
    p.verify_btn.click()
    idle()
    assert p.current()["state"]=="verified", p.status.text()
    p.side.setCurrentIndex(0)
    if capture:
        QApplication.processEvents()
        p.grab().save(str(capture/"desktop-projects.png"))
    for width,height in ((800,455), (1040,650), (1130,765)):
        p.resize(width,height)
        QApplication.processEvents()
        assert p.width()<=width and p.height()<=height, p.size()
        assert p.save_btn.isVisible() and p.save_btn.width()>=p.save_btn.sizeHint().width()
    p.new_btn.click()
    assert p.items.count()==0
    p.open_btn.click()
    idle()
    assert p.current()["note"]=="نسخهٔ مستقل پروژه"
    assert p.current()["layer"]["group"]=="صبح"
    window.resolution_btn.click()
    d = window.resolution_dialog
    d.archive.click()
    d.factor.button(4).click()
    d.bands.setText("۳، ۲، ۱")
    d.preview.click()
    wait(lambda:not d.running)
    assert d.generate.isEnabled(), d.message.text()
    d.generate.click()
    wait(lambda:not d.running)
    product = Path(d.service.request(dict(action="status"))["result"]["path"])
    d.close()
    p.tabs.setCurrentIndex(1)
    idle()
    assert p.runs.count()==1 and before[original] in p.text.toPlainText(), p.status.text()
    assert digest(product/"resolution.tif") in p.text.toPlainText()
    assert str(root) not in p.text.toPlainText()
    p.check_btn.click()
    idle()
    assert "هش تأیید شد" in p.text.toPlainText()
    if capture:
        QApplication.processEvents()
        p.grab().save(str(capture/"desktop-history.png"))
    on_modal(accept, QMessageBox)
    p.reuse_btn.click()
    idle()
    d = window.resolution_dialog
    assert d.factor.checkedId()==4 and d.bands.text()=="3, 2, 1"
    assert not d.generate.isEnabled() and not d.entries and not d.running
    assert len(list(product.parent.iterdir())) == 1
    d.close()
    p.attach_btn.click()
    p.save_btn.click()
    idle()
    assert p.document["revision"]==2 and len(p.document["outputs"])==1
    p.side.setCurrentIndex(2)
    path = root/"test.btproject"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path),"")):
        on_modal(accept, QMessageBox)
        p.light_btn.click()
        idle()
        first = digest(path)
        on_modal(accept, QMessageBox)
        p.light_btn.click()
        idle()
        assert digest(path)==first and "وجود" in p.status.text(), p.status.text()
    raw = path.read_text()
    assert str(folder) not in raw and extra.name not in raw and json.loads(raw)["outputs"]
    p.side.setCurrentIndex(0)
    with patch.object(QFileDialog,"getOpenFileName",return_value=(str(path),"")):
        on_modal(preview)
        p.import_btn.click()
        idle()
    assert p.document["id"]!=project_id and p.projects.count()==2 and p.current()["state"]=="unlinked"
    p.side.setCurrentIndex(2)
    on_modal(preview)
    p.match_btn.click()
    idle()
    assert p.current()["state"]=="ready", p.status.text()
    p.close()
    wait(lambda:window.projects_dialog is None)
    window.activateWindow()
    wait(window.isActiveWindow)
    QTest.keyClick(window, Qt.Key_P, Qt.ControlModifier|Qt.ShiftModifier)
    wait(lambda:window.projects_dialog and not window.projects_dialog.busy)
    p=window.projects_dialog
    assert p.projects.count()==2
    p.close()
    assert {f:digest(f) for f in folder.iterdir()}==before
    print("PASS desktop.main, Qt splash, project save/reopen, layers, history, recipe confirmation, export, no replacement, import, relink, keyboard")


def smoke(capture=None):
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOCALAPPDATA":tmp}), \
            patch("socket.socket.connect", side_effect=AssertionError("network")):
        root = Path(tmp)
        stage = startup.Splash.stage
        errors = []
        def check():
            app=QApplication.instance()
            window=app.workspace
            sys.excepthook=lambda *args:errors.append("".join(traceback.format_exception(*args)))
            try:
                exercise(window, root, capture, errors)
            except BaseException:
                errors.append(traceback.format_exc())
            finally:
                if window.projects_dialog:
                    window.projects_dialog.dirty=False
                window.close()
                app.quit()
        def track(splash, index, label):
            stage(splash,index,label)
            if index==3:
                QTimer.singleShot(230, check)
        with patch.object(startup.Splash, "stage", track):
            assert desktop.main()==0
        assert not errors, "\n".join(errors)


if __name__ == "__main__":
    smoke(Path(sys.argv[1]) if len(sys.argv)>1 else None)
