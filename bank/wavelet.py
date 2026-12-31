"""Offline JPEG 2000 and optional ECW. Bind each extension to a single driver.

An ECW installation is an operator decision, never a file or HTTP parameter.
No proprietary SDK, registration key, plugin download or licence discovery here.
"""
from contextlib import contextmanager, ExitStack
from functools import lru_cache
import os
import re
import struct

import rasterio
from rasterio._base import driver_can_create_copy
from rasterio.errors import RasterioError

from .safety import OPTIONS, JP2_EXTENSIONS, _layout, regular_file

JP2 = 'JP2OpenJPEG'
ECW = 'ECW'
BAD_JP2 = "ساختار JPEG 2000 معتبر نیست یا این نوع داده پشتیبانی نمی‌شود."
JP2_LIMIT = "اندازهٔ کاشی، شمار باند یا فرادادهٔ JPEG 2000 بیش از حد مجاز است. GeoTIFF کاشی‌بندی‌شده بسازید."
BAD_ECW = "خواندن امن ECW ممکن نشد. نسخه و مجوز درایور محلی را بررسی یا فایل را با ابزار مجاز به GeoTIFF تبدیل کنید."
OFFLINE = dict(OPTIONS, OPJ_NUM_THREADS='1', GDAL_HTTP_MAX_RETRY='0', GDAL_OPEN_REMOTE_GML='NO')
SIGNATURE = b'\x00\x00\x00\x0cjP  \r\n\x87\n'
SIZ = b'\xffO\xffQ'


@lru_cache(maxsize=1)
def _drivers():
    with rasterio.Env(**OFFLINE) as env:
        registered = env.drivers()
        return {name:driver_can_create_copy(name) for name in (JP2,ECW) if name in registered}


def formats():
    drivers = _drivers()
    jp2 = JP2 in drivers
    ecw = ECW in drivers and os.getenv('BANK_TASVIR_ECW') == '1'
    jp2_write = bool(drivers.get(JP2))
    ecw_write = bool(ecw and drivers.get(ECW) and os.getenv('BANK_TASVIR_ECW_WRITE') == '1')
    ecw_help = ("درایور محلی ECW فعال است. مجوز استفاده از داده و نرم‌افزار را بررسی کنید." if ecw else
                "درایور ECW نصب است. با مجوز معتبر، BANK_TASVIR_ECW=1 را پیش از اجرا تنظیم کنید."
                if ECW in drivers else
                "درایور ECW در GDAL برنامه نیست. با ابزار محلی دارای مجوز یک GeoTIFF زمین‌مرجع جدا بسازید.")
    return dict(jp2=jp2,ecw=ecw,jp2_write=jp2_write,ecw_write=ecw_write,
                jp2_help="خواندن JPEG 2000 با OpenJPEG فعال است." if jp2 else
                         "درایور JP2OpenJPEG در دسترس نیست. از GeoTIFF استفاده کنید.",
                ecw_help=ecw_help, ecw_installed=ECW in drivers,
                jp2_write_help="کپی بدون اتلاف، خاکستری یا RGB از نوع UInt8 یا UInt16 با ماسک آلفا در صورت نیاز."
                               if jp2_write else "رمزگذار JP2OpenJPEG در دسترس نیست. GeoTIFF را انتخاب کنید.",
                ecw_write_help="فقط RGB هشت‌بیتی با پوشش کامل، فشرده‌سازی با اتلاف و مجوز نوشتن معتبر."
                               if ecw_write else
                               "رمزگذار ECW در دسترس نیست. خروجی را با ابزار محلی مجاز از GeoTIFF بسازید."
                               if not drivers.get(ECW) else
                               "نوشتن ECW مجوز جدا می‌خواهد. پس از فعال‌سازی خواندن، BANK_TASVIR_ECW_WRITE=1 را تنظیم کنید.")


def _read(stream,n):
    b = stream.read(n)
    if len(b)!=n:
        raise ValueError(BAD_JP2)
    return b


