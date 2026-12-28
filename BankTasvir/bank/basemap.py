"""Offline raster backgrounds, distinct from the searchable image catalog.

Both interfaces ask for a bounded WGS84 display grid. No map descriptor,
network-capable virtual driver or GDAL URL is accepted as a background.
"""
import hashlib
import io
import json
import math
import secrets
import tempfile
import threading
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.crs import CRS
from rasterio.enums import ColorInterp, MaskFlags, Resampling
from rasterio.errors import RasterioError
from rasterio.transform import Affine, from_bounds
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window

from .geo import DATA
from .safety import (OPTIONS, TIFF_EXTENSIONS, JP2_EXTENSIONS, check_wkt, directory as map_directory,
                     local_path, open_raster, open_tiff, regular_file)

WORLD = (-180., -90., 180., 90.)
DRIVERS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
FORMATS = TIFF_EXTENSIONS | JP2_EXTENSIONS | DRIVERS.keys() | {".mbtiles", ".pmtiles", ".gpkg", ".ecw"}
INVALID_OPTIONS = "نوع ردیف، لایه یا محدوده با قالب این نقشه سازگار نیست."
MISSING = "فایل نقشه در دسترس نیست یا تغییر کرده است. آن را دوباره انتخاب کنید."
NO_CRS = "مختصات تصویر مشخص نیست. فایل زمین‌مرجع یا محدودهٔ دقیق WGS 84 لازم است."
TOO_BIG = "برای نمایش این نقشهٔ بزرگ، یک GeoTIFF کاشی‌بندی‌شده با سطوح کاهش وضوح انتخاب کنید."
MAX_FRAME = 8 * 1024**2
MAX_READ = 192 * 1024**2
NASA = "NASA Earth Observatory · Blue Marble · 2004"


def extent(values):
    if not isinstance(values, (tuple, list)) or len(values) != 4 or any(
            type(v) not in (int, float) or not -180 <= v <= 180 for v in values):
        raise ValueError(NO_CRS)
    w, s, e, n = values
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError(NO_CRS)
    return tuple(map(float, values))


def intersection(a, b):
    left, bottom, right, top = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if left < right and bottom < top:
        return left, bottom, right, top


def identity(path, folder=False):
    st = (map_directory(path) if folder else regular_file(path)).stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def companion(path, suffixes):
    for suffix in suffixes:
        for name in (suffix, suffix.upper()):
            try:
                item = regular_file(path.with_suffix(name))
            except FileNotFoundError:
                continue
            with item.open("rb") as handle:
                data = handle.read(65537)
            if len(data) > 65536:
                raise ValueError(NO_CRS)
            return data.decode("utf-8-sig").strip()
    return None


def reference(ds, path, bounds):
    if ds.crs and not ds.transform.is_identity:
        check_wkt(ds.crs.to_wkt())
        return ds.transform, ds.crs
    if bounds is not None:
        return from_bounds(*extent(bounds), ds.width, ds.height), CRS.from_epsg(4326)
    ext = path.suffix.lower()
    text = companion(path, (f".{ext[1]}{ext[-1]}w", ext+"w", ".wld"))
    projection = companion(path, (".prj",))
    if not text or not projection:
        raise ValueError(NO_CRS)
    # World file positions refer to the centre of the top-left pixel.
    try:
        a, d, b, e, x, y = map(float, text.split())
        transform = Affine(a, b, x, d, e, y) * Affine.translation(-.5, -.5)
        return transform, CRS.from_wkt(check_wkt(projection))
    except (ValueError, RasterioError):
        raise ValueError(NO_CRS) from None


@contextmanager
def open_image(path):
    if path == DATA / "satellite.tif.001":
        from .volumes import Volumes

        def opener(name, mode="rb"):
            if name != "satellite.tif" or mode != "rb":
                raise FileNotFoundError(name)
            return Volumes(path)

        with rasterio.Env(**OPTIONS), rasterio.open("satellite.tif", opener=opener,
                driver="GTiff", GEOREF_SOURCES="INTERNAL") as ds:
            yield ds
    elif path.suffix.lower() in TIFF_EXTENSIONS:
        with open_tiff(path) as ds:
            yield ds
    elif path.suffix.lower() in JP2_EXTENSIONS | {".ecw"}:
        # Use the same bounded, isolated, local-only wavelet stream as the catalog.
        with open_raster(path) as ds:
            yield ds
    else:
        driver = DRIVERS[path.suffix.lower()]
        with rasterio.Env(**OPTIONS, GDAL_GEOREF_SOURCES="INTERNAL", OPJ_NUM_THREADS="1"):
            with rasterio.open(regular_file(path), driver=driver) as ds:
                if ds.driver != driver:
                    raise ValueError(MISSING)
                yield ds


