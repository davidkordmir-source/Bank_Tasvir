"""Qt wheel regression via real window hit-testing, with a disposable archive."""
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

from desktop_smoke import QApplication, Photo, Window, style, wait
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QScrollArea, QWidget

from bank.native_basemap import BoundsDialog
from bank.native_globe import GlobeDialog
from bank.native_regions import ScreeningDialog
from test_catalog import make_tiff


def show(window):
    window.show()
    window.activateWindow()
    wait(window.isActiveWindow)


def wheel(target, angle=-120, pixels=0, phase=Qt.NoScrollPhase, pos=None):
    window = target.window()
    point = target.mapTo(window, pos or target.rect().center())
    recipient = window.childAt(point)
    assert recipient is target or target.isAncestorOf(recipient), (target, recipient)
    QTest.wheelEvent(window.windowHandle(), point * window.devicePixelRatioF(), QPoint(0, angle), QPoint(0, pixels),
                     Qt.NoModifier, phase)
    QApplication.processEvents()


def nested():
    outer = QScrollArea()
    outer.resize(450, 300)
    body = QWidget()
    body.resize(415, 740)
    outer.setWidget(body)
    inner = QScrollArea(body)
    inner.setGeometry(10, 10, 350, 215)
    form = QWidget()
    form.resize(315, 365)
    inner.setWidget(form)
    control = QComboBox(form)
    control.setGeometry(35, 158, 180, 35)
    control.addItems([str(i) for i in range(100)])
    control.setMaxVisibleItems(6)
    try:
        show(outer)
        a, b = inner.verticalScrollBar(), outer.verticalScrollBar()
        control.setFocus()
        wheel(control)
        assert a.value() > 0 and not b.value()
        a.setValue(a.maximum())
        wheel(control)
        assert b.value() > 0
        b.setValue(0)
        wheel(control, 0, -13)
        assert b.value() == 13
        a.setValue(0)
        b.setValue(0)
        wheel(control, 0, -7)
        assert a.value() == 7 and not b.value()
        control.setEditable(True)
        control.lineEdit().setFocus()
        wheel(control.lineEdit())
        assert a.value() > 7 and control.currentIndex() == 0
        control.setEditable(False)
        control.showPopup()
        wait(control.view().isVisible)
        view = control.view()
        wheel(view.viewport())
        assert view.verticalScrollBar().value() > 0 and control.currentIndex() == 0
        index = view.indexAt(view.viewport().rect().center())
        assert index.isValid() and index.row() > 0
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualRect(index).center())
        wait(lambda: not view.isVisible())
        assert control.currentIndex() == index.row()
        print("PASS nested scroll, edge handoff, pixel-only trackpad, editable and open combo")
    finally:
        outer.close()


def desktop(root):
    window = Window(root)
    try:
        show(window)
        window.reduce_motion(True)
        window.show_tab(0)
        wait(lambda: window.filter.isVisible() and window.map.base)
        picker = window.filter
        initial, scale = picker.currentIndex(), window.map.scale
        for focus in (window.search, picker):
            focus.setFocus()
            wait(focus.hasFocus)
            wheel(picker)
            wheel(picker, -15, -4, Qt.ScrollBegin)
            wheel(picker, -15, -4, Qt.ScrollUpdate)
            wheel(picker, -15, -4, Qt.ScrollEnd)
            assert picker.currentIndex() == initial and window.map.scale == scale
        QTest.keyClick(picker, Qt.Key_Down)
        assert picker.currentIndex() == initial + 1
        QTest.keyClick(picker, Qt.Key_Up)
        assert picker.currentIndex() == initial
        window.set_theme("ice")
        wheel(picker)
        assert picker.currentIndex() == initial and window.map.scale == scale
        window.toggle_panel()
        wheel(window.map, 120)
        assert window.map.scale > scale
        print("PASS archive picker, keyboard, theme change, overlay isolation and map zoom")

        screen = ScreeningDialog(window)
        show(screen)
        spin = screen.percent
        spin.setFocus()
        before = spin.value()
        wheel(spin)
        wheel(spin.lineEdit(), 120)
        assert spin.value() == before
        QTest.keyClick(spin, Qt.Key_Up)
        assert spin.value() == before + 1
        screen.reject()
        bounds = BoundsDialog(window, "field.png")
        bounds.set_bounds((0, 0, 10, 10))
        show(bounds)
        field = bounds.fields[0]
        field.setFocus()
        wheel(field)
        assert bounds.bounds() == [0, 0, 10, 10]
        bounds.reject()
        print("PASS cloud threshold and geographic bounds with focus inside numeric editor")

        path = root / "دشت.tif"
        make_tiff(path, 11, 40)
        original = path.read_bytes()
        photo = Photo(window, {"path": str(path), "name": path.name}, True)
        show(photo)
        wait(lambda: photo.info)
        photo.combo.setFocus()
        wheel(photo.combo)
        assert photo.combo.currentIndex() == 0 and photo.scale == 1
        wheel(photo.canvas, 120)
        assert photo.scale > 1
        photo.reject()
        assert original == path.read_bytes()
        globe = GlobeDialog(window)
        show(globe)
        start = globe.camera[2]
        wheel(globe.sky, 120)
        assert globe.camera[2] > start
        globe.reject()
        print("PASS 1:1 photo controls, picture and globe zoom, unchanged image")

        window.open_workbench()
        bench = window.workbench
        bench.show_panel("mosaic")
        m = bench.mosaic
        m.side.setCurrentIndex(1)
        area = m.side.currentWidget()
        area.setMaximumHeight(255)
        slider = m.sliders[0]
        wait(lambda: slider.isVisible() and area.verticalScrollBar().maximum() > 0)
        area.ensureWidgetVisible(slider)
        slider.setFocus()
        wait(slider.hasFocus)
        scroll = area.verticalScrollBar()
        old, value = scroll.value(), slider.value()
        wheel(slider, 120 if old else -120)
        assert scroll.value() != old and slider.value() == value
        QTest.keyClick(slider, Qt.Key_Right)
        assert slider.value() == value + 1
        print("PASS mosaic slider, scrolling and explicit keyboard adjustment")
    finally:
        window.close()
        QApplication.processEvents()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(
            socket.socket, "connect", side_effect=AssertionError("network")):
        app = QApplication([])
        style(app)
        nested()
        desktop(Path(tmp))
