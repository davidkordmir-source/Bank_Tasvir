"""Drive the Qt archive menus with disposable fixtures. Never invoke an OS file mutation."""
import json
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QMessageBox

from desktop_smoke import QApplication, QFileDialog, Window, style, wait
from test_regions import image, INNER
from bank import archive_actions, catalog
from bank.native_archive import Decision, Report, save_report
from bank.native_sources import SourcesDialog


def after_open(kind, fn, match=lambda widget: True):
    """Drive nested Qt event loops, surfacing assertion failures to this test."""
    done = []

    def drive():
        widget = QApplication.activePopupWidget() if kind is QMenu else QApplication.activeModalWidget()
        if not isinstance(widget, kind) or not match(widget):
            QTimer.singleShot(20, drive)
            return
        try:
            fn(widget)
            done.append(None)
        except Exception as exc:
            done.append(exc)
            widget.close()

    QTimer.singleShot(25, drive)

    def verify():
        wait(lambda: done)
        if done[0]:
            raise done[0]

    return verify


def context(widget, pos, caption):
    entries = []

    def choose(menu):
        entries.extend(a.text() for a in menu.actions() if not a.isSeparator())
        action = next(a for a in menu.actions() if a.text() == caption)
        assert action.isEnabled()
        QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())

    check = after_open(QMenu, choose)
    viewport = widget.viewport()
    event = QContextMenuEvent(QContextMenuEvent.Mouse, pos, viewport.mapToGlobal(pos))
    QApplication.sendEvent(viewport, event)
    check()
    return entries


def decision(value, path, default):
    def choose(dialog):
        assert dialog.buttons[default].isDefault()
        dialog.path.selectAll()
        assert dialog.path.createMimeDataFromSelection().text() == str(path)
        dialog.path.moveCursor(QTextCursor.Start)
        if "--capture" in sys.argv:
            dialog.grab().save("/tmp/qt19-" + value + ".png")
        if value == default:
            QTest.keyClick(dialog, Qt.Key_Enter)
        else:
            dialog.buttons[value].click()
    return after_open(Decision, choose, lambda dlg: value in dlg.buttons and ("hide" in dlg.buttons) == (default == "hide"))


