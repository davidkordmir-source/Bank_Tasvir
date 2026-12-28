"""Exercise the native orthophoto workbench with synthetic, non-sensitive imagery."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import rasterio
from rasterio.shutil import copy as raster_copy
from rasterio.transform import from_origin
from rasterio.warp import transform

from desktop_smoke import QApplication, QFileDialog, Photo, Window, style, wait
from test_ortho_formats import make_jp2
from test_ortho_model import make_scene


def write_ortho(path, west, value):
    with rasterio.open(path, "w", driver="GTiff", crs=32632, width=100, height=100, count=1,
                       transform=from_origin(west, 5_000_000, 5, 5), dtype="uint16") as ds:
        ds.write(np.full((100, 100), value, dtype=np.uint16), 1)


def select(button, path):
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        button.click()


def check_formats(w, d, finish, prepared, raw, model):
    """Exercise actual JP2 and codestream reads, without claiming an ECW decoder."""
    assert d.formats["jp2"]
    w.table.setCurrentCell(next(i for i, row in enumerate(w.items) if row["name"] == prepared.name), 0)
    assert "JP2" in w.selected_meta.text()
    with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")) as dialog:
        w.direct()
        assert "*.jp2" in dialog.call_args.args[3]
        d.dem_button.click()
        assert "*.jp2" not in dialog.call_args.args[3]
    viewer = Photo(w, w.row(), one_to_one=True)
    viewer.show()
    try:
        wait(lambda: viewer.info is not None)
        assert viewer.info["dtype"] == "uint16" and viewer.info["width"] == 128
    finally:
        viewer.close()

    d.step(0)
    while d.entries:
        d.remove.click()
    d.archive.click()
    assert d.entries[0][0] == "id" and Path(d.entries[0][2]) == prepared
    assert not d.confirm.isChecked()  # A valid CRS says nothing about prior terrain correction.
    d.preview.click()
    assert "تصحیح" in d.message.text() and not d.running
    d.confirm.click()
    d.pixel.clear()
    d.epsg.clear()
    finish(d.preview)
    d.step(1)
    assert d.formats["jp2_write"] and d.delivery.currentData() == "tif"
    with patch.dict(d.formats, ecw_write=False):
        d.delivery.setCurrentIndex(d.delivery.findData("ecw"))
        assert "ECW" in d.write_help.text() and not d.preview.isEnabled() and not d.generate.isEnabled()
    d.delivery.setCurrentIndex(d.delivery.findData("jp2"))
    assert d.preview.isEnabled() and not d.generate.isEnabled()
    finish(d.preview)
    generated = finish(d.generate)
    extra = generated["extra"]
    assert extra["lossless"] and extra["file"] == "ortho.jp2"
    assert extra["file"] in d.report.toPlainText()
    path = Path(d.directory)/extra["file"]
    assert extra["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    with rasterio.open(path) as ds:
        assert ds.driver == "JP2OpenJPEG" and ds.crs.to_epsg() == 32632
        assert ds.transform == from_origin(500000, 4990000, 2, 2)
        np.testing.assert_array_equal(ds.read(1), 36)
    with rasterio.open(Path(d.directory)/"ortho.tif") as ds:
        assert ds.driver == "GTiff" and ds.crs.to_epsg() == 32632
        assert ds.transform == from_origin(500000, 4990000, 2, 2)
        np.testing.assert_array_equal(ds.read(1), 36)

    d.step(0)
    d.remove.click()
    with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(raw)], "")) as dialog:
        d.browse.click()
        assert "*.ecw" in dialog.call_args.args[3] and "*.j2k" in dialog.call_args.args[3]
    d.confirm.click()
    finish(d.preview, "failed")
    assert not d.generate.isEnabled()
    d.mode.setCurrentIndex(d.mode.findData("rpc"))
    select(d.dem_button, prepared)
    assert "GeoTIFF" in d.message.text()
    assert Path(d.dem[2]).suffix == ".tif"
    select(d.browse, raw)
    assert not d.external.isChecked()
    finish(d.preview, "failed")
    assert "RPC" in d.message.text()
    d.external.click()
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(model), "")) as dialog:
        d.load_rpc.click()
        assert all(ext in dialog.call_args.args[3] for ext in ("*.json", "*.xml", "*.txt", "*.rpb"))
    assert "RPC00B" in d.rpc.toPlainText() and d.rpc.limit == 65536
    result = finish(d.preview)
    assert result["sensor"]["model"] == "RPC00B"
    generated = finish(d.generate)
    assert generated["extra"]["file"] == "ortho.jp2"
    with rasterio.open(Path(d.directory)/"ortho.tif") as ds:
        assert ds.crs.to_epsg() == 32632 and ds.dataset_mask().any()
        np.testing.assert_array_equal(ds.read(1, masked=True).compressed(), 91)

    d.step(0)
    d.remove.click()
    # This tests selection guidance only. No ECW file or proprietary driver is used.
    with patch.dict(d.formats, ecw=False):
        select(d.browse, raw.with_suffix(".ECW"))
        assert d.format_info.isVisible() and "GeoTIFF" in d.format_info.text()
        assert "ECW" in d.message.text() and not d.entries and not d.running
        QApplication.processEvents()
        scroll = d.pages.widget(0)
        assert scroll.widget().width() <= scroll.viewport().width()
    with patch.dict(d.formats, ecw=True):
        select(d.browse, raw.with_suffix(".ECW"))
        assert d.ecw_license.isVisible() and not d.ecw_license.isChecked()
        d.preview.click()
        assert "مجوز" in d.message.text() and not d.running
        d.ecw_license.click()
        assert d.arguments()["ecw_confirmed"] is True
        select(d.browse, raw.with_suffix(".ecw"))
        assert not d.ecw_license.isChecked()
        d.remove.click()
    d.step(1)
    with patch.dict(d.formats, ecw_write=True):
        d.delivery.setCurrentIndex(d.delivery.findData("ecw"))
        assert d.write_license.isVisible() and not d.write_license.isChecked()
        select(d.browse, prepared)
        try:
            d.arguments()
        except ValueError as exc:
            assert "مجوز" in str(exc)
        else:
            raise AssertionError("ECW export did not require separate confirmation")
        d.write_license.click()
        assert d.arguments()["ecw_write_confirmed"] is True
        d.delivery.setCurrentIndex(d.delivery.findData("tif"))
        assert not d.write_license.isChecked()


def smoke(capture=None):
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect", side_effect=AssertionError("network")):
        root = Path(tmp)
        raw, terrain, _ = make_scene(root/"source", size=512)
        plain, _, rpc = make_scene(root/"external", embedded=False)
        prepared = make_jp2(root/"source"/"مرتع.JP2")
        codestream = make_jp2(root/"external"/"field.j2k", georef=False, value=91)
        sidecar_source, _, _ = make_scene(root/"model")
        with rasterio.open(sidecar_source) as ds:
            raster_copy(ds, root/"model"/"scene.tif", driver="GTiff", RPB="YES")
        model = root/"model"/"scene.RPB"
        west, east = root/"west.tif", root/"east.tif"
        write_ortho(west, 500000, 1)
        write_ortho(east, 500250, 2)

        def originals():
            return {path: hashlib.sha256(path.read_bytes()).digest() for path in (raw, terrain, plain, west, east, prepared, codestream, model)}

        before = originals()
        w = Window(root)
        try:
            w.show()
            w.scan(str(raw.parent))
            wait(lambda: len(w.items) == 3)
            w.resize(800, 455)
            QApplication.processEvents()
            assert w.ortho_btn.isVisible() and w.ortho_btn.isEnabled()
            w.ortho_btn.click()
            d = w.ortho_dialog
            wait(d.isVisible)

            def finish(btn, phase="done"):
                btn.click()
                wait(lambda: not d.running)
                status = d.service.request(dict(action="status"))
                assert status["phase"] == phase, (status["phase"], d.message.text())
                return status["result"]

            d.preview.click()
            assert not d.running and not d.generate.isEnabled()
            w.table.setCurrentCell(next(i for i, row in enumerate(w.items) if row["name"] == raw.name), 0)
            d.archive.click()
            assert d.entries[0][0] == "id" and Path(d.entries[0][2]) == raw
            select(d.dem_button, terrain)
            d.preview.click()
            assert "بیضوی" in d.message.text() and not d.running
            d.heights.click()
            d.next.click()
            d.epsg.setText("۳۲۶۳۲")
            d.pixel.setText("۲٫۵")
            first = finish(d.preview)
            assert first["epsg"] == 32632 and first["pixel"] == 2.5
            assert first["sensor"] and first["coverage"] > 60 and not d.canvas.frame.isNull()
            assert d.generate.isEnabled() and not d.check.isEnabled()
            d.pixel.setText("nan")
            d.preview.click()
            assert not d.generate.isEnabled() and not d.running
            d.pixel.setText("۲٫۵")
            finish(d.preview)
            d.step(0)
            if capture:
                QTest.qWait(100)
                assert d.grab().save(str(capture))
            generated = finish(d.generate)
            dest = Path(d.directory)
            assert dest == Path(generated["path"]) and (dest/"preview.png").is_file()
            assert json.loads((dest/"report.json").read_text("utf8"))["accuracy"] is None
            assert d.check.isEnabled() and d.pages.currentIndex() == 2
            d.checkpoints.setPlainText("bad")
            finish(d.check, "failed")
            assert d.check.isEnabled() and not list(dest.glob("check-*.json"))
            # Analytical offsets for the UI test only, not an external accuracy validation.
            csv = ["id,lon,lat,column,row"]
            with rasterio.open(dest/"ortho.tif") as ds:
                assert ds.crs.to_epsg() == 32632
                for i in range(3):
                    col, row = ds.width//2 + 4*i, ds.height//2 + 3*i
                    x, y = ds.xy(row, col)
                    lon, lat = transform(32632, 4326, [x-3], [y+4])
                    csv.append(f"{i},{lon[0]},{lat[0]},{col},{row}")
            d.checkpoints.setPlainText("\n".join(csv))
            checked = finish(d.check)
            assert abs(checked["accuracy"]["rmse"]-5) < 1e-5 and (dest/checked["check_file"]).is_file()
            assert "RMSE" in d.report.toPlainText() and "شبکهٔ تصویرشده" in d.report.toPlainText()
            assert d.output.isVisible()
            d.checkpoints.setPlainText("invalid")
            assert "RMSE" not in d.report.toPlainText()
            finish(d.check, "failed")
            assert "RMSE" not in d.report.toPlainText() and (dest/checked["check_file"]).is_file()
            d.step(0)
            select(d.browse, plain)
            finish(d.preview, "failed")
            assert "RPC" in d.message.text() and not d.generate.isEnabled()
            d.external.click()
            d.rpc.setPlainText(rpc)
            finish(d.preview)
            assert d.generate.isEnabled()
            d.pixel.setText("۰٫۵")
            finish(d.preview)
            d.generate.click()
            assert d.running and d.stop.isVisible()
            d.stop.click()
            wait(lambda: not d.running)
            assert d.service.request(dict(action="status"))["phase"] == "cancelled"
            assert list(dest.parent.iterdir()) == [dest]
            d.mode.setCurrentIndex(d.mode.findData("ortho"))
            with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(west), str(east)], "")):
                d.browse.click()
            d.preview.click()
            assert "تصحیح" in d.message.text()
            d.up.click()
            assert Path(d.entries[0][2]) == east
            d.confirm.click()
            d.pixel.setText("5")
            d.method.setCurrentIndex(d.method.findData("nearest"))
            result = finish(d.preview)
            assert 32 < result["overlap"] < 34 and result["inputs"][0]["name"] == east.name
            finish(d.generate)
            with rasterio.open(Path(d.directory)/"ortho.tif") as ds:
                assert ds.read(1)[15, 65] == 2
            assert Path(d.directory) != dest and (dest/"ortho.tif").is_file()
            d.resize(720, 430)
            for tab in range(3):
                d.step(tab)
                QApplication.processEvents()
                scroll = d.pages.currentWidget()
                assert scroll.widget().width() <= scroll.viewport().width()
                assert d.rect().contains(d.preview.mapTo(d, d.preview.rect().center()))
            d.close()
            w.activateWindow()
            wait(w.isActiveWindow)
            QTest.keyClick(w, Qt.Key_U, Qt.ControlModifier | Qt.ShiftModifier)
            wait(d.isVisible)
            assert w.ortho_dialog is d and d.output.isVisible()
            check_formats(w, d, finish, prepared, codestream, model)
        finally:
            w.close()
        assert before == originals()
        print("PASS Qt orthophoto: local + archive, RPC metadata & DEM, preview, product, checked residuals, "
              "errors, cancel, ordered mosaic, controls, JP2 input/output, J2K + RPB, ECW guidance, source integrity, no external socket", flush=True)


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    smoke(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
