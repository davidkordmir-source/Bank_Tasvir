"""Translation-only, mask-aware variable-pixel linear reconstruction (Drizzle).

The affine transforms supply measured shifts, never a feature matcher. A sample
is a surface-brightness value, not an integrated flux. Each input square is
shrunk about its centre, deposited by exact overlap area and normalised by the
sum of valid weights. See Fruchter & Hook (2002), PASP 114, 144–152.
"""
import math

import numpy as np
from rasterio.windows import Window

from .quality import declared
from .sr_common import read, repeat

PIXFRAC = .70
BAD = "ترکیب به تصاویر ثبت‌شدهٔ هم‌مقیاس، هم‌جهت و هم‌دستگاه با جابه‌جایی زیرپیکسلی نیاز دارد."
MISMATCH = "هم‌خوانی تابشی یا مکانی کافی نیست. زمان، ابر، ترتیب باند و ثبت هندسی را بررسی کنید."
SCENE = "همسانی صحنه، کالیبراسیون، باندهای پیوسته، عاری بودن از ابر و ثبت دقیق ورودی‌ها را تأیید کنید."
WARNING = ("ترکیب به ثبت هندسی ورودی‌ها متکی است. کنترل نمونه‌ای همهٔ تغییرات یا ابرها را آشکار نمی‌کند. "
           "تعداد تصاویر مشارکت‌کننده در support.tif ثبت می‌شود.")


def offset(ref, ds):
    if ds.crs != ref.crs:
        raise ValueError(BAD)
    delta = ~ref.transform * ds.transform
    if not np.isfinite(delta).all() or max(
            math.hypot((delta.a-1)*x+delta.b*y, delta.d*x+(delta.e-1)*y)
            for x in (0, ds.width) for y in (0, ds.height)) > .01:
        raise ValueError(BAD)
    dx, dy = round(delta.c, 9), round(delta.f, 9)
    w = max(0., min(ref.width, ds.width+dx)-max(0., dx))
    h = max(0., min(ref.height, ds.height+dy)-max(0., dy))
    overlap = w*h/(ref.width*ref.height)
    if overlap < .50:
        raise ValueError("حداقل نصف سطح تصویر نخست باید با هر ورودی هم‌پوشانی هندسی داشته باشد.")
    return dx, dy, overlap


