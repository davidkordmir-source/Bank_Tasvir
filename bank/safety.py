"""Filesystem-only imports. A selected image share is not a general GDAL URL."""
import os
import re
import stat
import struct
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import rasterio

TIFF_EXTENSIONS = {".tif", ".tiff", ".btf", ".tf8", ".geotiff"}
JP2_EXTENSIONS = {".jp2", ".j2k", ".j2c", ".jpc"}
IMAGE_EXTENSIONS = TIFF_EXTENSIONS | JP2_EXTENSIONS | {".ecw"}
OPTIONS = dict(PROJ_NETWORK="OFF", GDAL_PAM_ENABLED="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
               GDAL_VRT_ENABLE_PYTHON="NO", GDAL_CACHEMAX=128 * 1024**2, GDAL_NUM_THREADS="1")
INVALID_PATH = "مسیر کامل و مستقیم فایل یا پوشه را وارد کنید. نشانی وب و پیوند مجاز نیست."
INVALID_TIFF = "ساختار تصویر TIFF یا فایل جانبی آن معتبر نیست."
BLOCK_LIMIT = 64 * 1024**2


def local_path(value, *, allow_share=False):
    """Validate path syntax before any I/O, including on stored paths."""
    if not isinstance(value, (str, Path)):
        raise ValueError(INVALID_PATH)
    path = Path(value)
    raw = str(value).replace("\\", "/")
    if (not path.is_absolute() or ".." in path.parts or any(ord(c) < 32 for c in raw)
            or str(path).lower().startswith("/vsi") or ":" in raw[2:] or "://" in raw):
        raise ValueError(INVALID_PATH)
    if raw.startswith("//"):
        # Ordinary Windows UNC only. Reject device namespaces and WebDAV redirects.
        if (os.name != "nt" or not allow_share or raw.startswith(("//?/", "//./", "///"))
                or "@" in path.drive or not path.drive.startswith("\\\\")):
            raise ValueError(INVALID_PATH)
    if os.name == "nt" and any(part.endswith((" ", ".")) or Path(part).is_reserved()
                                for part in path.parts[1:]):
        raise ValueError(INVALID_PATH)
    return path


def _check_path(path, kind):
    # Check ancestors top down: a linked parent can otherwise redirect an
    # apparently local file to a different directory or remote share.
    for parent in reversed(path.parents):
        _check_type(parent, stat.S_ISDIR)
    _check_type(path, kind)
    return path


