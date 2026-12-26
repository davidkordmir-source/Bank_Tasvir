"""Offline Qt integration. Run with QT_SCALE_FACTOR=1, 1.25, 1.5 or 2 and gdal_translate."""

import argparse
import hashlib
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog
from bank.desktop import Window, Photo, History, Difference, style
from bank import geo
from test_districts import districts_zip


def assert_only_basemap(reader):
    # The source checkout may only contain the small packaged fallback.
    packed = geo.DATA / "satellite.tif"
    source = packed if packed.is_file() else geo.DATA / "bmng.jpg"
    for call in reader.call_args_list:
        assert Path(call.args[0]) == source, call


def wait(check):
    end = time.monotonic() + 22
    while not check():
        if time.monotonic() > end:
            raise AssertionError(f"timeout at line {sys._getframe(1).f_lineno}")
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()


def fixture(folder):
    path = folder / "checkerboard.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=4096,
        height=4096,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_bounds(44, 33, 45, 34, 4096, 4096),
        tiled=True,
        blockxsize=256,
        blockysize=256,
        compress="deflate",
        BIGTIFF="YES",
        nodata=0,
    ) as ds:
        ds.update_tags(DATE_ACQUIRED="2020-01-02")
        for _, window in ds.block_windows(1):
            y, x = np.indices((256, 256))
            data = np.where((x + y) % 2 == 0, 20, 235)
            data[:, 8:31] = x[:, 8:31] * 8
            data[34:41, :] = 126
            data[50:53, 32:48] = int(window.row_off / 16) + 1
            ds.write(data.astype("uint8"), 1, window=window)
    bounds = transform_bounds("EPSG:4326", "EPSG:3857", 44, 33, 45, 34)
    with rasterio.open(
        folder / "later.tif",
        "w",
        driver="GTiff",
        width=512,
        height=512,
        count=1,
        dtype="uint8",
        crs="EPSG:3857",
        transform=from_bounds(*bounds, 512, 512),
        nodata=0,
    ) as ds:
        ds.update_tags(DATE_ACQUIRED="2024-01-01")
        ds.write(np.full((512, 512), 120, dtype="uint8"), 1)
    return path


def compare(view, path, root, capture):
    view.resize(1030, 712)
    view.show()
    wait(lambda: view.info and len(view.keys) and all(k in view.cache for k in view.keys))
    assert view.scale < 1
    view.zoom(2)
    view.cancel()
    assert view.tiles.stop.is_set()
    view.native()
    wait(lambda: all(k in view.cache for k in view.keys))
    dpr = view.canvas.devicePixelRatioF()
    pos = QPointF((view.offset()[0] + 2048.5) / dpr, (view.offset()[1] + 2048.5) / dpr)
    view.inspect(pos)
    wait(lambda: "[20]" in view.values.text())
    assert "2048" in view.values.text()
    if capture:
        view.grab().save(str(capture / "viewer.png"))
    # Read physical framebuffer bytes. The crop is derived from the integer
    # device-space origin, independent of widget size, DPI or point rounding.
    screen = view.canvas.grab().toImage()
    assert screen.devicePixelRatio() == dpr and view.scale == 1
    a, b = view.offset()
    native = screen.copy(a + 1792, b + 1856, 512, 384)
    native.save(str(root / "native.png"))
    ref = root / "reference.png"
    subprocess.run(
        [
            "gdal_translate",
            "-q",
            "-of",
            "PNG",
            "-srcwin",
            "1792",
            "1856",
            "512",
            "384",
            str(path),
            str(ref),
        ],
        check=True,
    )
    expected = np.array(Image.open(ref).convert("RGB"))
    actual = np.array(Image.open(root / "native.png").convert("RGB"))
    np.testing.assert_array_equal(actual, expected)
    old = Image.open(io.BytesIO(geo.render(path, 1600))).convert("RGB")
    # Same exact footprint in the 1600px JPEG (source width 4096).
    old = old.crop((700, 725, 900, 875)).resize((512, 384), Image.Resampling.BILINEAR)
    print(
        "DPR",
        dpr,
        "GDAL absolute max",
        np.abs(actual.astype(int) - expected).max(),
        "old mean abs",
        np.abs(np.array(old).astype(int) - expected).mean(),
        flush=True,
    )
    if capture:
        Image.fromarray(np.hstack([np.array(old), actual, expected])).save(
            capture / "comparison.png"
        )
    view.close()


