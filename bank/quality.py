"""Conservative offline screening, computed once per raster version, never at display time."""
import math
import re
from pathlib import Path

import numpy as np
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import RasterioError

TAGS = ("CLOUD_COVER", "CLOUDY_PIXEL_PERCENTAGE", "CLOUD_COVERAGE_ASSESSMENT", "EO:CLOUD_COVER")
UNKNOWN = (None, "unknown")
DEFAULT = 20
SIDE = 192
MAX_DECODE = 16 * 1024**2
LABELS = {
    "all": "همهٔ تصاویر", "favorites": "علاقه‌ها", "missing": "بدون مختصات",
    "cloudy": "ابری · دادهٔ فایل", "estimated": "احتمال ابر · RGB",
    "unknown": "ابر نامشخص", "failed": "خطای خواندن", "hidden": "پنهان‌شده‌ها",
}


def declared(tags):
    """Only whole-scene percentages with known units. Never infer fractions or parse free text."""
    found = []
    for key in TAGS:
        if key not in tags:
            continue
        raw = tags[key].strip()
        if len(raw) > 32 or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*%?", raw):
            return UNKNOWN
        n = float(raw.rstrip("%"))
        if not math.isfinite(n) or not 0 <= n <= 100:
            return UNKNOWN
        found.append((n, key))
    if found:
        return found[0] if all(v == found[0][0] for v, _ in found) else UNKNOWN


def sample(ds, bands):
    # Avoid sampling huge images without internal pyramids. Account for all
    # bands in pixel-interleaved blocks, including alpha and masks.
    scale = max(1, max(ds.shape) / SIDE)
    h, w = [max(1, int(v / scale)) for v in ds.shape]
    total = sum(np.dtype(t).itemsize for t in ds.dtypes) + ds.count
    if min(h, w) < 8 or max(a*b for a, b in ds.block_shapes)*total > MAX_DECODE:
        return None
    factor = max([1] + [k for k in ds.overviews(bands[0]) if 1 < k <= scale])
    if ds.width * ds.height * total > MAX_DECODE * factor**2:
        return None
    pixels = ds.read(bands, out_shape=(len(bands), h, w), masked=True,
                     resampling=Resampling.nearest)
    valid = ~np.ma.getmaskarray(pixels).any(axis=0)
    for data, index in zip(pixels.data, bands):
        if ds.nodatavals[index-1] is not None:
            valid &= data != ds.nodatavals[index-1]
    return pixels.data, valid


def detect(ds, path):
    tags = {k.upper(): v for k, v in ds.tags().items()}
    value = declared(tags)
    if value is not None:
        return value
    # No extrapolation through external masks or potentially resampled QA flags.
    if ds.count > 16 or any(Path(str(path) + ext).is_file() for ext in (".msk", ".MSK")):
        return UNKNOWN
    if (tags.get("SPACECRAFT_ID") in ("LANDSAT_8", "LANDSAT_9")
            and tags.get("COLLECTION_NUMBER") in ("2", "02")
            and ds.descriptions.count("QA_PIXEL") == 1):
        band = ds.descriptions.index("QA_PIXEL")+1
        if ds.dtypes[band-1] != "uint16" or ds.overviews(band):
            return UNKNOWN
        result = sample(ds, [band])
        if result is None:
            return UNKNOWN
        pixels, valid = result
        qa = pixels[0]
        valid &= (qa & 1) == 0  # USGS Collection 2, bit 0 is fill.
        if valid.sum() < 64:
            return UNKNOWN
        # High confidence cloud only, not cirrus, shadow, dilated cloud or snow.
        return float(((qa[valid] & 40) == 8).mean()*100), "QA_PIXEL"

    rgb = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
    if not all(c in ds.colorinterp for c in rgb) or min(ds.shape) < 64:
        return UNKNOWN
    bands = [ds.colorinterp.index(c)+1 for c in rgb]
    if any(ds.dtypes[b-1] != "uint8" for b in bands):
        return UNKNOWN
    if ColorInterp.alpha in ds.colorinterp:
        bands.append(ds.colorinterp.index(ColorInterp.alpha)+1)
    result = sample(ds, bands)
    if result is None:
        return UNKNOWN
    pixels, valid = result
    if len(bands) == 4:
        valid &= pixels[3] > 0
    if valid.sum() < max(1024, valid.size // 4):
        return UNKNOWN
    # A low-confidence review queue, not a cloud mask. Require a darker,
    # chromatic background, not just a bright page, a desert or a snowfield.
    lo, hi = pixels[:3].min(axis=0), pixels[:3].max(axis=0)
    background = (hi < 195) & (hi-lo >= 25) & valid
    if background.sum() < .15*valid.sum():
        return UNKNOWN
    white = ((lo >= 195) & (hi-lo <= 23) & (hi < 255) & valid)
    # Suppress isolated bright pixels, clipped highlights and tile borders.
    padded = np.pad(white.astype("uint8"), 1)
    support = sum(padded[i:i+lo.shape[0], j:j+lo.shape[1]] for i in range(3) for j in range(3))
    possible = white & (support >= 6)
    if possible.sum() < max(16, .01*valid.sum()):
        return UNKNOWN
    return float(possible.sum()*100 / valid.sum()), "RGB"


def assess(ds, path):
    try:
        return detect(ds, path)
    except (ValueError, RasterioError, OSError, IndexError, OverflowError, TypeError):
        # Optional screening cannot invalidate an otherwise usable footprint.
        return UNKNOWN


def caption(item):
    percent, source = item.get("cloud_pct"), item.get("cloud_source")
    if percent is None:
        return "پوشش ابر نامشخص" if source else "ابر بررسی نشده"
    provenance = {"RGB": "برآورد RGB با اطمینان کم", "QA_PIXEL": "نمونهٔ QA_PIXEL"}.get(source, source)
    return f"ابر {percent:.2f}٪ · {provenance}"


def threshold(db):
    row = db.execute("SELECT threshold FROM screening WHERE id=1").fetchone()
    return row[0] if row else DEFAULT


def configure(db, percent):
    if type(percent) is not int or not 1 <= percent <= 100:
        raise ValueError("آستانهٔ ابر باید عدد صحیح بین ۱ و ۱۰۰ باشد.")
    db.execute("UPDATE screening SET threshold=? WHERE id=1", (percent,))
    return {"threshold": percent}
