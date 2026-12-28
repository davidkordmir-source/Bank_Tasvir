"""Drive the real desktop workshop with the network disabled and a disposable catalog."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import numpy as np
import rasterio

from desktop_smoke import QApplication, QFileDialog, Window, style, wait
from resolution_fixtures import fields, vegetation, digest


def smoke(capture=None):
    with tempfile.TemporaryDirectory() as temp, patch("socket.socket.connect", side_effect=AssertionError("network")):
        root = Path(temp)
        source = root/"آرشیو محلی"
        source.mkdir()
        one = fields(source/"دشت ۱.tif")
        two = fields(source/"دشت ۲.tif", .5, .5)
        nasa, reference = vegetation(source, 2)
        original = {p: digest(p) for p in source.iterdir()}
        w = Window(root)
        try:
            w.show()
            w.scan(str(source))
            wait(lambda: len(w.items) == len(original))
            w.resize(800, 455)
            QApplication.processEvents()
            assert w.resolution_btn.isVisible()
            w.resolution_btn.click()
            d = w.resolution_dialog
            wait(d.isVisible)
            assert not d.generate.isEnabled()
            d.preview.click()
            assert "فایل" in d.message.text() or "تصویر" in d.message.text()

            def run(btn, phase="done"):
                assert btn.isEnabled()
                previous = d.job
                btn.click()
                wait(lambda: not d.running)
                status = d.service.request(dict(action="status"))
                assert d.job != previous and status["phase"] == phase, (status["phase"], d.message.text())
                return status["result"]

            def select(path):
                w.table.setCurrentCell(next(i for i, row in enumerate(w.items) if row["name"] == path.name), 0)
                d.archive.click()

            select(one)
            assert d.entries[0][0] == "ids"
            run(d.preview)
            d.factor.button(4).click()
            assert not d.generate.isEnabled()
            d.bands.setText("۳، ۲، ۱")
            run(d.preview)
            product = run(d.generate)
            with rasterio.open(one) as ds, rasterio.open(Path(product["path"])/"resolution.tif") as out:
                np.testing.assert_array_equal(out.read()[:, ::4, ::4], ds.read())
                np.testing.assert_array_equal(out.read_masks()[:, ::4, ::4], ds.read_masks())
                assert ds.bounds == out.bounds
            d.bands.clear()
            d.mode.setCurrentIndex(d.mode.findData("multi"))
            select(two)
            run(d.preview, "failed")
            assert "تأیید" in d.message.text()
            d.confirm.click()
            run(d.preview)
            assert run(d.generate)["multiple_pct"] > 75
            d.mode.setCurrentIndex(d.mode.findData("ai"))
            d.gpu.setChecked(True)
            d.factor.button(2).click()
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(nasa or one), "")):
                d.browse.click()
            d.delivery.setCurrentIndex(d.delivery.findData("jp2"))
            result = run(d.preview)
            assert result["model"]["model"] == "FSRCNN_x2"
            assert not d.canvas.after.isNull() and d.generate.isEnabled()
            assert "نامعلوم" in d.report.toPlainText()
            d.wipe.setFocus()
            QTest.keyClick(d.wipe, Qt.Key_Right)
            assert d.wipe.value() == 51
            QTest.mouseClick(d.canvas, Qt.LeftButton, Qt.NoModifier, d.canvas.rect().center())
            assert 48 <= d.wipe.value() <= 52
            if capture:
                d.resize(1170, 770)
                QApplication.processEvents()
                d.grab().save(str(capture))
            result = run(d.generate)
            assert result["extra"]["lossless"] and result["extra"]["grid_and_mask_verified"]
            if nasa:
                with rasterio.open(Path(result["path"])/"resolution.tif") as out:
                    rmse = float(np.sqrt(np.mean((out.read().astype(float)-reference)**2)))
                print(f"NASA vegetation UI 2x, held-out display RMSE {rmse:.5f}/255")
            d.delivery.setCurrentIndex(d.delivery.findData("ecw"))
            if not d.formats["ecw_write"]:
                assert not d.preview.isEnabled() and "ECW" in d.help.text()
            d.close()
            w.activateWindow()
            wait(w.isActiveWindow)
            QTest.keyClick(w, Qt.Key_R, Qt.ControlModifier | Qt.ShiftModifier)
            wait(d.isVisible)
        finally:
            w.close()
        assert {p: digest(p) for p in source.iterdir()} == original
        print("PASS Qt resolution, catalog + local selection, science, multi, AI, slider, JP2, unchanged sources")


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    smoke(Path(sys.argv[1]) if len(sys.argv)>1 else None)
