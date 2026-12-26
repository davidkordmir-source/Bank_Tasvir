"""Local GeoTIFF inspection and rendering. All catalog coordinates are WGS 84."""

import gzip
import io
import json
import math
import threading
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np
import rasterio
import shapely
from PIL import Image
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import NotGeoreferencedWarning, RasterioError
from rasterio.warp import transform

from .analysis import outline

DATA = Path(__file__).parent / "data"
FILE_CHANGED = "فایل تغییر کرده است. پس از همگام‌سازی خودکار دوباره تلاش کنید."
OPTIONS = dict(PROJ_NETWORK="OFF", GDAL_PAM_ENABLED="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
               GDAL_CACHEMAX=128 * 1024**2, GDAL_NUM_THREADS="1")
warnings.filterwarnings("ignore", category=NotGeoreferencedWarning)


class Atlas:
    """Natural Earth admin-1 boundaries followed by fallback country polygons."""

    def __init__(self):
        with gzip.open(DATA / "regions.gz", "rb") as stream:
            self.names = json.loads(stream.readline())
            shapes = []
            for _ in self.names:
                size = int.from_bytes(stream.read(4))
                shapes.append(stream.read(size))
        self.tree = shapely.STRtree(shapely.from_wkb(shapes))

    def locate(self, lon, lat):
        matches = self.tree.query(shapely.Point(lon, lat), predicate="intersects")
        if matches.size:
            return self.names[matches.min()]
        return "خارج از مرزهای ثبت‌شده", "", ""


def pixel_distance(lon1, lat1, lon2, lat2):
    """Approximate ground sampling distance at the center, in metres."""
    radians = math.radians
    a = math.sin(radians(lat2 - lat1) / 2) ** 2
    a += math.cos(radians(lat1)) * math.cos(radians(lat2)) * math.sin(radians(lon2 - lon1) / 2) ** 2
    return round(12_742_000 * math.asin(min(1, math.sqrt(a))), 4)


def footprint(dataset):
    # Sample the four edges, including corners, before reprojection. Transforming
    # only two corners loses rotated scenes and projected, curved edges.
    width, height = dataset.width, dataset.height
    cx, cy = width / 2, height / 2
    pixels = [(cx, cy), (cx + 1, cy)]
    for edge in (lambda t: (t, 0), lambda t: (1, t), lambda t: (1-t, 1), lambda t: (0, 1-t)):
        for i in range(21):
            x, y = edge(i / 20)
            pixels.append((x * width, y * height))
    xs, ys = zip(*(dataset.transform * pixel for pixel in pixels))
    lons, lats = transform(dataset.crs, "EPSG:4326", xs, ys)
    if not all(math.isfinite(v) for v in lons + lats) or min(lats) < -90.00001 or max(lats) > 90.00001:
        raise ValueError("خروجی تبدیل مختصات خارج از محدوده است.")
    edges = np.unwrap(lons[2:], period=360)
    left, right = float(edges.min()), float(edges.max())
    west = (left + 180) % 360 - 180
    east = west + right - left
    if right - left >= 359.99999:
        west, east = -180, 180
    elif east > 180:
        east -= 360
    return dict(outline=outline(edges, lats[2:]), lon=(lons[0] + 180) % 360 - 180, lat=lats[0], west=west, east=east,
                south=max(-90, min(lats[2:])), north=min(90, max(lats[2:])),
                resolution=pixel_distance(lons[0], lats[0], lons[1], lats[1]))


def acquisition_date(ds):
    """Only explicit capture dates. TIFFTAG_DATETIME can mean last edit."""
    tags = {k.upper(): v for k,v in ds.tags().items()}
    originals = [tags.get("EXIF_DATETIMEORIGINAL")]
    if "EXIF" in ds.tag_namespaces():
        originals.append(ds.tags(ns="EXIF").get("EXIF_DateTimeOriginal"))
    dates = set()
    for value in [tags.get(k) for k in ("DATE_ACQUIRED","ACQUISITION_DATE","ACQUISITIONDATETIME",
                                         "ACQUISITION_DATETIME","SENSING_TIME")] + originals:
        if not value:
            continue
        try:
            stamp = value.strip()
            moment = (datetime.strptime(stamp, "%Y:%m:%d %H:%M:%S") if stamp[4:5] == ":"
                      else datetime.fromisoformat(stamp))
            dates.add(moment.date().isoformat())
        except ValueError:
            continue
    return dates.pop() if len(dates)==1 else ""


