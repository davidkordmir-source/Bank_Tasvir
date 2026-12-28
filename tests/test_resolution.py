"""Non-destructive, disconnected tests for the three resolution paths."""
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.enums import ColorInterp as Color
from rasterio.transform import from_origin, Affine
from rasterio.windows import Window

from bank import catalog, resolution, scan, sr_common, sr_model, sr_writer, wavelet
from bank.safety import open_tiff, open_raster
from resolution_fixtures import fields, digest
from test_mosaic import Atlas
from test_ortho_formats import make_jp2


class ResolutionTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.base/"آرشیو آزمایشی"
        self.source.mkdir()
        self.db = self.base/"catalog.sqlite"
        catalog.initialize(self.db, Atlas())
        self.scanner = scan.Scanner(self.db, Atlas())
        self.addCleanup(self.scanner.close)
        self.service = self.scanner.resolution
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))

    def call(self, action="preview", phase="done", **settings):
        request = dict(action=action, mode="science", scale=2)
        request.update(settings)
        state = self.service.request(request)
        self.assertEqual(state["phase"], "running")
        self.service.worker.join(45)
        status = self.service.request(dict(action="status"))
        self.assertEqual(status["phase"], phase, status["message"])
        self.assertEqual(status["job"], state["job"])
        return status

    def export(self, paths=None, **settings):
        if paths:
            settings["paths"] = [str(path) for path in paths]
        before = self.call(**settings)
        self.assertEqual(before["result"]["scope"], "preview")
        result = self.call("start", preview_job=before["job"], **settings)["result"]
        self.assertEqual(result["scope"], "full")
        self.assertEqual(result["after"], before["result"]["after"])
        folder = Path(result["path"])
        report = json.loads((folder/"report.json").read_text())
        self.assertEqual(report["output_sha256"], digest(folder/"resolution.tif"))
        self.assertEqual(report["after_sha256"], digest(folder/"after.png"))
        self.assertEqual(report["before_sha256"], digest(folder/"before.png"))
        self.assertNotIn(str(self.source), (folder/"report.json").read_text())
        self.assertIsNone(report["effective_resolution"])
        return folder, report

    def expect_failure(self, reason, **settings):
        result = self.call(phase="failed", **settings)
        self.assertIn(reason, result["message"])
        return result

    def test_scientific_spectral_metadata_and_external_binary_mask(self):
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=False):
            path = fields(self.source/"مزرعه.tif", count=6, dtype="uint16", metadata=True,
                          t=from_origin(503000,5600000,1.3,2.1)*Affine.rotation(9))
        before = {p:digest(p) for p in self.source.iterdir()}
        self.assertEqual(len(before), 2)
        for scale in (2,4):
            folder, report = self.export([path], scale=scale, bands=[3,2,1], limits=[500, 3000])
            self.assertEqual(report["downsample_rmse"], [0.]*6)
            self.assertEqual(report["inputs"][0]["date"], "2023-08-03")
            self.assertEqual(report["inputs"][0]["sha256"], {p.name:v for p,v in before.items()})
            with open_tiff(path, sidecars=True) as src, open_tiff(folder/"resolution.tif") as dst:
                self.assertEqual(src.colorinterp, dst.colorinterp)
                self.assertEqual(src.dtypes, dst.dtypes)
                self.assertEqual(src.descriptions, dst.descriptions)
                self.assertEqual(src.scales, dst.scales)
                self.assertEqual(src.offsets, dst.offsets)
                self.assertEqual(src.units, dst.units)
                self.assertEqual(src.crs, dst.crs)
                self.assertEqual(src.bounds, dst.bounds)
                self.assertEqual(dst.transform, src.transform*Affine.scale(1/scale))
                self.assertEqual(dst.tags()["field"], "مرتع")
                self.assertEqual(dst.tags(3)["WAVELENGTH"], "640")
                self.assertEqual(dst.tags(6, ns="SPECTRAL")["FWHM"], "20")
                np.testing.assert_array_equal(dst.read(), sr_common.repeat(src.read(), scale))
                np.testing.assert_array_equal(dst.read_masks(), sr_common.repeat(src.read_masks(), scale))
        self.assertEqual({p:digest(p) for p in self.source.iterdir()}, before)

    def test_nodata_including_nan_alpha_and_valid_zero(self):
        for dtype, nodata in (("float32", float("nan")), ("uint16", 65535), ("int16", -32768)):
            path = fields(self.source/(dtype+".tif"), dtype=dtype, count=2, mask=False)
            with rasterio.open(path,"r+") as ds:
                a = ds.read(1)
                a[:25, 30:65] = nodata
                a[75:82] = 0
                ds.write(a,1)
                ds.nodata = nodata
            folder, report = self.export([path], scale=2)
            self.assertLess(report["coverage"], 100)
            with open_tiff(path) as src, open_tiff(folder/"resolution.tif") as dst:
                self.assertTrue(sr_writer.same_number(dst.nodata, nodata))
                np.testing.assert_array_equal(dst.read(), sr_common.repeat(src.read(), 2))
                np.testing.assert_array_equal(dst.read_masks(), sr_common.repeat(src.read_masks(), 2))
                self.assertEqual(dst.read_masks(1)[155, 4], 255)
        path = fields(self.source/"alpha.tif", count=4, mask=False)
        with rasterio.open(path, "r+") as ds:
            ds.colorinterp = (Color.red, Color.green, Color.blue, Color.alpha)
            alpha = ds.read(4)
            alpha[:30] = 0
            ds.write(alpha, 4)
        folder, _ = self.export([path])
        with open_tiff(path) as src, open_tiff(folder/"resolution.tif") as dst:
            np.testing.assert_array_equal(dst.read_masks(), sr_common.repeat(src.read_masks(), 2))
            np.testing.assert_array_equal(dst.read(4), sr_common.repeat(src.read(4), 2))

    def test_independent_nodata_stays_in_tiff_not_flattened_for_jp2(self):
        path = fields(self.source/"مزرعه.tif", mask=False)
        with rasterio.open(path,"r+") as ds:
            ds.nodata = 0
            ds.write(np.zeros((12, 12), dtype="uint8"), 1, window=Window(57, 78, 12, 12))
        preview = self.call(paths=[path], output="jp2")
        status = self.call("start", "failed", paths=[path], output="jp2", preview_job=preview["job"])
        self.assertIn("اعتبار مستقل", status["message"])
        self.assertFalse(list(self.service.folder.iterdir()))
        folder, _ = self.export([path])
        with open_tiff(folder/"resolution.tif") as out:
            self.assertEqual(out.read_masks(window=Window(114,156,1,1))[:,0,0].tolist(), [0,255,255])

    def test_sparse_non_byte_focus_controls_display_only(self):
        path = fields(self.source/"swath.tif", mask=False, height=800, width=800, dtype="uint16")
        with rasterio.open(path,"r+") as ds:
            mask = np.zeros(ds.shape, "uint8")
            mask[160:230, 160:230] = 255
            ds.write_mask(mask)
        self.expect_failure("روشنایی", paths=[path], focus=[100, 100])
        folder, report = self.export([path], focus=[10, 10])
        self.assertIn("preview", report["stretch"])
        with open_tiff(path) as src, open_tiff(folder/"resolution.tif") as dst:
            np.testing.assert_array_equal(dst.read()[:,::2,::2], src.read())

    def test_linear_geographic_and_absent_units(self):
        path = fields(self.source/"degrees.tif", crs=4326, t=from_origin(10,60,.0002,.0003))
        info = self.call(paths=[path],scale=4)["result"]
        self.assertEqual(info["units"], "degree")
        np.testing.assert_allclose(info["nominal_step"], [.00005, .000075])
        self.assertTrue(10 < info["center_metres"][0] < 12)
        self.assertTrue(32 < info["center_metres"][1] < 34)
        path = fields(self.source/"feet.tif", crs=2263, t=from_origin(990000,245000,10,20))
        info = self.call(paths=[path])["result"]
        self.assertEqual(info["units"], "US survey foot")
        self.assertEqual(info["source_step"], [10,20])
        np.testing.assert_allclose(info["center_metres"], [3.048, 6.096], rtol=.002)
        plain = fields(self.source/"plain.tif", crs=None)
        for mode in ("ai", "science"):
            folder, report = self.export([plain], mode=mode)
            self.assertTrue(all(report[k] is None for k in ("epsg", "units", "source_step", "nominal_step", "center_metres")))
            with open_tiff(folder/"resolution.tif") as ds:
                self.assertIsNone(ds.crs)
                self.assertTrue(ds.transform.is_identity)
        self.expect_failure("مختصات", paths=[plain], output="jp2")
        self.expect_failure("زمین‌مرجع", paths=[plain,path], mode="multi", scene_confirmed=True)

    def test_ai_matches_opencv_and_preserves_mask_halo(self):
        import cv2
        path = fields(self.source/"gray.tif", count=1, width=367, height=289)
        digest0 = digest(path)
        for s in (2,4):
            with patch.object(cv2.ocl,"haveOpenCL",return_value=False):
                folder, report = self.export([path], scale=s, mode="ai", gpu=True, output="jp2")
            self.assertIn(sr_model.FALLBACK, report["warnings"])
            self.assertEqual(report["model"]["sha256"], sr_model.HASHES[s])
            self.assertEqual(report["model"]["backend"], "CPU")
            self.assertTrue(0 < report["modelled_pct"] < 100)
            self.assertTrue(report["extra"]["lossless"] and report["extra"]["alpha_added"])
            with open_tiff(folder/"resolution.tif") as dst, open_tiff(path) as src:
                value, mask = src.read(1), src.read_masks(1)>0
                obs = dst.read(1)
                self.assertEqual(dst.bounds, src.bounds)
                self.assertEqual(dst.shape, tuple(n*s for n in src.shape))
                np.testing.assert_array_equal(dst.read_masks(1)>0, sr_common.repeat(mask, s))
                self.assertEqual(np.count_nonzero(obs[~sr_common.repeat(mask, s)]), 0)
                # Compare interior and all internal tile seams against the upstream
                # OpenCV convenience API running the entire independent image.
                model = cv2.dnn_superres.DnnSuperResImpl_create()
                model.readModel(str(sr_model.MODELS/f"FSRCNN_x{s}.pb"))
                model.setModel("fsrcnn", s)
                expected = model.upsample(value)
                clean = cv2.erode(mask.astype("uint8"), np.ones((33,33),"uint8")).astype(bool)
                near = sr_common.repeat(mask & ~clean,s)
                np.testing.assert_array_equal(obs[near], sr_common.repeat(value,s)[near])
                clean[:16,:] = clean[-16:,:] = clean[:,:16] = clean[:,-16:] = False
                selected = sr_common.repeat(clean,s)
                np.testing.assert_allclose(obs[selected], expected[selected], atol=1)
                self.assertGreater(np.mean(obs[selected]!=sr_common.repeat(value,s)[selected]), .5)
            self.assertEqual(digest0,digest(path))

    def test_ai_disabled_when_bytes_not_verified_and_cpu_retry(self):
        import cv2
        path = fields(self.source/"rgb.tif")
        fake = self.base/"fake"
        fake.mkdir()
        (fake/"FSRCNN_x4.pb").write_bytes(b"corrupt")
        with patch.object(sr_model, "MODELS", fake), patch.object(cv2.dnn, "readNetFromTensorflow") as reader:
            self.assertEqual(self.service.request(dict(action="formats"))["models"], {"2":False,"4":False})
            self.expect_failure("مدل", mode="ai", scale=4, paths=[path])
            self.call(paths=[path])
            reader.assert_not_called()
        engine = sr_model.Engine(2, False, [])
        engine.gpu = True
        first = engine._infer
        def fail_gpu(a):
            if engine.gpu:
                raise RuntimeError("artificial OpenCL driver failure")
            return first(a)
        with patch.object(engine, "_infer", fail_gpu):
            self.assertEqual(engine.infer(np.ones((8, 8), "float32")).shape,(16,16))
        self.assertIn(sr_model.FALLBACK,engine.notes)
        self.assertFalse(engine.gpu)

    def test_jp2_active_catalog_renamed_and_repeatable_product(self):
        path = make_jp2(self.source/"فصل ۲.jp2", value=504)
        first = digest(path)
        self.scanner.start(str(self.source))
        self.scanner.worker.join(12)
        with catalog.connection(self.db) as db:
            number = db.execute("SELECT id FROM images WHERE root_id>0 AND name=?", (path.name,)).fetchone()[0]
        a, one = self.export(ids=[number],output="jp2")
        path = path.rename(self.source/"مرتع ۴.jp2")
        self.scanner.run(self.source, 1, set())
        b, two = self.export(ids=[number],output="jp2")
        self.assertEqual(digest(path), first)
        self.assertEqual(one["output_sha256"], two["output_sha256"])
        self.assertNotEqual(a,b)
        with open_raster(b/"resolution.jp2") as ds:
            self.assertTrue((ds.read(1) == 504).all())

    def test_drizzle_weights_against_independent_area_calculation(self):
        shifts = [(0.,0.),(.25,.5),(-1.5,.75)]
        paths = [fields(self.source/f"field{i}.tif",dx,dy,count=1,mask=False,dtype="float32")
                 for i,(dx,dy) in enumerate(shifts)]
        arrays = []
        for p in paths:
            with open_tiff(p) as ds:
                arrays.append(ds.read(1))
        for s in (2,4):
            folder, report = self.export(paths, mode="multi", scale=s, scene_confirmed=True)
            self.assertGreater(report["multiple_pct"],80)
            self.assertEqual(report["fusion"]["frames"][2]["offset_pixels"],[-1.5,.75])
            with open_tiff(folder/"resolution.tif") as dst, open_tiff(folder/"support.tif") as counts:
                self.assertEqual(dst.transform,counts.transform)
                support, values = counts.read(1), dst.read(1)
            for x,y in [(0,0),(132,15),(255,255),(256,256),(257,255),(78,36),(values.shape[1]-1, 23)]:
                weights, weighted, n = 0., 0., 0
                def overlap(i, j, delta):
                    center = j+.5+delta
                    return max(0., min((i+1)/s,center+.35)-max(i/s,center-.35))
                for (dx,dy), arr in zip(shifts,arrays):
                    touched = False
                    for a in range(max(0,x//s-4), min(arr.shape[1],x//s+5)):
                        for b in range(max(0,y//s-4), min(arr.shape[0],y//s+5)):
                            area = overlap(x,a,dx)*overlap(y,b,dy)
                            weights += area
                            weighted += area*float(arr[b,a])
                            touched |= area > 1e-10
                    n += touched
                self.assertEqual(support[y,x],n)
                self.assertAlmostEqual(values[y,x], weighted/weights, places=6)

    def test_multi_checks_scene_mask_and_grid(self):
        ref = fields(self.source/"one.tif", metadata=True, dtype="uint16")
        def other(name, x=.5, y=.5, **changes):
            return fields(self.source/(name+".tif"), x, y, metadata=True, dtype="uint16", **changes)
        valid = other("valid",cloud=None)
        infrared = other("infrared")
        with rasterio.open(infrared,"r+") as ds:
            ds.update_tags(1, WAVELENGTH="900")
        self.expect_failure("طیفی", mode="multi", paths=[ref,infrared], scene_confirmed=True)
        self.expect_failure("تأیید", mode="multi", paths=[ref,valid])
        for path, why in ((ref,"تکراری"), (other("integer",x=2,y=-1),"فاز"),
                          (other("shifted",x=200),"هم‌پوشانی"), (other("bands",count=4),"باند"),
                          (other("crs",crs=32632),"هم‌مقیاس"),(other("cloud",cloud=35),"ابر"),
                          (other("mismatch",invert=True),"هم‌خوانی"),
                          (other("pixel",t=from_origin(510000,4900000,2,4)),"هم‌مقیاس")):
            self.expect_failure(why, mode="multi", paths=[ref,path], scene_confirmed=True)
        folder, report = self.export([ref,valid], mode="multi", scene_confirmed=True)
        self.assertIn("ابر", " ".join(report["warnings"]))
        self.assertIsNone(report["fusion"]["frames"][1]["declared_cloud_pct"])
        with open_tiff(folder/"support.tif") as support, open_tiff(folder/"resolution.tif") as dst, open_tiff(ref) as ds:
            self.assertEqual(dst.scales, ds.scales)
            self.assertEqual(dst.units, ds.units)
            np.testing.assert_array_equal(dst.dataset_mask(),sr_common.repeat(ds.dataset_mask(),2))
            self.assertTrue((support.read(1)[dst.dataset_mask()==0]==0).all())

    def test_big_sparse_preview_tile_budget_and_insufficient_disk(self):
        source = self.source/"sparse.tif"
        with rasterio.open(source,"w",driver="GTiff",width=100000,height=67000,count=1,dtype="uint8",
                           BIGTIFF="YES", tiled=True, blockxsize=256,blockysize=256,SPARSE_OK="YES",
                           crs=32631,transform=from_origin(501000,5300000,1,1)) as ds:
            ds.write(np.full((512,512),128,"uint8"),1,window=Window(49744,33244,512,512))
        self.assertLess(source.stat().st_size, 4000000)
        config = dict(paths=[str(source)], mode="ai",scale=4)
        with patch.object(sr_model, "read", wraps=sr_common.read) as pixels:
            state = self.call(**config)
            self.assertEqual(pixels.call_count,1)
            win = pixels.call_args.args[1]
            self.assertLessEqual(win.width*win.height, 192**2)
        self.assertEqual(state["result"]["sample_count"],640**2)
        self.assertEqual(state["result"]["width"],400000)
        with patch("bank.sr_writer.shutil.disk_usage") as disk:
            disk.return_value.free = 1024
            fail = self.call("start","failed",preview_job=state["job"],**config)
            self.assertIn("فضای",fail["message"])
        self.assertFalse(list(self.service.folder.iterdir()))

    def test_stale_preview_and_nondestructive_cancellation(self):
        path = fields(self.source/"input.tif")
        with self.assertRaises(ValueError):
            self.service.request(dict(action="start",paths=[path],mode="science",scale=2))
        preview = self.call(paths=[path])
        self.expect_failure("تغییر",action="start",preview_job=preview["job"],paths=[path],scale=4)
        preview = self.call(paths=[path])
        with rasterio.open(path,"r+") as ds:
            ds.update_tags(updated="yes")
        self.expect_failure("تغییر",action="start",preview_job=preview["job"],paths=[path])
        first = digest(path)
        ready, release = Event(), Event()
        write = sr_writer.Writer.write
        def blocked(*args):
            write(*args)
            ready.set()
            release.wait(5)
        with patch.object(sr_writer.Writer, "write",blocked):
            prev = self.call(paths=[path])
            config = dict(mode="science",scale=2,paths=[path],action="start",preview_job=prev["job"])
            state = self.service.request(config)
            try:
                self.assertTrue(ready.wait(8))
                with self.assertRaises(ValueError):
                    self.service.request(config)
                with self.assertRaises(ValueError):
                    self.service.request(dict(action="cancel",job="other"))
                self.service.request(dict(action="cancel",job=state["job"]))
            finally:
                release.set()
            self.service.worker.join(10)
        self.assertEqual(self.service.request(dict(action="status"))["phase"], "cancelled")
        self.assertFalse(list(self.service.folder.iterdir()))
        self.assertEqual(digest(path), first)

    def test_invalid_inputs_and_provenance(self):
        ref = fields(self.source/"original.tif")
        link = self.source/"link.tif"
        link.symlink_to(ref)
        self.expect_failure("پیوند", paths=[link])
        for path in ("//invalid/share.tif", "https://example.invalid/a.tif", "/vsicurl/unsafe.tif", "a.tif"):
            self.expect_failure("مسیر",paths=[path])
        corrupt = self.source/"broken.tif"
        corrupt.write_bytes(b"not an image")
        self.expect_failure("تصویر",paths=[corrupt])
        for settings in (dict(scale=3),dict(scale=2.),dict(focus=[-1,5]),dict(gpu=1),
                         dict(scale=True),dict(mode="other"),dict(bands=[1,1,1]),dict(limits=[10,1])):
            self.call(phase="failed", paths=[ref], **settings)
        self.expect_failure("GCP",paths=[fields(self.source/"bad.tif",t=Affine(0,0,500,0,-1,30),crs=4326)])
        self.expect_failure("تبدیل مکانی", paths=[fields(self.source/"outside.tif", t=from_origin(15,210,.05,.05), crs=4326)])
        self.expect_failure("مقیاس", paths=[fields(self.source/"bands.tif",metadata=True)],output="jp2")
        with patch.object(wavelet,"_drivers",return_value={}):
            self.expect_failure("ECW", paths=[ref], output="ecw")
            self.expect_failure("JP2", paths=[ref], output="jp2")
        self.assertFalse(self.service.folder.exists())

    def test_prevent_unverified_publication_and_source_alias(self):
        ref = fields(self.source/"input.tif")
        preview = self.call(paths=[ref])
        with patch("bank.sr_writer.verify_profile",side_effect=ValueError(sr_writer.MISMATCH)):
            self.expect_failure("محصول",action="start",paths=[ref], preview_job=preview["job"])
        self.assertFalse(list(self.service.folder.iterdir()))
        self.service.folder = self.source/"output"
        self.scanner.start(str(self.source))
        self.scanner.worker.join(15)
        self.expect_failure("پوشه", paths=[ref])
        self.assertFalse(self.service.folder.exists())
