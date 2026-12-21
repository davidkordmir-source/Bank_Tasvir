"""Exercise the real desktop widgets on a 1366 x 768 physical surface."""

from desktop_smoke import (
    QApplication,
    Path,
    Window,
    style,
    wait,
    Image,
    np,
    rasterio,
    from_bounds,
    tempfile,
    socket,
    patch,
)
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from bank.desktop import Difference, Photo
from threading import Event
from hashlib import sha256
import sys


def examples(folder):
    folder.mkdir()
    sheet = np.array(Image.open("bank/data/examples.png").convert("RGB"))
    sites = [
        (52, 36),
        (52.4, 35.8),
        (44, 33),
        (55, 30),
        (50, 28),
        (39, 36),
        (58, 34),
        (53, 40),
        (43, 29),
        (60, 28),
        (49, 39),
        (36, 33),
    ]
    names = "البرز زاگرس دجله کویر ساحل فرات دشت خزر رودخانه دریاچه جنگل دره".split()
    for i, ((x, y), name) in enumerate(zip(sites, names)):
        a, b = divmod(i, 3)
        rgb = sheet[a * 313 + 8 : a * 313 + 306, b * 418 + 8 : b * 418 + 410]
        with rasterio.open(
            folder / (name + ".tif"),
            "w",
            driver="GTiff",
            width=402,
            height=298,
            count=3,
            dtype="uint8",
            crs="EPSG:4326",
            transform=from_bounds(x - 1.4, y - 0.95, x + 1.4, y + 0.95, 402, 298),
        ) as ds:
            ds.update_tags(DATE_ACQUIRED=f"2025-{12 - i:02}-15")
            ds.write(rgb.transpose(2, 0, 1))


def capture(w, name):
    if "--capture" in sys.argv:
        assert w.grab().save(f"docs/themes/{name}.png")


