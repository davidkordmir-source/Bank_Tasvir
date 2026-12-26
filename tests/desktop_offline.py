"""Offline Qt workflow, including actual wheel, keyboard and bounds dialog input."""

from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

from desktop_smoke import QApplication, QFileDialog, Image, Window, style, wait
from PySide6.QtCore import QAbstractAnimation, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

from bank.native_basemap import BoundsDialog
from test_catalog import make_tiff


def exercise(root):
    w = Window(root)
    try:
        w.resize(1366, 768)
        w.show()
        w.activateWindow()
        m = w.map
        wait(lambda: w.isActiveWindow() and m.base)
        assert "NASA" in w.credit.text(), w.credit.text()
        assert m.basemap.info()["available"] and not m.basemap.info()["custom"]
        assert m.base[0].pixelColor(500, 300) != m.base[0].pixelColor(800, 300)
        origin = m.scale
        pivot = QPointF(830, 420)
        fixed = m.point(pivot)
        m.setFocus()
        for _ in range(3):
            event = QWheelEvent(pivot, pivot, QPoint(), QPoint(0, 120), Qt.NoButton,
                                Qt.NoModifier, Qt.NoScrollPhase, False)
            QApplication.sendEvent(m, event)
        wait(lambda: m.motion.state() == QAbstractAnimation.Stopped)
        assert abs(m.scale / origin - 2**1.2) < 1e-6
        assert (m.xy(*fixed) - pivot).manhattanLength() < 1e-6
        QTest.mousePress(m, Qt.LeftButton, pos=pivot.toPoint())
        moved = pivot.toPoint() + QPoint(-64, 15)
        QTest.mouseMove(m, moved)
        QTest.mouseRelease(m, Qt.LeftButton, pos=moved)
        assert (m.xy(*fixed) - moved).manhattanLength() < 1e-6
        QTest.keyClick(w, Qt.Key_0, Qt.ControlModifier)
        assert m.center == (0, 0) and m.scale == origin
        w.reduce_motion(True)
        m.zoom_at(2, pivot)
        assert m.scale == 2 * origin and m.motion.state() == QAbstractAnimation.Stopped
        m.zoom(10**8)
        assert m.scale == m.MAX_SCALE and m.scale > 2_000_000
        wait(lambda: m.base[2] == m.MAX_SCALE)
        assert "NASA" in w.credit.text(), w.credit.text()

        local = root / "بستر.png"
        color = (15, 142, 175)
        Image.new("RGB", (192, 96), color).save(local)
        box = [42, 30, 48, 34]
        entered = []
        execute = BoundsDialog.exec

        def fill(dialog):
            def confirm():
                dialog.set_bounds(box)
                dialog.accept()
                entered.append(True)
            QTimer.singleShot(40, confirm)
            return execute(dialog)

        with (
            patch.object(QFileDialog, "getOpenFileName", return_value=(str(local), "")),
            patch.object(BoundsDialog, "exec", fill),
        ):
            w.choose_basemap()
            wait(lambda: local.name in w.credit.text())
        assert entered and m.basemap.info()["bounds"] == box
        assert m.center == (45, 32)
        assert m.base[0].pixelColor(683, 384).getRgb()[:3] == color
        w.activateWindow()
        wait(w.isActiveWindow)
        m.world_view()
        QTest.keyClick(w, Qt.Key_9, Qt.ControlModifier)
        assert m.center == (45, 32)
        w.close()

        w = Window(root)
        w.show()
        wait(lambda: local.name in w.credit.text())
        assert w.map.reduced_motion and w.map.basemap.info()["bounds"] == box
        tiff = root / "tile.tif"
        make_tiff(tiff, 53, 32)
        w.select_basemap(str(tiff))
        wait(lambda: tiff.name in w.credit.text())
        assert abs(w.map.center[0] - 53) < 1e-6
        w.select_basemap("")
        wait(lambda: "NASA" in w.credit.text())
        assert not w.map.basemap.info()["custom"] and w.map.center == (0, 0)
        print("PASS offline map, anchored zoom, pan, reduced motion, shortcuts, local PNG, GeoTIFF and restart")
    finally:
        w.close()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(socket.socket, "connect", side_effect=AssertionError("network")) as network,
        patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS")) as dns,
    ):
        app = QApplication([])
        style(app)
        exercise(Path(directory))
        network.assert_not_called()
        dns.assert_not_called()