def image_metadata(path, atlas):
    meta = {"acquired": ""}
    try:
        with rasterio.open(path, driver="GTiff") as ds:
            meta.update(acquired=acquisition_date(ds), width=ds.width, height=ds.height, bands=ds.count,
                        dtype=ds.dtypes[0], crs=ds.crs.to_string() if ds.crs else "")
            if stamp := ds.tags().get("TIFFTAG_DATETIME"):
                try:
                    meta["date"] = datetime.strptime(stamp.strip(), "%Y:%m:%d %H:%M:%S").date().isoformat()
                    meta["date_source"] = "tiff"
                except ValueError:
                    pass
            if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
                meta["error"] = "سیستم مختصات یا تبدیل مکانی در فایل یافت نشد."
            else:
                position = footprint(ds)
                country, region, iso = atlas.locate(position["lon"], position["lat"])
                meta.update(**position, country=country, region=region, iso=iso)
    except (RasterioError, OSError, ValueError, IndexError, OverflowError) as exc:
        meta["error"] = "خطای خواندن تصویر یا مختصات • " + str(exc)[:300]
    return meta


def display_bands(ds):
    rgb = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
    if all(color in ds.colorinterp for color in rgb):
        return [ds.colorinterp.index(c) + 1 for c in rgb]
    bands = [i for i,c in enumerate(ds.colorinterp, 1) if c != ColorInterp.alpha]
    return bands[:3] if len(bands) >= 3 else bands[:1]


def read_pixels(ds, width, height, window=None):
    """Only materialize the selected bands at preview resolution."""
    indexes = display_bands(ds)
    pixels = ds.read(indexes, window=window, out_shape=(len(indexes), height, width),
                     masked=True, resampling=Resampling.nearest)
    if ds.colorinterp[0] == ColorInterp.palette:
        colors = ds.colormap(1)
        palette = np.zeros((max(colors) + 1, 3), dtype="uint8")
        for key, color in colors.items():
            palette[key] = color[:3]
        values = palette[pixels[0].filled(0)]
    else:
        values = np.moveaxis(pixels.filled(0), 0, 2)
        if values.dtype != np.uint8:
            values = np.abs(values) if np.iscomplexobj(values) else values.astype("float32")
            valid = ~np.moveaxis(np.ma.getmaskarray(pixels), 0, 2) & np.isfinite(values)
            for i in range(len(indexes)):
                band = values[:, :, i]
                samples = band[valid[:, :, i]]
                if samples.size:
                    low, high = np.percentile(samples, (2, 98))
                    if high > low:
                        band[:] = (band - low) * (255.0 / (high - low))
            values[~valid] = 0
            values = values.clip(0, 255).astype("uint8")
        if len(indexes) == 1:
            values = values[:, :, 0]
    valid = np.any(~np.ma.getmaskarray(pixels) & np.isfinite(pixels.data), axis=0)
    return values, valid


def render(path, size):
    """Request a decimated GDAL read, using internal overviews when available."""
    with rasterio.Env(**OPTIONS), rasterio.open(path, driver="GTiff") as ds:
        ratio = min(1.0, size / max(ds.width, ds.height))
        width, height = max(1, round(ds.width * ratio)), max(1, round(ds.height * ratio))
        values, _ = read_pixels(ds, width, height)
    output = io.BytesIO()
    Image.fromarray(values).save(output, "JPEG", quality=86)
    return output.getvalue()


class Previews:
    def __init__(self, directory):
        self.cache = directory / "previews"
        self.cache.mkdir(exist_ok=True)
        self.workers = threading.BoundedSemaphore(2)

    def get(self, row, large):
        # One cache slot per real row. Paths are not used as cache filenames.
        cache = self.cache / f"{row['id'] // 1000}" / f"{row['id']}.jpg"
        # Include same-size replacements with preserved file times in cache invalidation.
        version = row.get("seen") or row["mtime"]
        if not large and cache.is_file() and cache.stat().st_mtime_ns == version:
            return cache.read_bytes()
        with self.workers:
            path = Path(row["path"])
            if path.stat().st_mtime_ns != row["mtime"]:
                raise ValueError(FILE_CHANGED)
            data = render(path, 1600 if large else 480)
            if not large:
                save_preview(cache, data, version)
            return data


def save_preview(cache, data, mtime):
    import os
    from tempfile import NamedTemporaryFile

    cache.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=cache.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.utime(tmp.name, ns=(mtime, mtime))
        os.replace(tmp.name, cache)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