def run(root):
    folder = root / "samples"
    examples(folder)

    def snapshot():
        return {p.name: sha256(p.read_bytes()).digest() for p in folder.iterdir()}

    before = snapshot()
    w = Window(root)
    dpr = w.devicePixelRatioF()
    w.resize(round(1366 / dpr), round(768 / dpr))
    w.show()
    try:
        wait(lambda: w.map.base)
        if "--old" not in sys.argv:
            assert w.panel.isHidden() and not w.gallery.isVisible()
            w.panel_button.click()
            wait(lambda: w.start_folder.isVisible())
            if dpr == 1:
                capture(w, "empty")
        w.scan(str(folder))
        wait(lambda: len(w.items) == 12)
        w.star()
        wait(lambda: w.items[0]["favorite"])
        w.map.center = (49, 34)
        w.map.scale = 26 / dpr
        w.map.refresh()
        wait(lambda: w.map.base[1] == (49, 34))
        QTest.qWait(250)
        if "--old" in sys.argv:
            capture(w, "before")
            return

        def press(key, mods=Qt.ControlModifier):
            QTest.keyClick(w.focusWidget() or w, key, mods)
            QApplication.processEvents()

        w.activateWindow()
        wait(lambda: w.isActiveWindow())
        wait(lambda: not w.activity.isVisible())
        assert not w.gallery.cache and not w.gallery.isVisible()
        assert abs(w.width() * dpr - 1366) < 1 and abs(w.height() * dpr - 768) < 1
        assert w.panel.x() > w.map.x() and w.map.width() > w.width() * 0.6
        for button in w.findChildren(QPushButton):
            if button.isVisible():
                assert button.parentWidget().rect().contains(button.geometry()), button.text()
                if button.text():
                    assert button.width() >= button.fontMetrics().horizontalAdvance(
                        button.text()
                    ) + (24 if not button.icon().isNull() else 0), button.text()
        print(
            "DPR",
            dpr,
            "window",
            w.size(),
            "map",
            w.map.size(),
            "min",
            w.minimumSizeHint(),
            flush=True,
        )
        if dpr == 1:
            capture(w, "map")
        press(Qt.Key_F)
        assert w.search.hasFocus()
        press(Qt.Key_Tab, Qt.NoModifier)
        assert not w.search.hasFocus() and w.focusWidget().isVisible()
        press(Qt.Key_2, Qt.AltModifier)
        assert w.stack.currentIndex() == 1
        press(Qt.Key_1, Qt.AltModifier)
        assert w.stack.currentIndex() == 0
        started, stopped = Event(), Event()

        def blocked(row, event):
            started.set()
            if event.wait(3):
                stopped.set()

        with patch("bank.native_gallery.preview", side_effect=blocked):
            press(Qt.Key_G)
            wait(started.is_set)
            press(Qt.Key_G)
            wait(stopped.is_set)
        assert not w.gallery.cache
        press(Qt.Key_G)

        def visible():
            return [
                i
                for i in range(w.gallery.count())
                if w.gallery.viewport()
                .rect()
                .intersects(w.gallery.visualItemRect(w.gallery.item(i)))
            ]

        wait(
            lambda: (
                len(w.gallery.cache) == len(visible()) and w.map.base[0].height() == w.map.height()
            )
        )
        assert 2 < len(w.gallery.cache) < 12 and all(
            not isinstance(v, str) for v in w.gallery.cache.values()
        )
        print("visible previews", len(w.gallery.cache), "of", len(w.items), flush=True)
        if dpr == 1:
            capture(w, "gallery")
        if dpr == 1.5:
            capture(w, "compact")
        press(Qt.Key_Left, Qt.NoModifier)
        assert w.gallery.currentRow() == w.table.currentRow() == 1
        press(Qt.Key_Space)
        assert w.pair == [w.items[1]["id"]]
        w.table.setCurrentCell(
            next(
                i
                for i, r in enumerate(w.items)
                if r["name"] in ("البرز.tif", "زاگرس.tif") and i != 1
            ),
            0,
        )
        press(Qt.Key_Space)
        assert w.gallery.currentRow() == w.table.currentRow() and len(w.pair) == 2
        w.map.fit((37, 26, 61, 42))
        from shapely import box

        w.set_region(box(42, 30, 54, 38))
        wait(lambda: w.items and "coverage" in w.items[0])
        press(Qt.Key_3, Qt.AltModifier)
        assert w.stack.currentIndex() == 2
        w.measure()
        wait(lambda: "معتبر برآوردی" in w.report.toPlainText())
        wait(lambda: not w.activity.isVisible())
        if dpr == 1:
            capture(w, "tools")
        view = Photo(w, w.row(), True)
        view.show()
        wait(lambda: view.info and view.keys and all(k in view.cache for k in view.keys))
        diff = Difference(
            w,
            [w.row(r["id"]) for r in w.items if r["name"] in ("البرز.tif", "زاگرس.tif")],
            w.region,
        )
        diff.show()
        wait(lambda: diff.images)
        for dialog in (view, diff):
            print(type(dialog).__name__, dialog.size(), dialog.minimumSizeHint(), flush=True)
            assert dialog.width() <= w.width() and dialog.height() <= w.height() - 28
            dialog.close()
        w.activateWindow()
        wait(lambda: w.isActiveWindow())
        previous = w.map.width()
        center, scale = w.map.center, w.map.scale
        press(Qt.Key_B)
        wait(lambda: w.map.width() == previous and w.map.base[0].width() == w.map.width())
        assert not w.panel.isVisible() and w.map.center == center and w.map.scale == scale
        assert w.region is not None
        w.gallery.horizontalScrollBar().setValue(w.gallery.horizontalScrollBar().maximum())
        wait(lambda: any(k[0] == w.items[-1]["id"] for k in w.gallery.cache))
        w.close()
        w = Window(root)
        w.show()
        wait(lambda: w.items and w.map.base)
        assert w.panel.isHidden() and w.gallery.isVisible() and w.items[0]["favorite"]
        w.panel_button.click()
        w.film.click()
        assert w.panel.isVisible() and not w.gallery.isVisible()
        w.search.setText("absent")
        wait(lambda: not w.items and w.empty.isVisible())
        assert not w.inspector.isVisible()
        assert snapshot() == before
        print(
            "PASS keyboard, cancellation, preview bounds, tabs, panel, selection, restart, empty results, originals"
        )
    finally:
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.object(socket.socket, "connect", side_effect=AssertionError("offline")) as network,
    ):
        run(Path(temp))
        network.assert_not_called()
