"""Small synthetic landscapes with known masks, quality, geography and acquisition dates."""
import base64
from io import BytesIO
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import Affine, from_bounds
from rasterio.warp import transform_bounds
import shapely

from bank import catalog, districts, mosaic, scan


class Atlas:
    def locate(self,*args):
        return "","",""


BOX = [40,30,41,31]


def scene(path,value,bounds=BOX,*,acquired="",cloud=None,size=64,hole="",crs="EPSG:4326",rotate=0):
    a = np.full((size,size),value,dtype=np.uint8)
    transform = from_bounds(*transform_bounds("EPSG:4326",crs,*bounds),size,size)
    if rotate:
        transform *= Affine.rotation(rotate,(size/2,size/2))
    with rasterio.open(path,"w",driver="GTiff",width=size,height=size,count=2 if hole=="alpha" else 1,
                       dtype="uint8",crs=crs,transform=transform,nodata=0 if hole=="nodata" else None) as ds:
        if hole=="nodata":
            a[:,size//2:] = 0
        ds.write(a,1)
        if hole=="alpha":
            ds.colorinterp = (rasterio.enums.ColorInterp.gray,rasterio.enums.ColorInterp.alpha)
            a[:,:size//2] = 255
            a[:,size//2:] = 0
            ds.write(a,2)
        if acquired:
            ds.update_tags(DATE_ACQUIRED=acquired)
        if cloud is not None:
            ds.update_tags(CLOUD_COVER=str(cloud))


def decoded(result):
    return np.asarray(Image.open(BytesIO(base64.b64decode(result["png"]))))


class MosaicTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.folder = base/"data"
        self.folder.mkdir()
        self.path = base/"catalog.sqlite"
        catalog.initialize(self.path,Atlas())
        self.scanner = scan.Scanner(self.path,Atlas())
        self.addCleanup(self.scanner.close)
        self.cache = mosaic.FrameCache(65536)

    def sync(self):
        self.scanner.start(str(self.folder))
        self.scanner.worker.join(10)
        state = self.scanner.snapshot()
        self.assertEqual(state["phase"],"done",state)

    def render(self,bounds=BOX,offline=(),stop=None,**body):
        with catalog.connection(self.path) as db:
            return mosaic.render(db,{"width":64,"bounds":bounds,**body},offline,stop,self.cache)

    def test_quality_fills_valid_pixels_and_filters_do_not_infer(self):
        scene(self.folder/"clear.tif",20,hole="nodata",acquired="2019-01-01",cloud=0)
        scene(self.folder/"recent.tif",120,acquired="2025-02-01",cloud=45,size=128)
        scene(self.folder/"unknown.tif",200)
        self.sync()
        files = {f:f.read_bytes() for f in self.folder.iterdir()}
        with patch("socket.socket.connect",side_effect=AssertionError("network")):
            full = self.render(policy="clear")
        self.assertEqual([r["used"] for r in full["items"]],[50,50,0])
        self.assertEqual(full["center_id"],full["items"][1]["id"])
        self.assertEqual(full["valid"],100)
        self.assertEqual(full["items"][0]["coverage"],100)
        self.assertIsNone(full["items"][-1]["cloud_pct"])
        self.assertFalse(full["items"][-1]["acquired"])
        pixels = decoded(full)
        self.assertTrue((pixels[:,:32,:3]==20).all())
        self.assertTrue((pixels[:,32:,:3]==120).all())
        self.assertTrue((pixels[:,:,3]==255).all())
        for policy in ("detail","latest"):
            self.assertEqual(self.render(policy=policy)["items"][0]["name"],"recent.tif")
        old = self.render(max_cloud=10)
        self.assertEqual(len(old["items"]),1)
        self.assertEqual(old["valid"],50)
        self.assertIsNone(old["center_id"])
        self.assertTrue((decoded(old)[:,32:,3]==0).all())
        self.assertEqual(len(self.render(acquired_from="2024-01-01")["items"]),1)
        self.assertEqual(self.render(acquired_to="1980-01-01")["items"],[])
        self.assertEqual(files,{f:f.read_bytes() for f in self.folder.iterdir()})

    def test_projection_alpha_and_region_mask(self):
        scene(self.folder/"left.tif",30,hole="alpha",cloud=1)
        scene(self.folder/"right.tif",220,[40.5,30,41,31],crs="EPSG:3857",cloud=20)
        scene(self.folder/"outside.tif",62,[41,30,42,31])
        self.sync()
        result = self.render(policy="coverage")
        self.assertEqual(result["valid"],100)
        self.assertEqual(len(result["items"]),2)
        self.assertEqual(result["items"][0]["name"],"left.tif")
        self.assertTrue((decoded(result)[:,32:,0]==220).all())
        with catalog.connection(self.path) as db:
            area = shapely.box(*BOX).difference(shapely.box(40.25,30.25,40.75,30.75))
            project = districts.edit(db,dict(action="create",name="پوشش"),area)
        result = self.render(bounds=None,project=project["key"])
        self.assertEqual(result["valid"],100)
        self.assertEqual(result["bounds"],BOX)
        self.assertEqual(decoded(result)[32,32,3],0)
        self.assertIsNone(result["center_id"])
        self.assertIsNotNone(result["pitch"])

    def test_rotated_footprint_and_antimeridian_sides(self):
        scene(self.folder/"rotated.tif",17,rotate=45)
        scene(self.folder/"dateline.tif",90,[179,30,181,31])
        self.sync()
        result = self.render()
        self.assertAlmostEqual(result["items"][0]["coverage"],82.84,delta=.2)
        self.assertAlmostEqual(result["valid"],82.84,delta=2)
        self.assertEqual(decoded(result)[0,0,3],0)
        world = self.render([-180,30,180,31],width=1440)
        self.assertAlmostEqual(next(r["used"] for r in world["items"] if r["name"]=="dateline.tif"),100*2/360,places=3)
        self.assertTrue((decoded(world)[1,[0,-1],0]==90).all())
        for west in (179,-180):
            side = self.render([west,30,west+1,31])
            self.assertEqual(side["valid"],100)
            self.assertEqual(decoded(side)[32,32,0],90)
            self.assertIn("۱۸۰",self.render(None,id=side["center_id"])["warnings"][0])

    def test_cache_identity_disconnected_and_offline_source(self):
        path = self.folder/"one.tif"
        scene(path,22)
        self.sync()
        first = self.render()
        self.assertEqual(self.render(None)["items"],first["items"])
        with patch.object(mosaic,"open_raster",side_effect=AssertionError("cached raster")):
            self.assertEqual(self.render(),first)
            self.assertEqual(self.render(offline=[str(self.folder)])["valid"],0)
            self.assertEqual(self.render(root_id=0)["valid"],0)
        scene(path,99,size=80)
        stale = self.render()
        self.assertEqual(stale["valid"],0)
        self.assertTrue(stale["items"][0]["error"])
        self.sync()
        self.assertEqual(decoded(self.render())[0,0,0],99)
        with catalog.connection(self.path) as db:
            db.execute("INSERT INTO paused_roots SELECT id FROM roots WHERE id>0")
        self.assertEqual(self.render()["items"],[])
        with catalog.connection(self.path) as db:
            db.execute("DELETE FROM paused_roots")
            db.execute("UPDATE images SET manual=1 WHERE root_id>0")
        self.assertEqual(self.render()["items"],[])

    def test_limits_errors_and_cancellation(self):
        for i in range(3):
            scene(self.folder/f"{i}.tif",30+i,[40+i,30,41+i,31])
        self.sync()
        wide = [40,30,43,31]
        with patch.object(mosaic,"MAX_SCENES",1):
            partial = self.render(wide)
            self.assertTrue(partial["limited"])
            self.assertEqual(len(partial["items"]),1)
            self.assertLess(partial["valid"],40)
        with patch.object(mosaic,"MAX_BOXES",2):
            self.assertTrue(self.render(wide)["limited"])
        with patch.object(mosaic,"MAX_SHAPES",1):
            self.assertTrue(self.render(wide)["limited"])
        self.render(wide,width=600)
        self.assertLessEqual(self.cache.size,self.cache.budget)
        for opts in (dict(bounds=[0,0,0,0]),dict(width=9999),dict(policy="guess"),dict(max_cloud=-1),
                     dict(acquired_from="2024-01-30",acquired_to="2023-01-01"),dict(project="x")):
            with self.assertRaises(ValueError):
                self.render(**opts)
        stop = Event()
        stop.set()
        with self.assertRaises(ValueError):
            self.render(stop=stop)
