"""Open a populated catalog without opening catalog rasters. No source data."""

import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rasterio
from PySide6.QtWidgets import QApplication
from desktop_smoke import assert_only_basemap
from bank.desktop import Window, style, catalog


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        w = Window(path)
        w.close()
        with catalog.connection(w.db) as db:
            db.execute("INSERT INTO roots(id,path) VALUES (1,'synthetic')")
            db.executescript("""
                WITH RECURSIVE seq(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM seq WHERE i<99999),
                coords AS (SELECT i, (i%500)*0.72-179.64 x, (i/500)*0.9-89.55 y FROM seq)
                INSERT INTO images (root_id, path, name, lon, lat, west, south, east, north, favorite, crs, geo_state, outline)
                SELECT 1, i||'.tif', i||'.tif', x,y,x-.01,y-.01,x+.01,y+.01,i%2,'EPSG:4326','native',
                printf('{"type":"Polygon","coordinates":[[[%f,%f],[%f,%f],[%f,%f],[%f,%f],[%f,%f]]]}',
                   x-.01,y-.01,x+.01,y-.01,x+.01,y+.01,x-.01,y+.01,x-.01,y-.01) FROM coords;
            """)
        with patch("rasterio.open", wraps=rasterio.open) as reader:
            t = time.monotonic()
            w = Window(path)
            w.show()
            while not w.map.base or not w.items:
                app.processEvents()
                time.sleep(0.01)
                assert time.monotonic() - t < 15
            assert len(w.items) == 24 and sum(i["count"] for i in w.map.markers) == 100000
            print(
                "100k catalog, first native page and world markers (s)", round(time.monotonic() - t, 3)
            )
            w.filter.setCurrentIndex(1)
            w.query(2084)
            while w.page != 2084:
                app.processEvents()
                time.sleep(0.01)
                assert time.monotonic() - t < 20
            assert len(w.items) == 8 and all(i["favorite"] for i in w.items)
            w.close()
            assert_only_basemap(reader)
            print("PASS last favorites page, no catalog TIFF access")
