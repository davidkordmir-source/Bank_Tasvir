"""Reconcile local and intermittently available roots without touching source files."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bank import catalog, districts, scan
from bank.geo import Atlas
from bank.server import get_image
from test_catalog import make_tiff
from test_districts import FORM, layer


class LiveCatalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = Atlas()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "تصاویر"
        self.root.mkdir()
        self.database = self.directory / "catalog.sqlite"
        catalog.initialize(self.database, self.atlas)
        self.scanner = scan.Scanner(self.database, self.atlas)
        self.addCleanup(self.scanner.close)
        self.pending = set()

    def register(self, root):
        self.scanner.start(root)
        self.scanner.worker.join(10)
        state = self.scanner.snapshot()
        self.assertEqual(state["phase"], "done", state)

    def poll(self):
        self.pending = self.scanner.run(self.root, 1, self.pending)
        return self.scanner.snapshot()

    def items(self):
        with catalog.connection(self.database) as db:
            return catalog.results(db, {})["items"]

    def test_idle_rename_hide_restore_and_refresh(self):
        source = self.root / "source.tif"
        make_tiff(source, 44.6, 33.6)
        self.register(self.root)
        identifier = self.items()[0]["id"]
        with catalog.connection(self.database) as db:
            db.execute("UPDATE images SET favorite=1 WHERE id=?", (identifier,))
            districts.create(db, layer(), FORM)
            db.execute("INSERT INTO measurements VALUES(?, 'test', '{}')", (identifier,))
        revision = self.scanner.snapshot()["revision"]
        with patch("bank.scan.image_metadata", side_effect=AssertionError("unexpected raster read")):
            with catalog.connection(self.database) as db:
                version = db.execute("PRAGMA data_version").fetchone()[0]
                self.assertEqual(self.poll()["revision"], revision)
                self.assertEqual(db.execute("PRAGMA data_version").fetchone()[0], version)
            source = source.rename(self.root / "new.TIFF")
            self.assertGreater(self.poll()["revision"], revision)
            self.assertEqual(self.items()[0]["name"], source.name)
            other = source.rename(self.directory / "away.tif")
            self.poll()
            self.assertEqual(len(self.items()), 1)
            self.poll()
            with catalog.connection(self.database) as db:
                self.assertEqual(catalog.summary(db, False)["roots"][0]["count"], 0)
                self.assertEqual(catalog.summary(db, False)["favorites"], 0)
                self.assertEqual(catalog.summary(db, True)["total"], 12)
                self.assertFalse(catalog.markers(db, dict(viewport="0,0,90,90", step="1")))
                self.assertFalse(any(row["count"] for row in districts.listing(db)))
                with self.assertRaises(ValueError):
                    get_image(db, identifier)
            other.rename(source)
            self.poll()
        with catalog.connection(self.database) as db:
            self.assertEqual(get_image(db, identifier)["favorite"], 1)
            self.assertTrue(any(row["count"] for row in districts.listing(db)))
            self.assertEqual(db.execute("SELECT count(*) FROM measurements").fetchone()[0], 1)
        make_tiff(source, 51, 35)
        self.poll()
        with catalog.connection(self.database) as db:
            self.assertEqual(get_image(db, identifier)["favorite"], 1)
            self.assertAlmostEqual(get_image(db, identifier)["lon"], 51)
            self.assertEqual(db.execute("SELECT count(*) FROM measurements").fetchone()[0], 0)

    def test_manual_point_and_legacy_rename_survive_partial_writes(self):
        source = self.root / "missing.tif"
        make_tiff(source, 0, 0, crs=None)
        self.register(self.root)
        old = self.items()[0]
        with catalog.connection(self.database) as db:
            catalog.set_location(db, self.atlas, old["id"], 51.4, 35.6)
            db.execute("UPDATE images SET file_key=NULL, favorite=1 WHERE id=?", (old["id"],))
        renamed = source.rename(self.root / "legacy.btf")
        self.poll()
        renamed.write_bytes(b"partial")
        self.poll()
        self.assertEqual(self.items()[0]["size"], old["size"])
        make_tiff(renamed, 1, 2, crs=None)
        self.poll()
        item, = self.items()
        self.assertEqual((item["id"], item["name"]), (old["id"], renamed.name))
        self.assertEqual((item["manual"], item["lon"], item["lat"], item["favorite"]), (1, 51.4, 35.6, 1))
        self.assertNotEqual(item["seen"], old["seen"])

    def test_rename_and_reuse_of_original_path(self):
        source = self.root / "current.tif"
        make_tiff(source, 1, 2)
        self.register(self.root)
        old = self.items()[0]
        with catalog.connection(self.database) as db:
            db.execute("UPDATE images SET favorite=1 WHERE id=?", (old["id"],))
        archive = source.rename(self.root / "archive.tif")
        make_tiff(source, 50, 35)
        self.poll()
        rows = {r["name"]: r for r in self.items()}
        self.assertEqual(rows[archive.name]["id"], old["id"])
        self.assertEqual(rows[archive.name]["favorite"], 1)
        self.assertEqual(rows[source.name]["favorite"], 0)
        self.assertAlmostEqual(rows[source.name]["lon"], 50)

    def test_replacement_preserving_timestamp_and_size(self):
        source = self.root / "photo.tif"
        make_tiff(source, 1, 2)
        self.register(self.root)
        old = self.items()[0]
        replacement = self.directory / "replacement.tif"
        make_tiff(replacement, 52, 33)
        os.utime(replacement, ns=(old["mtime"], old["mtime"]))
        replacement.replace(source)
        self.assertEqual(source.stat().st_size, old["size"])
        if not source.stat().st_ino:
            self.skipTest("Filesystem does not expose file IDs")
        self.scanner.run(self.root, 1, set(), retry=True)
        row, = self.items()
        self.assertEqual(row["id"], old["id"])
        self.assertNotEqual(row["seen"], old["seen"])
        self.assertAlmostEqual(row["lon"], 52)

    def test_unavailable_subtree_never_confirms_removals(self):
        blocked = self.root / "restricted"
        blocked.mkdir()
        make_tiff(blocked / "one.tif", 3, 5)
        self.register(self.root)
        original = os.scandir

        def partial(path):
            if Path(path) == blocked:
                raise PermissionError("share access denied")
            return original(path)

        make_tiff(self.root / "two.tif", 1, 2)
        with patch("bank.scan.os.scandir", side_effect=partial):
            for _ in range(3):
                self.assertEqual(self.poll()["offline"], [str(self.root)])
            self.assertEqual(len(self.items()), 2)
        self.assertEqual(self.poll()["offline"], [])
        self.assertEqual(len(self.items()), 2)

    def test_stalled_share_does_not_block_another_root(self):
        other = self.directory / "other"
        other.mkdir()
        self.register(self.root)
        self.register(other)
        entered, release = threading.Event(), threading.Event()
        original = scan.inventory

        def stall(root, stop, detail=False):
            if root == self.root:
                entered.set()
                release.wait(10)
            return original(root, stop, detail)

        with patch("bank.scan.inventory", side_effect=stall), patch("bank.scan.INTERVAL", .05):
            try:
                self.scanner.watch()
                self.assertTrue(entered.wait(5))
                make_tiff(other / "available.tif", 12, 14)
                deadline = time.monotonic() + 5
                while not self.items() and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertEqual(self.items()[0]["name"], "available.tif")
            finally:
                release.set()
                self.scanner.close()
        self.assertTrue(all(not t.is_alive() for t in self.scanner.watchers.values()))

    def test_cancel_does_not_mark_files_absent(self):
        source = self.root / "old.tif"
        make_tiff(source, 4, 5)
        self.register(self.root)
        source.unlink()
        make_tiff(self.root / "new.tif", 51, 35)

        def cancel(path, atlas):
            self.scanner.stop.set()
            return {}

        with patch("bank.scan.image_metadata", side_effect=cancel):
            self.scanner.start(self.root)
            self.scanner.worker.join(10)
        self.assertEqual(self.scanner.snapshot()["phase"], "cancelled")
        self.assertEqual(self.items()[0]["name"], "old.tif")
