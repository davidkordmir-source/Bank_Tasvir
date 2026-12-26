"""Synthetic map fixtures. All files are local and all coordinates are asserted."""
import io
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
from PIL import Image
from rasterio.crs import CRS
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from bank.basemap import Basemap, WORLD

BOX = (44., 31., 48., 33.)
RGB = (50, 150, 201)


class MapFiles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = Basemap(self.root)
        self.stop = threading.Event()

    def sample(self):
        picture = self.base.render(BOX, 120, 60, self.stop)
        np.testing.assert_allclose(picture.getpixel((60, 30)), RGB + (255,), atol=4)
        self.assertIsNone(self.base.render((-30, -20, -20, -10), 20, 10, self.stop))

    def test_ordinary_images_require_explicit_location_and_persist(self):
        for fmt in ("png", "jpeg", "webp"):
            with self.subTest(fmt=fmt):
                path = self.root / ("نقشه." + fmt)
                Image.new("RGB", (120, 60), RGB).save(path)
                before = self.base.info()
                with self.assertRaisesRegex(ValueError, "مختصات"):
                    self.base.select(path)
                self.assertEqual(self.base.info(), before)
                self.assertEqual(self.base.select(path, BOX)["bounds"], list(BOX))
                self.base = Basemap(self.root)
                self.sample()
        path.unlink()
        fallback = Basemap(self.root).info()
        self.assertFalse(fallback["custom"])
        self.assertTrue(fallback["error"])
        self.assertTrue(fallback["available"])
        self.assertFalse(self.base.select("")["custom"])

    def test_world_file_pixel_centres_and_projection(self):
        path = self.root / "map.png"
        Image.new("RGB", (40, 20), RGB).save(path)
        path.with_suffix(".pgw").write_text("0.1\n0\n0\n-0.1\n44.05\n32.95\n")
        with self.assertRaises(ValueError):
            self.base.select(path)
        path.with_suffix(".prj").write_text(CRS.from_epsg(4326).to_wkt())
        np.testing.assert_allclose(self.base.select(path)["bounds"], BOX, atol=1e-8)
        self.sample()
        path.with_suffix(".pgw").write_text("1 0 0 0 0 1")
        with self.assertRaises(ValueError):
            self.base.select(path)

    def test_tiff_and_cog_projected_geographic_and_nodata(self):
        for driver, crs in (("GTiff", "EPSG:4326"), ("COG", "EPSG:3857")):
            with self.subTest(driver=driver):
                bounds = transform_bounds("EPSG:4326", crs, *BOX)
                path = self.root / (driver+".tif")
                with rasterio.open(path, "w", driver=driver, crs=crs, width=512, height=256, count=3,
                                   transform=from_bounds(*bounds, 512, 256), nodata=0, dtype="uint8") as ds:
                    data = np.full((256, 512, 3), RGB, dtype="uint8")
                    data[:, :80] = 0
                    ds.write(np.moveaxis(data, 2, 0))
                np.testing.assert_allclose(self.base.select(path)["bounds"], BOX, atol=1e-7)
                self.sample()
                self.assertEqual(self.base.render(BOX, 120, 60, self.stop).getpixel((5, 10))[3], 0)

    def test_jpeg2000_when_supported(self):
        with rasterio.Env() as env:
            if "JP2OpenJPEG" not in env.drivers():
                self.skipTest("GDAL has no JP2 driver")
        path = self.root / "map.jp2"
        with rasterio.open(path, "w", driver="JP2OpenJPEG", width=256, height=128, count=3,
                           crs="EPSG:4326", transform=from_bounds(*BOX, 256, 128), dtype="uint8") as ds:
            ds.write(np.moveaxis(np.full((128, 256, 3), RGB, dtype="uint8"), 2, 0))
        np.testing.assert_allclose(self.base.select(path)["bounds"], BOX, atol=1e-7)
        self.sample()

    def test_mbtiles_tms_and_xyz_polar_cutoff(self):
        for scheme in ("tms", "xyz"):
            path = self.root / (scheme + ".mbtiles")
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""CREATE TABLE metadata(name,value);
                    CREATE TABLE tiles(zoom_level,tile_column,tile_row,tile_data);
                    CREATE UNIQUE INDEX tile_index ON tiles(zoom_level,tile_column,tile_row);""")
                db.executemany("INSERT INTO metadata VALUES(?,?)", [("format", "png"), ("scheme", scheme)])
                for col in range(2):
                    for y in range(2):
                        buf = io.BytesIO()
                        Image.new("RGB", (256, 256), (col*180, y*180, 75)).save(buf, "PNG")
                        db.execute("INSERT INTO tiles VALUES(1,?,?,?)",
                                   (col, y if scheme == "xyz" else 1-y, buf.getvalue()))
                db.commit()
            digest = path.read_bytes()
            self.assertEqual(self.base.select(path)["kind"], "MBTiles")
            out = self.base.render(WORLD, 720, 360, self.stop)
            self.assertEqual(out.getpixel((100, 60)), (0, 0, 75, 255))
            self.assertEqual(out.getpixel((540, 260)), (180, 180, 75, 255))
            self.assertEqual(out.getpixel((100, 0))[3], 0)
            self.assertEqual(path.read_bytes(), digest)
            self.assertFalse(Path(str(path)+"-journal").exists())

    def test_invalid_archives_and_no_sql_views(self):
        for i, schema in enumerate((
            "CREATE VIEW tiles AS SELECT 1 AS zoom_level, x'01' AS tile_data",
            "CREATE TABLE tiles AS SELECT 1 AS zoom_level, x'01' AS tile_data",
            "CREATE TABLE tiles AS SELECT 1 AS zoom_level, zeroblob(4194305) AS tile_data",
        )):
            path = self.root / (str(i) + ".mbtiles")
            with closing(sqlite3.connect(path)) as db:
                db.executescript("CREATE TABLE metadata(name,value);" + schema)
            with self.assertRaises(ValueError):
                self.base.select(path)

    def test_unsafe_input_and_render_limits(self):
        for bad in ("../a.png", "https://example.invalid/a.tif", "/vsicurl/file.tif",
                    "//unconfigured/share/a.tif", "a.vrt", None):
            with self.assertRaises(ValueError), patch("rasterio.open", side_effect=AssertionError):
                self.base.select(bad, BOX)
        for bounds in ((10, 2, 9, 3), (0, 0, 5, float("nan")), (False, 0, 1, 3), ("0", 1, 2, 3)):
            with self.assertRaises(ValueError):
                self.base.select("", bounds)
        path = self.root / "a.tif"
        path.write_text("<VRTDataset/>")
        with self.assertRaises(ValueError):
            self.base.select(path, BOX)
        with self.assertRaises(ValueError):
            self.base.render(WORLD, 4096, 4096, self.stop)
        with self.assertRaises(ValueError):
            self.base.tile(self.base.info()["key"], 99, 0, 0)
        self.stop.set()
        self.assertIsNone(self.base.render(WORLD, 320, 160, self.stop))

    def test_tile_grid_bounds_and_selection_change(self):
        p = self.root / "grid.png"
        Image.new("RGB", (180, 90), RGB).save(p)
        key = self.base.select(p, (0, 0, 180, 90))["key"]
        with Image.open(io.BytesIO(self.base.tile(key, 1, 2, 0))) as image:
            self.assertEqual(image.getpixel((128, 128)), RGB+(255,))
        with Image.open(io.BytesIO(self.base.tile(key, 1, 2, 1))) as image:
            self.assertIsNone(image.getbbox())
        self.base.select("")
        with self.assertRaises(ValueError):
            self.base.tile(key, 1, 2, 0)

    def test_packaged_volumes_render_without_creating_another_copy(self):
        source = self.root / "satellite.tif"
        with rasterio.open(source, "w", driver="GTiff", width=128, height=64, count=3,
                           dtype="uint8", crs="EPSG:4326", transform=from_bounds(*WORLD, 128, 64)) as ds:
            ds.write(np.moveaxis(np.full((64, 128, 3), RGB, dtype="uint8"), 2, 0))
        raw = source.read_bytes()
        source.unlink()
        for i, offset in enumerate(range(0, len(raw), 8000), 1):
            (self.root / f"satellite.tif.{i:03d}").write_bytes(raw[offset:offset+8000])
        with patch("bank.basemap.DATA", self.root):
            base = Basemap(self.root)
            self.assertTrue(base.info()["available"])
            self.assertEqual(base.render(WORLD, 320, 160, self.stop).getpixel((64, 64)), RGB+(255,))
            with self.assertRaises(ValueError):
                base.select(self.root / "satellite.tif.001")
        self.assertFalse(source.exists())
