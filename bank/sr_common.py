"""Bounded sampling and metadata for offline resolution products."""
from dataclasses import dataclass
from io import BytesIO
import math

import numpy as np
from PIL import Image
from rasterio.enums import ColorInterp as Color, MaskFlags
from rasterio.transform import Affine
from rasterio.warp import transform
from rasterio.windows import Window

from . import geo
from .ortho_grid import check_images

BAD_GRID = "تبدیل مکانی یا واحد شبکه معتبر نیست. ابتدا زمین‌مرجع تصویر را بررسی کنید."
BAD_BANDS = "برای نمایش از شمارهٔ یک باند یا سه باند متفاوت قرمز، سبز و آبی استفاده کنید."
UNKNOWN = "مختصات و اندازهٔ زمینی پیکسل معلوم نیست. فقط یک TIFF با ابعاد پیکسلی ساخته می‌شود."
LIMIT = "ابعاد یا حجم محاسباتی بیش از حد است. ابتدا یک کپی برش‌خورده بسازید."
NO_TRUTH = "کوچک شدن گام شبکه به معنی افزایش قطعی جزئیات واقعی یا دقت مکانی نیست."
RGB = (Color.red, Color.green, Color.blue)
MIB = 1024**2


def repeat(array, scale):
    return array.repeat(scale, axis=-2).repeat(scale, axis=-1)


def product_window(win, scale):
    return Window(*(int(x) * scale for x in win.flatten()))


def valid(ds, data, masks, bands):
    """Intersection, including NaNs and numeric NoData hidden by a dataset mask."""
    good = (masks > 0).all(axis=0)
    for plane, band in zip(data, bands):
        good &= np.isfinite(plane)
        value = ds.nodatavals[band-1]
        if value is not None:
            good &= plane != value
        if ds.colorinterp[band-1] == Color.alpha:
            good &= plane > 0
    return good


def read(ds, window, bands):
    data = ds.read(indexes=bands, window=window)
    masks = ds.read_masks(indexes=bands, window=window)
    good = valid(ds, data, masks, bands)
    # An explicit GDAL mask or nodata can shadow a real alpha channel.
    if Color.alpha in ds.colorinterp:
        alpha = ds.colorinterp.index(Color.alpha)+1
        if alpha not in bands:
            good &= ds.read(alpha, window=window) > 0
    return data, masks, good


def layout(images, mode, notes):
    try:
        check_images(images)
    except ValueError as exc:
        if len(images) > 1:
            raise ValueError("تا ۱۶ باند عددی حقیقی، نوع، رنگ، واحد، شرح و کالیبراسیون یکسان لازم است.") from exc
        raise
    for ds in images:
        if ds.tags(ns="RPC") or ds.gcps[0] or ds.tags(ns="GEOLOCATION"):
            raise ValueError("مدل سنجنده، GCP یا شبکهٔ نامنظم قابل تکثیر نیست. نخست یک ارتوفوتوی مستقل بسازید.")
        if ds.tags(ns="BANK_TASVIR_SR").get("MODE") == "ai" and mode == "multi":
            raise ValueError("خروجی نمایشی هوش مصنوعی ورودی معتبر ترکیب چندتصویری نیست.")
        if ds.width > 2**30 or ds.height > 2**30 or min(ds.shape) < 1:
            raise ValueError(LIMIT)
        if mode == "multi" and (Color.alpha in ds.colorinterp or
                                any("QA_PIXEL" == (desc or "").upper() for desc in ds.descriptions)):
            raise ValueError("برای ترکیب، باندهای عددی پیوسته با ماسک اعتبار لازم است. آلفا یا باند QA را جدا کنید.")
        if not ds.crs:
            if mode == "multi":
                raise ValueError("همهٔ تصاویر باید زمین‌مرجع معتبر داشته باشند.")
            if not ds.transform.is_identity and ds.transform != Affine.scale(1, -1):
                raise ValueError("برای تبدیل ثبت‌شده، کد یا تعریف دستگاه مختصات وجود ندارد.")
            notes.append(UNKNOWN)
        else:
            if ds.transform.is_identity or ds.transform == Affine.scale(1, -1) or not ds.transform.determinant:
                raise ValueError(BAD_GRID)
            if not (ds.crs.is_geographic or ds.crs.is_projected):
                raise ValueError(BAD_GRID)
            try:
                geo.footprint(ds)
            except Exception as exc:
                raise ValueError(BAD_GRID) from exc
        if mode == "science":
            if len({str(n) for n in ds.nodatavals}) > 1 or any(not f for f in ds.mask_flag_enums):
                raise ValueError("ماسک مستقل یا NoData متفاوت باندها را نمی‌توان در این GeoTIFF دقیق حفظ کرد.")
            if any(n is not None and math.isinf(n) for n in ds.nodatavals):
                raise ValueError("مقدار NoData نامتناهی پشتیبانی نمی‌شود.")


