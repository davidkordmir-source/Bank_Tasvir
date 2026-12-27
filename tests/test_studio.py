"""Ordinary offline archive workflows including changes on disk and source pauses."""
import base64
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds

from bank import cartography as cart, catalog, geo, scan, studio


class LocalAtlas:
    def locate(self,*point):
        return "ایتالیا", "آلپ","IT"


def write(path, base=100, dated=True):
    # Synthetic broad Alpine landscape. Valid data in three distinct bands.
    data = np.full((3,64,128),base,dtype="uint16")
    data += np.arange(128,dtype="uint16")
    data[1] += 32
    data[2] += 64
    data[:,:4,:] = 0
    with rasterio.open(path,"w",driver="GTiff",count=3,dtype="uint16",nodata=0,
            crs="EPSG:4326",width=128,height=64,transform=from_bounds(9,45,11,46,128,64)) as ds:
        ds.write(data)
        if dated:
            ds.update_tags(SENSOR_ID="Scene Test",DATE_ACQUIRED="2019-03-15",CLOUD_COVER="12")


class Studio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.dbpath = root/"test.sqlite"
        self.a = root/"a"
        self.b = root/"b"
        self.a.mkdir()
        self.b.mkdir()
        self.path = self.a/"Alps.tif"
        write(self.path)
        shutil.copyfile(self.path,self.b/"copy.tif")
        write(self.b/"undated.tif",300,False)
        self.atlas = LocalAtlas()
        catalog.initialize(self.dbpath,self.atlas)
        self.scanner = scan.Scanner(self.dbpath,self.atlas)
        self.addCleanup(self.scanner.close)
        self.rescan(self.a)
        self.rescan(self.b)
        self.db = self.enterContext(catalog.connection(self.dbpath))
        self.item = catalog.results(self.db,dict(root_id=1))["items"][0]
        self.identifier = self.item["id"]
        self.body = {"layers":[{"id":self.identifier,"group":"طبیعت","opacity":1,"bands":[3,2,1]}]}

    def rescan(self,path):
        self.scanner.start(str(path))
        self.scanner.worker.join(10)
        self.assertEqual(self.scanner.snapshot()["phase"],"done")

    def act(self,action,**kwargs):
        with self.db:
            studio.modify(self.db,self.scanner,dict(action=action,**kwargs))

    def status(self):
        return studio.state(self.db,self.scanner)

    def test_filters_and_persistence(self):
        self.assertEqual(self.item["sensor"],"Scene Test")
        self.assertEqual(self.status()["counts"]["new"],3)
        filters = dict(sort="timeline",sensor="scene TEST",q="آلپ",acquired_from="2018-12-28",
                       acquired_to="2020-01-02",max_cloud="12",max_resolution="2000")
        self.act("save",name="آلپ کم‌ابر",filters=filters)
        with catalog.connection(self.dbpath) as other:
            saved = studio.state(other,self.scanner)["collections"][0]
            self.assertEqual(catalog.results(other,saved["filters"])["count"],2)
        for sort in ("newest","timeline"):
            self.assertEqual(catalog.results(self.db,dict(sort=sort))["items"][-1]["name"],"undated.tif")
        for opts in ({"acquired_to":"2021-01-01"},{"q":"uint16"},{"sensor":"Scene Test"},{"max_cloud":0}):
            count = 3 if opts.get("q") else 0 if "max_cloud" in opts else 2
            self.assertEqual(catalog.results(self.db,opts)["count"],count)
        self.act("save",name="خالی",filters={"max_cloud":"1"},id=saved["id"])
        self.act("delete",id=saved["id"])
        self.assertFalse(self.status()["collections"])
        for invalid in (dict(project="expired"),dict(sort="sql"),dict(max_cloud="nan"),dict(_selected=True)):
            with self.assertRaises(ValueError):
                self.act("save",name="bad",filters=invalid)

    def test_duplicates_review_and_pause(self):
        self.act("hash")
        self.scanner.duplicates.thread.join(10)
        self.assertEqual(self.status()["hashing"],dict(running=False,checked=2,errors=0))
        self.assertEqual(self.status()["counts"]["duplicates"],2)
        self.assertEqual([r["copies"] for r in catalog.results(self.db,{"view":"duplicates"})["items"]],[2,2])
        self.act("review",id=self.identifier,reviewed=True)
        self.assertEqual(catalog.results(self.db,dict(review="pending",view="duplicates"))["count"],1)
        self.scanner.enable(2,False)
        self.assertEqual(self.status()["counts"]["duplicates"],0)
        self.scanner.enable(2,True)
        self.assertEqual(self.status()["counts"]["duplicates"],2)
        path = self.path.rename(self.a/"new.tif")
        self.rescan(self.a)
        self.assertEqual(self.status()["counts"]["reviewed"],1)
        write(path,120)
        self.rescan(self.a)
        self.assertEqual(self.status()["counts"]["duplicates"],0)
        self.assertEqual(self.status()["counts"]["reviewed"],0)
        self.act("hash")
        self.act("stop")
        self.scanner.duplicates.thread.join(10)
        self.assertFalse(self.status()["hashing"]["running"])

    def test_board_and_report(self):
        self.act("pin",id=self.identifier)
        self.act("pin",id=self.identifier)
        self.act("note",id=self.identifier,note="سبز <script>alert(5)</script>",marks=[
            dict(x=.51,y=.37,text="دامنه‌های کوه <img>")])
        self.assertEqual(len(self.status()["board"]),1)
        report = studio.report(self.db).decode()
        self.assertIn("&lt;script&gt;",report)
        self.assertNotIn("<script>",report)
        self.assertIn("data:image/jpeg;base64,",report)
        self.assertIn("51.0000%",report)
        self.scanner.enable(1,False)
        self.assertNotIn("data:image/jpeg;base64,",studio.report(self.db).decode())
        self.scanner.enable(1,True)
        write(self.path,250)
        self.rescan(self.a)
        self.assertFalse(self.status()["board"][0]["available"])
        self.assertIn("سبز",self.status()["board"][0]["note"])
        self.act("unpin",id=self.identifier)
        self.assertTrue(self.path.exists())

    def test_slot_eviction(self):
        previews = geo.Previews(self.a)
        with patch.object(geo,"render",side_effect=[b"first",b"second",b"first"]) as mock:
            self.assertEqual(previews.get(self.item,False),b"first")
            self.assertEqual(previews.get(self.item,False),b"first")
            self.assertEqual(previews.get(dict(self.item,id=self.identifier+4096),False),b"second")
            self.assertEqual(previews.get(self.item,False),b"first")
            self.assertEqual(mock.call_count,3)

    def test_composite_layout_and_bounds(self):
        before = self.path.read_bytes()
        body = dict(self.body,title="<script>",bounds=[9,45,11,46])
        preview = cart.render(self.db,body)
        self.assertEqual(len(preview["histogram"]),256)
        self.assertAlmostEqual(sum(preview["histogram"])/(preview["width"]*preview["height"]),60/64,places=2)
        self.assertGreater(preview["scale_m"],0)
        image = Image.open(io.BytesIO(base64.b64decode(preview["png"])))
        self.assertEqual(image.getpixel((100,1))[-1],0)
        self.assertEqual(image.getpixel((100,100))[-1],255)
        layer = dict(body["layers"][0],brightness=100,opacity=0.5)
        brighter = cart.render(self.db,dict(body,layers=[layer]+body["layers"]))
        self.assertNotEqual(brighter["histogram"],preview["histogram"])
        self.assertIn("&lt;script&gt;",cart.layout(self.db,body).decode())
        for fmt in ("png","jpg"):
            data = cart.export(self.db,dict(body,format=fmt,width=256))
            self.assertEqual(Image.open(io.BytesIO(data)).size,(256,128))
        self.assertEqual(before,self.path.read_bytes())

    def test_raw_export_and_mask(self):
        body = dict(self.body,width=128,format="tif")
        body["layers"][0].update(brightness=-60,contrast=90)
        with MemoryFile(cart.export(self.db,body)) as mem, mem.open() as ds:
            self.assertEqual(ds.crs.to_epsg(),4326)
            self.assertEqual(ds.nodata,0)
            self.assertEqual(ds.dtypes[0],"uint16")
            self.assertEqual(ds.tags()["SENSOR_ID"],"Scene Test")
            self.assertEqual(ds.read(1)[12,6],170)
            self.assertEqual(ds.read(3)[12,6],106)
            self.assertFalse(ds.dataset_mask()[1].any())
        with MemoryFile(cart.export(self.db,dict(body,bounds=[9,45,10,46],crs="EPSG:3857"))) as mem, mem.open() as ds:
            self.assertEqual(ds.crs.to_epsg(),3857)
            self.assertLess(ds.read(3).max(),165)
        for change in (dict(width=5000),dict(bounds=[170,12,-170,14]),dict(crs="file:///"),
                       dict(layers=[dict(id=self.identifier,bands=[99])]),dict(layers=body["layers"]*9)):
            with self.assertRaises(ValueError):
                cart.export(self.db,dict(body,**change))
        self.scanner.enable(1,False)
        with self.assertRaises(ValueError):
            cart.render(self.db,body)

    def test_measure_and_bookmarks(self):
        result = cart.measure([[0,0],[1,0],[1,1],[0,1]])
        self.assertAlmostEqual(result["length_m"]/1000,333.57,places=1)
        self.assertAlmostEqual(result["area_m2"]/1e6,12363.7,places=1)
        for bad in ([[0,90],[0,95]],[[1,2]],[[179,1],[-179,0],[-179,1]]):
            with self.assertRaises(ValueError):
                cart.measure(bad)
        cart.bookmark(self.db,dict(name="آلپ",bounds=[9,45,11,46]))
        cart.bookmark(self.db,dict(name="آلپ",bounds=[8,45,11,46]))
        self.assertEqual(cart.bookmarks(self.db),[dict(name="آلپ",id=1,bounds=[8,45,11,46])])
        cart.bookmark(self.db,dict(id=1,delete=True))
        self.assertFalse(cart.bookmarks(self.db))