def _check_type(path, kind):
    info = path.lstat()
    junction = os.name == "nt" and getattr(info, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT
    if not kind(info.st_mode) or junction:
        raise ValueError(INVALID_PATH)


def regular_file(value, *, allow_share=False, suffixes=()):
    path = local_path(value, allow_share=allow_share)
    if suffixes and path.suffix.lower() not in suffixes:
        raise ValueError(INVALID_PATH)
    return _check_path(path, stat.S_ISREG)


def directory(value, *, allow_share=False):
    return _check_path(local_path(value, allow_share=allow_share), stat.S_ISDIR)


def check_wkt(text):
    """Accept geographic/projected definitions without external grid or pipeline directives."""
    # EPSG:3857 commonly includes +nadgrids=@null, which reads no grid file.
    if (not isinstance(text, str) or not text or len(text) > 65536 or "\0" in text
            or re.search(r'PARAMETERFILE\s*[\[(]|PROJ4_GRIDS|/vsi|://|\b(init|geoidgrids|grids|file)\s*='
                         r'|\bnadgrids\s*=(?!@null(?:[\s"]|$))|\bproj\s*=\s*pipeline', text, re.IGNORECASE)):
        raise ValueError("تعریف سیستم مختصات وابسته به منبع خارجی یا نامعتبر است.")
    return text


def _layout(ds, driver="GTiff"):
    if (ds.driver != driver or not 1 <= ds.count <= 1024 or min(ds.shape) <= 0
            or ((driver=="GTiff" or ds.crs) and not np.isfinite(ds.transform).all())):
        raise ValueError(INVALID_TIFF)
    try:
        size = sum(h*w*np.dtype(dtype).itemsize for (h, w), dtype in zip(ds.block_shapes, ds.dtypes))
    except TypeError as exc:
        raise ValueError(INVALID_TIFF) from exc
    if size > BLOCK_LIMIT:
        raise ValueError("حجم یک بلوک از حد امن ۶۴ مگابایت بیشتر است.")
    if ds.crs:
        check_wkt(ds.crs.to_wkt())
    return size


def _companions(path):
    # GDAL's normal sibling probing can open unrelated metadata and select
    # other drivers. Only expose explicitly checked TIFF masks/overviews.
    files = {"image.tif" if path.suffix.lower() in TIFF_EXTENSIONS else "image"+path.suffix.lower(): path}
    for ext in (".msk", ".ovr"):
        for suffix in (ext, ext.upper()):
            companion = Path(str(path) + suffix)
            try:
                _check_type(companion, stat.S_ISREG)
            except FileNotFoundError:
                continue
            if path.suffix.lower() not in TIFF_EXTENSIONS:
                raise ValueError("ماسک و هرم خارجی فقط برای TIFF مجاز است. از یک GeoTIFF مستقل استفاده کنید.")
            files["image.tif" + ext] = companion
            break
    return files


@contextmanager
def open_raster(value, *, sidecars=False):
    """Choose one explicit decoder. Only TIFF may have external masks/overviews."""
    path = local_path(value,allow_share=True)
    if path.suffix.lower() in TIFF_EXTENSIONS:
        with open_tiff(path,sidecars=sidecars) as ds:
            yield ds
    else:
        from .wavelet import open_image
        path = regular_file(path,allow_share=True,suffixes=IMAGE_EXTENSIONS)
        _companions(path)
        with open_image(path) as ds:
            yield ds


@contextmanager
def open_tiff(value, *, sidecars=False):
    """Read only a real local or selected LAN TIFF and optional safe sibling TIFFs."""
    path = regular_file(value, allow_share=True, suffixes=TIFF_EXTENSIONS)
    files = _companions(path) if sidecars else {}
    mask = None
    with rasterio.Env(**OPTIONS):
        if len(files) <= 1:
            with rasterio.open(path, driver="GTiff", GEOREF_SOURCES="INTERNAL") as ds:
                _layout(ds)
                ds.bank_mask_bytes = 0
                yield ds
            return

        # Use a private, read-only virtual directory for GDAL's companion
        # discovery. Never let a driver choose a path on the host filesystem.
        for name, file in files.items():
            if name == "image.tif":
                continue
            with rasterio.open(file, driver="GTiff", GEOREF_SOURCES="INTERNAL") as aux:
                size = _layout(aux)
                if name.endswith(".msk"):
                    mask = aux.shape, aux.count, size

        def opener(name, mode="rb"):
            if name not in files or mode != "rb":
                raise FileNotFoundError(name)
            stream = files[name].open("rb")
            if stream.read(4) not in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
                stream.close()
                raise ValueError(INVALID_TIFF)
            stream.seek(0)
            return stream

        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="TRUE"), rasterio.open(
                "image.tif", opener=opener, driver="GTiff", GEOREF_SOURCES="INTERNAL") as ds:
            size = _layout(ds)
            if mask and (mask[0] != ds.shape or mask[1] > ds.count or size + mask[2] > BLOCK_LIMIT
                         or not any(name.endswith(".msk") for name in ds.files)):
                raise ValueError(INVALID_TIFF)
            ds.bank_mask_bytes = mask[2] if mask else 0
            yield ds


def check_zip_directory(stream, max_entries, max_bytes):
    """Bound the central directory before ZipFile constructs every ZipInfo."""
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(max(0, size - 65557))
    tail = stream.read(65557)
    stream.seek(0)
    end = tail.rfind(b"PK\x05\x06")
    # No imported package is large enough to need a ZIP64 locator.
    if end < 0 or len(tail) - end < 22 or (end >= 20 and tail[end-20:end-16] == b"PK\x06\x07"):
        raise ValueError("ساختار ZIP معتبر نیست.")
    disk, start, here, total, length, offset, comment = struct.unpack_from("<4H2LH", tail, end+4)
    if (disk or start or here != total or not 1 <= total <= max_entries or length > max_bytes
            or offset + length + 22 + comment != size or end + 22 + comment != len(tail)):
        raise ValueError("ساختار یا اندازهٔ ZIP مجاز نیست.")


def local_output(value):
    """Only create or replace regular local files in the application profile."""
    path = local_path(value)
    directory(path.parent)
    try:
        _check_type(path, stat.S_ISREG)
    except FileNotFoundError:
        pass
    return path