def grid_info(ds, scale):
    """Vector norms in native CRS units and local WGS84 ellipsoid approximation."""
    info = dict(crs=ds.crs.to_string() if ds.crs else None,
                epsg=ds.crs.to_epsg() if ds.crs else None, units=None, source_step=None,
                nominal_step=None, center_metres=None, nominal_center_metres=None,
                effective_resolution=None, affine=None)
    if not ds.crs:
        return info
    t = ds.transform
    unit, factor = ds.crs.units_factor
    steps = [math.hypot(t.a, t.d), math.hypot(t.b, t.e)]
    if not unit or not all(math.isfinite(x) and x > 0 for x in (*steps, factor)):
        raise ValueError(BAD_GRID)
    info.update(units=unit, source_step=steps, nominal_step=[v/scale for v in steps],
                affine=list(t * Affine.scale(1/scale))[:6])
    # Approximate local spacing, including projection distortion, near the centre.
    # Limit the linearisation to small increments. Never call degrees or feet metres.
    x, y = ds.width / 2, ds.height / 2
    delta = min(1., (1e-5 if ds.crs.is_geographic else 50.) / (factor*max(steps)))
    a, b = zip(*(t * p for p in [(x, y), (x+delta, y), (x, y+delta)]))
    lon, lat = transform(ds.crs, 4326, a, b)
    phi, e2 = math.radians(lat[0]), 6.6943799901413165e-3
    d = 1 - e2 * math.sin(phi)**2
    meridian, prime = 6378137.*(1-e2)/d**1.5, 6378137./math.sqrt(d)
    m = [math.hypot(math.radians(lat[k]-lat[0]) * meridian,
                    math.radians(math.remainder(lon[k]-lon[0], 360)) * math.cos(phi) * prime) / delta
         for k in (1, 2)]
    if all(math.isfinite(v) and v > 1e-9 for v in m):
        info.update(center_metres=m, nominal_center_metres=[v/scale for v in m])
    return info


def display_bands(ds, requested, notes):
    if not isinstance(requested, list):
        raise ValueError(BAD_BANDS)
    if not requested:
        if all(c in ds.colorinterp for c in RGB):
            return tuple(ds.colorinterp.index(c)+1 for c in RGB)
        if ds.count > 1 and ds.colorinterp != (Color.gray, Color.alpha):
            notes.append("ترتیب RGB مشخص نیست. باند نخست برای نمایش انتخاب شد. شمارهٔ باندها را می‌توانید تعیین کنید.")
        return (1,)
    if (len(requested) not in (1, 3) or
            any(type(n) is not int or n not in ds.indexes or ds.colorinterp[n-1] == Color.alpha
                for n in requested) or len(set(requested)) != len(requested)):
        raise ValueError(BAD_BANDS)
    return tuple(requested)


