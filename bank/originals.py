"""Read-only file choices for the archive viewers. Never rewrite a catalog identity."""
from hashlib import sha256
from pathlib import Path
import re

from PIL import Image
from rasterio.errors import RasterioError

from .image_files import BAD_IMAGE, CHANGED, checked, header, picture

DEFAULT_MB = 50
MB = 1_000_000
LIMIT = 64
ROLE = re.compile(r"^(.+?)[ ._-]+(original|preview|thumb|thumbnail)$", re.I)
ROLE_NAMES = {"original": "original", "preview": "preview", "thumb": "preview", "thumbnail": "preview"}
TOO_LARGE = "تصویر برای نمایش کامل در مرورگر بزرگ است. فایل اصلی را در دسکتاپ باز کنید."


def name_parts(path):
    stem = Path(path).stem
    match = ROLE.fullmatch(stem)
    if match:
        return match[1], ROLE_NAMES[match[2].lower()]
    return stem, ROLE_NAMES.get(stem.lower(), "unknown")


def labels(path, fmt, ds):
    """Only complete role tokens or a reduced-image TIFF flag, never substrings."""
    tags = {key.lower(): value.strip().lower() for key, value in ds.tags().items()}
    roles = {name_parts(path)[1]}
    ids = {tags[k] for k in ("asset_id", "imageuniqueid", "exif_imageuniqueid") if tags.get(k)}
    for key in ("role", "image_role", "description", "tifftag_imagedescription", "exif_imagedescription"):
        value = tags.get(key, "")
        if value in ROLE_NAMES:
            roles.add(ROLE_NAMES[value])
    if fmt == "TIFF":
        # Some TIFFs supported by GDAL cannot be read by Pillow.
        try:
            with Image.open(path, formats=["TIFF"]) as tiff:
                if int(tiff.tag_v2.get(254, 0)) & 1:
                    return "preview", ids
        except (OSError, ValueError, TypeError, SyntaxError, Image.DecompressionBombError):
            pass
    roles.discard("unknown")
    if len(roles) > 1:
        return "conflict", ids
    return next(iter(roles), "unknown"), ids


def version(row):
    fields = ("id", "path", "mtime", "size", "file_key", "seen")
    return sha256(repr(tuple(row.get(k) for k in fields)).encode()).hexdigest()


def inspect(row):
    row = dict(row)
    entry = dict(photo=row, role=name_parts(row["path"])[1], format="", version=version(row))
    ids = set()
    try:
        path = checked(row)
        fmt = header(path)
        with picture(row, fmt=fmt) as ds:
            if row.get("width") and (row["width"], row["height"]) != (ds.width, ds.height):
                raise ValueError(CHANGED)
            if row.get("geo_state") == "failed" and not row.get("width"):
                ds.read(1, window=((0, 1), (0, 1)))
            entry["format"] = fmt or ds.driver
            row.update(width=ds.width, height=ds.height)
            entry["role"], ids = labels(path, fmt, ds)
    except (OSError, RasterioError, ValueError, IndexError, OverflowError) as exc:
        message = str(exc)
        entry["error"] = message if isinstance(exc, ValueError) and message else BAD_IMAGE
    return entry, ids


def siblings(db, row):
    """Narrow the query by indexed prefix, then require matching directory and base."""
    if db is None or not row.get("root_id") or row.get("hidden"):
        return
    path = Path(row["path"])
    base = name_parts(path)[0]
    prefix = str(path.parent / base)
    # All accepted separators are in the ASCII range from space through underscore.
    for candidate in db.execute("""SELECT * FROM images WHERE path>=? AND path<?
            AND root_id=? AND id<>? AND absent=0 AND hidden=0 AND sample IS NULL
            AND root_id NOT IN (SELECT root_id FROM paused_roots) ORDER BY path""",
            (prefix+" ", prefix+chr(ord("_")+1), row["root_id"], row["id"])):
        other = Path(candidate["path"])
        if other.parent == path.parent and name_parts(other)[0] == base:
            yield dict(candidate)


