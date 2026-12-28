"""Offline local raster packages, bounded reads, row order and fail-closed persistence."""
from contextlib import closing
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from pmtiles.tile import Compression
import rasterio
from rasterio.transform import from_bounds

from bank.basemap import Basemap, WORLD
from bank.tiles import MAX_BLOB
from tile_fixtures import PIXELS, tree, mb, gpkg, pm, blob


class TileTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = Basemap(self.root)
        self.stop = threading.Event()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))

    def verify(self, invert=False):
        result = self.base.render((-80, -70, 80, 70), 320, 280, self.stop)
        self.assertIsNotNone(result)
        for y in (0, 1):
            for x in (0, 1):
                np.testing.assert_allclose(result.getpixel((x*160+80, y*140+70)),
                                           PIXELS[1-y if invert else y][x]+(255,), atol=4)

    def test_xyz_tms_each_format_and_persistence(self):
        for scheme in ("xyz", "tms"):
            for fmt, side in (("PNG", 256), ("JPEG", 512), ("WEBP", 256)):
                with self.subTest(scheme=scheme, fmt=fmt):
                    path = tree(self.root/f"زمین {scheme} {fmt}", scheme, fmt, side)
                    before = self.base.info()
                    with self.assertRaisesRegex(ValueError, "XYZ"):
                        self.base.select(path)
                    self.assertEqual(self.base.info(), before)
                    selected = self.base.select(path, scheme=scheme)
                    self.assertEqual(selected["scheme"], scheme)
                    self.assertEqual(selected["tile_size"], side)
                    self.assertEqual(selected["levels"], [1])
                    self.assertEqual(selected["crs"], "EPSG:3857")
                    self.verify()
                    self.base = Basemap(self.root)
                    self.verify()
                    other = self.base.select(path, scheme="xyz" if scheme=="tms" else "tms")
                    self.assertNotEqual(other["key"], selected["key"])
                    self.verify(True)
                    self.assertFalse(self.base.select("")["custom"])

    def test_explicit_metadata_and_bounded_sparse_fallback(self):
        path = tree(self.root/"tms", "tms", meta=True)
        tile = path/"3"/"0"/"0.png"
        tile.parent.mkdir(parents=True)
        tile.write_bytes(blob(1, 0))
        selected = self.base.select(path)
        self.assertEqual(selected["scheme_source"], "metadata")
        self.assertEqual(selected["scheme"], "tms")
        self.assertEqual(selected["levels"], [1, 3])
        self.assertEqual(selected["coverage"], "tiles")
        self.verify()
        with patch("bank.tile_folder.LIMIT", 2):
            self.assertEqual(self.base.select(path)["coverage"], "world-fallback")
        (path/"metadata.json").write_text(json.dumps(dict(crs="EPSG:4326", scheme="xyz")))
        with self.assertRaisesRegex(ValueError, "3857"):
            self.base.select(path, scheme="tms")
        (path/"metadata.json").write_text('{"scheme":"xyz","scheme":"tms"}')
        with self.assertRaises(ValueError):
            self.base.select(path)
        (path/"metadata.json").write_text("{}")
        xml = path/"tilemapresource.xml"
        xml.write_text('<TileMap><SRS>EPSG:3857</SRS><TileSets profile="mercator"/></TileMap>')
        self.assertEqual(self.base.select(path)["scheme"], "tms")
        self.verify()
        xml.write_text('<!DOCTYPE root [<!ENTITY x SYSTEM "file:///x">]><TileMap>&x;</TileMap>')
        with self.assertRaises(ValueError):
            self.base.select(path)

    def test_tilejson_auto_ignores_url_templates(self):
        path = tree(self.root/"مزارع")
        (path/"tilejson.json").write_text('{"tilejson":"3.0.0","tiles":["https://example.invalid/{z}/{x}/{y}"]}')
        config = self.base.select(path)
        self.assertEqual(config["scheme"], "xyz")
        self.verify()
        self.assertIsNone(self.base.render((-180, 86, 180, 89), 300, 10, self.stop))
        self.stop.set()
        self.assertIsNone(self.base.render(WORLD, 200, 200, self.stop))

    def test_entry_budget_and_sparse_high_level_outside_initial_fit(self):
        root = self.root/"sparse"
        (root/"1"/"0").mkdir(parents=True)
        (root/"1"/"0"/"0.png").write_bytes(blob(0,0))
        (root/"3"/"7").mkdir(parents=True)
        (root/"3"/"7"/"7.png").write_bytes(blob(1,1))
        with patch("bank.tile_folder.MAX_ENTRIES", 1), self.assertRaises(ValueError):
            self.base.select(root, scheme="xyz")
        with patch("bank.tile_folder.LIMIT", 1):
            info = self.base.select(root, scheme="xyz")
        self.assertEqual(info["coverage"], "coarsest")
        self.assertEqual(info["bounds"][2], 0)
        region = (145,-84,155,-82)
        self.assertEqual(self.base.render(region, 64, 64, self.stop).getpixel((32,32))[:3], PIXELS[1][1])
        dbfile = mb(self.root/"sparse.mbtiles", "xyz")
        with closing(sqlite3.connect(dbfile)) as db:
            db.execute("DELETE FROM tiles WHERE tile_column!=0 OR tile_row!=0")
            db.execute("INSERT INTO tiles VALUES(3,7,7,?)", (blob(1,1),))
            db.commit()
        self.assertEqual(self.base.select(dbfile)["bounds"][2], 0)
        self.assertEqual(self.base.render(region, 64, 64, self.stop).getpixel((32,32))[:3], PIXELS[1][1])

    def test_mbt_automatic_and_manual(self):
        for scheme in ("xyz", "tms"):
            path = mb(self.root/f"{scheme}.mbtiles", scheme, meta=False)
            raw = path.read_bytes()
            info = self.base.select(path)
            self.assertEqual(info["scheme"], "tms")
            self.assertEqual(info["coverage"], "coarsest")
            self.verify(scheme=="xyz")
            self.base.select(path, scheme=scheme)
            self.verify()
            self.assertEqual(raw, path.read_bytes())
        with closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO metadata VALUES('crs','EPSG:4326')")
            db.commit()
        with self.assertRaisesRegex(ValueError, "3857"):
            self.base.select(path)

    def test_geopackage_layer_3857_and_geographic_4326(self):
        for code in (3857, 4326):
            path = gpkg(self.root/f"{code}.gpkg", names=("پوشش گیاهی", "fields"), epsg=code)
            raw = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "چند لایه"):
                self.base.select(path)
            self.assertEqual(self.base.tile_layers(path), ["fields", "پوشش گیاهی"])
            info = self.base.select(path, layer="پوشش گیاهی")
            self.assertEqual(info["crs"], f"EPSG:{code}")
            self.verify()
            self.base = Basemap(self.root)
            self.assertEqual(self.base.info()["layer"], "پوشش گیاهی")
            self.verify()
            self.assertEqual(raw, path.read_bytes())
            with self.assertRaises(ValueError):
                self.base.select(path, layer="gpkg_contents")
            self.assertEqual(self.base.info(), info)

    def test_gdal_created_geopackage(self):
        path = self.root/"gdal.gpkg"
        data = np.zeros((3, 512, 512), dtype="uint8")
        for y in (0, 1):
            for x in (0, 1):
                data[:, y*256:(y+1)*256, x*256:(x+1)*256] = np.array(PIXELS[y][x])[:, None, None]
        with rasterio.open(path,"w",driver="GPKG",crs="EPSG:4326",width=512,height=512,count=3,
                           dtype="uint8",tile_format="PNG",transform=from_bounds(-85,-85,85,85,512,512)) as ds:
            ds.write(data)
        self.assertEqual(self.base.select(path)["kind"], "GeoPackage")
        self.verify()

    def test_invalid_or_untrusted_sqlite_and_folder(self):
        for i, script in enumerate((
            "UPDATE gpkg_tile_matrix SET pixel_y_size=7",
            "UPDATE gpkg_spatial_ref_sys SET organization_coordsys_id=99999",
            "ALTER TABLE land RENAME TO removed; CREATE VIEW land AS SELECT * FROM removed",
            "UPDATE gpkg_contents SET table_name='invalid; select'",
            "UPDATE land SET tile_data=zeroblob(4194305)",
            "PRAGMA application_id=0",
        )):
            path = gpkg(self.root/f"bad{i}.gpkg")
            with closing(sqlite3.connect(path)) as db:
                db.executescript(script)
            with self.assertRaises(ValueError):
                self.base.select(path)
        for value in ("https://example.invalid/tiles", "//host/share", "../maps", "/vsicurl/tiles"):
            with self.assertRaises(ValueError):
                self.base.select(value, scheme="xyz")

    def test_pmtiles_v3_gzip_plain_and_bad_header(self):
        for fmt in ("PNG","JPEG","WEBP"):
            for compress in (Compression.NONE, Compression.GZIP):
                path = pm(self.root/f"{fmt}{compress.value}.pmtiles", fmt, compress)
                raw = path.read_bytes()
                info = self.base.select(path)
                self.assertEqual(info["scheme"], "xyz")
                self.assertEqual(info["coverage"], "header")
                self.verify()
                self.assertEqual(raw, path.read_bytes())
        for name, bad in (("truncated", raw[:-5]), ("offset", raw[:8]+b"\xff"*8+raw[16:]),
                          ("vector", raw[:99]+bytes([1])+raw[100:]), ("broken", b"x"*127)):
            path = self.root/(name+".pmtiles")
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.base.select(path)
            self.verify()

    def test_never_follow_or_load_oversized_tiles(self):
        root = tree(self.root/"grid", meta=True)
        self.base.select(root)
        file = root/"1"/"1"/"0.png"
        elsewhere = self.root/"elsewhere.png"
        file.replace(elsewhere)
        file.symlink_to(elsewhere)
        with self.assertRaises(ValueError):
            self.verify()
        file.unlink()
        with file.open("wb") as stream:
            stream.truncate(MAX_BLOB+1)
        with self.assertRaises(ValueError):
            self.verify()
        out = self.root/"out"
        (root/"1"/"1").rename(out)
        (root/"1"/"1").symlink_to(out, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.verify()
        self.assertEqual(elsewhere.read_bytes(), blob(1, 0))
        with self.assertRaises(ValueError):
            self.base.select(root/"1"/"1", scheme="xyz")

    def test_ecw_opt_in_and_bad_driver(self):
        path = self.root/"fields.ecw"
        path.write_bytes(b"synthetic missing decoder")
        with patch("bank.wavelet._drivers", return_value={}):
            with self.assertRaisesRegex(ValueError, "ECW"):
                self.base.select(path)
        self.assertFalse(self.base.info()["custom"])
