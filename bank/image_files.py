"""Local archive decoders. The analysis engine keeps its own format allowlist."""
from contextlib import contextmanager
import os
from pathlib import Path

import rasterio
from rasterio.errors import RasterioError

from . import wavelet
from .safety import IMAGE_EXTENSIONS, TIFF_EXTENSIONS, JP2_EXTENSIONS, OPTIONS, _layout, open_raster, regular_file

ARCHIVE_EXTENSIONS = IMAGE_EXTENSIONS | {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".bmp", ".gif", ".jpg2", ".jpeg2000"}
BAD_IMAGE = "قالب تصویر ناشناخته است یا فایل خراب است."
CHANGED = "فایل تغییر کرده است. پس از همگام‌سازی دوباره انتخاب کنید."
DRIVERS = {"TIFF": "GTiff", "JPEG": "JPEG", "PNG": "PNG", "BMP": "BMP", "WEBP": "WEBP", "GIF": "GIF"}
# A mask or an overview may itself have a valid TIFF header.
AUXILIARY = {".ovr", ".msk", ".aux", ".rrd", ".tfw", ".xml", ".wld", ".prj", ".jgw", ".pgw"}


def header(path):
    with regular_file(path, allow_share=True).open("rb") as stream:
        h = stream.read(12)
    if h[:4] in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
        return "TIFF"
    if h == wavelet.SIGNATURE or h.startswith(wavelet.SIZ):
        return "JPEG 2000"
    if h.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if h.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if h.startswith(b"BM") and h[6:10] == b"\0"*4:
        return "BMP"
    if h[:4] == b"RIFF" and h[8:] == b"WEBP":
        return "WEBP"
    return ""


def candidate(path):
    ext = Path(path).suffix.lower()
    return ext in ARCHIVE_EXTENSIONS or (ext not in AUXILIARY and bool(header(path)))


def checked(row):
    path = regular_file(row["path"], allow_share=True)
    info = path.stat()
    if ((row.get("mtime") is not None and info.st_mtime_ns != row["mtime"])
            or (row.get("size") is not None and info.st_size != row["size"])
            or (row.get("file_key") and row["file_key"] != f"{info.st_dev}:{info.st_ino}")):
        raise ValueError(CHANGED)
    return path


def legacy(path, fmt):
    ext = Path(path).suffix.lower()
    return (fmt == "TIFF" and ext in TIFF_EXTENSIONS) or (
        (not fmt or fmt == "JPEG 2000") and ext in JP2_EXTENSIONS) or (not fmt and ext == ".ecw")


@contextmanager
def picture(row, *, sidecars=False, fmt=None):
    """One validated, explicitly named driver. Never expose sibling files to new formats."""
    path = checked(row)
    if path.suffix.lower() in {".msk", ".ovr"}:
        raise ValueError("ماسک یا هرم جانبی فایل اصلی نیست.")
    if fmt is None:
        fmt = header(path)
    if legacy(path, fmt):
        with open_raster(path, sidecars=sidecars) as ds:
            yield ds
    elif fmt == "JPEG 2000":
        with wavelet.open_image(path, verified_jp2=True) as ds:
            yield ds
    elif fmt in DRIVERS:
        driver = DRIVERS[fmt]
        name = "image." + fmt.lower()
        before = path.stat()

        def opener(filename, mode="rb"):
            if filename != name or mode != "rb":
                raise FileNotFoundError(filename)
            stream = checked(row).open("rb")
            current = os.fstat(stream.fileno())
            if (not os.path.samestat(before, current) or before.st_size != current.st_size
                    or before.st_mtime_ns != current.st_mtime_ns):
                stream.close()
                raise ValueError(CHANGED)
            return stream

        with rasterio.Env(**OPTIONS), rasterio.open(name, opener=opener, driver=driver) as ds:
            _layout(ds, driver)
            yield ds
    else:
        raise ValueError(BAD_IMAGE)
    checked(row)


def metadata(path, atlas, raster_metadata):
    """Keep regular pictures out of geospatial metadata processing."""
    fmt = header(path)
    if legacy(path, fmt):
        return raster_metadata(path, atlas)
    item = dict(acquired="", sensor="", geo_state="failed", cloud_source="unknown")
    try:
        with picture({"path": path}, fmt=fmt) as ds:
            ds.read(1, window=((0, 1), (0, 1)))
            item.update(width=ds.width, height=ds.height, bands=ds.count, dtype=ds.dtypes[0],
                        crs="", geo_state="missing")
    except (RasterioError, OSError, ValueError, IndexError, OverflowError) as exc:
        item["error"] = str(exc) if fmt == "JPEG 2000" else BAD_IMAGE
    return item