def larger(original, preview):
    w, h = original["width"], original["height"]
    x, y = preview["width"], preview["height"]
    # Permit rounding a resized edge to the nearest pixel.
    return w > x and h > y and abs(w*y-h*x) <= max(w, h)


def too_large(width, height):
    return width*height > 24_000_000 or max(width, height) > 32768


def choices(db, row, *, web=False):
    first, identity = inspect(row)
    files = [first]
    if not first.get("error"):
        for sibling in siblings(db, row):
            if len(files) >= LIMIT:
                raise ValueError("تعداد فایل‌های هم‌نام زیاد است. از «تصویر اصلی» فایل را مستقیم باز کنید.")
            other, ids = inspect(sibling)
            if identity and ids and identity.isdisjoint(ids):
                continue
            files.append(other)
    if web:
        for item in files:
            photo = item["photo"]
            if not item.get("error") and item["role"] != "preview" and too_large(photo["width"], photo["height"]):
                item["error"] = TOO_LARGE
    return files


def decide(files, mb=DEFAULT_MB):
    if not 0 <= mb <= 10_000:
        raise ValueError("سقف حجم باید از ۰ تا ۱۰۰۰۰ MB باشد.")
    # Size is a hint for the order of manual choices. Never use it as proof.
    def priority(item):
        photo = item["photo"]
        return (bool(item.get("error")), item["role"] == "preview", item["role"] != "original",
                bool(mb and photo["size"] <= mb * MB), -(photo.get("width") or 0)*(photo.get("height") or 0))

    files = sorted(files, key=priority)
    available = [f for f in files if f["role"] != "preview" and not f.get("error")]
    previews = [f["photo"] for f in files if f["role"] == "preview" and not f.get("error")]
    selected = None
    if not available:
        reason = next((f["error"] for f in files if f.get("error")),
                      "فقط پیش‌نمایش موجود است. فایل اصلی را اضافه کنید.")
    elif len(available) != 1 or any(f.get("error") or f["role"] == "conflict" for f in files):
        reason = "نسخهٔ اصلی قطعی نیست. فایل را دستی انتخاب کنید."
    elif previews and not all(larger(available[0]["photo"], p) for p in previews):
        reason = "ابعاد یا نسبت طول و عرض با پیش‌نمایش سازگار نیست. فایل را دستی انتخاب کنید."
    else:
        selected = available[0]["photo"]["id"]
        reason = ("نام پایه و پوشه یکسان، برچسب پیش‌نمایش و ابعاد بزرگ‌تر با نسبت یکسان." if previews else
                  "فایل انتخابی شما با برچسب اصل." if available[0]["role"] == "original" else
                  "همان فایل انتخابی شما، بدون پیش‌نمایش هم‌نام.")
    return dict(files=files, selected=selected, reason=reason)


def browser_image(row, token):
    """PNG of the existing viewer's 1:1 display tiles. Never use the JPEG cache."""
    from io import BytesIO
    from threading import Event
    from . import native_pixels as pixels

    if token != version(row):
        raise ValueError(CHANGED)
    entry, _ = inspect(row)
    if entry.get("error"):
        raise ValueError(entry["error"])
    if entry["role"] == "preview":
        raise ValueError("این فایل پیش‌نمایش است. فایل اصلی را انتخاب کنید.")
    with picture(row, sidecars=True) as ds:
        if too_large(ds.width, ds.height):
            raise ValueError(TOO_LARGE)
        output = Image.new("RGBA", (ds.width, ds.height))
        stop = Event()
        bands = pixels.display_bands(ds)
        ranges = pixels.levels(ds, bands, "auto", stop)
        for y in range(0, ds.height, pixels.TILE):
            for x in range(0, ds.width, pixels.TILE):
                block = pixels.tile(ds, bands, ranges, (1, x, y), stop)
                output.paste(Image.fromarray(block), (x, y))
    data = BytesIO()
    output.save(data, "PNG")
    return data.getvalue()
