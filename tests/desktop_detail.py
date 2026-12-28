"""Exercise physical display grids, real menu selection and TIFFs with sockets disabled."""

import hashlib
from pathlib import Path
import socket
import subprocess
import tempfile
from unittest.mock import patch
from threading import Event

from desktop_smoke import fixture, wait, Window, style, Difference
import numpy as np
import rasterio
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shapely import box


def pixels(im):
    rgba = im.convertToFormat(QImage.Format_RGBA8888)
    return np.frombuffer(rgba.constBits(), np.uint8).reshape(im.height(), im.width(), 4).copy()


def choose(w, index):
    QTest.mouseClick(w.theme_btn, Qt.LeftButton)
    wait(lambda:w.commands.dialog is not None)
    dialog=w.commands.dialog
    key="ice" if index else "graphite"
    QTest.mouseClick(dialog.themes[key], Qt.LeftButton)
    QTest.mouseClick(dialog.save, Qt.LeftButton)
    wait(lambda:w.commands.dialog is None and w.theme.key==key)


def run(root):
    folder = root / "inputs"
    folder.mkdir()
    checker = fixture(folder)
    later = folder / "later.tif"
    with rasterio.open(later, "r+") as ds:
        a = ds.read(1)
        a[:, :160] = 0
        a[:, 384:] = 250
        ds.write(a, 1)

    def snapshot():
        return {p.name: hashlib.sha256(p.read_bytes()).digest() for p in folder.iterdir()}

    before = snapshot()
    w = Window(root)

    def launch():
        dpr = w.devicePixelRatioF()
        w.resize(round(1366 / dpr), round(768 / dpr))
        w.show()
        w.activateWindow()
        wait(lambda: w.isActiveWindow() and w.map.base)
        return dpr

    try:
        dpr = launch()
        assert w.theme.title.startswith("شب قطبی")
        assert not w.panel.isVisible() and not w.gallery.isVisible()
        w.scan(str(folder))
        wait(lambda: len(w.items) == 2 and not w.activity.isVisible())

        def pick(name):
            w.table.setCurrentCell(
                next(i for i, item in enumerate(w.items) if item["name"] == name), 0
            )
            return w.row()

        row = pick(checker.name)
        w.tabs.button(0).click()
        w.comparison.click()
        w.tabs.button(0).click()
        w.image_btn.click()
        wait(lambda: w.map.raster_ready)
        w.map.center = (44.5, 33.5)
        w.map.scale = 4096 / dpr
        w.map.refresh()
        wait(lambda: w.map.raster_ready)
        bounds = w.map.bounds()
        for button in (
            w.tabs.button(0),
            w.tabs.button(1),
            w.tabs.button(2),
            w.film,
            w.tabs.button(2),
            w.film,
        ):
            QTest.mouseClick(button, Qt.LeftButton)
            QApplication.processEvents()
            assert w.map.bounds() == bounds and w.map.size() == w.size()
        check = root / "ref.png"
        subprocess.run(
            [
                "gdal_translate",
                "-q",
                "-of",
                "PNG",
                "-srcwin",
                "1792",
                "1920",
                "512",
                "256",
                str(checker),
                str(check),
            ],
            check=True,
        )
        ref = np.asarray(Image.open(check).convert("RGB"))

        # Pixel position follows the unrounded device-space origin. Ignore
        # the exact half-pixel tie of one logical 911 px edge at 150%.
        def verify():
            canvas = pixels(w.map.grab().toImage())
            x = round(w.map.width() * dpr / 2) - 256
            y = round(w.map.height() * dpr / 2) - 128
            np.testing.assert_array_equal(canvas[y : y + 256, x : x + 512, :3], ref)

        verify()
        choose(w, 1)
        verify()
        assert w.map.bounds() == bounds
        print("DPR", dpr, "map framebuffer vs GDAL 512 x 256, max error 0", flush=True)
        # A cancelled result may not arrive over a later view.
        started = Event()

        def block(rows, frame, stop, **kwargs):
            started.set()
            stop.wait(3)
            return [], [], None

        with patch("bank.native_map.render", side_effect=block):
            w.map.zoom(0.7)
            wait(started.is_set)
            QTest.keyClick(w, Qt.Key_Escape)
            assert w.map.raster.stop.is_set()
        w.map.zoom(1.2)
        w.map.zoom(0.5)
        wait(lambda: w.map.raster_ready)
        np.testing.assert_allclose(w.map.raster_image[1].bounds, w.map.bounds(), atol=0.001)
        other = pick(later.name)
        wait(lambda: w.map.raster_ready)
        assert w.map.source_row["id"] == other["id"]
        w.map.scale = 1250 / dpr
        w.map.refresh()
        wait(lambda: w.map.raster_ready)
        rgba = pixels(w.map.raster_image[0])
        mid = rgba.shape[0] // 2
        assert rgba[mid, 200, 3] == 0 and rgba[mid, 1100, 0] == 250
        choose(w, 0)
        choose(w, 1)
        w.add_pair()
        region = box(44.125, 33.44, 44.875, 33.56)
        w.set_region(region)
        wait(lambda: w.items and "coverage" in w.items[0])
        diff = Difference(w, [row, other], w.region)
        diff.resize(round(1340 / dpr), round(690 / dpr))
        diff.show()
        try:
            diff.step.setCurrentText("224")
            diff.zoom.setValue(2)
            diff.x.setValue(0)
            diff.load()
            wait(lambda: diff.images and diff.high)
            assert diff.region.equals(region)
            assert max(diff.scores.shape) == 224
            diff.swipe.setValue(100)
            out = pixels(diff.photo.pixmap().toImage())
            h, width = out.shape[:2]
            assert width > 768 and width == round(diff.photo.width() * dpr), (
                width,
                diff.photo.size(),
            )
            l, b, r, t = diff.bounds
            xs = l + (np.arange(width) + 0.5) * (r - l) / width
            ys = t - (np.arange(h) + 0.5) * (t - b) / h
            ix = ((xs - 44) * 4096).astype(int)
            iy = ((34 - ys) * 4096).astype(int)
            with rasterio.open(checker) as ds:
                expected = ds.read(1)[np.ix_(iy, ix)]
            assert diff.valid.any() and (~diff.valid).any()
            np.testing.assert_array_equal(out[:, :, 0][diff.valid], expected[diff.valid])
            assert np.all(out[~diff.valid, :3] == [158, 168, 182])
            diff.mask.setChecked(True)
            masked = pixels(diff.photo.pixmap().toImage())
            assert np.all(masked[~diff.valid, :3] == [158, 168, 182])
            diff.mask.setChecked(False)
            diff.swipe.setValue(0)
            after = pixels(diff.photo.pixmap().toImage())
            assert np.all(after[diff.valid, 0] == 120)
            print(
                "display",
                width,
                h,
                "vs analysis",
                diff.scores.shape,
                "valid",
                diff.valid.sum(),
                "max error 0",
                flush=True,
            )
            diff.wheel_zoom(1)
            diff.cancel()
            assert diff.job.stop.is_set() and diff.visual.stop.is_set()
            diff.load()
            wait(lambda: diff.high and diff.images)
        finally:
            diff.close()
        assert w.region.equals(region)
        w.close()
        for index in (0, 1):
            w = Window(root)
            launch()
            assert w.theme.title.startswith("شب قطبی" if index else "مروارید روشن")
            choose(w, index)
            w.close()
        assert snapshot() == before
        print(
            "PASS two themes persisted, panel bounds, cancellation, original pixels, reprojection and NoData"
        )
    finally:
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with (
        tempfile.TemporaryDirectory() as folder,
        patch.object(socket.socket, "connect", side_effect=AssertionError("offline")) as client,
    ):
        run(Path(folder))
        client.assert_not_called()
