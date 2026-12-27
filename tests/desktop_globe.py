"""Offline Qt integration of globe and cartography from their header actions."""
import os
import socket
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from desktop_smoke import QApplication, Window, style, QFileDialog
from PySide6.QtCore import Qt,QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog
from bank.native_cartography import CartographyDialog, save_map
from bank.native_globe import GlobeDialog
from test_globe import scene
import rasterio


def wait(test,dialog=None):
    end = time.monotonic()+120
    while not test():
        if time.monotonic()>end:
            status = dialog.status.text() if hasattr(dialog,"status") else dialog.state.text() if dialog else ""
            raise AssertionError(f"timeout at {sys._getframe(1).f_lineno} {status}")
        QApplication.processEvents()
        time.sleep(.015)
    QApplication.processEvents()


def capture(dialog,tag):
    if "--capture" in sys.argv:
        dialog.grab().save(str(Path(tempfile.gettempdir())/f"b15-{tag}.png"))


def exercise(root):
    folder = root/"images"
    folder.mkdir()
    dem = folder/"elevation.tif"
    scene(dem,True)
    scene(folder/"landscape.tif",projected=True)
    original = dem.read_bytes()
    w = Window(root)
    w.show()
    try:
        wait(lambda:w.map.base)
        with patch.object(QFileDialog,"getExistingDirectory",return_value=str(folder)):
            w.folder()
        wait(lambda:len(w.items)==2)
        w.table.setCurrentCell(next(i for i,r in enumerate(w.items) if r["name"]=="landscape.tif"),0)

        def globe(d):
            d.show()
            try:
                wait(lambda:d.ready,d)
                target = d.camera
                QTest.keyClick(d.sky,Qt.Key_Left)
                assert d.camera!=target
                d.fit.click()
                wait(lambda:d.camera[2]>100 and d.ready,d)
                d.dem.setCurrentIndex(1)
                wait(lambda:d.ready and "زمین‌نما" in d.state.text(),d)
                capture(d,"synthetic-dem")
                d.spin.click()
                wait(lambda:d.ready and d.bearing==45,d)
                d.detail.click()
            finally:
                d.reject()
        with patch.object(GlobeDialog,"exec",globe), patch.object(w,"photo") as photo:
            w.globe_btn.click()
            assert photo.call_args.args[0]["name"]=="landscape.tif" and photo.call_args.args[1]
        print("PASS globe, projected overlay, synthetic DEM, rotate and 1:1 handoff",flush=True)

        def cartography(d):
            d.show()
            try:
                def loaded():
                    wait(lambda:not d.pending,d)
                    assert d.canvas.image and not d.canvas.image.isNull(),d.status.text()
                loaded()
                d.add_btn.click()
                assert len(d.layers)==2
                d.down.click()
                assert d.layers[0]["label"]=="landscape.tif"
                d.list.setCurrentRow(0)
                d.opacity.setValue(65)
                d.group.setText("آزمایش")
                d.group.editingFinished.emit()
                d.group_btn.click()
                assert d.layers[0]["hidden"]
                d.group_btn.click()
                assert not d.layers[0]["hidden"]
                d.panel.setCurrentIndex(1)
                d.band_mode.setCurrentIndex(2)
                d.bands[0].setValue(3)
                d.contrast.setValue(80)
                d.brightness.setValue(10)
                loaded()
                assert len(d.hist.values)==256 and sum(d.hist.values)>0
                d.mode_select.setCurrentIndex(1)
                center = d.canvas.view().center().toPoint()
                for p in (center+QPoint(-30,-30),center+QPoint(50,-30),center+QPoint(10,30)):
                    QTest.mouseClick(d.canvas,Qt.LeftButton,pos=p)
                assert "مساحت" in d.result.text(),d.result.text()
                capture(d,"cartography-test")
                d.clear.click()
                d.mode_select.setCurrentIndex(2)
                first,last=center-QPoint(60,60),center+QPoint(60,60)
                QTest.mousePress(d.canvas,Qt.LeftButton,pos=first)
                QTest.mouseMove(d.canvas,last)
                QTest.mouseRelease(d.canvas,Qt.LeftButton,pos=last)
                loaded()
                assert d.bounds and d.bounds[2]-d.bounds[0]<.2
                d.panel.setCurrentIndex(0)
                with patch.object(QInputDialog,"getText",return_value=("آزمایش",True)):
                    d.save_mark.click()
                assert d.mark.currentText()=="آزمایش"
                crop = d.bounds
                d.zoom_all.click()
                loaded()
                d.jump.click()
                loaded()
                assert d.bounds==crop
                d.panel.setCurrentIndex(2)
                d.pixels.setValue(256)
                d.crs.setCurrentIndex(1)
                d.title.setText("نقشهٔ نمونه")
                for fmt in ["tif","png","jpg","html"]:
                    path = root/("map."+fmt)
                    if fmt!="html":
                        d.format.setCurrentIndex(d.format.findData(fmt))
                    with patch.object(QFileDialog,"getSaveFileName",return_value=(str(path),"")):
                        (d.print_save if fmt=="html" else d.raster_save).click()
                    wait(lambda:not d.saving,d)
                    assert path.stat().st_size>0
                with rasterio.open(root/"map.tif") as source:
                    assert source.crs.to_epsg()==3857 and source.count==3 and source.width==256
                html = (root/"map.html").read_text()
                assert "نقشهٔ نمونه" in html and "data:image/png" in html
                try:
                    save_map(w.db,dem,dict(d.body(),format="tif",width=256))
                    raise AssertionError("overwrite accepted")
                except ValueError:
                    pass
                assert dem.read_bytes()==original
            finally:
                d.reject()
        with patch.object(CartographyDialog,"exec",cartography):
            w.cartography_btn.click()
        print("PASS layers, groups, styling, histogram, crop, measure, bookmark and four exclusive exports")
    finally:
        w.close()
        QApplication.processEvents()


if __name__=="__main__":
    def fail(*exc):
        import traceback
        traceback.print_exception(*exc)
        os._exit(1)
    sys.excepthook=fail
    app=QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket,"connect",side_effect=AssertionError("network")):
        exercise(Path(tmp))
