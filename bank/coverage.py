"""On-demand spherical area estimate using bounded native-resolution TIFF reads."""
import math
from pathlib import Path

import numpy as np
import rasterio
import shapely as shp
from rasterio.enums import ColorInterp, MaskFlags
from rasterio.errors import RasterioError
from rasterio.warp import transform
from rasterio.windows import Window

from . import analysis
from .geo import OPTIONS, display_bands

MAX_SAMPLES = 65536
MAX_WINDOWS = 1024
MAX_SIDE = 512
MAX_BLOCK_BYTES = 16 * 1024**2
READ_BUDGET = 128 * 1024**2
TOO_SPARSE = "نمونهٔ کافی برای این محدوده به دست نیامد. محدودهٔ کوچک‌تری انتخاب کنید."
UNAVAILABLE = "خواندن فایل یا ماسک ممکن نیست. اتصال درایو و سلامت فایل را بررسی کنید."


def check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise ValueError("سنجش لغو شد.")


def sample_grid(parts, areas, budget, jitter, cancel):
    """Stratify in (longitude, sin(latitude)), where equal cells have equal spherical area.

    Weight each polygon by its actual clipped area, not its bounding box. Keeping
    dateline pieces separate also avoids sampling a near-global empty envelope.
    """
    rng = np.random.default_rng(247)
    total = sum(areas)
    samples = []
    for part, area in zip(parts, areas):
        check_cancelled(cancel)
        side = max(1, math.isqrt(int(budget * area / total)))
        y, x = np.indices((side, side), dtype="float64")
        x += rng.random(x.shape) if jitter else .5
        y += rng.random(y.shape) if jitter else .5
        west, south, east, north = part.bounds
        lo, hi = math.sin(math.radians(south)), math.sin(math.radians(north))
        lon = west + x * ((east-west)/side)
        lat = np.degrees(np.arcsin(lo + y * ((hi-lo)/side)))
        inside = shp.contains_xy(part, lon, lat)
        count = int(inside.sum())
        if not count:
            raise ValueError(TOO_SPARSE)
        samples.append((lon[inside], lat[inside], np.full(count, area / count)))
    return tuple(np.concatenate(column) for column in zip(*samples))


def pixels(ds, lon, lat):
    if ds.crs == "EPSG:4326":
        center = (ds.bounds.left + ds.bounds.right)/2
        x, y = lon + 360*np.rint((center-lon)/360), lat
    else:
        x, y = map(np.asarray, transform("EPSG:4326", ds.crs, lon, lat))
    inverse = ~ds.transform
    col = inverse.a*x + inverse.b*y + inverse.c
    row = inverse.d*x + inverse.e*y + inverse.f
    if not (np.isfinite(row).all() and np.isfinite(col).all()):
        raise ValueError("تبدیل مختصات برای سنجش پوشش ممکن نشد.")
    inside = (col >= 0) & (col < ds.width) & (row >= 0) & (row < ds.height)
    return row[inside].astype("int64"), col[inside].astype("int64"), inside


