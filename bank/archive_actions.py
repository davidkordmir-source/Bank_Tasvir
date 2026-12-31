"""One catalogue ID per request. No caller-supplied path, shell or permanent delete."""
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import stat
import threading
import time
import unicodedata

import rasterio
from rasterio.errors import RasterioError
from rasterio.windows import Window

from . import catalog, districts, duplicates, facets, image_files, safety, wavelet, windows_recycle

UNAVAILABLE = "تصویر فعال پیدا نشد. اتصال پوشه و فهرست تصاویر را بررسی کنید."
UNSAFE = "مسیر یا هویت فایل معتبر نیست. پس از بررسی پوشه دوباره انتخاب کنید."
CHANGED = "فایل یا وضعیت پوشه تغییر کرده است. منتظر همگام‌سازی بمانید و دوباره انتخاب کنید."
DENIED = "دسترسی به فایل ممکن نیست. مجوز، اتصال پوشه و باز نبودن فایل را بررسی کنید."
LIMIT = threading.BoundedSemaphore(2)


def _row(db, identifier):
    row = db.execute(f"""SELECT images.*, (SELECT path FROM roots WHERE id=images.root_id) AS root
                      FROM images WHERE id=? AND root_id>0 AND absent=0 AND {facets.ACTIVE}""",
                     (identifier,)).fetchone()
    if not row:
        raise ValueError(UNAVAILABLE)
    return dict(row)