def sample_pairs(ref, ds, dx, dy, stop):
    """Compare native samples to bilinearly interpolated neighbours on the first grid."""
    ix, iy = math.floor(-dx), math.floor(-dy)
    fx, fy = -dx-ix, -dy-iy
    left, top = max(0, -ix), max(0, -iy)
    right, bottom = min(ref.width, ds.width-ix-1), min(ref.height, ds.height-iy-1)
    w, h = min(right-left, 40), min(bottom-top, 40)
    if min(w, h) < 8:
        raise ValueError("ناحیهٔ مشترک برای کنترل کیفیت کوچک است.")
    pairs = []
    for y in sorted(set(np.linspace(top, bottom-h, min(4, (bottom-top)//h), dtype=int))):
        for x in sorted(set(np.linspace(left, right-w, min(4, (right-left)//w), dtype=int))):
            stop()
            first, _, valid = read(ref, Window(int(x), int(y), w, h), ref.indexes)
            other, _, ok = read(ds, Window(int(x)+ix, int(y)+iy, w+1, h+1), ds.indexes)
            valid &= ok[:-1, :-1] & ok[:-1, 1:] & ok[1:, :-1] & ok[1:, 1:]
            if not valid.any():
                continue
            data = other.astype("float64")
            data[:, ~ok] = 0.
            interpolated = ((data[:, :-1, :-1]*(1-fx) + data[:, :-1, 1:]*fx)*(1-fy)
                            + (data[:, 1:, :-1]*(1-fx) + data[:, 1:, 1:]*fx)*fy)
            pairs.append(np.stack((first[:, valid], interpolated[:, valid])))
    if not pairs or sum(p.shape[-1] for p in pairs) < 256:
        raise ValueError("حداقل ۲۵۶ نمونهٔ معتبر مشترک برای سنجش هم‌خوانی لازم است.")
    return np.concatenate(pairs, axis=-1)


def agreement(first, other):
    if not np.isfinite([first, other]).all() or max(np.abs(first).max(), np.abs(other).max()) > 1e30:
        raise ValueError(MISMATCH)
    checks, textured = [], 0
    for a, b in zip(first, other):
        span = float(np.ptp(np.percentile(a, [2, 98])))
        err = math.sqrt(float(np.mean((a-b)**2)))
        if span <= max(1e-12, abs(float(a.mean()))*1e-6):
            if err > max(1e-9, abs(float(a.mean()))*.005):
                raise ValueError(MISMATCH)
            checks.append(dict(correlation=None, normalized_rmse=None))
            continue
        if not b.std():
            raise ValueError(MISMATCH)
        corr = float(np.corrcoef(a, b)[0, 1])
        if not (corr >= .80 and err/span <= .18):
            raise ValueError(MISMATCH)
        checks.append(dict(correlation=corr, normalized_rmse=err/span))
        textured += 1
    if not textured:
        raise ValueError("بافت کافی برای سنجش ثبت تصاویر وجود ندارد.")
    return dict(valid_pairs=first.shape[1], bands=checks)


def prepare(images, scale, notes, stop):
    reference = images[0]
    shifts, checks = [], []
    notes.append(WARNING)
    sensors = {}
    spectral = {}
    for i, ds in enumerate(images):
        stop()
        tags = {k.upper(): v for k, v in ds.tags().items()}
        for name in ("SENSOR_ID", "SPACECRAFT_ID", "INSTRUMENT", "SENSOR"):
            if name in tags and sensors.setdefault(name, tags[name]) != tags[name]:
                raise ValueError("شناسهٔ سنجنده یا ماهواره در فراداده یکسان نیست.")
        for band in range(ds.count+1):
            for ns in (None, "IMAGERY", "SPECTRAL", "SPECTRAL_PROPERTIES"):
                for key, raw in ds.tags(band, ns=ns).items():
                    name = key.strip().upper()
                    if name in {"WAVELENGTH", "CENTRAL_WAVELENGTH_UM", "CENTRAL_WAVELENGTH",
                                "WAVELENGTH_UNIT", "WAVELENGTH_UNITS", "FWHM", "FWHM_UM", "BAND_NAME"}:
                        value = raw.strip().casefold()
                        if spectral.setdefault((band, name), value) != value:
                            raise ValueError("اطلاعات طیفی باندهای ورودی یکسان نیست. طول موج و ترتیب باند را بررسی کنید.")
        cloud = declared(tags)
        if cloud and cloud[0] is not None and cloud[0] > 10:
            raise ValueError("پوشش ابر ثبت‌شده بیشتر از ۱۰ درصد است. ورودی کم‌ابر و ماسک‌شده انتخاب کنید.")
        if i:
            dx, dy, share = offset(reference, ds)
            if any(math.hypot(math.remainder(dx-x, 1), math.remainder(dy-y, 1)) < .08 for x, y in shifts):
                raise ValueError("فاز زیرپیکسلی تکراری یا بسیار نزدیک است. تکرار پیکسل یا انتقال صحیح دادهٔ تازه نمی‌افزاید.")
            metrics = agreement(*sample_pairs(reference, ds, dx, dy, stop))
        else:
            dx, dy, share, metrics = 0., 0., 1., None
        shifts.append((dx, dy))
        checks.append(dict(offset_pixels=[dx, dy], overlap_pct=share*100, sample_check=metrics,
                           declared_cloud_pct=cloud[0] if cloud else None))
    if len(images) < scale**2:
        notes.append("شمار مشاهده‌ها از تعداد خانه‌های هر پیکسل خروجی کمتر است. همهٔ خانه‌ها اطلاعات مستقل ندارند.")
    if any(v["declared_cloud_pct"] is None for v in checks):
        notes.append("پوشش ابر حداقل یک تصویر معلوم نیست. ورودی‌ها و ماسک‌ها را به‌صورت دیداری بررسی کنید.")
    return shifts, dict(pixfrac=PIXFRAC, frames=checks, reference=1, algorithm="Drizzle, equal frame weights",
                        min_overlap_pct=50, max_declared_cloud_pct=10, sample_min_correlation=.8,
                        sample_max_rmse_fraction_p02_p98=.18, min_phase_distance=.08)


def deposits(shift, scale, position, span, length):
    """Split a translated row into at most five strided updates per axis."""
    left = scale*(shift+(1-PIXFRAC)/2)
    right = left + scale*PIXFRAC
    steps = []
    for k in range(math.floor(left), math.ceil(right)):
        overlap = min(k+1, right) - max(k, left)
        if overlap <= 1e-10:
            continue
        # Destination index for source i is (i-position)*scale + k.
        off, phase = divmod(k, scale)
        start = max(0, position-off)
        end = min(length, position+span-off)
        if start < end:
            target = (start-position+off)*scale+phase
            steps.append((start, end, slice(target, target+(end-start)*scale, scale), overlap))
    if not steps:
        return 0, 0, []
    low = min(a for a, *_ in steps)
    high = max(b for _, b, *_ in steps)
    return low, high-low, [(slice(a-low, b-low), dest, weight) for a, b, dest, weight in steps]


def render(images, shifts, win, scale, stop):
    x, y, w, h = map(int, win.flatten())
    ref, _, good = read(images[0], win, images[0].indexes)
    valid = repeat(good, scale)
    total = np.zeros((len(ref), *valid.shape), dtype="float64")
    norm = np.zeros(valid.shape, dtype="float64")
    support = np.zeros(valid.shape, dtype="uint8")
    for ds, (dx, dy) in zip(images, shifts):
        stop()
        left, width, cols = deposits(dx, scale, x, w, ds.width)
        top, height, rows = deposits(dy, scale, y, h, ds.height)
        if not width or not height:
            continue
        data, _, ok = read(ds, Window(left, top, width, height), ds.indexes)
        if not ok.any():
            continue
        if np.max(np.abs(data[:, ok].astype("float64"))) > 1e30:
            raise ValueError(MISMATCH)
        data[:, ~ok] = 0
        covered = np.zeros_like(valid)
        for src_y, dst_y, wy in rows:
            for src_x, dst_x, wx in cols:
                observed = ok[src_y, src_x]
                covered[dst_y, dst_x] |= observed
                norm[dst_y, dst_x] += (wx*wy)*observed
                total[:, dst_y, dst_x] += (wx*wy)*data[:, src_y, src_x].astype("float64")
        support += covered
    # Output support is restricted to the valid footprint of the reference.
    # Retain reference values in any sub-cell that has no contributing drop.
    support[~valid] = 0
    use = support > 0
    np.divide(total, norm, out=total, where=use[None])
    if ref.dtype.kind in "iu":
        lim = np.iinfo(ref.dtype)
        np.rint(total, out=total)
        total.clip(lim.min, lim.max, out=total)
    out = repeat(ref, scale)
    out[:, use] = total[:, use].astype(ref.dtype)
    out[:, ~valid] = 0
    return out, ref, good, support
