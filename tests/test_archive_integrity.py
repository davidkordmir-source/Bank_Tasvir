"""Regression scenarios for interrupted local catalogs and linked user metadata."""
from pathlib import Path
import sqlite3
from contextlib import closing
from threading import Event
import tempfile
import unittest
from unittest.mock import patch

from bank import catalog, recovery, scan, studio
from bank.geo import Atlas
from bank.server import LocalServer
from test_catalog import make_tiff
from test_sources import wait


class ArchiveIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = Atlas()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.db = self.base/"catalog.sqlite"
        self.root = self.base/"جنگل و دریاچه"
        self.root.mkdir()

    def scanner(self):
        catalog.initialize(self.db,self.atlas)
        service = scan.Scanner(self.db,self.atlas)
        self.addCleanup(service.close)
        return service

    def items(self):
        with catalog.connection(self.db) as db:
            return {item["name"]:item for item in catalog.results(db,{})["items"]}

    def rescan(self,service):
        service.start(self.root)
        service.worker.join(15)
        self.assertEqual(service.snapshot()["phase"],"done",service.snapshot())

    @staticmethod
    def cycle(files):
        temp = files[-1].rename(files[-1].parent/"جابجایی.tmp")
        for i in range(len(files)-1,0,-1):
            files[i-1].rename(files[i])
        temp.rename(files[0])

    @patch("bank.scan.INTERVAL",.1)
    def test_swap_on_reconnect_preserves_board_and_review(self):
        other = self.base/"منبع دوم"
        other.mkdir()
        nested = self.root/("مناظر-کوهستانی-"*3)/("منطقه-فصل-بهار-"*3)
        nested.mkdir(parents=True)
        a,b = nested/"شتاب-رشد.tif", nested/"دریاچه.tif"
        make_tiff(a,40,15)
        make_tiff(b,42,15)
        if not a.stat().st_ino or not b.stat().st_ino:
            self.skipTest("A stable source file ID is required")
        original = a.read_bytes(),b.read_bytes()
        with LocalServer(self.base,0) as server:
            service = server.scanner
            service.connect_many([str(self.root),str(other)])
            wait(lambda:len(self.items())==2)
            old = self.items()[a.name]
            with catalog.connection(self.db) as db:
                db.execute("UPDATE images SET favorite=1 WHERE id=?",(old["id"],))
                for action,data in (("review",dict(reviewed=True)),("pin",{}),("note",dict(note="دشت",marks=[]))):
                    studio.modify(db,service,dict(action=action,id=old["id"],**data))
            service.enable(old["root_id"],False)
            with service.root_locks[old["root_id"]]:
                self.cycle([a,b])
            make_tiff(other/"flow.tif",44,15)
            wait(lambda:"flow.tif" in self.items())
            self.assertEqual(len(self.items()),1)
            service.enable(old["root_id"],True)
            wait(lambda:self.items().get(b.name,{}).get("lon")==old["lon"])
            moved = self.items()[b.name]
            self.assertEqual((moved["id"],moved["favorite"],moved["reviewed"]),(old["id"],1,True))
            self.assertFalse(self.items()[a.name]["favorite"])
            with catalog.connection(self.db) as db:
                card, = studio.board(db)
                self.assertEqual((card["note"],card["name"],card["available"]),("دشت",b.name,True))
            self.assertEqual((b.read_bytes(),a.read_bytes()),original)

    @patch("bank.scan.Inventory.LIMIT",1)
    def test_multiple_cycles_and_unrelated_replacement_on_disk(self):
        paths = [self.root/f"بهار-{i}.tif" for i in range(6)]
        for i,path in enumerate(paths):
            make_tiff(path,10+i,20)
        if not all(p.stat().st_ino for p in paths):
            self.skipTest("A stable source file ID is required")
        service = self.scanner()
        self.rescan(service)
        before = self.items()
        self.cycle(paths[:3])
        self.cycle(paths[3:5])
        make_tiff(self.base/"other.tif",30,20)
        (self.base/"other.tif").replace(paths[5])
        self.rescan(service)
        after = self.items()
        self.assertEqual(len(after),6)
        for target,source in enumerate((2,0,1,4,3,5)):
            item = after[paths[target].name]
            self.assertEqual(item["id"],before[paths[source].name]["id"])
            self.assertAlmostEqual(item["lon"],10+source if source<5 else 30)

    def test_corrupted_restore_receipt_does_not_block_startup(self):
        make_tiff(self.root/"اول.tif",10,20)
        service = self.scanner()
        self.rescan(service)
        service.close()
        message = self.base/"last-restore.json"
        for body in (b'{"phase":',b'[]',b'{"phase":"done","message":"ok"}'+b' '*4096):
            message.write_bytes(body)
            service = self.scanner()
            self.assertEqual(service.maintenance.state()["job"]["phase"],"error")
            self.assertIn("اول.tif",self.items())
            self.assertEqual(message.read_bytes(),body)
            service.close()

    @patch("bank.scan.Inventory.LIMIT",128)
    def test_large_rotation_respects_existing_transaction_and_duplicate_ids(self):
        # All versions share a timestamp and size. Only the file key is distinct.
        # Two extra duplicate identities must stay in the normal update queue.
        n = 12000
        with catalog.connection(":memory:") as db, closing(sqlite3.connect("")) as scratch, \
                closing(scan.Inventory()) as files, closing(scan.Inventory()) as updates:
            db.execute("""CREATE TABLE images(id INTEGER PRIMARY KEY,path TEXT UNIQUE,name,mtime,size,
                        file_key,absent,manual,date_source,acquired,error,width,cloud_source,sensor,root_id,seen,geo_state)""")
            db.executemany("""INSERT INTO images VALUES(?,?,NULL,8,3,?,0,0,'mtime','',NULL,64,'unknown','',1,0,'native')""",
                           ((i,str(i),str(i) if i<n else "duplicate") for i in range(n+2)))
            db.commit()
            for i in range(n):
                files[str(i)] = (8,3,str((i+1)%n))
            for i in (n,n+1):
                files[str(i)] = (8,3,"replacement")
            event = Event()
            moves,missing,*_ = scan.differences(db,1,files,event,False,"",updates,scratch)
            self.assertFalse(missing)
            self.assertFalse(list(moves))
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual([tuple(row) for row in scan.rotations(db,scratch,updates,1,event)],[(n,0)])
            self.assertTrue(db.in_transaction)
            self.assertEqual(set(updates),{str(n),str(n+1)})
            self.assertEqual(db.execute("SELECT count(*) FROM images WHERE seen=1 AND (path+1)%?=id",(n,)).fetchone()[0],n)
            db.rollback()
            self.assertEqual(db.execute("SELECT count(*) FROM images WHERE seen=1").fetchone()[0],0)

    def test_overlapping_restored_sources_rejected_even_if_paused(self):
        service = self.scanner()
        with catalog.connection(self.db) as db:
            db.execute("INSERT INTO roots(path) VALUES(?)",(str(self.root/"nested"),))
            db.execute("INSERT INTO roots(path) VALUES(?)",(str(self.root),))
            db.execute("INSERT INTO paused_roots VALUES(1)")
        work = service.maintenance
        entry = recovery.snapshot(self.db,work.folder,"همپوشانی")
        work.request(dict(action="restore",id=entry["id"],confirm=True))
        work.thread.join(15)
        state = work.state()
        self.assertEqual(state["job"]["phase"],"error",state)
        self.assertIsNone(state["pending"])
