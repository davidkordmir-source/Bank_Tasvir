import base64
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
import shapely as shp
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from bank import catalog, observations as obs
from bank.geo import image_metadata

AREA = shp.box(50,35,51,36)
POINT = dict(lon=50.4,lat=35.55,radius=.02)


def budget():
    return obs.Budget(threading.Event())


def raster(path, values, *, crs="EPSG:4326", date="", nodata=0, mask=None,
           bounds=AREA.bounds, big=False, extra=None):
    h,w = values.shape
    box = transform_bounds("EPSG:4326",crs,*bounds) if crs else bounds
    with rasterio.open(path,"w",driver="GTiff",width=w,height=h,count=1,dtype=values.dtype,
                       crs=crs,transform=from_bounds(*box,w,h),nodata=nodata,
                       BIGTIFF="YES" if big else "NO") as ds:
        ds.write(values,1)
        ds.update_tags(TIFFTAG_DATETIME="2026:04:05 07:08:09")
        if date:
            ds.update_tags(DATE_ACQUIRED=date)
        if extra:
            ds.update_tags(**extra)
        if mask is not None:
            ds.write_mask(mask)


def fixtures(folder):
    first = np.full((64,64),40,dtype="uint8")
    first[:,48:] = 0
    second = np.full((128,128),40,dtype="uint8")
    second[:,:32] = 0
    second[:64,64:96] = 190
    raster(folder/"first.tif",first,date="2019-04-19")
    raster(folder/"second.btf",second,date="2023-02-28",crs="EPSG:3857",big=True)
    raster(folder/"undated.tif",first)
    raster(folder/"unknown-mask.tif",first,nodata=None)
    raster(folder/"unlocated.tif",first,crs=None)


