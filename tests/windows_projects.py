r"""Windows release test with the bundled Python, Qt, projects and journal.

Run from the extracted BankTasvir folder, passing the path to this script
to runtime\python.exe -I -B. Only private temporary synthetic inputs are used.
"""
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Event
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from windows_workshop import QApplication, Window, fields, digest, style, wait
from bank import __version__, projects


def exercise(base):
    src=base/"تصاویر"
    src.mkdir()
    original=fields(src/"بهار.tif")
    before=digest(original)
    assert projects.read_hash(original,Event())==before
    print("PASS stable open file and path checks", __version__, flush=True)
    profile=base/"profile"
    profile.mkdir()
    w=Window(profile)
    try:
        w.show()
        w.scan(str(src))
        wait(lambda:w.map.base and len(w.items)==1 and not w.poll.isActive(),"map+index")
        w.projects_btn.click()
        wait(lambda:w.projects_dialog and not w.projects_dialog.busy,"projects")
        p=w.projects_dialog

        def idle():
            wait(lambda:not p.busy,"project operation")

        p.title.setText("پروژهٔ پنجره")
        p.note.setPlainText("یادداشت مستقل")
        p.side.setCurrentIndex(1)
        p.current_btn.click()
        assert p.items.count()==1,p.status.text()
        p.layer.click()
        p.image_note.setPlainText("تصویر آزمایشی")
        p.save_btn.click()
        idle()
        assert p.document.get("revision")==1,p.status.text()
        key=p.document["id"]
        assert p.current()["sha256"]==before and p.current()["layer"]
        p.new_btn.click()
        p.open_btn.click()
        idle()
        assert p.current()["note"]=="تصویر آزمایشی"
        p.side.setCurrentIndex(2)
        p.verify_btn.click()
        idle()
        assert p.current()["state"]=="verified",p.status.text()
        print("PASS project save, notes, layer, reopen and source SHA-256",flush=True)

        w.resolution_btn.click()
        d=w.resolution_dialog
        d.archive.click()
        d.factor.button(2).click()
        d.preview.click()
        wait(lambda:not d.running,"preview")
        assert d.generate.isEnabled(),d.message.text()
        d.generate.click()
        wait(lambda:not d.running,"new output")
        job=d.service.request(dict(action="status"))
        assert job["phase"]=="done"
        product=Path(job["result"]["path"])
        output=digest(product/"resolution.tif")
        d.close()
        p.tabs.setCurrentIndex(1)
        idle()
        assert p.runs.count()==1 and before in p.text.toPlainText(),p.status.text()
        assert output in p.text.toPlainText() and str(profile) not in p.text.toPlainText()
        p.check_btn.click()
        idle()
        assert "هش تأیید شد" in p.text.toPlainText()
        p.attach_btn.click()
        p.save_btn.click()
        idle()
        assert p.document.get("revision")==2 and len(p.document["outputs"])==1,p.status.text()
        asked=p.manager.request
        transfer=asked(dict(action="transfer",id=key,revision=2,confirmed=True,include=True))
        moved=base/"انتقال"
        shutil.copytree(profile/transfer["folder"],moved)
        raw=(moved/"project.btproject").read_text(encoding="utf-8")
        assert str(base) not in raw and str(src) not in raw
        assert digest(next((moved/"Images").rglob("*.tif")))==before
        assert digest(next((moved/"Products").rglob("resolution.tif")))==output
        assert digest(original)==before and digest(product/"resolution.tif")==output
        print("PASS journal, verified input/output hashes, attachment and selective transfer",flush=True)
    finally:
        if w.projects_dialog:
            # Release the disposable editor even if a test assertion failed.
            w.projects_dialog.dirty=False
        w.close()
        QApplication.processEvents()

    other=base/"other"
    other.mkdir()
    w=Window(other)
    try:
        w.show()
        ask=w.scanner.project_manager.request
        preview=ask(dict(action="preview",content=raw))
        assert not ask(dict(action="list"))["projects"]
        doc=ask(dict(action="import",ticket=preview["ticket"],confirmed=True))
        assert doc["id"]!=key and doc["items"][0]["state"]=="unlinked"
        w.scan(str(moved/"Images"))
        wait(lambda:len(w.items)==1 and not w.poll.isActive(),"destination")
        proposal=ask(dict(action="suggest",id=doc["id"],revision=doc["revision"]))
        assert proposal["matches"][0]["sha256"]==before
        linked=ask(dict(action="relink",ticket=proposal["ticket"],confirmed=True))
        checked=ask(dict(action="open",id=linked["id"],verify=True))
        assert checked["items"][0]["state"]=="verified"
        assert checked["note"]=="یادداشت مستقل" and checked["items"][0]["layer"]
        assert len(checked["outputs"])==1 and digest(original)==before
        print("PASS fresh profile, preview, confirmed import, relink, verified source and unchanged original",flush=True)
    finally:
        w.close()
        QApplication.processEvents()


if __name__=="__main__":
    app=QApplication([])
    app.setQuitOnLastWindowClosed(False)
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect",side_effect=AssertionError("network")) as net:
        exercise(Path(tmp))
        net.assert_not_called()