def subwindows(coords, block):
    # Never straddle native block boundaries, including non-power-of-two tiles.
    return (coords // block) * math.ceil(block / MAX_SIDE) + (coords % block) // MAX_SIDE


def mask_block_bytes(ds):
    """GDAL reads external masks as separate rasters with their own block layout."""
    sidecars = [name for name in ds.files if name.lower().endswith(".msk")]
    if not sidecars:
        if Path(ds.name + ".msk").exists():
            raise ValueError(UNAVAILABLE)
        return 0
    with rasterio.Env(**OPTIONS), rasterio.open(sidecars[0], driver="GTiff") as mask:
        if mask.shape != ds.shape or mask.count > ds.count:
            raise ValueError(UNAVAILABLE)
        return sum(h*w*np.dtype(dtype).itemsize for (h,w), dtype in zip(mask.block_shapes, mask.dtypes))


def plan(ds, overlap, indexes, cancel):
    """Reduce sampling density before any pixel reads if too many blocks would be touched."""
    parts = list(shp.get_parts(overlap))
    if not 1 <= len(parts) <= 512:
        raise ValueError(TOO_SPARSE)
    areas = [analysis.area(p) for p in parts]
    if min(areas) <= 0:
        raise ValueError(TOO_SPARSE)
    bh, bw = ds.block_shapes[indexes[0]-1]
    if any(ds.block_shapes[i-1] != (bh,bw) for i in indexes):
        raise ValueError("بلوک‌های باندها برای این سنجش سازگار نیستند.")
    # A single pixel may require decompressing an entire interleaved block.
    block_bytes = bh*bw*(sum(np.dtype(dtype).itemsize for dtype in ds.dtypes) + len(indexes))
    block_bytes += mask_block_bytes(ds)
    if block_bytes > MAX_BLOCK_BYTES:
        raise ValueError("بلوک داخلی این TIFF از حد حافظهٔ مجاز بزرگ‌تر است.")
    stride = math.ceil(ds.width / bw) * math.ceil(bw / MAX_SIDE)
    budget = MAX_SAMPLES
    while budget >= 64:
        check_cancelled(cancel)
        jitter = max(ds.width, ds.height) > math.isqrt(budget)
        lon, lat, weights = sample_grid(parts, areas, budget, jitter, cancel)
        if len(weights) > MAX_SAMPLES:
            budget //= 4
            continue
        rows, cols, inside = pixels(ds, lon, lat)
        if len(rows) < 64:
            raise ValueError(TOO_SPARSE)
        ids = subwindows(rows, bh)*stride + subwindows(cols, bw)
        order = np.argsort(ids)
        edges = np.flatnonzero(np.diff(ids[order])) + 1
        windows = len(edges)+1
        if windows <= MAX_WINDOWS and windows*block_bytes <= READ_BUDGET:
            return rows, cols, weights[inside], np.split(order, edges), len(weights)
        budget //= 4
    raise ValueError(TOO_SPARSE)


def explicit_mask(flags):
    # Derived NoData and alpha masks are already checked from native band values.
    return not flags or (MaskFlags.per_dataset in flags and MaskFlags.alpha not in flags)


def valid_samples(ds, bands, alpha, rows, cols, cancel, channels=None):
    top, left = int(rows.min()), int(cols.min())
    window = Window(left, top, int(cols.max())-left+1, int(rows.max())-top+1)
    positions = (rows-top, cols-left)
    good = np.ones(len(rows), dtype=bool)
    for band in bands + alpha:
        check_cancelled(cancel)
        values = ds.read(band, window=window)[positions]
        good &= np.isfinite(values)
        if band in alpha:
            good &= values > 0
            continue
        if channels is not None:
            channels.append(values)
        # GDAL can give precedence to a dataset mask over NoData or alpha.
        # Intersect the independent criteria rather than losing one of them.
        if explicit_mask(ds.mask_flag_enums[band-1]):
            good &= ds.read_masks(band, window=window)[positions] > 0
        nodata = ds.nodatavals[band-1]
        if nodata is not None:
            good &= values != nodata
    return good


def estimate(row, region, cancel=None):
    if row["sample"] is not None or row["manual"] or row["error"] or not row["crs"]:
        raise ValueError("سنجش به یک فایل زمین‌مرجع واقعی نیاز دارد.")
    if region is None or (total := analysis.area(region)) <= 0:
        raise ValueError("محدوده‌ای با مساحت مثبت انتخاب کنید.")
    overlap = analysis.polygonal(analysis.footprint(row).intersection(region))
    if not overlap.area:
        raise ValueError("تصویر با محدوده اشتراک سطحی ندارد.")
    path = Path(row["path"])

    def verify():
        info = path.stat()
        if info.st_mtime_ns != row["mtime"] or info.st_size != row["size"]:
            raise ValueError("فایل تغییر کرده است. پوشه را دوباره بررسی کنید.")

    check_cancelled(cancel)
    try:
        verify()
        # Probe the standard .msk sidecar by name without enumerating the directory.
        options = {**OPTIONS, "GDAL_DISABLE_READDIR_ON_OPEN": "TRUE"}
        with rasterio.Env(**options), rasterio.open(path, driver="GTiff", GEOREF_SOURCES="INTERNAL") as ds:
            if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
                raise ValueError("مرجع مکانی معتبر در فایل یافت نشد.")
            bands = display_bands(ds)
            alpha = [i for i,c in enumerate(ds.colorinterp,1) if c == ColorInterp.alpha]
            if not bands or len(alpha) > 1:
                raise ValueError("باندهای تصویر برای این سنجش قابل تشخیص نیستند.")
            flags = [ds.mask_flag_enums[i-1] for i in bands]
            mask = any(map(explicit_mask, flags))
            nodata = any(ds.nodatavals[i-1] is not None for i in bands)
            rows, cols, weights, groups, count = plan(ds, overlap, bands+alpha, cancel)
            valid_area = 0.
            for group in groups:
                good = valid_samples(ds, bands, alpha, rows[group], cols[group], cancel)
                valid_area += float(weights[group][good].sum())
        check_cancelled(cancel)
        verify()
    except (RasterioError, OSError, OverflowError, TypeError) as exc:
        raise ValueError(UNAVAILABLE) from exc

    geometric = analysis.percent(overlap, total)
    return dict(geometric=geometric, valid=min(geometric, 100*valid_area/total),
                samples=count, bands=bands, alpha=bool(alpha), mask=mask, nodata=nodata)
