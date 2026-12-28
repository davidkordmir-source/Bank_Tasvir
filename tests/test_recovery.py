"""Catalog-only snapshots and durable indexing, with real small TIFF inputs."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from bank import catalog, recovery, scan
from bank.geo import Atlas
from test_catalog import make_tiff


class MaintenanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = Atlas()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory/"آرشیو"
        self.root.mkdir()
        self.db = self.directory/"catalog.sqlite"
        self.load()

    def load(self):
        catalog.initialize(self.db,self.atlas)
        self.scanner = scan.Scanner(self.db,self.atlas)
        self.addCleanup(self.scanner.close)
        self.maintenance = self.scanner.maintenance

    def request(self,action,**fields):
        self.maintenance.request(dict(action=action,**fields))
        self.maintenance.thread.join(10)
        state = self.maintenance.state()
        self.assertNotEqual(state["job"]["phase"],"running")
        return state

    def index(self):
        self.scanner.start(self.root)
        self.scanner.worker.join(10)
        self.assertEqual(self.scanner.snapshot()["phase"],"done",self.scanner.snapshot())

    def test_roundtrip_undo_and_safety_copy(self):
        source = self.root/"عکس.tif"
        make_tiff(source,12,35)
        payload = source.read_bytes()
        self.index()
        with catalog.connection(self.db) as db:
            db.execute("UPDATE images SET favorite=1 WHERE root_id=1")
            original = db.execute("SELECT v FROM profile_state").fetchone()[0]
            recovery.layouts(db,"web",{"layouts":[dict(name="کارگاه",config='{"a":1}')]})
            db.execute("INSERT INTO smart_sets(name,filters) VALUES('انتخاب محلی','{}')")
        state = self.request("backup",name="پیش از ویرایش")
        self.assertEqual(state["job"]["phase"],"done",state)
        identifier = state["backups"][0]["id"]
        with catalog.connection(self.db) as db:
            db.execute("UPDATE images SET favorite=0 WHERE root_id=1")
            db.execute("DELETE FROM panel_layouts")
            db.execute("DELETE FROM smart_sets")
        with self.assertRaises(ValueError):
            self.maintenance.request(dict(action="restore",id=identifier))
        for attempt in range(2):
            state = self.request("restore",id=identifier,confirm=True)
            self.assertEqual(state["pending"],identifier,state)
            if attempt==0:
                self.maintenance.request(dict(action="undo"))
                self.assertIsNone(self.maintenance.state()["pending"])
        with self.assertRaises(sqlite3.OperationalError):
            recovery.apply_pending(self.db)  # active session blocks replacement
        self.scanner.close()
        self.load()
        state = self.maintenance.state()
        self.assertEqual(state["job"]["phase"],"done",state)
        self.assertEqual(len(state["backups"]),2)
        self.assertIsNone(state["pending"])
        self.assertFalse(state["scans"][0]["enabled"])
        with catalog.connection(self.db) as db:
            self.assertNotEqual(db.execute("SELECT v FROM profile_state").fetchone()[0],original)
            self.assertEqual(db.execute("SELECT name FROM smart_sets").fetchone()[0],"انتخاب محلی")
            self.assertEqual(recovery.layouts(db,"web")["layouts"][0]["name"],"کارگاه")
            self.assertEqual(catalog.results(db,{})["count"],0)
        self.scanner.enable(1,True)
        with catalog.connection(self.db) as db:
            self.assertTrue(catalog.results(db,{})["items"][0]["favorite"])
        self.assertEqual(payload,source.read_bytes())

    def test_archive_tamper_after_confirmation(self):
        entry = self.request("backup")["backups"][0]
        dest = recovery.location(self.maintenance.folder,entry["id"])
        self.request("restore",id=entry["id"],confirm=True)
        with dest.open("r+b") as f:
            f.seek(recovery.HEADER)
            f.write(b"BAD")
        self.scanner.close()
        self.load()
        state = self.maintenance.state()
        self.assertIsNone(state["pending"])
        self.assertEqual(state["job"]["phase"],"error")
        self.assertEqual(self.request("restore",id=entry["id"],confirm=True)["job"]["phase"],"error")
        with catalog.connection(self.db) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_foreign_schema_and_cancel(self):
        with catalog.connection(self.db) as db:
            db.execute("CREATE TRIGGER foreign_trigger AFTER UPDATE ON images BEGIN SELECT 1; END")
        entry = self.request("backup")["backups"][0]
        state = self.request("restore",id=entry["id"],confirm=True)
        self.assertEqual(state["job"]["phase"],"error")
        self.assertFalse(state["pending"])
        with self.assertRaises(recovery.Cancelled):
            def cancel(_):
                raise recovery.Cancelled
            recovery.snapshot(self.db,self.maintenance.folder,"قطع",cancel)
        self.assertEqual(len(self.maintenance.state()["backups"]),1)

    def test_layout_and_path_validation(self):
        with self.assertRaises(ValueError):
            self.maintenance.request(dict(action="restore",id="../catalog",confirm=True))
        (self.maintenance.folder/("f"*32+".btcatalog")).symlink_to(self.db)
        self.assertEqual(self.maintenance.state()["invalid"],1)
        with catalog.connection(self.db) as db:
            for items in ([dict(name="یک",config="[]{")],[dict(name="a",config="{}")]*11):
                with self.assertRaises(ValueError):
                    recovery.layouts(db,"web",dict(layouts=items))

    @patch("bank.scan.BATCH",4)
    def test_resume_revalidate_and_reconcile(self):
        for i in range(15):
            make_tiff(self.root/f"{i}.tif",12,35)
        real = scan.image_metadata
        reads = []

        def interrupt(path,atlas):
            reads.append(path)
            if len(reads)==6:
                self.scanner.stop.set()
            return real(path,atlas)

        with patch("bank.scan.image_metadata",side_effect=interrupt):
            self.scanner.start(self.root)
            self.scanner.worker.join(15)
        self.assertEqual(self.scanner.snapshot()["phase"],"cancelled")
        state = self.scanner.progress()[0]
        self.assertEqual((state["completed"],state["total"],state["phase"]),(4,15,"interrupted"))
        with catalog.connection(self.db) as db:
            known = {r[0] for r in db.execute("SELECT path FROM images WHERE root_id=1")}
            pending = [Path(r[0]) for r in db.execute("SELECT path FROM scan_work ORDER BY seq")]
        self.assertEqual(len(known),4)
        self.assertEqual(len(pending),11)
        pending[0].unlink()
        make_tiff(pending[1],22,35)
        make_tiff(self.root/"new.tif",10,8)
        self.scanner.close()
        self.load()
        reads.clear()
        with patch("bank.scan.image_metadata",side_effect=lambda p,a:reads.append(p) or real(p,a)):
            self.index()
        self.assertTrue(self.scanner.progress()[0]["resumed"])
        self.assertFalse(set(reads)&known)
        self.assertNotIn(str(pending[0]),reads)
        self.assertEqual(len(reads),11)
        with catalog.connection(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM scan_work").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM scan_progress").fetchone()[0],0)
            self.assertAlmostEqual(db.execute("SELECT lon FROM images WHERE path=?",(str(pending[1]),)).fetchone()[0],22.)
            self.assertEqual(catalog.results(db,{})["count"],15)
        self.assertTrue((self.root/"new.tif").is_file())

    def test_second_process_does_not_consume_active_queue(self):
        make_tiff(self.root/"first.tif",10,8)
        self.index()
        make_tiff(self.root/"new.tif",11,9)
        guard = recovery.lease(self.db,True,scan_root=1)
        try:
            self.scanner.start(self.root)
            self.scanner.worker.join(10)
            state = self.scanner.snapshot()
            self.assertEqual(state["phase"],"failed")
            self.assertFalse(state["offline"])
            with catalog.connection(self.db) as db:
                self.assertEqual(catalog.results(db,{})["count"],1)
        finally:
            guard.close()
        self.index()
        with catalog.connection(self.db) as db:
            self.assertEqual(catalog.results(db,{})["count"],2)

    def test_untrusted_backup_path_outside_registered_root(self):
        make_tiff(self.root/"safe.tif",10,8)
        self.index()
        with catalog.connection(self.db) as db:
            db.execute("UPDATE images SET path=? WHERE root_id=1",(str(self.directory/"external.tif"),))
        entry = self.request("backup")["backups"][0]
        state = self.request("restore",id=entry["id"],confirm=True)
        self.assertEqual(state["job"]["phase"],"error",state)
        self.assertFalse(state["pending"])
