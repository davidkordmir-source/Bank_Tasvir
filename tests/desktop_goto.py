"""Go To Coordinate through the desktop shortcut and the map tool."""
import argparse
import hashlib
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

from desktop_smoke import QApplication, Window, style, wait
from test_studio import write
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import shapely as shp


def exercise(root, capture):
    scenes = root/"scenes"
    scenes.mkdir()
    source = scenes/"Alpine sample.tif"
    write(source)
    before = hashlib.sha256(source.read_bytes()).digest()
    host = Window(root)
    try:
        host.show()
        host.scanner.start(str(scenes))
        wait(lambda:not host.scanner.worker.is_alive())
        host.reload()
        m = host.map
        wait(lambda:len(host.items)==1 and m.selected and m.base)
        # Install both overlays through their owners. A live refresh rebuilds
        # the canvas from the window model while the dialog is open.
        host.pick(10.4,45.6)
        host.set_region(shp.box(10.2,45.5,10.6,45.7), query=False)
        selection = m.selected,m.pin,m.aoi
        original = m.center,m.scale,m.destination
        m.setFocus()
        QTest.keyClick(m,Qt.Key_J,Qt.ControlModifier|Qt.ShiftModifier)
        wait(lambda:host.goto_dialog and host.goto_dialog.isVisible())
        dialog = host.goto_dialog
        assert dialog.text.hasFocus()
        dialog.text.setText("46.25, 10.5")
        dialog.go.click()
        assert dialog.isVisible() and dialog.message.text()
        assert (m.center,m.scale,m.destination)==original
        dialog.order.setCurrentIndex(dialog.order.findData("latlon"))
        dialog.text.setText("۴۶٫۲۵, ۱۰٫۵")
        wait(lambda:dialog.origin.text())
        assert all(w.text()!="—" for w in dialog.values.values())
        if capture:
            assert dialog.grab().save(str(capture/"coordinates.png"))
        QTest.keyClick(dialog.text,Qt.Key_Return)
        wait(lambda:not dialog.isVisible())
        assert m.destination==m.center==(10.5,46.25)
        assert m.scale>=original[1]
        assert (m.selected,m.pin,m.aoi)==selection
        wait(lambda:m.base and m.base[1]==m.center)
        image = m.grab().toImage()
        if capture:
            assert host.grab().save(str(capture/"destination.png"))
        dpr = image.devicePixelRatio()
        pos = m.xy(*m.destination)
        # Read the actual amber map pin, away from its center cutout.
        pixel = image.pixelColor(round((pos.x()-8)*dpr),round((pos.y()-22)*dpr))
        assert pixel.name()=="#ffbc57",pixel.name()
        host.goto_btn.click()
        wait(dialog.isVisible)
        assert host.goto_dialog is dialog and dialog.clear.isEnabled()
        state = m.center,m.scale,m.destination
        dialog.order.setCurrentIndex(dialog.order.findData("lonlat"))
        dialog.text.setText("10.5, 95")
        dialog.go.click()
        assert (m.center,m.scale,m.destination)==state and dialog.isVisible()
        assert all(w.text()=="—" for w in dialog.values.values())
        dialog.text.setText("10.25, 46.5")
        dialog.keep.setChecked(True)
        dialog.go.click()
        assert m.center==(10.25,46.5) and m.scale==state[1]
        for mode, text in (("geo","46°15′00″N 10°30′00″E"),("geo","46°15′N 10°30′E"),
                           ("utm","32N 500000 5100000"),("epsg","500000 5100000")):
            host.goto_btn.click()
            wait(dialog.isVisible)
            dialog.format.setCurrentIndex(dialog.format.findData(mode))
            dialog.order.setCurrentIndex(0)
            if mode=="epsg":
                dialog.crs.setText("EPSG:32632")
            dialog.text.setText(text)
            dialog.go.click()
            assert not dialog.isVisible(),(mode,dialog.message.text())
            if mode=="geo":
                assert m.center==(10.5,46.25)
            else:
                assert abs(m.center[0]-9)<1e-8 and 46<m.center[1]<46.1
            assert m.center==m.destination
        host.goto_btn.click()
        wait(dialog.isVisible)
        dialog.crs.setText("EPSG:4326")
        dialog.text.setText("46.25, 10.5")
        assert dialog.order.isVisible()
        dialog.order.setCurrentIndex(dialog.order.findData("latlon"))
        dialog.go.click()
        assert m.center==(10.5,46.25)
        host.goto_btn.click()
        wait(dialog.isVisible)
        center = m.center
        dialog.use_center()
        assert dialog.origin.text()=="EPSG:4326"
        dialog.clear.click()
        assert m.destination is None and m.center==center
        assert (m.selected,m.pin,m.aoi)==selection
        dialog.reject()
        assert hashlib.sha256(source.read_bytes()).digest()==before
    finally:
        host.close()
        QApplication.processEvents()


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture",type=Path)
    args = parser.parse_args()
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket,"connect",
            side_effect=AssertionError("unexpected external connection")) as network:
        exercise(Path(tmp),args.capture)
        network.assert_not_called()
    print("Qt Go To: hotkey, map button, decimals, DMS, DDM, UTM, EPSG, pin, clear and errors OK")
