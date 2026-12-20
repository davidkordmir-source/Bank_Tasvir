"""Pixel-grid and transfer-function checks with small real TIFF files."""

from threading import Event
from tempfile import TemporaryDirectory
from pathlib import Path
import hashlib
import unittest

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin

from bank import native_pixels as px


class Pixels(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "تصویر.tif"
        self.stop = Event()

    def create(self, data, **opts):
        c, h, w = data.shape
        with rasterio.open(
            self.path,
            "w",
            driver="GTiff",
            width=w,
            height=h,
            count=c,
            dtype=data.dtype,
            transform=from_origin(0, 1000, 2, 2),
            crs="EPSG:3857",
            **opts,
        ) as ds:
            ds.write(data)

    def test_big_and_classic_edges_and_probe(self):
        data = np.random.default_rng(77).integers(1, 255, (3, 129, 407), dtype="uint8")
        for big in (True, False):
            self.create(data, tiled=big, BIGTIFF="YES" if big else "NO")
            before = hashlib.sha256(self.path.read_bytes()).digest()
            with px.source(self.path) as ds:
                bands = [3, 2, 1]
                ranges = px.levels(ds, bands, "auto", self.stop)
                actual = np.hstack([px.tile(ds, bands, ranges, (1, x, 0), self.stop) for x in (0, 256)])
                np.testing.assert_array_equal(actual[:, :, :3], data[::-1].transpose(1, 2, 0))
                raw, a, xy = px.probe(ds, bands, 256, 50)
                self.assertEqual(raw, data[::-1, 50, 256].tolist())
                self.assertEqual(a, 255)
                self.assertAlmostEqual(xy[0], 513 / 111319.490793, places=8)
                self.assertEqual(px.metadata(ds)["res"], (2, 2))
                off = Event()
                off.set()
                self.assertIsNone(px.tile(ds, bands, ranges, (1, 0, 0), off))
            self.assertEqual(before, hashlib.sha256(self.path.read_bytes()).digest())

    def test_alpha_nodata_and_mask(self):
        data = np.full((4, 32, 32), 125, dtype="uint8")
        data[3, 0, 0] = data[1, 0, 1] = 0
        self.create(data, nodata=0)
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK="NO"), rasterio.open(self.path, "r+") as ds:
            ds.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
            mask = np.full(ds.shape, 255, dtype="uint8")
            mask[0, 2] = 0
            ds.write_mask(mask)
        with px.source(self.path) as ds:
            bands = px.metadata(ds)["bands"]
            ranges = px.levels(ds, bands, "auto", self.stop)
            tile = px.tile(ds, bands, ranges, (1, 0, 0), self.stop)
            self.assertEqual(tile[0, :4, 3].tolist(), [0, 0, 0, 125])

    def test_contrast_independent_of_spatial_detail(self):
        data = np.arange(512, dtype="uint16")[None, None, :] * 4
        self.create(data)
        with px.source(self.path) as ds:
            ranges = px.levels(ds, [1], (0, 2044), self.stop)
            values = np.hstack([px.tile(ds, [1], ranges, (1, x, 0), self.stop) for x in (0, 256)])
            np.testing.assert_array_equal(values[0, :, 0], np.rint(np.arange(512) * 255 / 511))
            self.assertEqual(px.probe(ds, [1], 256, 0)[0], [1024])
            self.assertGreater(px.levels(ds, [1], "auto", self.stop)[0][1], 1900)

    def test_palette(self):
        self.create(np.array([[[0, 1]]], dtype=np.uint8))
        with rasterio.open(self.path, "r+") as ds:
            ds.write_colormap(1, {0: (12, 44, 82), 1: (51, 100, 2)})
        with px.source(self.path) as ds:
            levels = px.levels(ds, [1], "auto", self.stop)
            self.assertEqual(
                px.tile(ds, [1], levels, (1, 0, 0), self.stop)[0, 1].tolist(), [51, 100, 2, 255]
            )

    def test_overview_does_not_replace_native_window(self):
        y, x = np.indices((1024, 1024))
        data = (20 + ((x + y) % 2) * 214).astype("uint8")
        self.create(data[None, :, :], tiled=True)
        with rasterio.open(self.path, "r+") as ds:
            ds.build_overviews([2, 4], rasterio.enums.Resampling.average)
        with px.source(self.path) as ds:
            self.assertEqual(px.metadata(ds)["overviews"], [2, 4])
            ranges = px.levels(ds, [1], "auto", self.stop)
            far = px.tile(ds, [1], ranges, (4, 0, 0), self.stop)
            self.assertTrue((far[:, :, 0] == 127).all())
            near = px.tile(ds, [1], ranges, (1, 256, 256), self.stop)
            np.testing.assert_array_equal(near[:, :, 0], data[256:512, 256:512])

    def test_large_sparse_without_overview(self):
        from rasterio.windows import Window

        with rasterio.open(
            self.path,
            "w",
            driver="GTiff",
            width=100000,
            height=100000,
            count=1,
            dtype="uint16",
            tiled=True,
            BIGTIFF="YES",
            SPARSE_OK="TRUE",
            transform=from_origin(0, 1000, 2, 2),
            crs="EPSG:3857",
        ) as ds:
            ds.write(np.full((256, 256), 5000, dtype="uint16"), 1, window=Window(50176, 50176, 256, 256))
        with px.source(self.path) as ds:
            ranges = [(0, 10000)]
            near = px.tile(ds, [1], ranges, (1, 50176, 50176), self.stop)
            self.assertTrue((near[:, :, 0] == 128).all())
            self.assertEqual(px.probe(ds, [1], 50200, 50200)[0], [5000])
            far = px.tile(ds, [1], ranges, (128, 32768, 32768), self.stop)
            self.assertEqual(far.shape, (256, 256, 4))
            self.assertEqual(far[:, :, 0].max(), 128)
