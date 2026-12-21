"""Qt end-to-end check from map/shape actions through the modal comparison."""

import hashlib
import os
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import rasterio
import shapefile
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton
from bank.desktop import Window, Difference, style
from desktop_smoke import wait


def fixtures(root):
    for index, crs in enumerate(("EPSG:4326", "EPSG:3857")):
        a = np.full((512, 512), 30, dtype="uint8")
        if index:
            a[165:210, 42:80] = 120  # selected change
            a[80:125, 110:155] = 175  # inside envelope, in polygon hole
            a[420:462, 410:442] = 250  # far outside
            a[45:64, 40:90] = 0  # NoData only on the second image
        bounds = transform_bounds("EPSG:4326", crs, 0, 0, 1, 1)
        with rasterio.open(
            root / f"{index}.tif",
            "w",
            driver="GTiff",
            width=512,
            height=512,
            dtype="uint8",
            count=1,
            transform=from_bounds(*bounds, 512, 512),
            crs=crs,
            nodata=0,
            tiled=not index,
            BIGTIFF="YES" if index else "NO",
        ) as ds:
            ds.write(a, 1)
            ds.update_tags(DATE_ACQUIRED=f"202{index}-01-01")
    with shapefile.Writer(str(root / "areas")) as writer:
        writer.field("LABEL", "C")
        writer.poly(
            [
                [(0.02, 0.51), (0.02, 0.95), (0.42, 0.95), (0.42, 0.51), (0.02, 0.51)],
                [(0.2, 0.72), (0.32, 0.72), (0.32, 0.87), (0.2, 0.87), (0.2, 0.72)],
            ]
        )
        writer.record("بغداد")
    (root / "areas.prj").write_text(rasterio.CRS.from_epsg(4326).to_wkt(version="WKT1_ESRI"))
    (root / "areas.cpg").write_text("UTF-8")


def click(parent, name):
    QTest.mouseClick(
        next(b for b in parent.findChildren(QPushButton) if b.text() == name), Qt.LeftButton
    )


def exercise(w, mode):
    errors = []
    done = []
    selected = w.region

    def inspect():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, Difference)

            def check(expected):
                wait(lambda: dialog.images)
                actual = set(np.unique(dialog.scores).tolist())
                assert actual == expected, (mode, actual, expected)

            whole = {0, 90, 145, 220, 65535}
            if mode == "none":
                check(whole)
                assert not dialog.scope.isEnabled()
                np.testing.assert_allclose(dialog.bounds, [0, 0, 1, 1], atol=1e-8)
            else:
                expected = {0, 90, 145, 65535} if mode == "map" else {0, 90, 65534, 65535}
                check(expected)
                assert dialog.region.equals(selected)
                np.testing.assert_allclose(dialog.bounds, selected.bounds)
                dialog.mask.setChecked(True)
                for swipe in (0, 100):
                    dialog.swipe.setValue(swipe)
                    canvas = dialog.photo.pixmap().toImage()
                    for code, rgb in ((65534, (23, 36, 53)), (65535, (158, 168, 182))):
                        ys, xs = np.where(dialog.scores == code)
                        if len(ys):
                            i = len(ys) // 2
                            x = int((xs[i] + 0.5) * canvas.width() / dialog.scores.shape[1])
                            y = int((ys[i] + 0.5) * canvas.height() / dialog.scores.shape[0])
                            assert canvas.pixelColor(x, y).getRgb()[:3] == rgb
                dialog.swipe.setValue(50)
                if mode == "shape" and len(sys.argv) > 1:
                    dialog.grab().save(sys.argv[1])
                dialog.step.setCurrentText("768")
                click(dialog, "محاسبه")
                click(dialog, "توقف")
                assert dialog.job.stop.is_set()
                click(dialog, "محاسبه")
                check(expected)
                np.testing.assert_allclose(dialog.bounds, selected.bounds)
                assert max(dialog.scores.shape) == 768
                dialog.zoom.setValue(2)
                dialog.x.setValue(0)
                dialog.y.setValue(100)
                click(dialog, "محاسبه")
                wait(lambda: dialog.images)
                l, b, r, t = selected.bounds
                np.testing.assert_allclose(dialog.bounds, [l, b, (r + l) / 2, (b + t) / 2])
                dialog.scope.setCurrentIndex(1)
                check(whole)
                dialog.scope.setCurrentIndex(0)
                check(expected)
                np.testing.assert_allclose(dialog.bounds, selected.bounds)
            done.append(True)
        except BaseException as exc:
            errors.append(exc)
        finally:
            if dialog:
                dialog.reject()

    QTimer.singleShot(0, inspect)
    QTest.mouseClick(w.compare_btn, Qt.LeftButton)
    if errors:
        raise errors[0]
    assert done and w.region is selected
    print("PASS", mode, flush=True)


def run(root):
    folder = root / "inputs"
    folder.mkdir()
    fixtures(folder)

    def snapshot():
        return {p.name: hashlib.sha256(p.read_bytes()).digest() for p in folder.iterdir()}

    before = snapshot()
    w = Window(root)
    w.show()
    try:
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)):
            QTest.mouseClick(w.tabs.button(0), Qt.LeftButton)
            click(w, "افزودن پوشه")
        wait(lambda: len(w.items) == 2)
        for i in (0, 1):
            w.table.setCurrentCell(i, 0)
            QTest.mouseClick(w.comparison, Qt.LeftButton)
        w.map.fit((0, 0, 1, 1))
        w.draw.click()
        QTest.mousePress(w.map, Qt.LeftButton, pos=w.map.xy(0.02, 0.95).toPoint())
        QTest.mouseRelease(w.map, Qt.LeftButton, pos=w.map.xy(0.42, 0.51).toPoint())
        assert w.region is not None
        exercise(w, "map")
        with patch.object(
            QFileDialog,
            "getOpenFileNames",
            return_value=([str(p) for p in folder.glob("areas.*")], ""),
        ):
            QTest.mouseClick(w.tabs.button(1), Qt.LeftButton)
            click(w, "شیپ‌فایل")
        click(w, "محدوده از شیپ")
        exercise(w, "shape")
        w.save_group(dict(field="LABEL"))
        wait(lambda: w.project)
        exercise(w, "district")
        QTest.mouseClick(w.clear_btn, Qt.LeftButton)
        exercise(w, "none")
        assert before == snapshot()
    finally:
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.object(socket.socket, "connect", side_effect=AssertionError("offline")),
    ):
        run(Path(temp))
