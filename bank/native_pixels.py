"""Read-only source-grid renderer. No thumbnails, JPEG or warp in the 1:1 path."""

import math
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import ColorInterp, Resampling
from rasterio.windows import Window
from rasterio.warp import transform

from .coverage import explicit_mask, mask_block_bytes
from .geo import OPTIONS, display_bands

TILE = 256


@contextmanager
def source(path, stamp=None):
    path = Path(path)
    if stamp and path.stat().st_mtime_ns != stamp:
        raise ValueError("فایل تغییر کرده است. پوشه را دوباره بررسی کنید.")
    options = {**OPTIONS, "GDAL_DISABLE_READDIR_ON_OPEN": "TRUE"}
    with rasterio.Env(**options), rasterio.open(path, driver="GTiff", GEOREF_SOURCES="INTERNAL") as ds:
        size = sum(h * w * np.dtype(t).itemsize for (h, w), t in zip(ds.block_shapes, ds.dtypes))
        if size + mask_block_bytes(ds) > 64 * 1024**2:
            raise ValueError("حجم یک بلوک از حد امن ۶۴ مگابایت بیشتر است.")
        yield ds


def metadata(ds):
    return dict(
        width=ds.width,
        height=ds.height,
        count=ds.count,
        bands=display_bands(ds),
        crs=ds.crs.to_string() if ds.crs else "بدون مرجع",
        res=ds.res,
        dtype=ds.dtypes[0],
        overviews=ds.overviews(1),
    )


def read(ds, bands, win, shape, average=False):
    # Keep data, explicit mask, declared nodata and alpha independent. GDAL
    # can hide one behind another in a single masked=True read.
    alpha = np.full(shape, 255, dtype=np.uint8)
    method = Resampling.average if average else Resampling.nearest
    values = []
    for band in bands:
        a = ds.read(band, window=win, out_shape=shape, resampling=method)
        bad = ~np.isfinite(a)
        nodata = ds.nodatavals[band - 1]
        if nodata is not None:
            bad |= a == nodata
        if explicit_mask(ds.mask_flag_enums[band - 1]):
            bad |= ds.read_masks(band, window=win, out_shape=shape) == 0
        alpha[bad] = 0
        values.append(a)
    if ColorInterp.alpha in ds.colorinterp:
        index = ds.colorinterp.index(ColorInterp.alpha) + 1
        a = ds.read(index, window=win, out_shape=shape)
        full = np.iinfo(a.dtype).max if a.dtype.kind in "ui" else 1
        opacity = np.nan_to_num(a.astype(float) / full).clip(0, 1)
        alpha = np.minimum(alpha, np.rint(255 * opacity).astype("uint8"))
    return values, alpha


def probe(ds, bands, x, y):
    if not (0 <= x < ds.width and 0 <= y < ds.height):
        raise ValueError("خارج از تصویر")
    data, opacity = read(ds, bands, Window(x, y, 1, 1), (1, 1))
    pos = None
    if ds.crs and not ds.transform.is_identity and ds.transform.determinant:
        a, b = ds.xy(y, x)
        try:
            lon, lat = transform(ds.crs, "EPSG:4326", [a], [b])
            if math.isfinite(lon[0]) and math.isfinite(lat[0]):
                pos = lon[0], lat[0]
        except rasterio.errors.RasterioError:
            pass
    return [v.item() for v in data], opacity.item(), pos


def magnitude(a):
    return np.abs(a) if np.iscomplexobj(a) else a


def levels(ds, bands, mode, stop):
    """One transfer function per band across every tile and zoom."""
    if ds.colorinterp[bands[0] - 1] == ColorInterp.palette and len(bands) == 1:
        cmap = ds.colormap(bands[0])
        table = np.zeros((max(cmap) + 1, 4), dtype="uint8")
        for k, v in cmap.items():
            table[k] = v
        return table
    if isinstance(mode, tuple):
        return [mode] * len(bands)
    if mode == "direct" or (mode == "auto" and all(ds.dtypes[b - 1] == "uint8" for b in bands)):
        return [(0, 255)] * len(bands)
    samples = [[] for _ in bands]
    # At most 16 small windows regardless of raster dimensions.
    w, h = min(64, ds.width), min(64, ds.height)
    for y in np.unique(np.linspace(0, ds.height - h, 4, dtype=int)):
        for x in np.unique(np.linspace(0, ds.width - w, 4, dtype=int)):
            if stop.is_set():
                return
            data, alpha = read(ds, bands, Window(int(x), int(y), w, h), (h, w))
            for dest, v in zip(samples, data):
                dest.append(magnitude(v[alpha > 0]))
    ranges = []
    for parts in samples:
        values = np.concatenate(parts)
        lo, hi = np.percentile(values, [2, 98]) if values.size else (0, 255)
        if hi <= lo:
            lo, hi = min(0, float(values.min())), max(1, float(values.max()))
        ranges.append((float(lo), float(hi)))
    return ranges


def rgba(values, alpha, ranges):
    if isinstance(ranges, np.ndarray):
        out = ranges[values[0]]
        out[:, :, 3] = np.minimum(out[:, :, 3], alpha)
        return out
    out = np.empty((*alpha.shape, 4), dtype="uint8")
    for i, (v, (lo, hi)) in enumerate(zip(values, ranges)):
        if v.dtype == np.uint8 and (lo, hi) == (0, 255):
            out[:, :, i] = v
        else:
            scaled = (magnitude(v).astype(float) - lo) / (hi - lo) * 255
            out[:, :, i] = np.rint(np.nan_to_num(scaled).clip(0, 255))
    if len(values) == 1:
        out[:, :, 1:3] = out[:, :, 0:1]
    out[:, :, 3] = alpha
    return out


def tile(ds, bands, ranges, key, stop):
    step, x, y = key
    w, h = min(TILE * step, ds.width - x), min(TILE * step, ds.height - y)
    nx, ny = math.ceil(w / step), math.ceil(h / step)
    out = np.empty((ny, nx, 4), dtype="uint8")
    # Decimated nearest reads let GDAL use overviews. Limit calls without
    # pyramids, including cancellation checkpoints on very sparse previews.
    chunk = TILE if ds.overviews(bands[0]) else max(8, min(TILE, 1024 // step))
    avg = 1 < step <= 4 and not isinstance(ranges, np.ndarray)
    for j in range(0, ny, chunk):
        for i in range(0, nx, chunk):
            if stop.is_set():
                return
            part = out[j : j + chunk, i : i + chunk]
            win = Window(
                x + i * step,
                y + j * step,
                min(chunk * step, w - i * step),
                min(chunk * step, h - j * step),
            )
            data, alpha = read(ds, bands, win, part.shape[:2], avg)
            part[:] = rgba(data, alpha, ranges)
    return out
