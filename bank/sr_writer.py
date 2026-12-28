"""Private staging, lossless master verification and optional local delivery copies."""
from contextlib import ExitStack
import hashlib
import math
import secrets
import shutil
import tempfile

import numpy as np
import rasterio
from rasterio.enums import MaskFlags
from rasterio.transform import Affine

from . import __version__, ortho_export
from .orthophoto import checksum, write_report
from .safety import directory, open_tiff
from .sr_common import product_window

MISMATCH = "محصول با نمونه‌ها، ماسک، اطلاعات باند یا هندسهٔ درخواستی هم‌خوان نیست. فایل ناقص نگه داشته نشد."
FULL = "فضای خالی پروفایل برای فایل‌های خروجی و کار موقت کافی نیست."
# Tags whose meaning changes with a new lattice or a new TIFF encoding.
STRUCTURAL = ("STATISTICS_", "OVERVIEW_", "TIFFTAG_XRESOLUTION", "TIFFTAG_YRESOLUTION",
              "TIFFTAG_RESOLUTIONUNIT", "TIFFTAG_SOFTWARE", "TIFFTAG_MINSAMPLEVALUE",
              "TIFFTAG_MAXSAMPLEVALUE", "TIFFTAG_PREDICTOR", "TIFFTAG_ROWSPERSTRIP",
              "TIFFTAG_COMPRESSION", "TIFFTAG_TILE", "TIFFTAG_STRIP", "TIFFTAG_GEOPIXELSCALE")
# Do not replay executable, geolocation, file-reference or stale driver domains.
DOMAINS = (None, "IMAGERY", "SPECTRAL", "SENSOR", "SPECTRAL_PROPERTIES")


def scientific_tags(ds):
    records, used = {}, 0
    for band in range(ds.count+1):
        for ns in DOMAINS:
            tags = {k: v for k, v in ds.tags(band, ns=ns).items() if not k.upper().startswith(STRUCTURAL)}
            used += sum(len(k)+len(v) for k, v in tags.items())
            if used > 512*1024 or len(tags) > 1024:
                raise ValueError("حجم فراداده از حد ایمن بیشتر است.")
            if tags:
                records[band, ns] = tags
    return records


def profile(ds, spec, mode, scale):
    options = dict(driver="GTiff", width=spec.width, height=spec.height,
                   count=spec.count, dtype=spec.dtype, tiled=True,
                   blockxsize=spec.tile, blockysize=spec.tile, compress="deflate",
                   BIGTIFF="IF_SAFER", NUM_THREADS="1")
    if ds.crs:
        options.update(crs=ds.crs, transform=ds.transform * Affine.scale(1/scale))
    if mode == "science" and ds.nodata is not None:
        options.update(nodata=ds.nodata)
    return options


def attributes(dst, src, spec, mode, scale, records):
    dst.colorinterp = spec.colorinterp
    if mode != "ai":
        dst.scales, dst.offsets = spec.scales, spec.offsets
        for band, (name, unit) in enumerate(zip(src.descriptions, src.units), 1):
            if name:
                dst.set_band_description(band, name)
            if unit:
                dst.set_band_unit(band, unit)
    for (band, ns), tags in records.items():
        dst.update_tags(band, ns=ns, **tags)
    dst.update_tags(ns="BANK_TASVIR_SR", VERSION=__version__, MODE=mode, FACTOR=scale,
                    EFFECTIVE_RESOLUTION="Unknown",
                    METHOD={"science":"Nearest, unmodified samples",
                            "multi":"Drizzle, estimated values, see support.tif",
                            "ai":"FSRCNN, estimated texture for display only"}[mode])


def same_number(a, b):
    return a == b or (a is not None and b is not None and math.isnan(a) and math.isnan(b))


def verify_profile(check, src, spec, mode, scale, records):
    if (check.shape != (spec.height, spec.width) or check.dtypes != spec.dtypes or
            check.crs != src.crs or check.colorinterp != spec.colorinterp or
            check.tags(ns="BANK_TASVIR_SR").get("MODE") != mode or
            (src.crs and not check.transform.almost_equals(src.transform*Affine.scale(1/scale), precision=1e-10)) or
            (not src.crs and not check.transform.is_identity) or
            (mode != "ai" and (check.scales != src.scales or check.offsets != src.offsets or
                               check.descriptions != src.descriptions or check.units != src.units)) or
            (mode == "science" and not same_number(check.nodata, src.nodata))):
        raise ValueError(MISMATCH)
    for (band, ns), expected in records.items():
        if not expected.items() <= check.tags(band, ns=ns).items():
            raise ValueError(MISMATCH)


def fingerprint(digest, samples, masks):
    digest.update(np.ascontiguousarray(samples))
    digest.update(np.ascontiguousarray(masks))


