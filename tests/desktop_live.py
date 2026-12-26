"""Drive the desktop entry point against a temporary folder, without manual refresh."""

import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from desktop_smoke import QApplication, QFileDialog, Window, wait
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from test_catalog import make_tiff
import desktop


def check(w):
    folder = w.db.parent.parent / "تصاویر"
    folder.mkdir()
    original = folder / "first.tif"
    make_tiff(original, 51.4, 35.7)
    contents = original.read_bytes()
    w.panel_button.click()
    wait(lambda: w.start_folder.isVisible())
    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)):
        w.start_folder.click()
    wait(lambda: len(w.items) == 1 and not w.activity.isVisible())
    identifier = w.row()["id"]
    w.favorite.click()
    wait(lambda: w.items and w.items[0]["favorite"])

    nested = folder / "sub"
    nested.mkdir()
    added = nested / "second.TIFF"
    make_tiff(added, 49.3, 37.2)
    wait(lambda: {r["name"] for r in w.items} == {original.name, added.name})
    assert w.row()["id"] == identifier
    renamed = original.rename(nested / "تهران.tif")
    wait(lambda: {r["name"] for r in w.items} == {renamed.name, added.name})
    assert w.row()["id"] == identifier and w.row()["favorite"]
    assert w.gallery.currentItem().text() == renamed.name
    added.unlink()
    wait(lambda: len(w.items) == w.gallery.count() == 1)

    # Simulate a share disappearing and changing while disconnected.
    away = folder.rename(folder.with_name("disconnected"))
    wait(lambda: w.scanner.snapshot()["offline"])
    assert w.row()["id"] == identifier
    make_tiff(away / "back.tif", 48.5, 34.8)
    away.rename(folder)
    wait(lambda: len(w.items) == 2 and not w.scanner.snapshot()["offline"])
    assert w.row()["id"] == identifier and w.row()["favorite"]

    w.close()
    (folder / "back.tif").unlink()
    make_tiff(folder / "startup.tif", 46.3, 38.1)
    reopened = Window(w.db.parent)
    reopened.show()
    try:
        wait(lambda: {r["name"] for r in reopened.items} == {renamed.name, "startup.tif"})
        assert [r["id"] for r in reopened.items if r["favorite"]] == [identifier]
        assert renamed.read_bytes() == contents
    finally:
        reopened.close()


def run():
    failures = []

    class TestWindow(Window):
        def show(self):
            super().show()
            QTimer.singleShot(0, self.exercise)

        def exercise(self):
            app = QApplication.instance()
            app.setQuitOnLastWindowClosed(False)
            try:
                check(self)
            except Exception as error:
                failures.append(error)
            finally:
                if self.isVisible():
                    self.close()
                app.quit()

    with (
        tempfile.TemporaryDirectory() as root,
        patch.dict(os.environ, LOCALAPPDATA=root),
        patch("bank.desktop.Window", TestWindow),
        patch.object(QMessageBox, "warning") as warning,
        patch.object(sys, "excepthook", sys.excepthook),
        patch.object(sys, "stdout", sys.stdout),
        patch.object(sys, "stderr", sys.stderr),
    ):
        status = desktop.main()
        if failures:
            raise failures[0]
        warning.assert_not_called()
        assert status == 0
    print("PASS desktop live add, rename, favorite, removal, reconnection and restart")


if __name__ == "__main__":
    run()
