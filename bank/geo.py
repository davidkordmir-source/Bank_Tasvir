"""Local raster inspection and rendering. All catalog coordinates are WGS 84."""

import gzip
import os
import hashlib
import io
import json
import math
import threading
import warnings
from functools import lru_cache
from zipfile import ZipFile
from datetime import datetime
from pathlib import Path

import numpy as np
import shapely
from PIL import Image
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import NotGeoreferencedWarning, RasterioError
from rasterio.warp import transform

from .analysis import outline
from .quality import assess
from .image_files import picture
from .safety import OPTIONS, open_raster, regular_file, directory as check_directory, local_output

DATA = Path(__file__).parent / "data"
FILE_CHANGED = "فایل تغییر کرده است. پس از همگام‌سازی خودکار دوباره تلاش کنید."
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

        # Same Natural Earth populated places as the offline map. A point is
        # not a settlement boundary. Only report proximity, with the distance.
        with ZipFile(DATA / "atlas.zip") as archive:
            self.places = json.loads(gzip.decompress(archive.read("cities.json")))
        self.settlements = shapely.STRtree(shapely.points([(x,y) for x,y,_,_ in self.places]))
        self.nearby = lru_cache(8192)(self._nearby)

    def _nearby(self, lon, lat):
        # Ten kilometres plus a margin to select candidates before great-circle distance.
        reach = min(180, .1 / max(.0001,math.cos(math.radians(lat))))
        centers = [lon]
        if lon - reach < -180:
            centers.append(lon+360)
        if lon + reach > 180:
            centers.append(lon-360)
        best = None
        for x in centers:
            area = shapely.box(x-reach,lat-.1,x+reach,lat+.1)
            for idx in self.settlements.query(area):
                px,py,name,_ = self.places[idx]
                distance = pixel_distance(lon,lat,px,py)
                if name and distance <= 10000 and (best is None or distance < best[1]):
                    best = name,distance
        return best or (None,None)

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
    if any(abs(v) > 3600 for v in lons):
        raise ValueError("طول جغرافیایی تصویر معتبر نیست.")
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
    meta = {"acquired": "", "sensor":"", "geo_state": "failed", "cloud_source": "unknown"}
    try:
        with open_raster(path) as ds:
            meta.update(acquired=acquisition_date(ds), width=ds.width, height=ds.height, bands=ds.count,
                        dtype=ds.dtypes[0], crs=ds.crs.to_string() if ds.crs else "")
            tags = {k.upper(): v.strip() for k,v in ds.tags().items()}
            meta["sensor"] = next((tags[k][:120] for k in
                ("SENSOR_ID","SENSOR","INSTRUMENT","SPACECRAFT_ID") if tags.get(k)), "")
            meta["geo_state"] = "invalid"
            meta["cloud_pct"], meta["cloud_source"] = assess(ds, path)
            if stamp := ds.tags().get("TIFFTAG_DATETIME"):
                try:
                    meta["date"] = datetime.strptime(stamp.strip(), "%Y:%m:%d %H:%M:%S").date().isoformat()
                    meta["date_source"] = "tiff"
                except ValueError:
                    pass
            if not ds.crs or ds.transform.is_identity:
                meta["geo_state"] = "missing"
                meta["error"] = "سیستم مختصات یا تبدیل مکانی در فایل یافت نشد."
            elif not math.isfinite(ds.transform.determinant) or not ds.transform.determinant:
                meta["error"] = "تبدیل مکانی فایل معتبر نیست."
            else:
                position = footprint(ds)
                if not position.get("outline"):
                    raise ValueError("مرز تصویر قابل تبدیل نیست.")
                country, region, iso = atlas.locate(position["lon"], position["lat"])
                meta.update(**position, geo_state="native", country=country, region=region, iso=iso)
                if iso and hasattr(atlas,"nearby"):
                    meta["nearby"],meta["distance_m"] = atlas.nearby(position["lon"],position["lat"])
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
    if not (1 <= width <= 4096 and 1 <= height <= 4096 and width*height <= 4*1024**2):
        raise ValueError("اندازهٔ پیش‌نمایش بیش از حد مجاز است.")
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


def render(path, size, *, archive_row=None):
    """Request a decimated GDAL read, using internal overviews when available."""
    with (picture(archive_row) if archive_row else open_raster(path)) as ds:
        ratio = min(1.0, size / max(ds.width, ds.height))
        width, height = max(1, round(ds.width * ratio)), max(1, round(ds.height * ratio))
        values, _ = read_pixels(ds, width, height)
    output = io.BytesIO()
    Image.fromarray(values).save(output, "JPEG", quality=86)
    return output.getvalue()


class Previews:
    def __init__(self, directory):
        self.cache = check_directory(directory.absolute()) / "previews"
        self.cache.mkdir(exist_ok=True)
        check_directory(self.cache)
        self.workers = threading.BoundedSemaphore(2)

    def get(self, row, large):
        # Direct-mapped disk cache. Include the row identity in the 100ns
        # version token so a slot collision can never just reuse the scan stamp.
        slot = row["id"] % 4096
        cache = self.cache / f"{slot // 1000}" / f"{slot}.jpg"
        # Include same-size replacements with preserved file times in cache invalidation.
        key = (row["id"], row.get("seen"), row["mtime"], row.get("file_key"), row.get("size"))
        version = 946684800000000000 + 100 * int.from_bytes(
            hashlib.blake2b(repr(key).encode(),digest_size=7).digest())
        if not large:
            try:
                info = regular_file(cache).stat()
                if info.st_mtime_ns == version and info.st_size <= 2 * 1024**2:
                    with cache.open("rb") as f:
                        # A different worker could have replaced the slot since stat().
                        if os.fstat(f.fileno()).st_mtime_ns == version:
                            return f.read(2 * 1024**2)
            except FileNotFoundError:
                pass
        with self.workers:
            path = regular_file(row["path"], allow_share=True)
            if path.stat().st_mtime_ns != row["mtime"]:
                raise ValueError(FILE_CHANGED)
            data = render(path, 1600 if large else 480, archive_row=row)
            if not large:
                save_preview(cache, data, version)
            return data


def save_preview(cache, data, mtime):
    import os
    from tempfile import NamedTemporaryFile

    check_directory(cache.parent.parent)
    cache.parent.mkdir(exist_ok=True)
    local_output(cache)
    with NamedTemporaryFile(dir=cache.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.utime(tmp.name, ns=(mtime, mtime))
        os.replace(tmp.name, cache)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