def display(rgb, transform, crs, view, width, height):
    output = np.zeros((4, height, width), dtype=np.uint8)
    reproject(rgb, output, src_transform=transform, src_crs=crs, src_alpha=4,
              dst_transform=from_bounds(*view, width, height), dst_crs="EPSG:4326", dst_alpha=4,
              resampling=Resampling.bilinear, num_threads=1, warp_mem_limit=32,
              ERROR_THRESHOLD=0.0)
    return Image.fromarray(np.moveaxis(output, 0, 2))


class Raster:
    def __init__(self, path, bounds):
        self.path = path
        with open_image(path) as ds:
            self.kind = ds.driver
            if (not 1 <= ds.count <= 32 or min(ds.shape) <= 0 or max(ds.shape) > 2**30
                    or any(np.dtype(dt).kind not in "uif" for dt in ds.dtypes)):
                raise ValueError(TOO_BIG)
            self.transform, self.crs = reference(ds, path, bounds)
            if not np.isfinite(self.transform).all() or not self.transform.determinant:
                raise ValueError(NO_CRS)
            corners = [self.transform * (x, y) for x in (0, ds.width) for y in (0, ds.height)]
            x, y = zip(*corners)
            geo = transform_bounds(self.crs, "EPSG:4326", min(x), min(y), max(x), max(y), densify_pts=41)
            if not all(map(math.isfinite, geo)) or geo[0] > geo[2]:
                raise ValueError(NO_CRS)
            self.bounds = extent(intersection(geo, WORLD))
            self.factor = sum(np.dtype(dt).itemsize for dt in ds.dtypes)
            self.levels = [1, *ds.overviews(1)]
            self.all_valid = all(MaskFlags.all_valid in flags for flags in ds.mask_flag_enums)
            if ((ds.driver in {"PNG", "JPEG", "WEBP"} and ds.width * ds.height * self.factor > MAX_READ)
                    or max(self.levels) <= 0 or ds.width * ds.height * self.factor / max(self.levels)**2 > MAX_READ
                    or max(h*w for h, w in ds.block_shapes) * self.factor > 64 * 1024**2):
                raise ValueError(TOO_BIG)
            self.bands = [ds.colorinterp.index(c)+1 for c in
                          (ColorInterp.red, ColorInterp.green, ColorInterp.blue) if c in ds.colorinterp]
            if len(self.bands) != 3:
                self.bands = [1] if ds.count < 3 else [1, 2, 3]
            self.palette = None
            if ds.colorinterp[0] == ColorInterp.palette:
                data = ds.colormap(1)
                if not data or max(data) > 65535:
                    raise ValueError(TOO_BIG)
                self.palette = np.array([data.get(i, (0, 0, 0, 0)) for i in range(max(data)+1)], "uint8")
            self.scale = None
            if self.palette is None and ds.dtypes[0] != "uint8":
                sample = ds.read(self.bands, out_shape=(len(self.bands), 256, 256), masked=True)
                values = sample.compressed()
                values = values[np.isfinite(values)]
                if values.size:
                    low, high = np.percentile(values, [1, 99])
                    self.scale = float(low), max(1., float(high-low))

    def render(self, view, width, height, stop):
        area = intersection(view, self.bounds)
        if not area or stop.is_set():
            return None
        west, south, east, north = transform_bounds("EPSG:4326", self.crs, *area, densify_pts=41)
        inverse = ~self.transform
        cols, rows = zip(*(inverse * (x, y) for x in (west, east) for y in (south, north)))
        with open_image(self.path) as ds:
            x0, y0 = max(0, math.floor(min(cols))-1), max(0, math.floor(min(rows))-1)
            x1, y1 = min(ds.width, math.ceil(max(cols))+1), min(ds.height, math.ceil(max(rows))+1)
            if x1 <= x0 or y1 <= y0:
                return None
            win = Window(x0, y0, x1-x0, y1-y0)
            # Limit decoded sources as well as output. GDAL chooses internal overviews
            # from the decimation ratio for this window before reprojection.
            ratio = max(1., win.width / (width * 1.25), win.height / (height * 1.25),
                        math.sqrt(win.width * win.height / MAX_FRAME))
            level = max(k for k in self.levels if 1 <= k <= ratio*1.15)
            if win.width * win.height * self.factor / level**2 > MAX_READ:
                ratio = max(ratio, next(k for k in sorted(self.levels)
                                        if win.width * win.height * self.factor / k**2 <= MAX_READ))
            w, h = max(1, round(win.width/ratio)), max(1, round(win.height/ratio))
            values = ds.read(self.bands, window=win, out_shape=(len(self.bands), h, w),
                             resampling=Resampling.nearest if self.palette is not None else Resampling.bilinear)
            if stop.is_set():
                return None
            # A full all-valid GDAL mask can require scanning billions of pixels
            # even when the colour data came from one small overview.
            mask = 255 if self.all_valid else ds.dataset_mask(window=win, out_shape=(h, w))
            if self.palette is not None:
                pixels = self.palette[values[0].clip(0, len(self.palette)-1)]
                pixels[:, :, 3] = np.minimum(pixels[:, :, 3], mask)
                rgb = np.moveaxis(pixels, 2, 0)
            else:
                if self.scale:
                    low, span = self.scale
                    values = (values.astype("float32") - low) * (255/span)
                    values = np.nan_to_num(values, copy=False).clip(0, 255)
                rgb = np.empty((4, h, w), dtype="uint8")
                rgb[:3] = values
                rgb[3] = mask
            transform = self.transform * Affine.translation(x0, y0) * Affine.scale(win.width/w, win.height/h)
        if not stop.is_set():
            return display(rgb, transform, self.crs, view, width, height)


