"""Synthetic meadow with known RPC00B relief displacement and local terrain."""
import json
from pathlib import Path
import tempfile
import unittest
import warnings

import numpy as np
import rasterio
from rasterio.errors import NotGeoreferencedWarning
from rasterio.transform import RPCTransformer, from_bounds

from bank.ortho_model import BAD_DEM, BAD_GEOMETRY, BAD_HEIGHT, BAD_RPC, Model, NO_TERRAIN
from bank.safety import open_tiff


def _coeff(i, value):
    values = [0.] * 20
    values[i] = value
    return values


def make_scene(folder, *, embedded=True, height=50, size=128):
    """A synthetic landscape. The DEM may be a scalar or a size × size array."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    src, dem = folder/"meadow.tif", folder/"terrain.tif"
    sample = _coeff(1, 1.25)
    sample[3] = .25
    rpc = rasterio.rpc.RPC(
        height_off=0, height_scale=200, lat_off=45, lat_scale=.01,
        long_off=11, long_scale=.01, line_off=(size-1)/2, line_scale=size/2,
        samp_off=(size-1)/2, samp_scale=size/2, line_den_coeff=_coeff(0, 1),
        line_num_coeff=_coeff(2, -1.25), samp_den_coeff=_coeff(0, 1), samp_num_coeff=sample)
    options = dict(driver="GTiff", width=size, height=size, tiled=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with rasterio.open(src, "w", count=3, dtype="uint8", **options) as ds:
            if embedded:
                ds.update_tags(ns="RPC", **rpc.to_gdal())
            for _, win in ds.block_windows(1):
                x = (np.arange(win.width)+win.col_off)/size
                y = (np.arange(win.height)[:, None]+win.row_off)/size
                texture = 14*np.sin(72*x+6*y) + 11*np.cos(48*y-7*x)
                river = abs(y-.48-.17*np.sin(6*x)) < .05
                data = np.stack([np.where(river, 33, 55+130*x+texture),
                                 np.where(river, 106, 100+110*y+texture),
                                 np.where(river, 150, 55+texture)])
                ds.write(data.astype("uint8"), window=win)
    with rasterio.open(dem, "w", count=1, dtype="float32", nodata=-9999,
                       crs=4326, transform=from_bounds(10.988, 44.988, 11.012, 45.012, size, size),
                       **options) as ds:
        grid = np.broadcast_to(np.asarray(height, np.float32), ds.shape)
        for _, win in ds.block_windows(1):
            ds.write(grid[win.toslices()], 1, window=win)
        ds.set_band_unit(1, "m")
    return src, dem, json.dumps(rpc.to_gdal())


class OrthoModelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.src, self.dem, self.text = make_scene(self.root)

    def test_pixel_convention_terrain_and_outline(self):
        for h, col, west in [(0, 63.5, 10.992), (50, 67.5, 10.9915), (-50, 59.5, 10.9925)]:
            s, d, _ = make_scene(self.root, height=h)
            with open_tiff(s) as src, open_tiff(d) as dem:
                model = Model(src, dem)
                self.assertEqual(model.metadata["origin"], "embedded")
                self.assertEqual(len(model.footprint), 64)
                np.testing.assert_allclose(model.footprint[::16],
                    [(west, 45.008), (west+.016, 45.008), (west+.016, 44.992), (west, 44.992)],
                    atol=1e-9, rtol=0)
                self.assertEqual(model.metadata["edge_terrain_samples"], 64)
                x, y, good = model.source_pixels([[11., 11.009, 11.011, 200.]], [[45.]*4])
                np.testing.assert_array_equal(good, [[True, True, False, False]])
                np.testing.assert_allclose(x, [[col, col+72, np.nan, np.nan]])
                np.testing.assert_allclose(y, [[63.5, 63.5, np.nan, np.nan]])

    def test_nonlinear_against_gdal(self):
        s, d, text = make_scene(self.root, embedded=False)
        fields = json.loads(text)
        # Exercise all four polynomials, including mixed and cubic RPC00B terms.
        rng = np.random.default_rng(71)
        for name in ("SAMP_DEN_COEFF", "SAMP_NUM_COEFF", "LINE_DEN_COEFF", "LINE_NUM_COEFF"):
            coeff = np.array(fields[name].split(), dtype=float)
            coeff[1:] += rng.uniform(-.003, .003, size=19)
            fields[name] = coeff.tolist()
        fields["HEIGHT_OFF"] = 10
        with open_tiff(s) as src, open_tiff(d) as dem:
            model = Model(src, dem, json.dumps(fields))
            self.assertEqual(model.metadata["origin"], "json")
            lon, lat = 11+rng.uniform(-.007, .007, (10, 8)), 45+rng.uniform(-.007, .007, (10, 8))
            x, y, good = model.source_pixels(lon, lat)
            self.assertTrue(good.all())
            # GDAL returns image *corner* coordinates, so subtract 0.5.
            with RPCTransformer(model.rpc) as projection:
                row, col = projection.rowcol(lon.ravel(), lat.ravel(), [50]*lon.size, op=lambda v: v)
            np.testing.assert_allclose(x.ravel(), col-.5, atol=1e-10, rtol=0)
            np.testing.assert_allclose(y.ravel(), row-.5, atol=1e-10, rtol=0)

    def test_interpolates_scaled_dem_without_filling_holes(self):
        heights = np.zeros((128, 128))
        heights[:, 64:] = 100
        heights[64, 48] = -9999
        heights[45, 25] = np.nan
        heights[40:44, 80:86] = 1000
        s, d, _ = make_scene(self.root, height=heights)
        with rasterio.open(d, "r+") as ds:
            ds.scales = (.5,)
            ds.offsets = (10.,)
        with open_tiff(s) as src, open_tiff(d) as dem:
            model = Model(src, dem)
            coords = [(11., 45.)] + [dem.xy(r, c) for r, c in [(64, 48), (45, 25), (42, 83)]]
            lon, lat = np.asarray(coords).T
            x, _, good = model.source_pixels(lon, lat)
            np.testing.assert_array_equal(good, [True, False, False, False])
            self.assertAlmostEqual(x[0], 63.5+64*.25*35/200, places=8)

    def test_partial_dem_no_boundary_invention(self):
        heights = np.full((128, 128), -9999.)
        heights[50:78, 50:78] = 50
        s, d, _ = make_scene(self.root, height=heights)
        with open_tiff(s) as src, open_tiff(d) as dem:
            model = Model(src, dem)
            self.assertEqual(model.metadata["edge_terrain_samples"], 0)
            self.assertAlmostEqual(model.footprint[0][0], 10.992)
            x, _, valid = model.source_pixels([[11., 11.006]], [[45., 45.]])
            np.testing.assert_array_equal(valid, [[True, False]])
            np.testing.assert_allclose(x, [[67.5, np.nan]])

    def test_projected_utm_dem_and_mask(self):
        from rasterio.warp import transform_bounds
        bounds = transform_bounds(4326, 32632, 10.988, 44.988, 11.012, 45.012)
        with rasterio.open(self.dem, "w", driver="GTiff", width=128, height=128, count=1,
                           dtype="int16", crs="EPSG:32632",
                           transform=from_bounds(*bounds, 128, 128)) as ds:
            ds.write(np.full((128, 128), 40, dtype="int16"), 1)
            mask = np.ones((128, 128), bool)
            mask[:60, :] = False
            ds.write_mask(mask)
        with open_tiff(self.src) as src, open_tiff(self.dem) as dem:
            model = Model(src, dem)
            self.assertLess(model.metadata["edge_terrain_samples"], 64)
            x, _, valid = model.source_pixels([[11., 11.]], [[45., 45.003]])
            self.assertAlmostEqual(x[0, 0], 63.5+3.2)
            np.testing.assert_array_equal(valid, [[True, False]])

    def test_rejects_unusable_calibration(self):
        with open_tiff(self.src) as src, open_tiff(self.dem) as dem:
            with self.assertRaisesRegex(ValueError, "داخلی"):
                Model(src, dem, self.text)
        s, d, text = make_scene(self.root, embedded=False)
        fields = json.loads(text)
        with open_tiff(s) as src, open_tiff(d) as dem:
            with self.assertRaisesRegex(ValueError, "سنجنده"):
                Model(src, dem)
            for wrong in ["null", "{", " "*33000, "[]", "9"*10000, text.replace('"LAT_OFF"', '"LINE_OFF"'),
                          json.dumps(dict(fields, EXTRA="unexpected")),
                          json.dumps(dict(fields, LAT_OFF="NaN")), json.dumps(dict(fields, LAT_OFF="4_5")),
                          json.dumps(dict(fields, LAT_OFF=99)), json.dumps(dict(fields, LONG_OFF=-181)),
                          json.dumps(dict(fields, HEIGHT_SCALE="1e-500")),
                          json.dumps(dict(fields, SAMP_NUM_COEFF="1 2 3")),
                          json.dumps(dict(fields, LONG_SCALE=0)), json.dumps(dict(fields, LINE_OFF=True))]:
                with self.subTest(wrong=wrong[:20]), self.assertRaisesRegex(ValueError, BAD_RPC):
                    Model(src, dem, wrong)
            with self.assertRaisesRegex(ValueError, "به ارتفاع"):
                Model(src, dem, json.dumps(dict(fields, SAMP_NUM_COEFF=_coeff(1, 1.25))))
            for wrong in [{"LINE_DEN_COEFF": [0.]*20},
                          {"SAMP_DEN_COEFF": [1., 2.] + [0.]*18},
                          {"LINE_NUM_COEFF": fields["SAMP_NUM_COEFF"]},
                          {"LINE_NUM_COEFF": _coeff(8, 1.0)}]:
                with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, BAD_GEOMETRY):
                    Model(src, dem, json.dumps(dict(fields, **wrong)))

    def test_rejects_invalid_terrain_and_heights(self):
        with open_tiff(self.src) as src:
            for terrain in (None, src):
                with self.assertRaisesRegex(ValueError, BAD_DEM):
                    Model(src, terrain)
        for invalid in (-9999, -300, 600, np.nan, np.inf):
            s, d, _ = make_scene(self.root, height=invalid)
            with open_tiff(s) as src, open_tiff(d) as dem:
                with self.assertRaisesRegex(ValueError, NO_TERRAIN):
                    Model(src, dem)
        for change, message in [(lambda ds: ds.set_band_unit(1, "ft"), BAD_HEIGHT),
                                (lambda ds: ds.update_tags(VERTICAL_DATUM="EGM96"), BAD_HEIGHT),
                                (lambda ds: setattr(ds, "crs", rasterio.CRS.from_epsg(4269)), BAD_DEM)]:
            s, d, _ = make_scene(self.root)
            with rasterio.open(d, "r+") as ds:
                change(ds)
            with open_tiff(s) as src, open_tiff(d) as dem:
                with self.assertRaisesRegex(ValueError, message):
                    Model(src, dem)

    def test_cancellation_reaches_dem_iterations(self):
        def cancelled():
            raise RuntimeError("cancel request")
        with open_tiff(self.src) as src, open_tiff(self.dem) as dem:
            with self.assertRaisesRegex(RuntimeError, "cancel request"):
                Model(src, dem, stop=cancelled)

    def test_sparse_terrain_window_limit(self):
        # 24k x 24k sparsely encoded terrain. A naive read would need >2 GiB.
        s, d, _ = make_scene(self.root)
        size = 24576
        with rasterio.open(d, "w", driver="GTiff", width=size, height=size, count=1, tiled=True,
                           sparse_ok=True, dtype="float32", crs=4326,
                           transform=from_bounds(10.988, 44.988, 11.012, 45.012, size, size)):
            pass
        self.assertLess(d.stat().st_size, 1024**2)
        with open_tiff(s) as src, open_tiff(d) as dem:
            reads = []
            original = dem.read

            def bounded(*args, **kwargs):
                window = kwargs["window"]
                reads.append(window.width*window.height)
                return original(*args, **kwargs)

            dem.read = bounded
            model = Model(src, dem)
            points = np.linspace(-.008, .008, 32)
            x, y = np.meshgrid(11+points, 45+points)
            col, row, valid = model.source_pixels(x, y)
            self.assertTrue(valid.all())
            np.testing.assert_allclose(col, 63.5+(x-11)*8000)
            np.testing.assert_allclose(row, 63.5-(y-45)*8000)
            self.assertTrue(reads)
            self.assertLessEqual(max(reads), 1024**2)
            with self.assertRaises(ValueError):
                model.source_pixels(np.zeros((1025, 1024)), np.zeros((1025, 1024)))


if __name__ == "__main__":
    unittest.main()
