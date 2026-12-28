"""Exercise real catalog-to-HTTP downloads, including competing validity signals."""
import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
import tempfile
import threading
import unittest

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds

from bank import cartography, catalog
from bank.server import LocalServer


class ArchiveExports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        base = Path(tmp.name)
        src = base
        for i in range(5):
            src = src / (str(i) + " درخت و دریاچه " * 4 + "🌱")
        src.mkdir(parents=True)
        cls.src = src
        cls.transform = from_bounds(9,45,11,46,128,64)
        for name,count,dtype,nodata in (("thermal",1,"float32",-99),
                                        ("plants",1,"int16",-99),
                                        ("forest",4,"uint8",None),
                                        ("seasons",4,"uint16",65000)):
            with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(
                    src/(name+".tif"),"w",driver="GTiff",count=count,width=128,height=64,dtype=dtype,
                    nodata=nodata,transform=cls.transform,crs=4326) as ds:
                data = np.full((count,64,128),40,dtype)
                data[0,7,7] = 0
                if count==4:
                    ds.colorinterp = (ColorInterp.red,ColorInterp.green,ColorInterp.blue,ColorInterp.alpha)
                    data[1],data[2],data[3] = 60,80,np.iinfo(dtype).max
                    data[3,9,9] = 0
                    data[3,10,10] = 1
                if nodata is not None:
                    data[0,6,6] = nodata
                ds.write(data)
                ds.scales = tuple((i+1)*.5 for i in range(count))
                ds.offsets = (10,)*count
                for k in range(count):
                    ds.set_band_unit(k+1,"m")
                mask = np.full((64,128),255,"uint8")
                mask[:3] = 0
                ds.write_mask(mask)
                ds.update_tags(DATE_ACQUIRED="2023-09-19",SENSOR_ID="Synthetic")
        (src/"broken.jp2").write_bytes(b"not an image")
        (src/"broken.tif").write_bytes(b"II*\0")
        with rasterio.open(src/"بدون مرجع.tif","w",driver="GTiff",count=1,width=64,height=64,dtype="uint8") as ds:
            ds.write(np.ones(ds.shape,"uint8"),1)
            ds.update_tags(DATE_ACQUIRED="2021-01-01",ACQUISITION_DATE="2020-01-01",
                           CLOUD_COVER="17",CLOUDY_PIXEL_PERCENTAGE="15")
        cls.originals = cls.hashes()
        (base/"profile").mkdir()
        cls.server = LocalServer(base/"profile",0)
        cls.addClassCleanup(cls.server.server_close)
        t = threading.Thread(target=cls.server.serve_forever)
        t.start()
        cls.addClassCleanup(t.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.request("/api/scan",{"path":str(src)})
        cls.server.scanner.worker.join(30)
        with catalog.connection(cls.server.database) as db:
            cls.items = {r["name"]:dict(r) for r in db.execute("SELECT * FROM images WHERE root_id>0")}

    @classmethod
    def hashes(cls):
        return {f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in cls.src.iterdir()}

    @classmethod
    def request(cls,path,params,expected=200):
        conn = HTTPConnection(*cls.server.server_address,timeout=30)
        try:
            origin = "http://127.0.0.1:"+str(cls.server.server_port)
            conn.request("POST",path,json.dumps(params),{"Origin":origin,"Content-Type":"application/json",
                                                       "X-Bank-Tasvir":"1"})
            response = conn.getresponse()
            data = response.read()
            if response.status!=expected:
                raise AssertionError((response.status,data[:250]))
            return data
        finally:
            conn.close()

    def tearDown(self):
        self.assertEqual(self.originals,self.hashes())

    def download(self,name,expected=200,**extra):
        layer = dict(id=self.items[name]["id"])
        if name in ("forest.tif","seasons.tif"):
            layer["bands"] = [3,2,1]
        options = dict(layers=[layer],width=128,format="tif",action="export")
        options.update(extra)
        return self.request("/api/cartography",options,expected)

    def test_reopen_preserves_dataset_mask_nodata_alpha_and_units(self):
        for name in ("plants.tif","thermal.tif","forest.tif","seasons.tif"):
            with self.subTest(name=name), MemoryFile(self.download(name)) as mem, mem.open() as out:
                self.assertEqual(out.crs.to_epsg(),4326)
                self.assertEqual(out.transform,self.transform)
                self.assertEqual(out.units,("m",)*out.count)
                self.assertEqual(out.offsets,(10,)*out.count)
                self.assertEqual(out.tags()["SENSOR_ID"],"Synthetic")
                self.assertEqual(out.tags()["DATE_ACQUIRED"],"2023-09-19")
                expected = np.ones((64,128),bool)
                expected[:3] = False
                if name!="forest.tif":
                    expected[6,6] = False
                if out.count==3:
                    expected[9,9] = False
                    self.assertEqual(out.scales,(1.5,1,.5))
                    self.assertEqual(out.read()[:,10,10].tolist(),[80,60,40])
                else:
                    self.assertEqual(out.scales,(.5,))
                self.assertEqual(out.read(out.count)[7,7],0)
                np.testing.assert_array_equal(out.dataset_mask()>0,expected)

    def test_reproject_edge_and_refuse_oversize(self):
        with MemoryFile(self.download("seasons.tif",crs="EPSG:3857",bounds=[8,45,12,46])) as mem,mem.open() as out:
            self.assertEqual(out.crs.to_epsg(),3857)
            mask = out.dataset_mask()
            self.assertFalse(mask[:,:31].any())
            self.assertFalse(mask[0].any())
            self.assertTrue(mask[-2,70])
        self.download("plants.tif",400,width=4096,bounds=[9,45,10,46])
        self.download("plants.tif",400,width=10**9)
        self.download("plants.tif",400,bounds=[9,45.99,11,46],width=512)

    def test_bad_input_isolated_and_no_position_invented(self):
        for name in ("broken.jp2","broken.tif"):
            self.assertEqual(self.items[name]["geo_state"],"failed")
            self.download(name,400)
        bad = self.items["بدون مرجع.tif"]
        self.assertEqual(bad["geo_state"],"missing")
        self.assertIsNone(bad["lon"])
        self.assertFalse(bad["acquired"])
        self.assertEqual(bad["cloud_source"],"unknown")
        self.download(bad["name"],400)

    def test_closing_edge_can_cross_an_otherwise_simple_line(self):
        with self.assertRaises(ValueError):
            cartography.measure([[0,0],[0,2],[2,0],[3,2]])
        self.assertEqual(cartography.measure([[0,0],[1,0],[2,0]])["area_m2"],0)
