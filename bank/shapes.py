"""Bounded, in-memory import of one ESRI Shapefile. Never extract to disk."""
import base64
import binascii
import io
import math
import stat
import struct
import zipfile
import zlib
from pathlib import PurePosixPath

import numpy as np
import rasterio
import shapefile
import shapely as shp
from rasterio.crs import CRS
from rasterio.errors import RasterioError
from rasterio.warp import transform
from shapely.geometry import mapping, shape

from .safety import OPTIONS, check_wkt, check_zip_directory

MAX_UPLOAD = 8 * 1024**2
MAX_EXPANDED = 16 * 1024**2
MAX_FEATURES = 5000
MAX_POINTS = 60000
EXTENSIONS = {".shp", ".shx", ".dbf", ".prj", ".cpg"}
INVALID = "ساختار شیپ‌فایل یا نمایه و جدول آن معتبر نیست."
LIMIT = "شیپ‌فایل بیش از حد بزرگ است. حداکثر ۵۰۰۰ عارضه و ۶۰۰۰۰ رأس مجاز است."


def safe_name(name):
    if not isinstance(name, str) or not name or len(name) > 512:
        raise ValueError(INVALID)
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ":" in name or ".." in path.parts or any(ord(c) < 32 for c in name):
        raise ValueError("مسیر ناامن در پروندهٔ ورودی.")
    return path


def zip_members(data):
    stream = io.BytesIO(data)
    check_zip_directory(stream, 32, 128 * 1024)
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > 32 or sum(entry.file_size for entry in entries) > MAX_EXPANDED:
            raise ValueError("حد ZIP پس از باز شدن ۱۶ مگابایت و ۳۲ ورودی است.")
        names = set()
        for entry in entries:
            path = safe_name(entry.orig_filename)
            if str(path).casefold() in names:
                raise ValueError(INVALID)
            names.add(str(path).casefold())
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if (entry.flag_bits & 1 or kind not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or entry.file_size > 200 * max(1, entry.compress_size)):
                raise ValueError("نوع فشرده‌سازی یا ورودی ZIP مجاز نیست.")
            if entry.is_dir() or path.name.startswith("._") or "__MACOSX" in path.parts:
                continue
            if path.suffix.lower() == ".zip":
                raise ValueError("ZIP تو در تو مجاز نیست.")
            if path.suffix.lower() in EXTENSIONS:
                yield path, archive.read(entry)


