"""Offline band calculations and durable queue tests on generated landscapes."""
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_bounds

from bank import batch, calculator, catalog, scan
from test_studio import LocalAtlas, write


class Formula(unittest.TestCase):
    def compute(self,expr):
        data = {1:np.array([[2.,0.,4.]]),2:np.array([[6.,1.,0.]])}
        return calculator.Formula(expr).evaluate(data,np.array([[True,True,False]]))

    def test_arithmetic(self):
        for text,expected in [
                (" -B۱ × ۲ + b2 ÷ .5 ",[8,2]),("b1 - b2 - 3",[ -7,-4]),
                ("nd(B2, B1)",[.5,1]),("clip(B1+B2,2,5)",[5,2]),
                ("min(abs(-B1),B2)",[2,0]),("log(max(1,b1))",[np.log(2),0]),
                ("sqrt(B1 * b1 + ۰٫۵e1)",[3,np.sqrt(5)]),
                ("B2/B1",[3,np.nan]),("clip(1/B1,0,9)",[.5,np.nan]),
                ("sqrt(-B1)",[np.nan,0]),("log(B1)",[np.log(2),np.nan]),
                ("clip(B1, 4, 3)",[np.nan,np.nan])]:
            with self.subTest(text=text):
                np.testing.assert_allclose(self.compute(text),[expected+[np.nan]],equal_nan=True)

    def test_allowlist(self):
        for text in [None,True,[],1,"","B0","B10000","1","B1 ** 2","B1.__class__",
                     "B1[0]","B1; open('/tmp')","B1 #","__import__('os')","eval(B1)",
                     "(B1","B1)","B1+","B1 1","nd(B1)","nd(B1,B2,B3)","clip(B1,2,)",
                     "B1/inf","B1+1e200","B1\n+3","B1+\u202e1","X1","B1==3","B1+NaN",
                     "-"*17+"B1","B1"*129,"B1+"*48+"B1","+".join(f"B{i+1}" for i in range(17))]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                calculator.Formula(text)

    def test_streaming_statistics(self):
        a = np.arange(600,dtype="float64").reshape(20,30)
        a[::3,:] = np.nan
        stats = batch.Stats()
        for strip in a:
            stats.add(strip)
        result = stats.result()
        self.assertAlmostEqual(result["mean"],np.nanmean(a))
        self.assertAlmostEqual(result["stddev"],np.nanstd(a))
        self.assertEqual(result["valid"],390)
        with self.assertRaises(ValueError):
            batch.Stats().result()


