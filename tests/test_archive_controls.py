"""Disposable sources only. The Windows transfer is a reversible stub in this suite."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import shapely

from bank import archive_actions as actions, catalog, districts, facets, geo, globe, scan, studio
from bank.server import geometry, get_image, Handler
from test_catalog import make_tiff


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = geo.Atlas()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.folder = self.work/"ماه‌واره، بهار"
        self.folder.mkdir()
        self.path = self.folder/"دریاچه، نمونه.tif"
        make_tiff(self.path,7,46)
        self.data = self.path.read_bytes()
        self.db = self.work/"local.sqlite"
        catalog.initialize(self.db,self.atlas)
        self.scanner = scan.Scanner(self.db,self.atlas)
        self.addCleanup(self.scanner.close)
        self.rescan()
        self.item = self.results()["items"][0]
        self.id = self.item["id"]

    def rescan(self, folder=None):
        self.scanner.start(str(folder or self.folder))
        self.scanner.worker.join(20)
        self.assertEqual(self.scanner.snapshot()["phase"],"done")

    def results(self, **params):
        with catalog.connection(self.db) as db:
            return catalog.results(db, params)

    def act(self,action,**kw):
        return actions.request(self.scanner,dict(action=action,id=self.id,**kw))

    def test_hide_restart_rename_and_restore_district_favorite_board(self):
        with catalog.connection(self.db) as db:
            db.execute("UPDATE images SET favorite=1 WHERE id=?", (self.id,))
            districts.edit(db,dict(action="create",name="دریاچه"),shapely.box(6,45,8,47))
            studio.modify(db,self.scanner,dict(action="pin",id=self.id))
            studio.modify(db,self.scanner,dict(action="note",id=self.id,note="بهار"))
            self.assertEqual(districts.listing(db)[0]["count"],1)
        for bad in (False,1,"true",None):
            with self.assertRaises(ValueError):
                self.act("hide",confirmed=bad)
        self.act("hide",confirmed=True)
        changed = self.path.rename(self.folder/"بهار.tif")
        self.rescan()
        catalog.initialize(self.db,self.atlas)
        with catalog.connection(self.db) as db:
            self.assertEqual(districts.listing(db)[0]["count"],0)
            self.assertEqual(studio.board(db),[])
            self.assertEqual(catalog.summary(db,False)["hidden"],1)
            for view in ("all","hidden","favorites"):
                self.assertEqual(catalog.markers(db,dict(view=view,step=5,viewport="-180,-90,180,90")),[])
            with self.assertRaises(ValueError):
                get_image(db,self.id)
        self.assertEqual(self.results()["count"],0)
        hidden, = self.results(view="hidden")["items"]
        self.assertEqual((hidden["id"],hidden["name"],hidden["hidden"]),(self.id,changed.name,1))
        self.assertFalse(hidden["mappable"])
        self.assertEqual(self.act("report")["code"],"ok")
        for action in ("reveal","prepare_recycle"):
            with self.assertRaises(ValueError):
                self.act(action)
        self.act("restore")
        with catalog.connection(self.db) as db:
            self.assertEqual(districts.listing(db)[0]["count"],1)
            self.assertEqual(studio.board(db)[0]["note"],"بهار")
            self.assertTrue(catalog.results(db,{"view":"favorites"})["items"][0]["mappable"])
        self.assertEqual(changed.read_bytes(),self.data)

    def test_remove_readd_including_paused_original_and_nested_paths(self):
        other = self.work/"other"
        other.mkdir()
        make_tiff(other/self.path.name,3,44)
        self.rescan(other)
        identifier = self.item["root_id"]
        with self.assertRaises(ValueError):
            self.scanner.remove_source(identifier)
        self.act("hide",confirmed=True)
        self.scanner.enable(identifier,False)
        self.scanner.remove_source(identifier,confirmed=True)
        catalog.initialize(self.db,self.atlas)
        self.assertEqual(self.results(view="hidden")["count"],0)
        self.assertEqual(self.results()["count"],1)
        self.assertEqual(len(self.scanner.progress()),1)
        nested = self.folder/"child"
        nested.mkdir()
        for bad in (self.work,nested):
            with self.assertRaises(ValueError):
                self.scanner.connect_many([str(bad)])
        with self.assertRaises(ValueError):
            self.scanner.enable(identifier,True)
        self.rescan()
        self.assertEqual(self.results(view="hidden")["items"][0]["id"],self.id)
        self.act("restore")
        self.scanner.remove_source(identifier,confirmed=True)
        self.assertEqual(self.scanner.connect_many([str(self.folder)]*2)["connected"],1)
        self.assertEqual(self.results()["count"],2)
        self.assertEqual(self.path.read_bytes(),self.data)

    def test_missing_manual_invalid_and_corrupt_replacement_never_plotted(self):
        with catalog.connection(self.db) as db:
            db.execute("UPDATE images SET geo_state='missing',manual=1 WHERE id=?", (self.id,))
            facets.flush(db)
            for key, value in [("geo_state","invalid"),("lon",181),("lat",None),("outline",None),
                               ("south",90),("crs",""),("manual",1)]:
                db.execute("UPDATE images SET manual=0,geo_state='native',lon=7,lat=46,crs='EPSG:4326',outline=?,south=45 WHERE id=?",
                           (geo.image_metadata(self.path,self.atlas)["outline"],self.id))
                db.execute(f"UPDATE images SET {key}=? WHERE id=?", (value,self.id))
                facets.flush(db)
                row = catalog.results(db,{"view":"missing"})["items"][0]
                self.assertFalse(row["mappable"])
                self.assertFalse(globe.eligible(row))
                self.assertIsNone(geometry(row))
                self.assertEqual(catalog.results(db,dict(bbox="6,44,8,47"))["count"],0)
                for step in (0.01,10):
                    self.assertFalse(catalog.markers(db,dict(step=step,viewport="-180,-90,180,90")))
            db.execute("UPDATE images SET manual=0 WHERE id=?", (self.id,))
            facets.flush(db)
        self.path.write_bytes(b"unfinished")
        self.rescan()
        self.assertFalse(self.results()["items"][0]["mappable"])
        self.assertEqual(self.results(view="failed")["count"],1)
        self.path.write_bytes(self.data)
        self.rescan()
        self.assertTrue(self.results()["items"][0]["mappable"])

    def test_diagnostics_privacy_and_failures(self):
        (self.folder/"bad.tif").write_bytes(b"broken")
        (self.folder/"wrong.tif").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.folder/"damaged.tif").write_bytes(b"II*\0")
        (self.folder/"unsupported.ecw").write_bytes(b"test")
        make_tiff(self.folder/"plain.tif",10,8,crs=None)
        make_tiff(self.folder/"invalid.tif",10,95)
        with patch.object(actions.wavelet,"_drivers",return_value={}):
            self.rescan()
            results = {}
            for row in self.results()["items"]:
                doc = actions.request(self.scanner,dict(action="report",id=row["id"]))
                results[row["name"]] = doc["code"]
                self.assertNotIn(str(self.folder),json.dumps(doc,ensure_ascii=False))
                self.assertTrue(all(doc[k] for k in ("stage","advice","reason","checked_at","modified_at")))
            self.assertEqual(results, {self.path.name:"ok","bad.tif":"malformed","wrong.tif":"unsupported_format",
                                       "damaged.tif":"decode_error","plain.tif":"missing_georef",
                                       "invalid.tif":"invalid_georef","unsupported.ecw":"missing_driver"})
        with patch.object(Path,"open",side_effect=PermissionError(13,str(self.path))):
            result = self.act("report")
            self.assertEqual(result["code"],"unreadable")
            self.assertNotIn(str(self.folder),str(result))
        self.path.rename(self.work/"moved.tif")
        self.assertEqual(self.act("report")["code"],"missing_file")

    def test_reveal_and_path_guards(self):
        with patch.object(actions,"_reveal") as show:
            self.act("reveal")
            show.assert_called_once_with(self.path)
            self.scanner.enable(self.item["root_id"],False)
            with self.assertRaises(ValueError):
                self.act("reveal")
            self.scanner.enable(self.item["root_id"],True)
            with self.assertRaises(ValueError):
                self.act("reveal",path=str(self.work))
            actual = self.folder.rename(self.work/"renamed")
            self.folder.symlink_to(actual,target_is_directory=True)
            for action in ("reveal","prepare_recycle"):
                with self.assertRaises(ValueError):
                    self.act(action)
            self.assertEqual(show.call_count,1)
            self.assertEqual(self.path.read_bytes(),self.data)

    def test_transfer_refusal_token_expiration_identity_and_replay(self):
        def confirm(token):
            return self.act("recycle",confirmed=True,token=token)
        with patch.object(actions.windows_recycle,"available",side_effect=ValueError("not available")):
            with self.assertRaises(ValueError):
                self.act("prepare_recycle")
        with patch.object(actions.windows_recycle,"available"), patch.object(actions.windows_recycle,"move") as move:
            lookup = lambda:self.act("prepare_recycle")["token"]
            with self.assertRaises(ValueError):
                confirm("invented")
            with self.assertRaises(ValueError):
                self.act("recycle",confirmed=False,token=lookup())
            token = lookup()
            with patch.object(actions.time,"monotonic",return_value=10**14), self.assertRaises(ValueError):
                confirm(token)
            copy = self.work/"duplicate.tif"
            os.link(self.path,copy)
            with self.assertRaises(ValueError):
                lookup()
            copy.unlink()
            token = lookup()
            old = self.path.rename(copy)
            self.path.write_bytes(self.data)
            os.utime(self.path,ns=(old.stat().st_atime_ns,old.stat().st_mtime_ns))
            with self.assertRaises(ValueError):
                confirm(token)
            move.assert_not_called()
            self.rescan()
            token = lookup()
            move.side_effect = PermissionError
            with self.assertRaises(ValueError):
                confirm(token)
            with self.assertRaises(ValueError):
                confirm(token)
            self.assertEqual(move.call_count,1)
            self.assertEqual(self.path.read_bytes(),self.data)
            companion = Path(str(self.path)+".ovr")
            companion.write_bytes(b"sidecar")
            bin_path = self.work/"recovered.tif"
            def simulate(path,valid):
                self.assertTrue(valid())
                path.rename(bin_path)
            move.side_effect = simulate
            confirm(lookup())
            self.assertEqual(bin_path.read_bytes(),self.data)
            self.assertEqual(companion.read_bytes(),b"sidecar")
            self.assertEqual(self.results()["count"],0)
            bin_path.rename(self.path)
            self.rescan()
            self.assertEqual(self.results()["items"][0]["id"],self.id)

    def test_local_web_never_accepts_any_physical_delete_or_path(self):
        class Server:
            scanner = self.scanner
            database = self.db
        class Local:
            server = Server()
        with patch.object(actions.windows_recycle,"move") as move:
            for path, body in (("archive",dict(action="recycle",confirmed=True,token="x")),
                               ("archive",dict(action="prepare_recycle")),
                               ("archive",dict(action="hide",confirmed=True,path=str(self.path))),
                               ("reveal",dict(path=str(self.path))),("archive",dict(action="hide")),
                               ("sources",dict(action="remove",confirmed=1)),
                               ("location",dict(lon=0,lat=0))):
                with self.assertRaises(ValueError):
                    Handler.modify(Local(),"/api/"+path,dict(body,id=self.id))
            move.assert_not_called()
        self.assertEqual(self.path.read_bytes(),self.data)