def exercise(root):
    folder = root / "آرشیو محلیِ تصویرها"
    folder.mkdir()
    original = folder / "با مرجع.tif"
    missing = folder / "بدون‌مرجع.tif"
    broken = folder / "ناقص.tif"
    image(original, INNER)
    image(missing, None)
    broken.write_bytes(b"partial")
    originals = {path: path.read_bytes() for path in folder.iterdir()}
    window = Window(root)

    def view(name, count):
        index = window.filter.findData(name)
        assert index >= 0
        window.filter.setCurrentIndex(index)
        window.filter.activated.emit(index)
        wait(lambda: window.filter.currentData() == name and len(window.items) == count
             and window.search_job.future.done())
        QApplication.processEvents()

    def gallery(caption):
        return context(window.gallery, window.gallery.visualItemRect(window.gallery.currentItem()).center(), caption)

    def listing(caption):
        return context(window.table, window.table.visualItemRect(window.table.currentItem()).center(), caption)

    try:
        window.show()
        window.show_tab(0)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)):
            window.folder()
        wait(lambda: len(window.items) == 3 and not window.poll.isActive())
        window.film.click()
        wait(lambda: window.gallery.isVisible())
        # Preserve a pre-upgrade manual point as metadata only.
        identifier = next(i["id"] for i in window.items if i["path"] == str(missing))
        with catalog.connection(window.db) as db:
            catalog.set_location(db, window.atlas, identifier, 44.55, 33.55)
        view("missing", 1)
        assert window.row()["manual"] and window.row()["id"] == identifier
        assert window.focus is None and window.map.selected is None
        assert not window.locator.isEnabled() and not window.comparison.isEnabled()
        window.image_mode(True)
        assert window.map.source_row is None
        with patch.object(archive_actions, "_reveal") as explorer:
            gallery("نمایش فایل در پوشه")
            wait(lambda: not window.archive.pending)
            explorer.assert_called_once_with(missing)
        print("PASS Qt filmstrip reveal using verified path, legacy point excluded", flush=True)

        view("failed", 1)
        wait(lambda: window.items and window.items[0]["path"] == str(broken))
        destination = root / "گزارش.json"

        def report(dialog):
            assert dialog.report["code"] == "malformed"
            long_name = Report(window, {**dialog.report, "name": "W" * 248 + ".tif"})
            assert long_name.minimumSizeHint().width() < 750
            long_name.deleteLater()
            if "--capture" in sys.argv:
                dialog.grab().save("/tmp/qt19-report.png")
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
                dialog.export.click()
            record = json.loads(destination.read_text("utf-8"))
            assert "name" not in record and str(folder) not in destination.read_text("utf-8")
            assert record["reason"] and record["advice"] and record["checked_at"]
            for forbidden in (original, destination):
                try:
                    save_report(dialog.report, forbidden)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Overwrote file during report export")
            dialog.accept()

        check = after_open(Report, report)
        listing("گزارش بررسی و خطا…")
        check()
        print("PASS Qt list diagnostics, JSON privacy and no overwrite", flush=True)

        view("missing", 1)
        wait(lambda: window.items and window.items[0]["id"] == identifier)
        check = decision("cancel", missing, "hide")
        listing("حذف یا پنهان‌کردن…")
        check()
        assert not window.archive.pending and not window.row()["hidden"]
        with patch.object(archive_actions.windows_recycle, "available"), patch.object(
                archive_actions.windows_recycle, "move", side_effect=PermissionError) as move:
            for answer in ("cancel", "recycle"):
                check = decision("prepare_recycle", missing, "hide")
                confirm = decision(answer, missing, "cancel")
                if answer == "recycle":
                    error = after_open(QMessageBox, lambda dlg: dlg.accept())
                gallery("حذف یا پنهان‌کردن…")
                check()
                confirm()
                if answer == "recycle":
                    error()
                    move.assert_called_once()
                else:
                    move.assert_not_called()
                assert not window.row()["hidden"] and missing.read_bytes() == originals[missing]
        print("PASS Qt two-step cancellation, simulated permission failure, unchanged original", flush=True)

        # A stale popup must never act on the replacement file with the same name.
        with patch("bank.native_archive.warn") as warning, patch.object(archive_actions, "request") as service:
            window.archive.run(window, {**window.items[0], "file_key": "old"}, "reveal")
            warning.assert_called_once()
            service.assert_not_called()
        window.favorite.click()
        wait(lambda: window.items and window.items[0]["favorite"])
        check = decision("hide", missing, "hide")
        gallery("حذف یا پنهان‌کردن…")
        check()
        wait(lambda: not window.items and not window.archive.pending)
        window.scan(str(folder))
        wait(lambda: not window.poll.isActive() and not window.items)
        view("all", 2)
        assert all(i["id"] != identifier for i in window.items)
        window.studio_btn.click()
        studio = window.studio
        wait(lambda: studio.state and studio.item)
        studio.queue("hidden")
        wait(lambda: studio.item and studio.item["id"] == identifier)
        assert studio.state["counts"]["hidden"] == 1
        assert not studio.inspector.globe.isEnabled()
        studio.detach_btn.click()
        wait(lambda: studio.linked and studio.linked.preview.photos)
        assert not studio.linked.projected.isEnabled() and studio.linked.map.source_row is None
        studio.detach_btn.click()
        point = QPoint(studio.grid.viewport().width() - 34, 25)
        entries = context(studio.grid, point, "بازگرداندن به آرشیو")
        assert "نمایش فایل در پوشه" not in entries and not any("حذف" in x for x in entries)
        wait(lambda: not studio.grid.count and not studio.state["counts"]["hidden"])
        studio.close()
        wait(lambda: len(window.items) == 3)
        assert window.row(identifier)["favorite"]
        print("PASS Qt hide, rescan, independent preview, Studio restore and favorite", flush=True)

        index = next(i for i, row in enumerate(window.items) if row["path"] == str(original))
        window.table.setCurrentCell(index, 0)
        window.image_mode(True)
        wait(lambda: window.map.source_row and window.map.raster_ready)
        check = decision("hide", original, "hide")
        listing("حذف یا پنهان‌کردن…")
        check()
        wait(lambda: len(window.items) == 2 and window.map.source_row is None)
        view("hidden", 1)
        assert not window.map.selected and not window.focus and not window.locator.isEnabled()
        listing("بازگرداندن به آرشیو")
        wait(lambda: not window.items)
        view("all", 3)
        print("PASS Qt hiding projected raster clears map and suppresses marker", flush=True)

        panel = SourcesDialog(window)
        panel.show()
        wait(lambda: panel.table.rowCount() == 1)
        for action in ("cancel", "remove"):
            confirm = decision(action, folder, "cancel")
            panel.table.cellWidget(0, 4).click()
            confirm()
            if action == "cancel":
                assert panel.table.rowCount() == 1
        wait(lambda: not panel.busy and not panel.table.rowCount() and not window.items)
        panel.paths.setPlainText(str(folder))
        panel.add.click()
        wait(lambda: not panel.busy and panel.table.rowCount() == 1 and len(window.items) == 3)
        panel.accept()
        assert window.row(identifier)["favorite"]
        assert {path: path.read_bytes() for path in folder.iterdir()} == originals
        print("PASS Qt source removal, re-add, metadata and byte preservation", flush=True)
    finally:
        window.close()
        QApplication.processEvents()


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket, "connect",
            side_effect=AssertionError("network")) as network:
        exercise(Path(tmp))
        network.assert_not_called()
