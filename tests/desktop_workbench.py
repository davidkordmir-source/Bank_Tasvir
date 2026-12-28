"""Exercise the actual workbench, named layouts, on-disk recovery and restart."""
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

from PySide6.QtWidgets import QMessageBox
from desktop_smoke import QApplication, QInputDialog, Window, wait, style
from test_catalog import make_tiff
from bank import catalog


def exercise(root):
    folder = root/"آرشیو"
    folder.mkdir()
    for i in range(25):
        make_tiff(folder/f"scene-{i:02}.tif",10+i*.1,15)
    window = Window(root)
    try:
        window.show()
        window.scanner.start(folder)
        wait(lambda: window.scanner.snapshot()["phase"]=="done")
        window.workbench_btn.click()
        wb = window.workbench
        wait(lambda: wb.selected and wb.results.count()==24)
        wb.next.click()
        wait(lambda: wb.page==2 and wb.results.count()==1)
        wb.query.setText("scene-03")
        wait(lambda: wb.selected and wb.selected["name"]=="scene-03.tif")
        wb.shortcuts["calculator"].click()
        wait(lambda: wb.calculator.isVisible() and wb.calculator.data)
        dock = wb.docks["calculator"]
        dock.setFloating(True)
        wait(dock.isFloating)
        with patch.object(QInputDialog,"getText",return_value=("جدا",True)):
            wb.save_layout()
        wb.reset()
        wait(lambda: not dock.isFloating())
        wb.restore_layout(2)
        wait(dock.isFloating)
        wb.reset(True)
        wait(lambda: not dock.isFloating() and wb.mosaic.isVisible() and wb.calculator.isVisible())
        wb.reset()
        wb.shortcuts["backup"].click()
        panel = wb.backup
        wait(lambda: panel.data and len(panel.data["scans"])==1)
        with patch.object(QInputDialog,"getText",return_value=("آزمون محلی",True)):
            panel.create.click()
        wait(lambda: panel.copies.count()==1 and panel.recover.isEnabled())
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            panel.recover.click()
        wait(lambda: panel.data["pending"])
        wb.close()
        wait(lambda: window.workbench is None)
    finally:
        window.close()
        QApplication.processEvents()
    window = Window(root)
    try:
        window.show()
        window.open_workbench()
        wb = window.workbench
        assert "جدا" in wb.saved
        assert window.scanner.progress()[0]["phase"]=="paused"
        with catalog.connection(window.db) as db:
            assert catalog.results(db,{})["count"]==0
        wb.show_panel("backup")
        wait(lambda: wb.backup.toggle.isEnabled())
        wb.backup.toggle.click()
        wait(lambda: wb.results.count()==24)
        assert len(list(folder.glob("*.tif")))==25
    finally:
        window.close()
        QApplication.processEvents()


if __name__=="__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as working, patch.object(socket.socket,"connect",
            side_effect=AssertionError("unexpected network connection")) as network:
        exercise(Path(working))
        network.assert_not_called()
    print("PASS Qt workbench search, paging, floating and split layouts, backup, restore, reconnect, offline")