def check(root, args):
    images = root / "images"
    images.mkdir()
    path = fixture(images)
    before = {f: hashlib.sha256(f.read_bytes()).digest() for f in images.iterdir()}
    w = Window(root)
    if args.planet:
        # The small Warsaw test extract contains z15 only. Fix the viewport
        # independently of the virtual screen's default size and DPI.
        w.resize(1366, 768)
    w.show()
    wait(lambda: w.map.base)
    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(images)):
        w.folder()
    wait(lambda: len(w.items) == 2)
    w.table.setCurrentCell(next(i for i, r in enumerate(w.items) if r["name"] == path.name), 0)
    w.add_pair()
    w.locate()
    compare(Photo(w, w.row()), path, root, args.capture)
    w.star()
    wait(lambda: any(i["favorite"] for i in w.items))
    w.table.setCurrentCell(next(i for i, r in enumerate(w.items) if r["name"] == "later.tif"), 0)
    w.add_pair()
    assert len(w.pair) == 2
    diff = Difference(w, [w.row(i) for i in w.pair])
    diff.show()
    diff.cancel()
    diff.load()
    wait(lambda: diff.images)
    diff.mask.setChecked(True)
    diff.threshold.setValue(15)
    diff.swipe.setValue(80)
    assert diff.scores.shape == (448, 448)
    diff.close()
    history = History(w, (44.5, 33.5))
    history.show()
    wait(lambda: history.photo.pixmap() and not history.photo.pixmap().isNull())
    assert len(history.data) == 2
    history.time.setValue(1)
    wait(lambda: history.photo.pixmap() and not history.photo.pixmap().isNull())
    history.close()
    layer = root / "name.zip"
    layer.write_bytes(districts_zip())
    with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(layer)], "")):
        w.shape()
    w.use_layer()
    w.save_group(dict(field="LABEL", parent="عراق"))
    wait(lambda: w.project and len(w.items) == 2 and "coverage" in w.items[0])
    w.measure()
    wait(lambda: "معتبر برآوردی" in w.report.toPlainText())
    with patch.object(QInputDialog, "getInt", side_effect=[(95, True), (3, True)]):
        w.plan()
    wait(lambda: w.map.points)
    with (
        patch.object(QInputDialog, "getText", return_value=("2020-01-01", True)),
        patch.object(QInputDialog, "getDouble", return_value=(10, True)),
    ):
        w.gaps()
    wait(lambda: w.layers)
    w.set_region(None)
    w.map.fit((44.39, 33.31, 44.41, 33.33))
    wait(lambda: "OpenStreetMap" in w.credit.text())
    if args.planet:
        with patch.object(
            QFileDialog, "getOpenFileName", return_value=(str(args.planet.resolve()), "")
        ):
            w.planet()
        w.map.fit((21.004, 52.2265, 21.020, 52.2335))
        wait(lambda: "Protomaps" in w.credit.text() and "OpenStreetMap" in w.credit.text())
    if args.capture:
        w.grab().save(str(args.capture / "archive.png"))
    w.close()
    with patch("rasterio.open", wraps=rasterio.open) as reader:
        w = Window(root)
        w.show()
        wait(lambda: len(w.items) == 2)
        assert sum(i["favorite"] for i in w.items) == 1 and w.groups.count() == 3
        if args.planet:
            assert w.map.planet.archive
        w.close()
    assert_only_basemap(reader)
    assert before == {f: hashlib.sha256(f.read_bytes()).digest() for f in images.iterdir()}
    print(
        "PASS catalog, scan, map, shapes, groups, coverage, history, changes, restart, immutable TIFFs"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--planet", type=Path)
    opts = parser.parse_args()
    app = QApplication([])
    style(app)
    with (
        tempfile.TemporaryDirectory() as folder,
        patch.object(socket.socket, "connect", side_effect=AssertionError("network")),
    ):
        check(Path(folder), opts)