class Basemap:
    def __init__(self, directory):
        self.config = directory.absolute() / "basemap.json"
        self.lock = threading.Lock()
        self.workers = threading.BoundedSemaphore(2)
        self.cache = OrderedDict()
        self.source = None
        self.error = ""
        try:
            with regular_file(self.config).open("rb") as handle:
                saved = json.loads(handle.read(16385))
            if saved:
                self.source = self._source(saved["path"], saved.get("bounds"), saved.get("scheme", "auto"),
                                            saved.get("layer"), saved.get("ecw_confirmed", False))
        except FileNotFoundError:
            self.error = MISSING if self.config.exists() else ""
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RasterioError, RecursionError, OverflowError):
            self.error = MISSING
        if self.source is None:
            try:
                self.source = self._source("", None)
            except (OSError, ValueError, RasterioError):
                self.error = MISSING

    @staticmethod
    def _source(value, bounds, scheme="auto", layer=None, ecw_confirmed=False):
        if (scheme not in ("auto", "xyz", "tms") or not (layer is None or isinstance(layer, str))
                or type(ecw_confirmed) is not bool):
            raise ValueError(INVALID_OPTIONS)
        if not isinstance(value, (str, Path)) or len(str(value)) > 4096:
            raise ValueError(MISSING)
        if bounds is not None:
            bounds = extent(bounds)
        custom = value != ""
        if not custom:
            value = DATA / "satellite.tif"
            if not value.is_file():
                value = DATA / "satellite.tif.001"
            if not value.is_file():
                value, bounds = DATA / "bmng.jpg", WORLD
        path = local_path(value)
        folder = False
        if custom:
            try:
                map_directory(path)
                folder = True
            except ValueError:
                regular_file(path, suffixes=FORMATS)
        stamp = identity(path, folder)
        suffix = path.suffix.lower()
        if ((layer and (folder or suffix != ".gpkg")) or
                (not folder and scheme != "auto" and suffix != ".mbtiles") or
                (not folder and bounds is not None and suffix in {".mbtiles", ".gpkg", ".pmtiles"})):
            raise ValueError(INVALID_OPTIONS)
        if folder:
            from .tile_folder import Folder
            source = Folder(path, scheme, bounds)
        elif suffix == ".mbtiles":
            from .mbtiles import Tiles
            source = Tiles(path, scheme)
        elif suffix == ".gpkg":
            from .tile_gpkg import GeoPackage
            source = GeoPackage(path, layer)
        elif suffix == ".pmtiles":
            from .tile_pm import PMTiles
            source = PMTiles(path)
        else:
            if suffix == ".ecw":
                from .wavelet import formats
                caps = formats()
                if not caps["ecw"]:
                    raise ValueError(caps["ecw_help"])
                if not ecw_confirmed:
                    raise ValueError("مجوز خواندن محلی نقشهٔ ECW را تأیید کنید.")
            source = Raster(path, bounds)
        if identity(path, folder) != stamp:
            raise ValueError(MISSING)
        source.custom, source.stamp, source.folder = custom, stamp, folder
        # A reselected directory can contain changed descendants without a
        # changed root mtime. Never reuse the previous browser cache in that case.
        token = secrets.token_hex(8) if folder else ""
        fingerprint = (path, stamp, source.bounds, scheme, layer, token)
        source.key = hashlib.sha256(repr(fingerprint).encode()).hexdigest()[:24]
        return source

    def info(self):
        source = self.source
        extra = {}
        if isinstance(source, Raster):
            extra = dict(crs=source.crs.to_string(), overviews=source.levels)
        elif source:
            extra = source.info()
        return dict(key=source.key if source else "", custom=bool(source and source.custom), **extra,
                    name=source.path.name if source and source.custom else "Blue Marble",
                    kind=source.kind if source else "", bounds=list(source.bounds if source else WORLD),
                    available=bool(source), error=self.error,
                    attribution=NASA if source and not source.custom else "")

    def select(self, path, bounds=None, scheme="auto", layer=None, ecw_confirmed=False):
        try:
            source = self._source(path, bounds, scheme, layer, ecw_confirmed)
        except (OSError, RasterioError, OverflowError, TypeError) as exc:
            raise ValueError(MISSING) from exc
        settings = dict(path=str(source.path), bounds=bounds, scheme=scheme, layer=layer,
                        ecw_confirmed=ecw_confirmed and source.path.suffix.lower()==".ecw")
        data = json.dumps(settings if source.custom else None,
                          ensure_ascii=False, allow_nan=False)
        with self.lock:
            with tempfile.NamedTemporaryFile(dir=self.config.parent, delete=False) as temp:
                name = Path(temp.name)
                temp.write(data.encode("utf-8"))
            try:
                name.replace(self.config)
            finally:
                name.unlink(missing_ok=True)
            self.source, self.error = source, ""
            self.cache.clear()
            return self.info()

    @staticmethod
    def tile_layers(value):
        from .tile_gpkg import layers
        return layers(regular_file(value, suffixes={".gpkg"}))

    def render(self, bounds, width, height, stop, *, key=None):
        if not (0 < width <= 4096 and 0 < height <= 4096 and width*height <= MAX_FRAME):
            raise ValueError(TOO_BIG)
        source = self.source
        if not source or stop.is_set():
            return None
        if (key is not None and source.key != key) or identity(source.path, source.folder) != source.stamp:
            raise ValueError(MISSING)
        with self.workers, rasterio.Env(**OPTIONS):
            return source.render(extent(bounds), width, height, stop)

    def tile(self, key, z, x, y):
        if not (0 <= z <= 22 and 0 <= x < 2**(z+1) and 0 <= y < 2**z):
            raise ValueError("کاشی خارج از محدوده است.")
        address = key, z, x, y
        with self.lock:
            if not self.source or key != self.source.key:
                raise ValueError(MISSING)
            if address in self.cache:
                self.cache.move_to_end(address)
                return self.cache[address]
        step = 180 / 2**z
        left, top = x*step-180, 90-y*step
        image = self.render((left, top-step, left+step, top), 256, 256, threading.Event(), key=key)
        with io.BytesIO() as out:
            (image or Image.new("RGBA", (256, 256))).save(out, "PNG", compress_level=2)
            raw = out.getvalue()
        with self.lock:
            if len(self.cache) >= 96:
                self.cache.popitem(last=False)
            self.cache[address] = raw
        return raw