def _size(stream,length):
    """Bound the true codec tile before OpenJPEG allocates component buffers."""
    if length<45 or _read(stream,4)!=SIZ:
        raise ValueError(BAD_JP2)
    n,_,x,y,x0,y0,tw,th,tx,ty,bands = struct.unpack('>HH8IH',_read(stream,38))
    if (not 1<=bands<=32 or n!=38+3*bands or length<4+n or
            not (tx<=x0<x and ty<=y0<y and tx+tw>x0 and ty+th>y0)):
        raise ValueError(BAD_JP2)
    if (max(x,y,tw,th)>2**30 or
            min(tw,x-x0)*min(th,y-y0)*bands*4>256*1024**2 or
            ((x-tx+tw-1)//tw)*((y-ty+th-1)//th)>65535):
        raise ValueError(JP2_LIMIT)
    for precision,dx,dy in struct.iter_unpack('BBB',_read(stream,3*bands)):
        if (precision & 127)>30 or not dx or not dy:
            raise ValueError(BAD_JP2)
    return x-x0,y-y0


def inspect_jp2(stream):
    end = stream.seek(0,os.SEEK_END)
    stream.seek(0)
    signature = _read(stream,12)
    if signature.startswith(SIZ):
        stream.seek(0)
        return _size(stream,end)
    if signature != SIGNATURE:
        raise ValueError(BAD_JP2)
    offset, total, dims = 12, 0, None
    for _ in range(4096):
        if offset == end and dims:
            return dims
        stream.seek(offset)
        length,kind = struct.unpack('>I4s',_read(stream,8))
        if length == 1:
            length = int.from_bytes(_read(stream,8),'big')
        elif not length:
            length = end-offset
        offset += length
        count = offset-stream.tell()
        if count<0 or offset>end or kind in (b'ftbl',b'dtbl'):
            raise ValueError(BAD_JP2)
        if kind==b'jp2c':
            if dims is not None:
                raise ValueError(BAD_JP2)
            dims = _size(stream,count)
        elif kind!=b'free':
            total += count
            if total>8*1024**2:
                raise ValueError(JP2_LIMIT)
            # Standard GML namespace declarations are not requests. Reject
            # external link directives, DTDs and file/grid URLs before GDAL.
            if kind in (b'asoc',b'xml ',b'uuid',b'jp2h'):
                payload = _read(stream,count).lower().replace(b'\0',b'')
                if any(k in payload for k in (b'<!entity',b'<!doctype',b'file://',b'/vsi',b'xml:base')) or re.search(
                        rb"""(?:xlink:)?href\s*=\s*["'](?!#|urn:|gmljp2://)""",payload):
                    raise ValueError(BAD_JP2)
    raise ValueError(JP2_LIMIT)


@contextmanager
def open_image(path, *, verified_jp2=False):
    """Expose one validated stream to GDAL, never its siblings or a URI."""
    # An archive alias still goes through all inspect_jp2 checks below.
    suffix = ".jp2" if verified_jp2 else path.suffix.lower()
    jp2 = suffix in JP2_EXTENSIONS
    if not jp2 and suffix!='.ecw':
        raise ValueError(BAD_JP2)
    available = formats()
    key = 'jp2' if jp2 else 'ecw'
    if not available[key]:
        raise ValueError(available[key+'_help'])
    driver = JP2 if jp2 else ECW
    name = 'image'+suffix
    with ExitStack() as stack:
        try:
            stack.enter_context(rasterio.Env(**OFFLINE))
            with path.open('rb') as f:
                stat = os.fstat(f.fileno())
                dims = inspect_jp2(f) if jp2 else None

            def opener(filename, mode='rb'):
                if filename != name or mode != 'rb':
                    raise FileNotFoundError(filename)
                stream = regular_file(path,allow_share=True).open('rb')
                current = os.fstat(stream.fileno())
                if (not os.path.samestat(stat,current) or stat.st_size != current.st_size or
                        stat.st_mtime_ns != current.st_mtime_ns):
                    stream.close()
                    raise ValueError("فایل در حال تغییر است. دوباره تلاش کنید.")
                return stream

            ds = stack.enter_context(rasterio.open(name,opener=opener,driver=driver))
            _layout(ds,driver)
            if ds.count>32 or max(ds.shape)>2**30 or dims and dims!=(ds.width,ds.height):
                raise ValueError(JP2_LIMIT if jp2 else BAD_ECW)
            ds.bank_mask_bytes = 0
        except (RasterioError, OSError, OverflowError) as exc:
            raise ValueError(BAD_JP2 if jp2 else BAD_ECW) from exc
        yield ds
