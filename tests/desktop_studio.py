"""Run the real desktop Studio and viewer with QT_QPA_PLATFORM=offscreen."""
from pathlib import Path
import socket
import tempfile
import time
from unittest.mock import patch

from desktop_smoke import QApplication, QFileDialog, QInputDialog, Window, Photo, style
from test_regions import populate, tag, image, INNER
from PySide6.QtCore import Qt, QTimer, QRect
from PySide6.QtTest import QTest

from bank.native_board import export_html
from bank.native_display import safe_rect
from bank.native_gallery import key


def wait(check):
    end = time.monotonic() + 55
    while not check():
        assert time.monotonic() < end, "Qt Studio timeout"
        QApplication.processEvents()
        time.sleep(0.015)
    QApplication.processEvents()


def exercise(root):
    folder = root / "scenes"
    populate(folder)
    for i in range(7, 30):
        path = folder / f"Tile-{i:03}.tif"
        image(path, INNER)
        tag(path, SENSOR_ID="SAMPLE", DATE_ACQUIRED=f"2024-01-{i:02}")
    first = folder / "Scene-2020.tif"
    original = first.read_bytes()
    w = Window(root)
    try:
        w.show()
        wait(lambda: w.map.base)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)):
            w.folder()
        wait(lambda: len(w.items) == 24)
        w.studio_btn.click()
        s = w.studio
        wait(lambda: s.state and s.item and s.grid.count == 34)
        assert s.health.sources.rowCount() == 1
        assert s.state["counts"]["missing"] == 1 and s.state["counts"]["failed"] == 1
        QTest.keyClick(s.grid, Qt.Key_End)
        wait(lambda: s.item and s.grid.current == 33)
        assert len(s.grid.pages) <= s.grid.MAX_PAGES
        s.queue("missing")
        wait(lambda: s.item and s.item["geo_state"] == "missing" and key(s.item) in s.grid.thumbs)
        assert s.inspector.native.isEnabled() and not s.inspector.globe.isEnabled()
        assert not isinstance(s.grid.thumbs[key(s.item)], str)
        opened = []

        def confirm_original():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, Photo) and dialog.info and dialog.scale == 1:
                opened.append(dialog.row["id"])
                dialog.reject()
            else:
                QTimer.singleShot(30, confirm_original)

        QTimer.singleShot(50, confirm_original)
        QTimer.singleShot(60000, lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
        s.inspector.native.click()
        assert opened == [s.item["id"]]
        s.inspector.review.click()
        wait(lambda: s.item and s.item["reviewed"])
        s.switch(s.GALLERY)
        s.restore(dict(sensor="SAMPLE", acquired_from="2024-01-26", max_resolution="10000"))
        wait(lambda: s.grid.count == 4 and s.item)
        assert s.inspector.values["sensor"].text() == "SAMPLE"
        with patch.object(QInputDialog, "getText", return_value=("منطقهٔ من", True)):
            s.save_filter.click()
        wait(lambda: s.state["collections"])
        s.reset()
        wait(lambda: s.grid.count == 34)
        s.load_collection(s.state["collections"][0])
        wait(lambda: s.grid.count == 4)
        with patch("bank.native_studio.warn") as warning:
            s.load_collection({"id": 404, "name": "پاک شده", "filters": {"project": "district:404:gone"}})
            warning.assert_called_once()
        assert s.params()["sensor"] == "SAMPLE" and s.collection["id"] != 404
        fresh = folder / "Fresh.tif"
        image(fresh, INNER)
        tag(fresh, SENSOR_ID="SAMPLE", DATE_ACQUIRED="2024-02-10")
        wait(lambda: s.grid.count == 5 and s.item)
        fresh.unlink()
        wait(lambda: s.grid.count == 4 and s.item)
        s.switch(s.TIME)
        wait(lambda: s.item and s.stage.photos)
        assert s.item["acquired"] == "2024-01-26"
        s.inspector.pin.click()
        wait(lambda: len(s.state["board"]) == 1)
        s.reference.click()
        s.next.click()
        wait(lambda: len(s.stage.photos) == 2)
        s.swipe.setValue(27)
        assert s.stage.split == 27
        s.detach_btn.click()
        wait(lambda: s.linked and s.linked.map.raster_ready)
        s.next.click()
        wait(lambda: s.linked.map.raster_ready and s.linked.map.source_row["id"] == s.item["id"])
        s.linked.projected.click()
        wait(lambda: s.linked.preview.photos)
        s.linked.relocate()
        assert QApplication.primaryScreen().availableGeometry().contains(s.linked.geometry().center())
        s.detach_btn.click()
        assert s.linked is None
        s.inspector.pin.click()
        wait(lambda: len(s.state["board"]) == 2)
        s.tabs[s.BOARD].click()
        wait(lambda: s.board.stage.photos)
        s.board.note.setPlainText("یادداشت محلی <script>")
        with patch.object(QInputDialog, "getText", return_value=("دامنه", True)):
            QTest.mouseClick(s.board.stage, Qt.LeftButton, pos=s.board.stage.target().center())
        s.board.list.setCurrentRow(1)
        wait(lambda: s.state["board"][0]["marks"])
        report = root / "report.html"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(report), "")):
            s.board.export_button.click()
            wait(lambda: not s.board.exporting)
        doc = report.read_text("utf8")
        assert "دامنه" in doc and "&lt;script&gt;" in doc and "data:image/jpeg" in doc
        for forbidden in (first, report):
            try:
                export_html(w.db, forbidden)
            except ValueError:
                continue
            raise AssertionError("A report must never overwrite an existing file.")
        assert first.read_bytes() == original and report.read_text("utf8") == doc
        s.close()
        wait(lambda: w.studio is None)
        w.settings.setValue("studio/gallery", QRect(-99999, -99999, 1500, 950))
        w.studio_btn.click()
        s = w.studio
        wait(lambda: s.state)
        assert QApplication.screenAt(s.geometry().center()) is not None
        assert s.state["board"][0]["note"].startswith("یادداشت")
        assert s.state["counts"]["reviewed"] == 1
        assert safe_rect(QRect(-9999, -9999, 6, 6), s.screen()).left() >= s.screen().availableGeometry().left()
    finally:
        w.close()
        QApplication.processEvents()


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket, "connect",
            side_effect=AssertionError("network")) as network:
        exercise(Path(tmp))
        network.assert_not_called()
    print("PASS Qt Studio virtualization, 1:1, live smart set, review, timeline, linked viewer, board and safe report")
