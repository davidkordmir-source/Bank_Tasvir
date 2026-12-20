import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
import shapely as shp
from rasterio.enums import ColorInterp
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from bank import analysis, catalog, coverage
from bank.geo import footprint
from bank.server import LocalServer

REGION = shp.box(50, 35, 51, 36)


class CoverageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def image(self, values, *, crs="EPSG:4326", nodata=None, mask=None, external=False,
              bounds=REGION.bounds, rotate=False, alpha=False, big=False):
        path = self.work / ("آزمون.btf" if big else "آزمون.tif")
        n = 80000 if big else values.shape[-1]
        transform = from_bounds(*transform_bounds("EPSG:4326", crs, *bounds), n, n)
        if rotate:
            transform *= rasterio.Affine.rotation(45, (n/2,n/2))
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=not external), rasterio.open(
                path, "w", driver="GTiff", width=n, height=n, count=values.shape[0],
                dtype=values.dtype, crs=crs, transform=transform, nodata=nodata, tiled=True,
                blockxsize=256, blockysize=256, BIGTIFF="YES" if big else "NO", SPARSE_OK="YES") as ds:
            if not big:
                ds.write(values)
            if alpha:
                ds.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
            if mask is not None:
                ds.write_mask(mask)
        with rasterio.open(path) as ds:
            return dict(**footprint(ds), name=path.name, path=str(path), root_id=1, size=path.stat().st_size,
                        mtime=path.stat().st_mtime_ns, crs=crs, manual=None, sample=None, error=None)

    def test_whole_denominator_nodata_and_project_hole(self):
        data = np.ones((1,100,100), dtype="uint8")
        data[:,25:75,25:75] = 0
        row = self.image(data, nodata=0)
        stats = coverage.estimate(row, REGION)
        self.assertAlmostEqual(stats["geometric"],100)
        self.assertAlmostEqual(stats["valid"],75)
        self.assertTrue(stats["nodata"])
        self.assertAlmostEqual(coverage.estimate(row, shp.box(50,35,52,36))["valid"],37.5)
        hole = shp.box(50.25,35.25,50.75,35.75)
        self.assertEqual(coverage.estimate(row, hole)["valid"],0)
        self.assertAlmostEqual(coverage.estimate(row, REGION-hole)["valid"],100)
        self.assertEqual(len(list(self.work.iterdir())), 1)

    def test_mask_sidecar_internal_and_nodata_intersection(self):
        data = np.ones((1,100,100), dtype="uint8")
        data[:,:,:25] = 0
        mask = np.full((100,100),255,dtype="uint8")
        mask[:,75:] = 0
        for external in (False, True):
            row = self.image(data, mask=mask, nodata=0, external=external)
            before = {f:f.read_bytes() for f in self.work.iterdir()}
            result = coverage.estimate(row, REGION)
            self.assertTrue(result["mask"] and result["nodata"])
            self.assertAlmostEqual(result["valid"],50)
            self.assertEqual(before, {f:f.read_bytes() for f in self.work.iterdir()})

    def test_rgb_all_bands_and_alpha(self):
        data = np.full((4,100,100),255,dtype="uint8")
        data[1,:,:25] = 0
        data[3,:,75:] = 0
        data[3,:,50:75] = 128
        result = coverage.estimate(self.image(data, nodata=0, alpha=True), REGION)
        self.assertTrue(result["alpha"])
        self.assertEqual(result["bands"],[1,2,3])
        self.assertAlmostEqual(result["valid"],50)

    def test_alpha_without_nodata_and_unreadable_sidecar(self):
        data = np.full((4,100,100),1,dtype="uint8")
        data[3,:25,:] = 0
        row = self.image(data,alpha=True)
        result = coverage.estimate(row, REGION)
        self.assertTrue(result["alpha"])
        self.assertFalse(result["mask"] or result["nodata"])
        self.assertAlmostEqual(result["valid"],75,delta=.3)
        Path(row["path"]+".msk").write_bytes(b"broken")
        with self.assertRaises(ValueError):
            coverage.estimate(row, REGION)

    def test_truncated_tile_and_nonstandard_blocks(self):
        row = self.image(np.ones((1,100,100),dtype="uint8"))
        path = Path(row["path"])
        with path.open("r+b") as file:
            file.truncate(row["size"]//2)
        with self.assertRaises(ValueError):
            coverage.estimate(dict(row,mtime=path.stat().st_mtime_ns,size=path.stat().st_size),REGION)
        coords = np.arange(2000)
        ids = coverage.subwindows(coords, 704)
        for key in np.unique(ids):
            group = coords[ids == key]
            self.assertLessEqual(len(group), coverage.MAX_SIDE)
            self.assertEqual(group[0]//704, group[-1]//704)

    def test_undeclared_black_and_nonfinite(self):
        data = np.zeros((1,100,100),dtype="float32")
        data[:,:,:25] = np.nan
        data[:,:,25:50] = np.inf
        result = coverage.estimate(self.image(data),REGION)
        self.assertFalse(result["mask"] or result["nodata"] or result["alpha"])
        self.assertAlmostEqual(result["valid"],50)

    def test_projected_rotated_and_dateline(self):
        data = np.ones((1,100,100),dtype="uint8")
        data[:,:,:25] = 0
        for crs in ("EPSG:3857","EPSG:32639"):
            row = self.image(data,crs=crs,nodata=0)
            self.assertAlmostEqual(coverage.estimate(row,REGION)["valid"],75,delta=.5)
        rotated = self.image(data,rotate=True,nodata=0)
        stats = coverage.estimate(rotated,shp.box(49,34,52,37))
        self.assertAlmostEqual(stats["valid"]/stats["geometric"],.75,delta=.01)
        crossing = self.image(data,bounds=(179,35,181,36),nodata=0)
        stats = coverage.estimate(crossing,analysis.rectangle(179,35,-179,36))
        self.assertAlmostEqual(stats["valid"],75,delta=.25)

    def test_latitude_weighting(self):
        data = np.ones((1,100,100),dtype="uint8")
        data[:,:50,:] = 0
        bounds = (10,0,11,60)
        row = self.image(data,bounds=bounds,nodata=0)
        stats = coverage.estimate(row,shp.box(*bounds))
        expected = 100*np.sin(np.deg2rad(30))/np.sin(np.deg2rad(60))
        self.assertAlmostEqual(stats["valid"], expected,delta=.25)

    def test_changed_broken_and_missing_are_unknown(self):
        row = self.image(np.ones((1,100,100),dtype="uint8"))
        path = Path(row["path"])
        for bad in (dict(row,mtime=0),dict(row,manual=1),dict(row,sample=0)):
            with self.assertRaises(ValueError):
                coverage.estimate(bad,REGION)
        path.write_bytes(b"unreadable")
        with self.assertRaises(ValueError):
            coverage.estimate(dict(row,mtime=path.stat().st_mtime_ns,size=path.stat().st_size),REGION)
        path.unlink()
        with self.assertRaises(ValueError):
            coverage.estimate(row,REGION)

    def test_bigtiff_bounded_windows_and_cancellation(self):
        row = self.image(np.zeros((1,1,1),dtype="uint8"),big=True,nodata=0)
        with open(row["path"], "rb") as handle:
            self.assertEqual(handle.read(4),b"II+\x00")
        with patch("bank.coverage.valid_samples",wraps=coverage.valid_samples) as reads:
            result = coverage.estimate(row,REGION)
            self.assertEqual(result["valid"],0)
            self.assertLessEqual(result["samples"],coverage.MAX_SAMPLES)
            self.assertLessEqual(reads.call_count,coverage.MAX_WINDOWS)
            for call in reads.call_args_list:
                for axis in call.args[3:5]:
                    self.assertLess(np.ptp(axis),coverage.MAX_SIDE)
        cancel = threading.Event()
        sample = coverage.valid_samples
        def interrupt(*args):
            output = sample(*args)
            cancel.set()
            return output
        with patch("bank.coverage.valid_samples",side_effect=interrupt) as reads:
            with self.assertRaisesRegex(ValueError,"لغو"):
                coverage.estimate(row,REGION,cancel)
            self.assertLessEqual(reads.call_count,2)

    def test_http_cancel_and_cleanup(self):
        row = self.image(np.ones((1,100,100),dtype="uint8"))
        with LocalServer(self.work,0) as server:
            with catalog.connection(server.database) as db:
                db.execute("INSERT INTO roots(id,path) VALUES(1,'tmp')")
                catalog.save_images(db,[row])
                image_id = db.execute("SELECT id FROM images WHERE root_id=1").fetchone()[0]
            running = threading.Event()
            def hold(row,region,event):
                running.set()
                event.wait(timeout=5)
                coverage.check_cancelled(event)
                return {}
            def post(suffix):
                body = json.dumps(dict(ticket="test",id=image_id,bbox="50,35,51,36")).encode()
                url = f"http://127.0.0.1:{server.server_port}/api/coverage" + suffix
                req = urllib.request.Request(url,data=body,headers={"X-Bank-Tasvir":"1"})
                try:
                    with urllib.request.urlopen(req,timeout=10) as res:
                        return json.load(res)
                except urllib.error.HTTPError as exc:
                    return json.load(exc)
            worker = threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                with patch("bank.coverage.estimate",side_effect=hold):
                    responses = []
                    task = threading.Thread(target=lambda: responses.append(post("")))
                    task.start()
                    self.assertTrue(running.wait(5))
                    self.assertTrue(post("/cancel")["cancelled"])
                    task.join(timeout=10)
                    self.assertIn("لغو",responses[0]["error"])
                    self.assertFalse(server.coverage_jobs)
                self.assertAlmostEqual(post("")["valid"],100)
            finally:
                server.shutdown()
                worker.join()
