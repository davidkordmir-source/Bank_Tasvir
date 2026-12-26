"""Real Qt region and quality controls. No network, temporary catalog and images."""
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from desktop_smoke import QApplication, QFileDialog, Window, style, wait
from test_regions import image, populate, INNER
from bank.native_regions import RegionDialog, ScreeningDialog
from bank import catalog
from bank.native_sources import SourcesDialog


def exercise(root, capture=False):
    folder = root/"scenes"
    populate(folder)
    w = Window(root)
    try:
        w.resize(1366,768)
        w.show()
        w.activateWindow()
        wait(lambda: w.isActiveWindow() and w.map.base)
        with patch.object(QFileDialog,"getExistingDirectory",return_value=str(folder)):
            w.folder()
        wait(lambda: len(w.items)==11)
        w.map.fit((44,33,45,34))
        w.draw.click()
        QTest.mousePress(w.map,Qt.LeftButton,pos=w.map.xy(44.35,33.8).toPoint())
        QTest.mouseRelease(w.map,Qt.LeftButton,pos=w.map.xy(44.75,33.35).toPoint())
        wait(lambda: w.region is not None and w.region_btn.isVisible() and len(w.items)==8)
        def form(dialog,action,execute):
            def enter():
                if action=="threshold":
                    dialog.percent.setValue(45)
                    dialog.accept()
                elif action=="delete":
                    dialog.delete()
                else:
                    dialog.name.setText(action)
                    dialog.parent_path.setText("استان / شهرستان")
                    if capture and action=="روستای آفتاب":
                        dialog.grab().save("/tmp/b14-dialog.png")
                    dialog.save.click()
            QTimer.singleShot(80,enter)
            return execute(dialog)
        def submit(action):
            cls = ScreeningDialog if action=="threshold" else RegionDialog
            execute = cls.exec
            with patch.object(cls,"exec",lambda d:form(d,action,execute)):
                QTest.mouseClick(w.quality_btn if cls==ScreeningDialog else w.region_btn,Qt.LeftButton)
        def view(key,count):
            idx = w.filter.findData(key)
            assert idx>=0
            w.filter.setCurrentIndex(idx)
            w.filter.activated.emit(idx)
            wait(lambda: len(w.items)==count)
        submit("روستای آفتاب")
        wait(lambda: w.project and w.groups.count()==2 and "روستای آفتاب" in w.groups.currentText())
        wait(lambda: len(w.items)==8 and w.map.base and abs(w.map.scale-w.map.base[2])<1e-6 and sum(i["count"] for i in w.map.markers)==8)
        if capture:
            QTest.qWait(800)
            w.grab().save("/tmp/b14-native.png")
        view("cloudy",5)
        submit("threshold")
        wait(lambda: len(w.items)==2)
        view("estimated",1)
        assert w.items[0]["name"]=="RGB.tif"
        submit("نقشهٔ روستا")
        wait(lambda: "نقشهٔ روستا" in w.groups.currentText() and len(w.items)==8)
        image(folder/"new.tif",INNER)
        wait(lambda: len(w.items)==9)
        (folder/"new.tif").rename(root/"removed.tif")
        wait(lambda: len(w.items)==8)
        with patch("bank.native_regions.confirm",return_value=True):
            submit("delete")
        wait(lambda: w.groups.count()==1 and len(w.items)==11 and w.region is None)
        view("missing",1)
        assert w.items[0]["name"]=="missing.tif"
        view("all",11)
        view("failed",1)
        assert w.items[0]["name"]=="broken.tif"
        with catalog.connection(w.db) as db:
            assert catalog.summary(db,False)["threshold"]==45
        assert len(list(folder.iterdir()))==11
        view("all",11)
        a,b = root/"two",root/"three"
        for path in (a,b):
            path.mkdir()
            image(path/"extra.tif",INNER)
        panel = SourcesDialog(w)
        panel.show()
        panel.paths.setPlainText(str(a)+"\n"+str(b))
        panel.add.click()
        wait(lambda:not panel.busy and panel.table.rowCount()==3 and len(w.items)==13)
        panel.table.cellWidget(0,3).click()
        wait(lambda:not panel.busy and len(w.items)==2)
        if capture:
            panel.grab().save("/tmp/b14-source-dialog.png")
        panel.table.cellWidget(0,3).click()
        wait(lambda:not panel.busy and len(w.items)==13)
        panel.accept()
        panel.deleteLater()
    finally:
        w.close()
        QApplication.processEvents()


if __name__=="__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket,"connect",side_effect=AssertionError("network")):
        exercise(Path(tmp),"--capture" in sys.argv)
    print("PASS Qt draw, eight scenes, rename, live membership, threshold, filters, delete and offline")