def display_range(ds, bands, limits, stop, preview=None):
    if not isinstance(limits, list):
        raise ValueError(BAD_BANDS)
    if limits:
        if (len(limits) != 2 or any(type(n) not in (int, float) or not -1e30 <= n <= 1e30 for n in limits)
                or not limits[0] < limits[1] or limits[1]-limits[0] < 1e-30):
            raise ValueError("حد پایین و بالای روشنایی باید دو عدد صعودی باشند.")
        return tuple(limits), "manual"
    if ds.dtypes[0] == "uint8":
        return (0., 255.), "uint8"
    # One shared stretch across the frame. Never decimate a full-resolution
    # multi-terabyte scene without pyramids, or stretch independent tiles.
    w, h = min(ds.width, 48), min(ds.height, 48)
    samples = []
    for y in sorted(set(np.linspace(0, ds.height-h, 3, dtype=int))):
        for x in sorted(set(np.linspace(0, ds.width-w, 3, dtype=int))):
            stop()
            data, _, good = read(ds, Window(int(x), int(y), w, h), bands)
            if good.any():
                samples.append(data[:, good].ravel())
    if not samples and preview is not None:
        # Sparse swaths may miss the nine sample windows. The user's bounded
        # focus window is fixed by the preview signature for the whole run.
        stop()
        data, _, good = read(ds, preview, bands)
        if good.any():
            samples.append(data[:, good].ravel())
            source = "preview 0.5–99.5%"
    else:
        source = "sampled 0.5–99.5%"
    if not samples:
        return None, "no samples"
    low, high = map(float, np.percentile(np.concatenate(samples), [0.5, 99.5]))
    if not -1e30 <= low <= high <= 1e30:
        raise ValueError("دامنهٔ عددی نمونه‌ها برای نمایش بسیار بزرگ است.")
    if low == high:
        width = max(abs(low)*.01, 1)
        low, high = low-width, low+width
    return (low, high), source


def uint8(data, limits):
    low, high = limits
    if data.dtype == np.uint8 and low == 0 and high == 255:
        return data
    values = np.nan_to_num(data.astype("float64"), copy=False, nan=low, posinf=high, neginf=low)
    values = (values.clip(low, high) - low) * (255. / (high-low))
    return np.rint(values).clip(0, 255).astype("uint8")


def png(data, good, limits):
    rgba = np.empty((*good.shape, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.moveaxis(uint8(data, limits), 0, 2)
    rgba[:, :, 3] = good*255
    rgba[~good, :3] = 0
    with BytesIO() as buf:
        Image.fromarray(rgba).save(buf, "PNG", compress_level=2)
        return buf.getvalue()


@dataclass(frozen=True)
class Product:
    width: int
    height: int
    count: int
    dtype: str
    colorinterp: tuple
    scales: tuple
    offsets: tuple
    units: tuple
    tile: int

    @classmethod
    def make(cls, ds, mode, scale, bands):
        width, height = ds.width*scale, ds.height*scale
        count = len(bands) if mode == "ai" else ds.count
        dtype = "uint8" if mode == "ai" else ds.dtypes[0]
        if max(width, height) >= 2**31 or width*height > 2**38:
            raise ValueError(LIMIT)
        # Largest working sets are float64 accumulators, masks and diagnostic
        # arrays. Bound by output tile span regardless of scene size.
        tile = 256 if count > 4 or mode == "multi" else 512
        if mode == "ai":
            return cls(width, height, count, dtype, RGB if count == 3 else (Color.gray,),
                       (1.,)*count, (0.,)*count, (None,)*count, tile)
        return cls(width, height, count, dtype, ds.colorinterp, ds.scales, ds.offsets, ds.units, tile)

    @property
    def dtypes(self):
        return (self.dtype,)*self.count

    def bytes_needed(self, mode, output):
        tiled = math.ceil(self.width/self.tile)*math.ceil(self.height/self.tile)*self.tile**2
        raw = tiled * (self.count*np.dtype(self.dtype).itemsize + 1 + (mode == 'multi'))
        return math.ceil(1.15*raw) * (1 if output == "tif" else 4) + 96*MIB

    def windows(self, scale):
        edge = self.tile//scale
        for y in range(0, self.height//scale, edge):
            for x in range(0, self.width//scale, edge):
                yield Window(x, y, min(edge, self.width//scale-x), min(edge, self.height//scale-y))

    def preview(self, scale, focus):
        edge = min(640, self.tile if self.count > 4 else 640)//scale
        w, h = min(self.width//scale, edge), min(self.height//scale, edge)
        x, y = (round((size//scale-span)*percent/100)
                for size, span, percent in zip((self.width, self.height), (w, h), focus))
        return Window(x, y, w, h)