def _file(row, *, recycle=False):
    root = safety.local_path(row["root"], allow_share=not recycle)
    path = safety.local_path(row["path"], allow_share=not recycle)
    if (path == root or not path.is_relative_to(root) or path.name != row["name"] or
            any(c!="\u200c" and unicodedata.category(c) in ("Cf","Cc") for c in str(path))):
        raise ValueError(UNSAFE)
    # Reject all types of reparse point, including non-junction redirects.
    identities = []
    for part in (*reversed(path.parents), path):
        st = part.lstat()
        if (getattr(st,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or
                not (stat.S_ISREG if part == path else stat.S_ISDIR)(st.st_mode)):
            raise ValueError(UNSAFE)
        identities.append((st.st_dev, st.st_ino))
    if not duplicates.matches(row,st):
        raise ValueError(CHANGED)
    if recycle:
        if (path.suffix.lower() not in safety.IMAGE_EXTENSIONS or not row["file_key"]
                or not st.st_ino or st.st_nlink != 1 or not st.st_mode & stat.S_IWRITE
                or getattr(st,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_READONLY):
            raise ValueError("فقط فایل محلیِ قابل تغییر با هویت یکتا و بدون پیوند قابل بازیافت است.")
    return path, (row["id"], row["root_id"], str(root), str(path), identities, st.st_mtime_ns,
                  st.st_ctime_ns, st.st_size, st.st_nlink)


def _stamp(value):
    try:
        if value is not None:
            return datetime.fromtimestamp(value / 1e9, timezone.utc).isoformat(timespec="seconds")
    except (ValueError,TypeError,OverflowError,OSError):
        pass
    return ""


def report(row):
    """Diagnose the selected version without including raw exceptions, tags or paths."""
    suffix = Path(row["path"]).suffix.lower()
    diagnostics = dict(size_bytes=row["size"], last_indexed_utc=_stamp(row["seen"]),
                       width=row["width"], height=row["height"], bands=row["bands"],
                       legacy_pin=bool(row["manual"]), hidden=bool(row["hidden"]),
                       gdal=rasterio.__gdal_version__, sample_pixels=0)
    def result(code, stage, reason, advice):
        # Even an old database with a malformed name must not export a path.
        name = str(row["path"]).replace("\\","/").rsplit("/",1)[-1]
        name = "".join(c for c in name if c=="\u200c" or unicodedata.category(c) not in ("Cf","Cc"))
        return dict(id=row["id"], name=name, stage=stage, code=code, reason=reason,
                    advice=advice, diagnostics=diagnostics, checked_at=_stamp(time.time_ns()),
                    modified_at=_stamp(row["mtime"]))

    try:
        path, signature = _file(row)
    except FileNotFoundError:
        return result("missing_file","دسترسی","فایل یا پوشه پیدا نشد.",DENIED)
    except OSError as exc:
        diagnostics["errno"] = exc.errno
        return result("unreadable","دسترسی","خواندن مسیر ممکن نیست.",DENIED)
    except ValueError as exc:
        if str(exc)==CHANGED:
            return result("changed","تطابق با فهرست","نسخهٔ فعلی با فهرست یکسان نیست.",CHANGED)
        return result("unsafe_path","اعتبارسنجی","خواندن مسیر ایمن نیست.",UNSAFE)

    # The archive can display pictures that do not belong to the raster tools.
    try:
        fmt = image_files.header(path)
        if fmt and not image_files.legacy(path, fmt):
            with image_files.picture(row, fmt=fmt) as ds:
                diagnostics.update(decoder=ds.driver, width=ds.width, height=ds.height,
                                   bands=ds.count, dtype=ds.dtypes[0])
                ds.read(1, window=Window(0, 0, 1, 1))
                diagnostics["sample_pixels"] = 1
            if _file(row)[1] != signature:
                return result("changed", "تطابق با فهرست", CHANGED, DENIED)
            return result("ok", "بررسی تصویر", f"نمونهٔ فایل {fmt} خوانده شد.",
                          "خواندن نمونه، سلامت تمام فایل را تضمین نمی‌کند.")
    except (OSError, RasterioError, ValueError, OverflowError, IndexError):
        return result("unsupported_format", "بررسی تصویر", image_files.BAD_IMAGE,
                      "از کامل بودن فایل و دسترسی به قالب آن مطمئن شوید.")

    decoder = "GTiff" if suffix in safety.TIFF_EXTENSIONS else (
        wavelet.JP2 if suffix in safety.JP2_EXTENSIONS else wavelet.ECW if suffix==".ecw" else None)
    if not decoder:
        return result("unsupported_format","انتخاب قالب","این پسوند در آرشیو پشتیبانی نمی‌شود.",
                      "با ابزار محلی مجاز یک کپی GeoTIFF بسازید.")
    diagnostics["decoder"] = decoder
    if decoder != "GTiff":
        status = wavelet.formats()
        kind = "jp2" if decoder==wavelet.JP2 else "ecw"
        if not status[kind]:
            disabled = kind=="ecw" and status["ecw_installed"]
            return result("driver_disabled" if disabled else "missing_driver","انتخاب درایور",
                          "درایور فعال نیست." if disabled else "درایور قالب در دسترس نیست.",status[kind+"_help"])
    stage = "بررسی سرآیند"
    try:
        with path.open("rb") as stream:
            header = stream.read(16)
        if ((decoder=="GTiff" and header[:4] not in (b"II*\0",b"MM\0*",b"II+\0",b"MM\0+")) or
                (decoder==wavelet.JP2 and not header.startswith((wavelet.SIGNATURE,wavelet.SIZ)))):
            if header.startswith((b"\x89PNG",b"\xff\xd8\xff",b"GIF8",b"%PDF")):
                return result("unsupported_format",stage,"قالب واقعی با پسوند تصویر سازگار نیست.",
                              "تغییر پسوند تبدیل قالب نیست. از فایل اصلی یا یک تبدیل معتبر استفاده کنید.")
            return result("malformed",stage,"امضای فایل ناقص یا ناسازگار است.",
                          "کامل بودن انتقال و پسوند را بررسی و نسخهٔ سالم را بازیابی کنید.")
        stage = "باز کردن تصویر"
        with safety.open_raster(path,sidecars=True) as ds:
            diagnostics.update(width=ds.width,height=ds.height,bands=ds.count,
                               dtype=ds.dtypes[0],crs_present=bool(ds.crs))
            stage = "خواندن نمونه"
            ds.read(1, window=Window(0,0,1,1))
            diagnostics["sample_pixels"] = 1
        if _file(row)[1] != signature:
            raise ValueError(CHANGED)
    except (OSError,RasterioError,ValueError,OverflowError,IndexError) as exc:
        diagnostics["exception"] = type(exc).__name__
        if str(exc)==CHANGED:
            return result("changed","تطابق با فهرست","تصویر هنگام بررسی تغییر کرد.",CHANGED)
        if isinstance(exc, OSError) and exc.errno:
            diagnostics["errno"] = exc.errno
            return result("unreadable",stage,"خواندن فایل ممکن نیست.",DENIED)
        if str(exc) == wavelet.JP2_LIMIT or "۶۴ مگابایت" in str(exc):
            return result("resource_limit",stage,"ساختار تصویر از حد امن پردازش بزرگ‌تر است.",
                          "یک GeoTIFF کاشی‌بندی شده با بلوک کوچک‌تر بسازید.")
        return result("decode_error",stage,"رمزگشایی ممکن نشد. خرابی یا ناسازگاری ساختار محتمل است.",
                      "داده، فشرده‌سازی، ماسک و فایل هرم را با ابزار محلی بررسی کنید.")
    if row["geo_state"]=="failed":
        return result("index_error","فهرست‌سازی","آخرین خواندن آرشیو ناموفق بود، نمونه اکنون خوانا است.",
                      "پس از همگام‌سازی مجدد، وضعیت را بررسی کنید.")
    if row["manual"] or row["geo_state"]=="missing":
        return result("missing_georef","زمین‌مرجع","مرجع مکانی معتبر در فایل ثبت نشده است.",
                      "نسخهٔ دارای CRS و تبدیل مکانی معتبر تهیه کنید. پین دستی برای جانمایی کافی نیست.")
    if not facets.reliable({**row,"hidden":0}):
        return result("invalid_georef","تبدیل مکانی","مختصات یا محدودهٔ تصویر قابل اعتماد نیست.",
                      "CRS، تبدیل پیکسلی و محدودهٔ جغرافیایی را در فایل مبدأ بررسی کنید.")
    return result("ok","بررسی نمونه","سرآیند و پیکسل نمونه خوانا است و آرشیو مرجع مکانی دارد.",
                  "بررسی نمونه سلامت همهٔ پیکسل‌ها یا دقت مکانی را تضمین نمی‌کند.")


def _reveal(path):
    if os.name!="nt":
        raise ValueError("نمایش در Explorer فقط در ویندوز در دسترس است.")
    # A PIDL avoids Explorer command-line parsing (commas, spaces and Unicode).
    import ctypes as ct
    shell, ole = ct.windll.shell32, ct.windll.ole32
    if ole.CoInitializeEx(None,2) not in (0,1):
        raise ValueError(DENIED)
    try:
        pidl = ct.c_void_p()
        if shell.SHParseDisplayName(ct.c_wchar_p(str(path)),None,ct.byref(pidl),0,None) or not pidl:
            raise ValueError(DENIED)
        try:
            if shell.SHOpenFolderAndSelectItems(pidl,0,None,0):
                raise ValueError(DENIED)
        finally:
            ole.CoTaskMemFree(pidl)
    finally:
        ole.CoUninitialize()


def _execute(scanner, body):
    identifier, action = body["id"], body["action"]
    offline = scanner.snapshot()["offline"]
    with catalog.connection(scanner.database) as db:
        if action in ("hide","restore","recycle"):
            db.execute("BEGIN IMMEDIATE")
        row = _row(db,identifier)
        if action=="report":
            with LIMIT:
                return report(row)
        if bool(row["hidden"]) != (action=="restore"):
            raise ValueError(CHANGED)
        if action in ("hide","restore"):
            row["hidden"] = int(action=="hide")
            db.execute("UPDATE images SET hidden=? WHERE id=?", (row["hidden"],identifier))
        else:
            if row["root"] in offline:
                raise ValueError("پوشه فعلاً در دسترس نیست. اتصال را بررسی کنید.")
            if action=="reveal":
                path,_ = _file(row)
                if not image_files.candidate(path):
                    raise ValueError(UNSAFE)
                _reveal(path)
                return {"ok":True}
            # Only one single-use confirmation per native scanner instance.
            if action=="prepare_recycle":
                path, identity = _file(row,recycle=True)
                windows_recycle.available(path)
                nonce = secrets.token_urlsafe(32)
                scanner.recycle_pending = (nonce, time.monotonic()+120, identity)
                return dict(token=nonce,path=str(path),count=1)
            pending, scanner.recycle_pending = scanner.recycle_pending, None
            if (not pending or not isinstance(body["token"],str) or not body["token"].isascii()
                    or not secrets.compare_digest(body["token"],pending[0]) or time.monotonic()>pending[1]):
                raise ValueError("تأیید حذف معتبر نیست یا منقضی شده است.")
            path, identity = _file(row,recycle=True)
            if identity!=pending[2]:
                raise ValueError(CHANGED)
            windows_recycle.available(path)
            windows_recycle.move(path, lambda: _file(row,recycle=True)[1]==identity)
            try:
                path.lstat()
            except FileNotFoundError:
                pass
            else:
                raise ValueError("انتقال تأیید نشد. پوشه و سطل بازیافت را بررسی کنید.")
            db.execute("UPDATE images SET absent=1 WHERE id=?", (identifier,))
        districts.refresh(db,[row])
        facets.flush(db)
    scanner.notify()
    return {"ok":True}


def request(scanner, body):
    action = body.get("action")
    keys = {"action","id"}
    if action in ("hide","recycle"):
        keys.add("confirmed")
        if body.get("confirmed") is not True:
            raise ValueError("تأیید صریح لازم است.")
    if action=="recycle":
        keys.add("token")
    if (set(body)!=keys or action not in ("hide","restore","report","reveal","prepare_recycle","recycle")
            or type(body.get("id")) is not int or not 0<body["id"]<2**63 or scanner.closed.is_set()):
        raise ValueError(UNAVAILABLE)
    try:
        return _execute(scanner,body)
    except OSError as exc:
        raise ValueError(DENIED) from exc
