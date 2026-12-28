import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from bank import catalog
from bank.geo import Atlas, Previews
from bank.scan import Scanner
from bank.server import geometry


def make_tiff(path, x, y, step=.01, crs="EPSG:4326"):
    with rasterio.open(path, "w", driver="GTiff", width=64, height=48, count=1,
                       dtype="uint16", crs=crs, transform=from_origin(x - 32*step, y + 24*step, step, step)) as ds:
        ds.write(np.arange(64 * 48, dtype="uint16").reshape(48, 64), 1)


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = Atlas()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "تصاویر"
        self.root.mkdir()
        self.database = self.directory / "index.sqlite"
        catalog.initialize(self.database, self.atlas)
        self.scanner = Scanner(self.database, self.atlas)

    def scan(self):
        self.scanner.start(self.root)
        self.scanner.worker.join(timeout=10)
        state = self.scanner.snapshot()
        self.assertEqual(state["phase"], "done", state)
        return state

    def test_scanning_and_recovery(self):
        nested = self.root / "sub"
        nested.mkdir()
        original = self.root / "تهران.TIF"
        make_tiff(original, 51.4, 35.68)
        make_tiff(nested / "utm.tiff", 500000, 3950000, 10, "EPSG:32639")
        make_tiff(nested / "missing.tif", 3, 5, crs=None)
        (self.root / "broken.tif").write_bytes(b"not a tiff")
        self.assertEqual(self.scan()["errors"], 2)
        with catalog.connection(self.database) as db:
            stats = catalog.summary(db, False)
            self.assertEqual((stats["total"], stats["missing"], stats["failed"]), (4, 1, 1))
            self.assertEqual(catalog.results(db, {"country": "ایران"})["count"], 2)
            utm = catalog.results(db, {"q": "32639"})["items"][0]
            self.assertAlmostEqual(utm["lon"], 51.0, places=4)
            self.assertAlmostEqual(utm["resolution"], 10, delta=.1)
            item = catalog.results(db, {"region": "تهران", "q": "تهران.TIF"})["items"][0]
            self.assertTrue(Previews(self.directory).get(item, False).startswith(b"\xff\xd8"))
            db.execute("UPDATE images SET favorite=1 WHERE id=?", (item["id"],))
            missing = catalog.results(db, {"view": "missing", "q": "missing"})["items"][0]
            catalog.set_location(db, self.atlas, missing["id"], 2.32, 48.88)

        self.assertEqual(self.scan()["skipped"], 4)
        make_tiff(original, 55.62, 26.74)
        (self.root / "broken.tif").unlink()
        self.assertEqual(self.scan()["removed"], 1)
        with catalog.connection(self.database) as db:
            self.assertEqual(catalog.results(db, {"view": "favorites"})["items"][0]["region"], "هرمزگان")
            manual = catalog.results(db, {"bbox": "2,48,3,49"})
            self.assertEqual(manual["count"], 0)
            pinned = catalog.results(db, {"view":"missing"})["items"][0]
            self.assertEqual(pinned["manual"], 1)
            self.assertIsNone(geometry(pinned))
            self.assertEqual(catalog.results(db, {"demo": "1"})["count"], 12)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM footprints").fetchone()[0], 15)

    def test_intersection_including_dateline(self):
        make_tiff(self.root / "dateline.tif", 179.9, 20)
        make_tiff(self.root / "other.tif", 0, 20)
        self.scan()
        with catalog.connection(self.database) as db:
            for bbox in ("179.8,19,180,21", "-179.95,19,-179.9,21", "170,19,-170,21"):
                result = catalog.results(db, {"bbox": bbox})
                self.assertEqual(result["count"], 1)
                self.assertEqual(geometry(result["items"][0])["type"], "MultiPolygon")
            self.assertEqual(catalog.results(db, {"bbox": "1,19,10,21"})["count"], 0)
            markers = catalog.markers(db, {"step": "1", "viewport": "-180,-90,180,90"})
            self.assertEqual(sum(m["count"] for m in markers), 2)
