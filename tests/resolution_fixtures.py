"""Synthetic fields and an optional public NASA Blue Marble vegetation crop."""
import hashlib
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import Affine, from_origin
from rasterio.windows import Window

from bank import basemap, geo


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fields(path, dx=0., dy=0., *, height=226, width=318, mask=True, dtype="uint8",
           crs=32631, t=None, count=3, metadata=False, cloud=2., invert=False):
    """Continuous reflectances sampled at known phases. Never user files."""
    x, y = np.meshgrid(np.arange(width)+dx+.5, np.arange(height)+dy+.5)
    field = np.where(np.sin(x/17+y/40) >= 0, np.cos(y*.55), np.sin(x*.48))
    lum = 122 + 26*np.sin(.18*x) + 32*np.cos(.24*y) + 14*field + 14*np.sin(y*.08-x*.09)
    if invert:
        lum = 255-lum
    bands = np.stack([lum*(.86, 1.17, .68, 1.04)[i%4]+i for i in range(count)])
    if dtype == "uint16":
        bands *= 31
    if "float" in dtype:
        bands /= 255.
    opts = dict(driver="GTiff", width=width, height=height, count=count, dtype=dtype,
                tiled=True, blockxsize=128, blockysize=128)
    if crs:
        opts.update(crs=crs, transform=(t or from_origin(510000, 4900000, 3, 4))*Affine.translation(dx, dy))
    with rasterio.open(path, "w", **opts) as dst:
        dst.write(bands.astype(dtype))
        if mask:
            dst.write_mask(((x+y>45) & ((x-width*.3)**2+(y-height*.4)**2 > 13**2)).astype("uint8")*255)
        if cloud is not None:
            dst.update_tags(CLOUD_COVER=str(cloud))
        if metadata:
            dst.update_tags(DATE_ACQUIRED="2023-08-03", SENSOR="test", field="مرتع")
            dst.scales = tuple(.0001*(k+1) for k in range(count))
            dst.offsets = tuple(-.02*k for k in range(count))
            for k in range(1, count+1):
                dst.set_band_description(k, f"Band {k} • پوشش گیاهی")
                dst.set_band_unit(k, "reflectance")
                dst.update_tags(k, WAVELENGTH=str(400+80*k))
                dst.update_tags(k, ns="SPECTRAL", FWHM="20")
    return path


def vegetation(folder, scale=2, x=83500, y=31960):
    """Known reference: central South Island, New Zealand, NASA BMNG August 2004."""
    packed = geo.DATA/"satellite.tif"
    if not packed.is_file():
        packed = geo.DATA/"satellite.tif.001"
    if not packed.is_file():
        return None, None
    with basemap.open_image(packed) as ds:
        win = Window(x, y, 640, 480)
        reference = ds.read([1, 2, 3], window=win)
        reduced = np.rint(reference.reshape(3, 480//scale, scale, 640//scale, scale).mean(axis=(2, 4))).astype("uint8")
        transform = ds.window_transform(win)*Affine.scale(scale)
        crs = ds.crs
    name = Path(folder)/f"NASA_BMNG_{scale}x.tif"
    with rasterio.open(name, "w", driver="GTiff", width=640//scale, height=480//scale, crs=crs,
                       transform=transform, count=3, dtype="uint8") as ds:
        ds.write(reduced)
        ds.update_tags(CREDIT="NASA Earth Observatory, Reto Stöckli, August 2004")
    return name, reference