class Writer:
    """A fresh subdirectory becomes visible as a completed run only after checks."""
    def __init__(self, stack, folder, ds, spec, mode, scale, output, records):
        self.ds, self.spec, self.mode, self.scale = ds, spec, mode, scale
        self.output, self.records = output, records
        directory(folder.parent)
        folder.mkdir(exist_ok=True, mode=0o700)
        self.folder = directory(folder)
        if shutil.disk_usage(folder).free < spec.bytes_needed(mode, output):
            raise ValueError(FULL)
        self.staging = directory(stack.enter_context(tempfile.TemporaryDirectory(prefix=".pending-", dir=folder)))
        self.master = self.staging/"resolution.tif"
        self.support = self.staging/"support.tif"
        self.digest = hashlib.sha256()
        self.support_digest = hashlib.sha256()
        stack.enter_context(rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True))
        self.files = stack.enter_context(ExitStack())
        creation = profile(ds, spec, mode, scale)
        self.dst = self.files.enter_context(rasterio.open(self.master, "w", **creation))
        attributes(self.dst, ds, spec, mode, scale, records)
        self.explicit_mask = any(MaskFlags.per_dataset in flags and MaskFlags.alpha not in flags
                                 for flags in ds.mask_flag_enums)
        if mode == "multi":
            creation.update(count=1, dtype="uint8")
            self.count = self.files.enter_context(rasterio.open(self.support, "w", **creation))
            self.count.set_band_description(1, "Distinct contributing frames, 0 = no support")
            self.count.update_tags(BANK_TASVIR=__version__, PRODUCT="Drizzle support")

    def write(self, win, values, good, masks, support):
        window = product_window(win, self.scale)
        self.dst.write(values, window=window)
        if self.mode == "science":
            if self.output != "tif" and self.spec.colorinterp[-1].name != "alpha" and (
                    not np.array_equal((masks > 0).any(axis=0), good) or not (masks == masks[0]).all()):
                raise ValueError("در نسخهٔ فشرده نمی‌توان اعتبار مستقل باندها را دقیق نگه داشت. GeoTIFF انتخاب کنید.")
            if self.explicit_mask:
                if not np.isin(masks, [0, 255]).all() or not (masks == masks[0]).all():
                    raise ValueError("ماسک چندسطحی یا مستقل از باند در ماسک داخلی تک‌بیتی حفظ نمی‌شود.")
                self.dst.write_mask(masks[0], window=window)
        else:
            mask = good.astype("uint8")*255
            self.dst.write_mask(mask, window=window)
            masks = np.broadcast_to(mask, values.shape)
        fingerprint(self.digest, values, masks)
        if self.mode == "multi":
            self.count.write(support, 1, window=window)
            self.support_digest.update(np.ascontiguousarray(support))

    def verify(self, report, stop, progress):
        self.files.close()
        verified = hashlib.sha256()
        with open_tiff(self.master) as check:
            verify_profile(check, self.ds, self.spec, self.mode, self.scale, self.records)
            for _, window in check.block_windows(1):
                stop()
                fingerprint(verified, check.read(window=window), check.read_masks(window=window))
            if verified.digest() != self.digest.digest():
                raise ValueError(MISMATCH)
            report["sample_and_mask_sha256"] = verified.hexdigest()
            if self.mode == "multi":
                with open_tiff(self.support) as count:
                    if (count.crs != check.crs or count.transform != check.transform or
                            count.shape != check.shape or count.dtypes != ("uint8",)):
                        raise ValueError(MISMATCH)
                    observed = hashlib.sha256()
                    for _, window in count.block_windows(1):
                        stop()
                        observed.update(np.ascontiguousarray(count.read(1, window=window)))
                    if observed.digest() != self.support_digest.digest():
                        raise ValueError(MISMATCH)
                report["support_sha256"] = checksum(self.support, stop)
            if self.output != "tif":
                extra = ortho_export.deliver(check, self.staging, self.output, report["coverage"] < 100,
                                             stop, progress)
                path = self.staging/("resolution." + self.output)
                (self.staging/extra["file"]).rename(path)
                extra.update(file=path.name, sha256=checksum(path, stop))
                report["extra"] = extra
        progress(98, "ثبت گزارش و شناسهٔ فایل‌ها")
        report["output_sha256"] = checksum(self.master, stop)

    def commit(self, report, before, after, stop):
        for name, image in [("before", before), ("after", after)]:
            (self.staging/(name+".png")).write_bytes(image)
            report[name+"_sha256"] = hashlib.sha256(image).hexdigest()
        write_report(self.staging/"report.json", report)
        final = directory(self.folder)/("run-"+secrets.token_hex(12))
        stop()
        directory(self.staging).rename(final)
        return str(final)
