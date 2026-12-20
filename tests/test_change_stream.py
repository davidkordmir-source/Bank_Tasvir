"""Real compressed TIFFs with data in every block. No full-size allocation."""
import base64
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds
from rasterio.windows import Window

from bank import coverage as cv, observations as obs
from bank.geo import footprint

BOUNDS = (50,35,51,36)


def write(path, second=False, layout=256, size=10240, crs="EPSG:4326"):
    bounds = transform_bounds("EPSG:4326", crs, *BOUNDS)
    opts = dict(tiled=True,blockxsize=layout,blockysize=layout) if layout else dict(tiled=False,blockysize=16)
    with rasterio.open(path,"w",driver="GTiff",width=size,height=size,count=1,
                       dtype="uint8",nodata=0,compress="DEFLATE",crs=crs,
                       transform=from_bounds(*bounds,size,size),BIGTIFF="YES" if path.suffix==".btf" else "NO",
                       **opts) as ds:
        for y in range(0,size,256):
            h=min(size-y,256)
            data=np.full((h,size),40,dtype="uint8")
            if second:
                data[:,3*size//4:]=0
                if y<size//2:
                    data[:size//2-y,size//2:3*size//4]=190
            else:
                data[:,:size//4]=0
            ds.write(data,1,window=Window(0,y,size,h))
    with rasterio.open(path) as ds:
        return dict(id=1+int(second),path=str(path),name=path.name,crs=crs,mtime=path.stat().st_mtime_ns,
                    size=path.stat().st_size,manual=None,sample=None,error=None,**footprint(ds))


def pair(folder):
    return [write(folder/"first.btf"),write(folder/"second.tif",True,0,crs="EPSG:3857")]


def compare(rows,body=None,report=None):
    job=obs.Budget(threading.Event())
    # A long overall operation is legal. Other analysis tools retain these guards.
    job.deadline=0
    job.remaining=0
    return obs.changes(rows,body or {},job,report)


class StreamTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)

    def test_large_mixed_crs_matches_small_reference_and_old_guards(self):
        rows=pair(self.folder)
        small=[write(self.folder/"a.tif",size=128,layout=128),
               write(self.folder/"b.tif",True,128,128,"EPSG:3857")]
        expected=compare(small)
        original={p:p.read_bytes() for p in self.folder.iterdir()}
        events=[]
        result=compare(rows,report=events.append)
        self.assertEqual(result["scores"],expected["scores"])
        self.assertEqual(result["images"],expected["images"])
        np.testing.assert_allclose(result["bounds"],BOUNDS)
        self.assertEqual(result["common"],100352)
        scores=np.frombuffer(base64.b64decode(result["scores"]),dtype="<u2")
        self.assertEqual((scores==150).sum(),24976)
        self.assertEqual((scores==65535).sum(),100352)
        self.assertEqual([e["percent"] for e in events],sorted(e["percent"] for e in events))
        for i in (1,2):
            reports=[e for e in events if e["phase"]=="read" and e["image"]==i]
            self.assertGreater(reports[-1]["windows"],cv.MAX_WINDOWS)
            self.assertEqual(reports[-1]["completed"],reports[-1]["windows"])
            self.assertLessEqual(max(np.diff([e["completed"] for e in reports])),64)
        lon,lat=obs.grid(result["bounds"],448,448)
        for row in rows:
            with self.assertRaisesRegex(ValueError,"تعداد بلوک"):
                obs.read(row,lon,lat,obs.Budget(threading.Event()),True)
        self.assertEqual(original,{p:p.read_bytes() for p in self.folder.iterdir()})

    def test_volume_alone_and_resolutions(self):
        rows=[write(self.folder/"volume.tif",layout=512),write(self.folder/"b.tif",True,128,128)]
        lon,lat=obs.grid(BOUNDS,448,448)
        with self.assertRaisesRegex(ValueError,"تعداد بلوک"):
            obs.read(rows[0],lon,lat,obs.Budget(threading.Event()),True)
        for side in (224,448,768):
            reports=[]
            result=compare(rows,dict(side=side),reports.append)
            self.assertEqual(result["width"],side)
            self.assertEqual(result["common"],side*side//2)
            self.assertEqual(result["bounds"],BOUNDS)
            self.assertEqual(max(r["windows"] for r in reports if r["phase"]=="read"),400)
        with self.assertRaises(ValueError):
            compare(rows,dict(side=99999))

    def test_rotated_affine_mask_and_seams(self):
        n=768
        y,x=np.indices((n,n))
        data=(10+(7*x+13*y)%150).astype("uint8")
        after=data.copy()
        after[123:517,217:691]+=27
        mask=np.ones_like(data)
        mask[233:374,303:323]=0
        tf=from_bounds(*BOUNDS,n,n)*rasterio.Affine.rotation(13,(n/2,n/2))
        rows=[]
        for i,values in enumerate([data,after]):
            path=self.folder/f"affine{i}.tif"
            with rasterio.open(path,"w",driver="GTiff",width=n,height=n,count=1,crs="EPSG:4326",
                               dtype="uint8",transform=tf,tiled=True,blockxsize=16,blockysize=16) as ds:
                ds.write(values,1)
                if i:
                    ds.write_mask(mask)
            with rasterio.open(path) as ds:
                rows.append(dict(id=i,name=path.name,path=str(path),crs="EPSG:4326",sample=None,
                                 manual=None,error=None,size=path.stat().st_size,
                                 mtime=path.stat().st_mtime_ns,**footprint(ds)))
        result=compare(rows)
        # Independent in-memory, single affine pass over the entire output.
        xx,yy=obs.grid(result["bounds"],result["width"],result["height"])
        col,row=(~tf)*(xx,yy)
        valid=(row>=0)&(col>=0)&(row<n)&(col<n)
        r,c=row.clip(0,n-1).astype(int),col.clip(0,n-1).astype(int)
        expected=np.where(valid & (mask[r,c]>0),after[r,c].astype("uint16")-data[r,c],65535)
        np.testing.assert_array_equal(np.frombuffer(base64.b64decode(result["scores"]),dtype="<u2"),expected)

    def test_bad_blocks_are_specific_and_not_partial_results(self):
        a=write(self.folder/"a.tif",size=256,layout=128)
        b=write(self.folder/"b.tif",True,128,256)
        path=Path(b["path"])
        with path.open("r+b") as f:
            f.truncate(b["size"]-32)
        b.update(size=path.stat().st_size,mtime=path.stat().st_mtime_ns)
        with self.assertRaisesRegex(ValueError,"خواندن بلوک"):
            compare([a,b])
        path.unlink()
        with self.assertRaisesRegex(ValueError,"در دسترس نیست"):
            compare([a,b])
        b=write(path,True,3072,3072)
        with self.assertRaisesRegex(ValueError,"یک بلوک داخلی"):
            compare([a,b])

    def test_cancel_stops_io_then_retry(self):
        from unittest.mock import patch
        from bank.change_jobs import ChangeJobs
        import time
        rows=[write(self.folder/"a.tif",size=1024,layout=32),write(self.folder/"b.tif",True,128,128)]
        jobs=ChangeJobs()
        self.addCleanup(jobs.close)
        started,release=threading.Event(),threading.Event()
        valid=cv.valid_samples
        def paused(*args):
            result=valid(*args)
            started.set()
            release.wait(5)
            return result
        with patch.object(cv,"valid_samples",side_effect=paused) as calls:
            jobs.start("first",rows,{})
            self.assertTrue(started.wait(5))
            jobs.start("second",rows,{})
            self.assertEqual(jobs.status("second")["phase"],"waiting")
            with self.assertRaises(ValueError):
                jobs.start("third",rows,{})
            self.assertTrue(jobs.cancel("first")["cancelled"])
            self.assertTrue(jobs.cancel("second")["cancelled"])
            release.set()
            deadline=time.monotonic()+5
            while jobs.active and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertFalse(jobs.active)
            self.assertFalse(jobs.finished)
            self.assertEqual(calls.call_count,1)
        jobs.start("again",rows,{})
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            response=jobs.status("again")
            if "result" in response:
                self.assertEqual(response["result"]["common"],448*224)
                break
            time.sleep(.02)
        else:
            self.fail("retry failed")
