"""Small real rotated and sparse raster fixtures. No desktop required."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import ColorInterp

from bank.native_raster import Frame, render


class RasterTests(unittest.TestCase):
    def test_rotated_mask_alpha_seams(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rgb.tif"
            m = Affine.translation(10, 20) * Affine.rotation(14) * Affine.scale(0.001, -0.001)
            y, x = np.indices((512, 512))
            rgb = np.stack([x % 255, y % 255, x // 2, np.where(y < 100, 0, 255)]).astype("uint8")
            with (
                rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True),
                rasterio.open(
                    path,
                    "w",
                    driver="GTiff",
                    width=512,
                    height=512,
                    count=4,
                    dtype="uint8",
                    tiled=True,
                    blockxsize=128,
                    blockysize=128,
                    crs="EPSG:4326",
                    transform=m,
                    BIGTIFF="YES",
                ) as ds,
            ):
                ds.colorinterp = (
                    ColorInterp.red,
                    ColorInterp.green,
                    ColorInterp.blue,
                    ColorInterp.alpha,
                )
                ds.write(rgb)
                ds.write_mask(np.where((x >= 150) & (x < 185), 0, 255).astype("uint8"))
            frame = Frame((10, 19.6, 10.487, 20.032), 487, 432, 1)
            (im,), levels, _ = render([{"path": path}], frame, Event())
            self.assertEqual(levels, [1])
            actual = np.frombuffer(im.constBits(), dtype=np.uint8).reshape(432, 487, 4)
            j, i = np.indices((432, 487))
            a, b = ~m * (10 + (i + 0.5) * 0.001, 20.032 - (j + 0.5) * 0.001)
            valid = (a >= 0) & (a < 512) & (b >= 100) & (b < 512) & ((a < 150) | (a >= 185))
            np.testing.assert_array_equal(actual[:, :, 3] > 0, valid)
            np.testing.assert_array_equal(
                actual[valid, :3], rgb[:3, b[valid].astype(int), a[valid].astype(int)].T
            )
            stop = Event()

            def cancel(_):
                stop.set()

            with self.assertRaises(ValueError):
                render([{"path": path}], frame, stop, progress=cancel)
            _, levels, _ = render([{"path": path}], Frame(frame.bounds, 42, 40, 1), Event())
            self.assertGreater(levels[0], 1)

    def test_missing_and_invalid(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "broken.tif"
            for create in (False, True):
                if create:
                    path.write_bytes(b"invalid")
                with self.assertRaisesRegex(ValueError, "broken.tif"):
                    render([{"path": path}], Frame((0, 0, 1, 1), 42, 42, 1), Event())