class Calculator(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root/"catalog.sqlite"
        self.folder = self.root/"archive"
        self.folder.mkdir()
        self.source = self.folder/"دریاچه.tif"
        write(self.source)
        self.second = self.folder/"valley.tif"
        write(self.second,300)
        self.single = self.folder/"plain.tif"
        self.raw = np.arange(509*301,dtype="int32").reshape(301,509)
        self.raw[:,7:10] = -999
        with rasterio.open(self.single,"w",driver="GTiff",width=509,height=301,count=1,
                           dtype="int32",nodata=-999,tiled=True,crs="EPSG:3857",
                           transform=from_bounds(1e6,5e6,1.1e6,5.1e6,509,301)) as ds:
            ds.write(self.raw,1)
        catalog.initialize(self.db,LocalAtlas())
        self.scanner = scan.Scanner(self.db,LocalAtlas())
        self.addCleanup(self.scanner.close)
        self.rescan()
        self.queue = self.scanner.batch
        self.ids = [self.identifiers[p.name] for p in (self.source,self.second,self.single)]

    def rescan(self):
        self.scanner.start(self.folder)
        self.scanner.worker.join(10)
        self.assertEqual(self.scanner.snapshot()["phase"],"done")
        with catalog.connection(self.db) as db:
            self.identifiers = {r["name"]:r["id"] for r in catalog.results(db,{})["items"]}

    def inspect(self,identifier,**opts):
        with catalog.connection(self.db) as db:
            return calculator.inspect(db,dict(id=identifier,**opts))

    def jobs(self):
        result = self.queue.request({"action":"status"})
        self.assertFalse(result["error"],result)
        return result["jobs"]

    def add(self,ids=None,formula="nd(B3,B1)",fmt="tif",**kwargs):
        if ids is not None:
            kwargs.update(ids=ids)
        return self.queue.request(dict(action="start",formula=formula,format=fmt,**kwargs))["jobs"][0]

    def wait(self):
        end = time.monotonic()+8
        while time.monotonic()<end:
            jobs = self.jobs()
            if all(j["phase"] not in ("queued","running") for j in jobs) and not self.queue.thread:
                return jobs
            time.sleep(.01)
        self.fail(f"timeout {jobs}")

    def test_probe_nodata_and_source_values(self):
        row = self.inspect(self.ids[0],x=12,y=7,formula="nd(B3,B1)")
        self.assertEqual([b["value"] for b in row["bands"]],[112,144,176])
        self.assertAlmostEqual(row["value"],64/288)
        self.assertEqual(row["valid"],128*60)
        with Image.open(io.BytesIO(base64.b64decode(row["png"]))) as preview:
            self.assertEqual(preview.size,(128,64))
            self.assertEqual(preview.getpixel((0,0))[3],0)
        empty = self.inspect(self.ids[0],x=12,y=2)
        self.assertIsNone(empty["value"])
        self.assertEqual([b["value"] for b in empty["bands"]],[None]*3)
        p = self.inspect(self.ids[-1],x=508,y=300)
        self.assertEqual(p["source_x"],509-256)
        self.assertEqual(p["source_y"],301-256)
        self.assertEqual(p["value"],self.raw[-1,-1])
        for bad in [dict(x=-1),dict(y=64),dict(y=1.5),dict(x=True),dict(formula="B4")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.inspect(self.ids[0],**bad)

    def test_alpha_mask_and_no_crs(self):
        file = self.folder/"alpha.tif"
        with rasterio.open(file,"w",driver="GTiff",width=16,height=16,count=4,
                           dtype="uint8",transform=from_bounds(1,2,3,4,16,16)) as ds:
            a = np.full((4,16,16),88,dtype="uint8")
            a[3] = 255
            a[3,5,5] = 0
            ds.write(a)
            ds.colorinterp=(ColorInterp.red,ColorInterp.green,ColorInterp.blue,ColorInterp.alpha)
            mask = np.full((16,16),255,dtype="uint8")
            mask[3,3] = 0
            ds.write_mask(mask)
        self.rescan()
        image = self.identifiers[file.name]
        self.assertIsNone(self.inspect(image,x=5,y=5)["value"])
        self.assertIsNone(self.inspect(image,x=3,y=3)["value"])
        self.assertEqual(self.inspect(image,x=0,y=0)["valid"],254)
        self.add([image],"B1")
        self.add([image],"B1","json")
        json_job,tif_job = self.wait()
        self.assertEqual(tif_job["phase"],"failed")
        self.assertEqual(json_job["phase"],"done")

    def test_positive_uint16_alpha_is_not_rounded_away(self):
        file = self.folder/"subtle.tif"
        with rasterio.open(file,"w",driver="GTiff",width=16,height=16,count=4,
                           dtype="uint16",transform=from_bounds(1,2,3,4,16,16)) as ds:
            values = np.full((4,16,16),300,dtype="uint16")
            values[3] = 1
            values[3,0,0] = 0
            ds.write(values)
            ds.colorinterp=(ColorInterp.red,ColorInterp.green,ColorInterp.blue,ColorInterp.alpha)
        self.rescan()
        result = self.inspect(self.identifiers[file.name],x=1,y=1)
        self.assertEqual(result["valid"],255)
        self.assertEqual(result["value"],300)
        self.assertEqual(result["bands"][0]["value"],300)

    def test_preview_budget_and_cache(self):
        # Sparse pixels give a genuine large source grid with no costly fixture.
        path = self.folder/"big.tif"
        with rasterio.open(path,"w",driver="GTiff",width=12000,height=12000,count=1,
                           dtype="uint8",tiled=True,SPARSE_OK="YES",crs="EPSG:4326",
                           transform=from_bounds(9,45,11,46,12000,12000)) as ds:
            ds.write(np.array([[37]],dtype="uint8"),1,window=rasterio.windows.Window(6000,6000,1,1))
        self.rescan()
        result = self.inspect(self.identifiers[path.name])
        self.assertEqual((result["preview_width"],result["preview_height"]),(384,384))
        self.assertEqual(result["value"],37)
        for i in range(10):
            self.inspect(self.ids[0],formula=f"B1+{i}")
        self.assertLessEqual(len(calculator.PREVIEWS),8)
        cached = self.inspect(self.ids[0],formula="B1+9",x=12,y=7)
        other = self.inspect(self.ids[0],formula="B1+9",x=11,y=7)
        self.assertEqual(cached["png"],other["png"])
        self.assertEqual(cached["value"]-other["value"],1)

    def test_changed_during_read_rejected(self):
        original = calculator.preview
        def changed(*args):
            result = original(*args)
            self.source.touch()
            return result
        with patch.object(calculator,"preview",changed), self.assertRaises(ValueError):
            self.inspect(self.ids[0])

    def test_batch_full_grid_and_non_destructive(self):
        before = hashlib.sha256(self.single.read_bytes()).digest()
        self.add([self.ids[-1]]*2,"B1/7")
        job, = self.wait()
        self.assertEqual((job["phase"],job["failed"],job["total"],job["progress"]),("done",0,1,100))
        with rasterio.open(self.single) as ds, rasterio.open(next(Path(job["output"]).glob("*.tif"))) as result:
            self.assertEqual(result.crs,ds.crs)
            self.assertEqual(result.transform,ds.transform)
            self.assertEqual(result.shape,ds.shape)
            self.assertTrue(np.isnan(result.nodata))
            self.assertEqual(result.tags()["FORMULA"],"B1/7")
            self.assertEqual(result.dtypes,("float32",))
            reference = np.where(self.raw==-999,np.nan,self.raw/7).astype("float32")
            np.testing.assert_array_equal(result.read(1),reference)
        self.assertEqual(before,hashlib.sha256(self.single.read_bytes()).digest())
        self.queue.request({"action":"clear"})
        self.assertFalse(self.jobs())
        self.assertTrue(list(Path(job["output"]).glob("*.tif")))
        with catalog.connection(self.queue.path) as db:
            self.assertFalse(db.execute("SELECT * FROM items").fetchall())

    def test_collection_and_bad_input(self):
        with catalog.connection(self.db) as db:
            db.execute("INSERT INTO smart_sets VALUES(1,?,?)",("مجموعه",json.dumps({"bands":"multi"})))
        self.add(collection=1,formula="B2-B1",fmt="json")
        job, = self.wait()
        self.assertEqual(job["done"],2)
        files = list(Path(job["output"]).glob("*.json"))
        self.assertEqual(len(files),2)
        data = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual((data["mean"],data["stddev"],data["nodata"]),(32,0,512))
        self.add([self.ids[-1],self.ids[1]],"B2")
        mixed = self.wait()[0]
        self.assertEqual((mixed["phase"],mixed["done"],mixed["failed"]),("failed",1,1))
        self.assertIn(self.single.name,mixed["error"])
        for bad in [dict(ids=[]),dict(ids=[True]),dict(ids=[self.ids[0]]*2001),
                    dict(ids=[1]),dict(ids=[1.0]),dict(ids=self.ids,collection=1),
                    dict(collection=99),dict(ids=self.ids,fmt="png"),dict(ids=self.ids,formula="evil")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.add(**bad)

    def test_invalidations(self):
        self.scanner.enable(1,False)
        with self.assertRaises(ValueError):
            self.inspect(self.ids[0])
        with self.assertRaises(ValueError):
            self.add(self.ids)
        self.scanner.enable(1,True)
        write(self.source,190)
        with self.assertRaises(ValueError):
            self.inspect(self.ids[0])
        self.add([self.ids[0]])
        job, = self.wait()
        self.assertEqual(job["phase"],"failed")
        self.assertFalse(list(Path(job["output"]).glob("*.tif")))

    def test_symlink_rejected_and_no_replace(self):
        dest = self.root/"Exports"
        try:
            dest.symlink_to(self.folder,target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            self.add(self.ids)
        with self.assertRaises(FileExistsError):
            batch.publish(self.second,self.source)
        with self.assertRaises(ValueError):
            batch.subfolder(self.root,"../unsafe")

    def hold(self,action):
        entered,release = threading.Event(),threading.Event()
        render = batch.render
        def delayed(*args):
            entered.set()
            release.wait(5)
            render(*args)
        with patch.object(batch,"render",delayed):
            first = self.add(self.ids[:2])
            try:
                self.assertTrue(entered.wait(5))
                self.queue.request(dict(action=action,id=first["id"]))
            finally:
                release.set()
            job, = self.wait()
        self.assertEqual(job["done"],0)
        self.assertEqual(job["failed"],0)
        self.assertFalse(list(Path(job["output"]).iterdir()))
        return job

    def test_pause_resume_reopen(self):
        job = self.hold("pause")
        self.assertEqual(job["phase"],"paused")
        self.queue.close()
        with catalog.connection(self.queue.path) as db:
            db.execute("UPDATE jobs SET phase='running'")
        self.queue = batch.Queue(self.db)
        self.addCleanup(self.queue.close)
        self.assertEqual(self.jobs()[0]["phase"],"paused")
        self.assertIsNone(self.queue.thread)
        self.queue.request(dict(action="resume",id=job["id"]))
        job, = self.wait()
        self.assertEqual((job["phase"],job["done"]),("done",2))

    def test_cancel_during_work(self):
        self.assertEqual(self.hold("cancel")["phase"],"cancelled")

    def test_generation_guard(self):
        job = self.hold("pause")
        with catalog.connection(self.db) as db:
            db.execute("UPDATE profile_state SET v='restored' WHERE k='generation'")
        with self.assertRaises(ValueError):
            self.queue.request(dict(action="resume",id=job["id"]))
        self.assertEqual(self.jobs()[0]["phase"],"paused")

    def test_same_profile_cannot_steal_running_queue(self):
        other = batch.Queue(self.db)
        self.addCleanup(other.close)
        other.request({"action":"status"})
        entered,release = threading.Event(),threading.Event()
        render = batch.render
        def delayed(*args):
            entered.set()
            release.wait(5)
            render(*args)
        with patch.object(batch,"render",delayed):
            self.add(self.ids[:1])
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(ValueError):
                    other.request({"action":"clear"})
                self.assertEqual(self.jobs()[0]["phase"],"running")
            finally:
                release.set()
            self.assertEqual(self.wait()[0]["phase"],"done")
        self.assertEqual(other.request({"action":"status"})["jobs"][0]["done"],1)

    def test_disconnect_at_publication(self):
        def disconnect(*args):
            render(*args)
            self.scanner.enable(1,False)
        render = batch.render
        with patch.object(batch,"render",disconnect):
            self.add(self.ids[:2])
            job, = self.wait()
        self.assertEqual((job["phase"],job["failed"]),("failed",2))
        self.assertFalse(list(Path(job["output"]).iterdir()))
