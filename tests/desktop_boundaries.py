"""Offline desktop map controls and safe handling of unreferenced catalog rows."""
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

from desktop_smoke import QApplication, Window, style, wait


def exercise(root):
    window = Window(root)
    try:
        window.resize(1366, 768)
        window.show()
        m = window.map
        wait(lambda: m.base and "NASA" in window.credit.text())
        assert m.countries and m.provinces
        ratio = min(m.devicePixelRatioF(), 4096 / max(m.width(),m.height()),
                    (8_000_000/(m.width()*m.height()))**.5)
        assert m.base[0].width() == round(m.width()*ratio)
        m.display_source(dict(manual=1, lon=10, lat=43, geo_state="missing"))
        assert m.source_row is None and not m.request.isActive()
        m.fit((4, 42, 17, 49))
        wait(lambda: m.base[1] == (10.5, 45.5) and not m.timer.isActive())
        both = m.base[0]
        if "--capture" in sys.argv:
            window.grab().save("/tmp/qt19-map.png")

        def toggle(name):
            clicked = []
            previous = m.base[0]
            def choose():
                menu = QApplication.activePopupWidget()
                if not isinstance(menu, QMenu):
                    return
                for action in menu.actions():
                    if action.text().startswith(name) and action.isCheckable():
                        clicked.append(action.text())
                        QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
                        return
                menu.close()
            QTimer.singleShot(60, choose)
            window.basemap_menu()
            assert clicked
            wait(lambda: m.base[0] is not previous)
            return m.base[0]

        countries = toggle("مرز استان")
        assert m.countries and not m.provinces and both != countries
        plain = toggle("مرز کشور")
        assert not m.countries and not m.provinces and plain != countries
        provinces = toggle("مرز استان")
        assert m.provinces and not m.countries and provinces != plain and provinces != both
        window.close()
        window = Window(root)
        window.show()
        wait(lambda: window.map.base)
        assert window.map.provinces and not window.map.countries
        window.show_tab(1)
        checkbox = window.boundary_controls["countries"]
        wait(checkbox.isVisible)
        assert not checkbox.isChecked()
        checkbox.click()
        assert window.map.countries and window.map.provinces
        print("PASS offline Qt basemap render, independent country/province menu toggles, restart and manual exclusion")
    finally:
        window.close()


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
