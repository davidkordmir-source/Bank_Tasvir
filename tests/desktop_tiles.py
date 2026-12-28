"""Exercise z/x/y storage direction through real map widgets and rendered Qt pixels."""
from pathlib import Path
import tempfile
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QTimer

from bank.native_basemap import TileOptions
from desktop_smoke import QApplication, QFileDialog, QInputDialog, Window, style, wait
from tile_fixtures import PIXELS, tree, mb, gpkg, pm


def exercise(root):
    xyz = tree(root/"کرهٔ سبز", "xyz", "JPEG")
    tms = tree(root/"کاشی جنگل", "tms", "WEBP", 512, meta=True)
    pack = gpkg(root/"land.gpkg", names=("wetland", "fields"))
    w = Window(root)
    try:
        w.show()
        w.show_tab(1)
        w.resize(1366, 768)
        m = w.map
        w.toggle_boundary("countries",False)
        w.toggle_boundary("provinces",False)
        wait(lambda: m.base and "NASA" in w.credit.text())
        w.reduce_motion(True)

        def verify(path, prev, inverted=False):
            wait(lambda: w.source_btn.isEnabled() and path.name in w.credit.text() and m.base[0] is not prev)
            assert "EPSG" in w.source_note.text()
            for y, lat in enumerate((33, -33)):
                for x, lon in enumerate((-55, 55)):
                    p = m.xy(lon, lat)*m.base[0].devicePixelRatioF()
                    color = m.base[0].pixelColor(round(p.x()), round(p.y())).getRgb()[:3]
                    np.testing.assert_allclose(color, PIXELS[1-y if inverted else y][x], atol=5)

        original = TileOptions.exec

        def pick(path, code, auto=False, inverted=False):
            prev = m.base[0]
            choices = []
            def set_scheme(dialog):
                def change():
                    key = "auto" if auto and not choices else code
                    choices.append(key)
                    dialog.scheme.setCurrentIndex(dialog.scheme.findData(key))
                    dialog.confirm.click()
                QTimer.singleShot(20, change)
                return original(dialog)
            with (patch.object(QFileDialog,"getExistingDirectory",return_value=str(path)),
                  patch.object(TileOptions,"exec",set_scheme)):
                w.tile_folder_btn.click()
                verify(path, prev, inverted)
            return choices

        assert pick(xyz,"xyz",True) == ["auto","xyz"]
        assert pick(xyz,"tms",inverted=True) == ["tms"]
        assert pick(tms,"tms",True) == ["auto"]
        assert m.basemap.info()["tile_size"] == 512
        for path in (pack, mb(root/"raster.mbtiles"), pm(root/"nature.pmtiles")):
            before = m.base[0]
            def accept(dialog):
                QTimer.singleShot(15, dialog.confirm.click)
                return original(dialog)
            with (patch.object(QFileDialog, "getOpenFileName", return_value=(str(path),"")),
                  patch.object(QInputDialog, "getItem", return_value=("fields",True)),
                  patch.object(TileOptions,"exec",accept)):
                w.choose_basemap()
                verify(path, before)
            if path == pack:
                assert m.basemap.info()["layer"] == "fields"
        w.close()
        w = Window(root)
        w.show()
        wait(lambda: "nature.pmtiles" in w.credit.text())
        w.select_basemap("")
        wait(lambda: w.source_btn.isEnabled() and "NASA" in w.credit.text())
    finally:
        w.close()
    print("PASS Qt map picker, ambiguous and inverted rows, 512 TMS, GeoPackage layer, MBTiles, raster PMTiles, restart, NASA")


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect", side_effect=AssertionError("network")):
        exercise(Path(tmp))