class Observations(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=self.enterContext(catalog.connection(":memory:"))
        self.db.executescript(catalog.SCHEMA)
        self.db.execute("INSERT INTO roots VALUES(1,'local',NULL)")
        fixtures(self.root)
        for file in sorted(self.root.iterdir()):
            self.add(file)
        self.initial={f:f.read_bytes() for f in self.root.iterdir()}

    def add(self,file):
        class Atlas:
            def locate(self,x,y):
                return ("","","")
        row=dict(image_metadata(file,Atlas()),name=file.name,path=str(file),root_id=1,
                 mtime=file.stat().st_mtime_ns,size=file.stat().st_size)
        catalog.save_images(self.db,[row])

    def get(self,name):
        return self.db.execute("SELECT * FROM images WHERE name=?",(name,)).fetchone()

    def test_point_date_masks_unavailable(self):
        result=obs.history(self.db,POINT,budget())
        self.assertEqual(result["missing"],1)
        items=result["items"]
        self.assertEqual([i["date"] for i in items],["2019-04-19","2023-02-28","",""])
        self.assertEqual([i["status"] for i in items],["valid","valid","valid","unmasked"])
        self.assertEqual(obs.history(self.db,dict(POINT,lon=50.85),budget())["items"][0]["status"],"empty")
        frames=[obs.scene(self.get(name),POINT,budget()) for name in ("first.tif","second.btf")]
        self.assertEqual(frames[0]["bounds"],frames[1]["bounds"])
        self.assertEqual(self.initial,{f:f.read_bytes() for f in self.root.iterdir()})
        (self.root/"first.tif").unlink()
        self.assertEqual(obs.history(self.db,POINT,budget())["items"][0]["status"],"error")
        self.assertEqual(obs.history(self.db,dict(POINT,lon=10),budget())["items"],[])

    def test_conflict_invalid_capture_and_explicit_mask(self):
        a=np.ones((32,32),dtype="uint8")
        mask=a.copy()
        mask[8:24,8:24]=0
        for name,stamp,meta in (("conflict","2021-02-28",{"SENSING_TIME":"2022-01-01"}),
                                ("invalid","2021-02-29",{})):
            file=self.root/(name+".tif")
            raster(file,a,mask=mask,date=stamp,extra=meta)
            self.add(file)
            self.assertEqual(self.get(file.name)["acquired"],"")
            with self.assertRaisesRegex(ValueError,"پیکسل"):
                obs.scene(self.get(file.name),POINT,budget())

    def test_change_common_mask_and_control(self):
        a,b=self.get("first.tif"),self.get("second.btf")
        self.assertEqual((self.root/"second.btf").read_bytes()[:4],b"II+\x00")
        diff=obs.changes([a,b],{},budget())
        values=np.frombuffer(base64.b64decode(diff["scores"]),dtype="<u2").reshape(448,448)
        self.assertTrue((values[:,:112]==65535).all())
        self.assertTrue((values[:,336:]==65535).all())
        self.assertTrue((values[:210,224:336]==150).all())
        self.assertTrue((values[:,112:224]==0).all())
        self.assertEqual(diff["common"],448*224)
        control=obs.changes([a,self.get("undated.tif")],{},budget())
        self.assertEqual(set(np.frombuffer(base64.b64decode(control["scores"]),dtype="<u2")),{0,65535})
        with self.assertRaisesRegex(ValueError,"مشترک"):
            obs.changes([a,b],dict(zoom=8,x=0),budget())
        self.assertEqual(self.initial,{f:f.read_bytes() for f in self.root.iterdir()})

    def test_greedy_overlap_holes_and_unknown(self):
        def plan(area=AREA,limit=2,target=100,params=None):
            return obs.plan_cover(self.db,params or {},area,dict(target=target,limit=limit),budget())
        result=plan()
        self.assertEqual([round(i["gain"]) for i in result["selected"]],[75,25])
        self.assertAlmostEqual(result["total"],100)
        self.assertEqual(len(result["problems"]),1)
        self.assertAlmostEqual(plan(limit=1)["remaining"],25)
        self.assertEqual(len(plan(target=70)["selected"]),1)
        self.assertEqual(plan(params={"q":"unknown-mask"})["shares"][2],100)
        hole=shp.box(50.25,35.25,50.75,35.75)
        without=plan(AREA-hole)
        self.assertFalse(any(hole.contains(shp.Point(x,y)) for y,x,k in without["points"]))
        self.assertEqual(self.initial,{f:f.read_bytes() for f in self.root.iterdir()})
        (self.root/"second.btf").unlink()
        self.assertAlmostEqual(plan()["shares"][2],25)

    def test_cancel_deadline_and_window_caps(self):
        for ending in ("cancel","deadline"):
            job=budget()
            if ending=="cancel":
                job.cancel.set()
            else:
                job.deadline=0
            with self.assertRaises(ValueError):
                obs.plan_cover(self.db,{},AREA,dict(target=100,limit=2),job)
        job=budget()
        job.remaining=0
        with self.assertRaisesRegex(ValueError,"بلوک"):
            obs.scene(self.get("first.tif"),POINT,job)

    def test_spatial_limits_with_100k_rows(self):
        self.db.executescript("""
            WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<100000)
            INSERT INTO images(root_id,name,path,west,south,east,north,crs,acquired,geo_state,lon,lat,outline)
            SELECT 1,i||'.tif',i||'.tif',10,10,11,11,'EPSG:4326','2022-01-01','native',10.5,10.5,
                '{"type":"Polygon","coordinates":[[[10,10],[11,10],[11,11],[10,11],[10,10]]]}' FROM seq;
        """)
        with patch.object(obs,"read",side_effect=ValueError("offline")) as reader:
            self.assertEqual(len(obs.history(self.db,POINT,budget())["items"]),4)
            self.assertEqual(reader.call_count,4)
            reader.reset_mock()
            pt=dict(lon=10.5,lat=10.5)
            first=obs.history(self.db,pt,budget())
            second=obs.history(self.db,dict(pt,page=2),budget())
            self.assertTrue(first["more"])
            self.assertLess(first["items"][-1]["id"],second["items"][0]["id"])
            self.assertEqual(reader.call_count,2*obs.PAGE)
            reader.reset_mock()
            result=obs.plan_cover(self.db,{},shp.box(10,10,11,11),dict(target=95,limit=3),budget())
            self.assertEqual(reader.call_count,obs.LIMIT)
            self.assertTrue(result["truncated"])
            self.assertAlmostEqual(result["shares"][2],100)

    def test_sparse_big_tiff_and_mid_read_cancel(self):
        file=self.root/"large.btf"
        with rasterio.open(file,"w",driver="GTiff",width=80000,height=80000,count=1,
                           dtype="uint8",crs="EPSG:4326",transform=from_bounds(10,10,11,11,80000,80000),
                           BIGTIFF="YES",SPARSE_OK="YES",tiled=True,blockxsize=256,blockysize=256,
                           nodata=0) as ds:
            ds.write(np.full((256,256),57,dtype="uint8"),1,window=rasterio.windows.Window(0,0,256,256))
        self.add(file)
        point=dict(lon=10.001,lat=10.999)
        sample=obs.cv.valid_samples
        with patch.object(obs.cv,"valid_samples",wraps=sample) as reads:
            self.assertEqual(obs.history(self.db,point,budget())["items"][0]["status"],"valid")
            self.assertEqual(reads.call_count,1)
            self.assertEqual(len(reads.call_args.args[3]),1)
        job=budget()
        def stop(*args):
            result=sample(*args)
            job.cancel.set()
            return result
        with patch.object(obs.cv,"valid_samples",side_effect=stop) as reads:
            with self.assertRaisesRegex(ValueError,"لغو"):
                obs.plan_cover(self.db,{},shp.box(10,10,11,11),dict(target=95,limit=1),job)
            self.assertLessEqual(reads.call_count,2)

    def test_unmasked_opt_in_and_actual_nodata_hole(self):
        file=self.root/"hole.tif"
        data=np.full((64,64),11,dtype="uint8")
        data[16:48,16:48]=0
        raster(file,data)
        self.add(file)
        result=obs.plan_cover(self.db,{"q":"hole.tif"},AREA,dict(target=95,limit=2),budget())
        self.assertAlmostEqual(result["shares"][3],25)
        self.assertAlmostEqual(result["total"],75)
        self.assertEqual(obs.history(self.db,dict(POINT),budget())["items"][-1]["status"],"empty")
        result=obs.plan_cover(self.db,{"q":"unknown-mask"},AREA,
                              dict(target=95,limit=2,allowUnmasked=True),budget())
        self.assertAlmostEqual(result["total"],100)
        self.assertFalse(result["selected"][0]["mask"])

    def test_catalog_v070_rescan_keeps_identity_and_manual_point(self):
        from bank.scan import Scanner
        from bank.geo import Atlas
        dbpath=self.root/"v070.sqlite"
        with catalog.connection(dbpath) as db:
            db.executescript(catalog.BASE_SCHEMA.replace(", acquired TEXT",""))
            db.execute("INSERT INTO roots VALUES(1,?,NULL)",(str(self.root),))
            for i,name in enumerate(["first.tif","unlocated.tif"],1):
                path=self.root/name
                db.execute("""INSERT INTO images(id,root_id,path,name,size,mtime,favorite,manual,lon,lat,date_source)
                    VALUES (?,1,?,?,?,?,1,?,50,35,'tiff')""",
                    (i,str(path),name,path.stat().st_size,path.stat().st_mtime_ns,i-1))
        atlas=Atlas()
        catalog.initialize(dbpath,atlas)
        scanner=Scanner(dbpath,atlas)
        scanner.start(self.root)
        scanner.worker.join(10)
        self.assertEqual(scanner.snapshot()["phase"],"done")
        with catalog.connection(dbpath) as db:
            self.assertEqual(tuple(db.execute("SELECT acquired,favorite FROM images WHERE id=1").fetchone()),("2019-04-19",1))
            self.assertEqual(tuple(db.execute("SELECT lon,lat,manual,favorite FROM images WHERE id=2").fetchone()),(50,35,1,1))