def components(files):
    if not isinstance(files, list) or not 1 <= len(files) <= 5:
        raise ValueError("یک ZIP یا اجزای هم‌نام یک شیپ‌فایل را انتخاب کنید.")
    entries = []
    size = 0
    for item in files:
        name = safe_name(item["name"])
        if len(item["data"]) > 4*((MAX_UPLOAD - size + 2)//3):
            raise ValueError("حجم ورودی باید حداکثر ۸ مگابایت باشد.")
        raw = base64.b64decode(item["data"], validate=True)
        size += len(raw)
        if size > MAX_UPLOAD:
            raise ValueError("حجم ورودی باید حداکثر ۸ مگابایت باشد.")
        entries.append((name, raw))
    if len(entries) == 1 and entries[0][0].suffix.lower() == ".zip":
        entries = zip_members(entries[0][1])
    parts = {}
    stem = None
    for name, data in entries:
        ext = name.suffix.lower()
        prefix = str(name.with_suffix("")).casefold()
        if ext in parts or ext not in EXTENSIONS or (stem is not None and stem != prefix):
            raise ValueError("فقط اجزای یک شیپ‌فایل هم‌نام را انتخاب کنید.")
        stem = prefix
        parts[ext] = data
    if not all(parts.get(ext) for ext in (".shp", ".shx", ".dbf")):
        raise ValueError("هر سه فایل هم‌نام .shp و .shx و .dbf لازم‌اند.")
    if not parts.get(".prj"):
        raise ValueError("فایل .prj لازم است. سیستم مختصات بدون آن مشخص نیست.")
    return parts


def validate(parts):
    """Check all record lengths and counts before the reader allocates arrays."""
    data, index, table = (parts[k] for k in (".shp", ".shx", ".dbf"))
    for stream in (data, index):
        if (len(stream) < 100 or struct.unpack_from(">I", stream)[0] != 9994
                or struct.unpack_from(">I", stream, 24)[0]*2 != len(stream)
                or struct.unpack_from("<I", stream, 28)[0] != 1000):
            raise ValueError(INVALID)
    kind = struct.unpack_from("<I", data, 32)[0]
    if kind not in (1, 3, 5, 8, 11, 13, 15, 18, 21, 23, 25, 28) or data[32:36] != index[32:36]:
        raise ValueError("فقط هندسهٔ نقطه، خط یا چندضلعی پشتیبانی می‌شود.")
    count, header, stride = struct.unpack_from("<IHH", table, 4)
    if count > MAX_FEATURES:
        raise ValueError(LIMIT)
    if (len(index) != 100+8*count or header < 33 or not stride or header+count*stride > len(table)
            or table[header-1] != 13):
        raise ValueError(INVALID)
    offset = 100
    points = 0
    for i in range(count):
        start, words = struct.unpack_from(">II", index, 100+8*i)
        number, size = struct.unpack_from(">II", data, offset)
        if start*2 != offset or size != words or number != i+1 or words < 2:
            raise ValueError(INVALID)
        offset += 8+words*2
        if offset > len(data):
            raise ValueError(INVALID)
        record = memoryview(data)[start*2+8:offset]
        code = struct.unpack_from("<I", record)[0]
        if code == 0:
            continue
        if code != kind:
            raise ValueError(INVALID)
        n = 1
        if kind % 10 == 1:
            minimum = 28 if kind == 11 else 20
        else:
            n = struct.unpack_from("<I", record, 36 if kind % 10 == 8 else 40)[0]
            minimum = 40 + 16*n
            if kind % 10 != 8:
                rings = struct.unpack_from("<I", record, 36)[0]
                if not 1 <= rings <= min(512, n):
                    raise ValueError(LIMIT)
                offsets = struct.unpack_from(f"<{rings}I", record, 44)
                if offsets[0] or offsets[-1] >= n or any(a >= b for a,b in zip(offsets, offsets[1:])):
                    raise ValueError(INVALID)
                minimum += 4 + 4*rings
            if 10 < kind < 20:
                minimum += 16+8*n
        points += n
        if points > MAX_POINTS:
            raise ValueError(LIMIT)
        if not n or len(record) < minimum:
            raise ValueError(INVALID)
    if offset != len(data):
        raise ValueError(INVALID)
    return [table[header+i*stride] != 42 for i in range(count)]


class Names:
    """Read only named scalar DBF fields by original record number, never memo files."""
    def __init__(self, parts, indices):
        self.raw = parts[".dbf"]
        self.indices = indices
        self.fields = {}
        self.encoding = ""
        self.start, self.stride = struct.unpack_from("<HH", self.raw, 8)
        label = parts.get(".cpg", b"")[:100].decode("utf-8-sig", "replace").strip().lower()
        if label in ("utf-8","utf8","65001"):
            self.encoding = "utf-8"
        elif label in ("1256","windows-1256","cp1256","ansi 1256"):
            self.encoding = "cp1256"
        elif label in ("iso-8859-6","iso8859-6"):
            self.encoding = "iso8859-6"
        elif not label:
            try:
                self.raw[self.start:].decode("utf-8")
                self.encoding = "utf-8"
            except UnicodeDecodeError:
                if self.raw[29] == 0x7e:
                    self.encoding = "cp1256"
        # Unsupported text encoding must not prevent manual category naming.
        if not self.encoding or (self.start-33)%32:
            return
        offset = 1
        for pos in range(32,self.start-1,32):
            width = self.raw[pos+16]
            if offset+width > self.stride:
                raise ValueError(INVALID)
            if self.raw[pos+11] in b"CN" and len(self.fields)<256:
                try:
                    field = self.raw[pos:pos+11].split(b"\0")[0].decode(self.encoding).strip()
                except UnicodeDecodeError:
                    field = ""
                if field and field not in self.fields:
                    self.fields[field] = (offset,width)
            offset += width

    def value(self, field, i):
        offset, width = self.fields[field]
        start = self.start+self.stride*i+offset
        try:
            return self.raw[start:start+width].rstrip(b"\0 ").decode(self.encoding).strip()
        except UnicodeDecodeError:
            raise ValueError("رمزگذاری نام در DBF با فایل CPG سازگار نیست.") from None

    def column(self, field):
        if field not in self.fields:
            raise ValueError("فیلد نام در جدول شیپ‌فایل یافت نشد.")
        return [self.value(field,i) for i in self.indices]

    def choices(self):
        fields = []
        for name in self.fields:
            try:
                fields.append(dict(name=name, sample=self.value(name,self.indices[0])[:80]))
            except ValueError:
                continue
        return fields


def read_layer(files, collect=None):
    try:
        parts = components(files)
        active = validate(parts)
        with rasterio.Env(**OPTIONS):
            try:
                if len(parts[".prj"]) > 65536:
                    raise ValueError
                crs = CRS.from_wkt(check_wkt(parts[".prj"].decode("utf-8-sig").strip()))
                if not (crs.is_geographic or crs.is_projected):
                    raise ValueError
            except (ValueError, RasterioError):
                raise ValueError("تعریف سیستم مختصات در .prj معتبر نیست.") from None

            # Retain original IDs across null shapes and deleted DBF records.
            with shapefile.Reader(shp=io.BytesIO(parts[".shp"]), shx=io.BytesIO(parts[".shx"])) as reader:
                geometries, indices = [], []
                for feature in reader.iterShapes():
                    if feature.shapeType and active[feature.oid]:
                        geometries.append(shape(feature.__geo_interface__))
                        indices.append(feature.oid)
            if not geometries:
                raise ValueError("لایهٔ انتخابی عارضه‌ای ندارد.")
            coords = shp.get_coordinates(geometries)
            if not len(coords) or not np.isfinite(coords).all():
                raise ValueError(INVALID)
            x, y = transform(crs, "EPSG:4326", *coords.T)
            if not (all(math.isfinite(v) and abs(v) <= 180 for v in x)
                    and all(math.isfinite(v) and abs(v) <= 90 for v in y)):
                raise ValueError("مختصات عارضه خارج از محدودهٔ زمین است.")
            shapes = shp.set_coordinates(geometries, np.column_stack([x, y]))
        if not shp.is_valid(shapes).all() or shp.is_empty(shapes).any():
            raise ValueError("لایه دارای هندسهٔ خالی یا نامعتبر است.")
        polygon = shapes[0].geom_type in ("Polygon", "MultiPolygon")
        # Preserve internal boundaries on screen. Only analysis uses the union.
        layer = dict(geometry=mapping(shp.GeometryCollection(shapes)), count=len(shapes), crs=crs.to_string())
        if polygon and collect is not None:
            table = Names(parts, indices)
            layer.update(fields=table.choices(), encoding=table.encoding)
            collect.append((shapes,table))
        return layer, shp.union_all(shapes) if polygon else None
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, binascii.Error, shapefile.ShapefileException,
            struct.error, UnicodeError, TypeError, KeyError, IndexError, OverflowError, OSError, EOFError,
            RuntimeError, NotImplementedError, RasterioError, shp.errors.GEOSException) as exc:
        raise ValueError(INVALID) from exc
