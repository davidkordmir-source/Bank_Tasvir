"""Interactive mosaic smoke. Use --gl with a GL 3.3 desktop (including Mesa/Xvfb)."""
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
import shapely

from desktop_smoke import QApplication, Window, Photo, style, wait
from test_mosaic import scene, BOX
from bank import catalog, districts
from bank.accelerate import DisplayEngine, transfer
from bank.native_ui import image


def array(frame):
    rgba = frame.convertToFormat(QImage.Format_RGBA8888)
    return np.frombuffer(rgba.constBits(),np.uint8).astype(float)


def compare():
    # Asymmetric frame catches flipped rows and edges leaking into no-data.
    engine = DisplayEngine()
    arr = np.arange(127*17*4,dtype=np.uint8).reshape(17,127,4)
    arr[:8,:,:3] = 180
    arr[:,:,3] = 255
    arr[:,7:17,:] = 0
    source = image(arr)
    try:
        for args in ((0,100,0),(7,85,40),(-10,120,0)):
            gpu = engine.apply(source,*args)
            cpu = transfer(source,*args)
            difference = np.max(np.abs(array(gpu)-array(cpu)))
            assert difference<=1,difference
            if "--gl" in sys.argv:
                assert engine.status.startswith("OpenGL"),engine.status
        print("PASS shader parity",engine.status,engine.renderer,flush=True)
        with patch.object(engine,"draw",side_effect=RuntimeError("no display")):
            fallback = engine.apply(source,7,85,40)
            assert engine.status=="CPU"
            assert np.array_equal(array(fallback),array(transfer(source,7,85,40)))
    finally:
        engine.close()


def smoke():
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect",side_effect=AssertionError("network")):
        folder = Path(tmp)/"source"
        folder.mkdir()
        scene(folder/"clear.tif",20,hole="alpha",acquired="2019-01-01",cloud=0)
        scene(folder/"recent.tif",120,acquired="2025-02-01",cloud=50)
        w = Window(Path(tmp))
        try:
            w.show()
            w.scanner.start(str(folder))
            wait(lambda:not w.scanner.worker.is_alive())
            with catalog.connection(w.db) as db:
                districts.edit(db,dict(action="create",name="پهنه"),shapely.box(40,30,40.5,31))
            w.open_workbench()
            bench = w.workbench
            bench.show_panel("mosaic")
            m = bench.mosaic
            wait(lambda:m.isVisible() and bench.selected and not m.busy)
            assert m.data and m.data["valid"]==100,m.message.text()
            assert m.folder.count()==2 and m.area.count()==2
            assert not m.source.isNull() and m.open.isEnabled()
            if "--gl" in sys.argv:
                assert m.engine.status.startswith("OpenGL")
            if QApplication.platformName()=="offscreen":
                assert m.engine.status=="CPU"
            m.policy.setCurrentIndex(m.policy.findData("clear"))
            wait(lambda:not m.busy)
            assert m.ranks.count()==2 and m.data["items"][0]["name"]=="clear.tif"
            observed = []

            def close_dialog():
                dialog = QApplication.activeModalWidget()
                if dialog:
                    observed.append(isinstance(dialog,Photo))
                    dialog.close()

            QTimer.singleShot(300,close_dialog)
            m.open.click()
            assert observed==[True]
            m.canvas.setFocus()
            QTest.keyClick(m.canvas,Qt.Key_Plus)
            QTest.keyClick(m.canvas,Qt.Key_Plus)
            wait(lambda:not m.busy)
            west = m.data["bounds"][0]
            assert west>40
            center = m.canvas.rect().center()
            QTest.mousePress(m.canvas,Qt.LeftButton,pos=center)
            QTest.mouseMove(m.canvas,center+QPoint(30,0))
            QTest.mouseRelease(m.canvas,Qt.LeftButton,pos=center+QPoint(30,0))
            wait(lambda:not m.busy)
            assert m.data["bounds"][0]<west
            QTest.keyClick(m.canvas,Qt.Key_Home)
            wait(lambda:not m.busy)
            assert np.allclose(m.data["bounds"],BOX)
            m.area.setCurrentIndex(1)
            wait(lambda:not m.busy)
            assert m.data["bounds"]==[40,30,40.5,31]
            # The host may already have selected either row during its live refresh.
            assert bench.results.count()==2 and bench.results.currentRow() in (0,1)
            previous = bench.selected["id"]
            bench.results.setCurrentRow(1-bench.results.currentRow())
            wait(lambda:not m.busy)
            assert bench.selected["id"] != previous
            assert m.anchor==bench.selected["id"] and np.allclose(m.data["bounds"],BOX)
            m.side.setCurrentIndex(1)
            m.cloud.setValue(20)
            m.start.setText("2018-01-01")
            QTest.keyClick(m.start,Qt.Key_Return)
            wait(lambda:not m.busy)
            assert m.ranks.count()==1 and abs(m.data["valid"]-50)<.5
            m.auto.setChecked(False)
            m.sliders[0].setValue(10)
            wait(lambda:not m.redraw.isActive())
            assert m.engine.status=="CPU"
            assert np.array_equal(array(m.canvas.frame),array(transfer(m.source,10,100,0)))
            m.start.setText("invalid")
            QTest.keyClick(m.start,Qt.Key_Return)
            wait(lambda:not m.busy)
            assert not m.data and "YYYY" in m.message.text()
            m.reset()
            wait(lambda:not m.busy)
            assert m.data["valid"]==100
            m.toggle.click()
            assert not m.side.isVisible()
            m.toggle.click()
            assert m.side.isVisible()
            print("PASS Window/workbench, real 1:1, movement, area, filters, transfer, no external socket",flush=True)
        finally:
            w.close()


if __name__=="__main__":
    app = QApplication([])
    style(app)
    compare()
    smoke()
