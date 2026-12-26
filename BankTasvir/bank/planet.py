"""Local-only PMTiles v3 reader for the Protomaps v4 vector basemap."""
import hashlib
import json
import os
import threading
import zlib
from array import array
from bisect import bisect_right
from collections import OrderedDict
from pathlib import Path

from pmtiles.tile import Compression, TileType, deserialize_header, zxy_to_tileid

INVALID = "فایل ناقص یا ناسازگار است. فایل برداری Protomaps نسخهٔ ۴ با قالب PMTiles v3 را انتخاب کنید."
MISSING = "فایل نقشه در دسترس نیست یا تغییر کرده است. مسیر و اتصال درایو را بررسی کنید."
MAX_BLOCK = 4 * 1024**2
MAX_TILE = 8 * 1024**2


def inflate(data, limit):
    obj = zlib.decompressobj(31)
    try:
        result = obj.decompress(data, limit+1)
    except zlib.error:
        raise ValueError(INVALID) from None
    if not obj.eof or obj.unused_data or len(result)>limit:
        raise ValueError(INVALID)
    return result


def directory(data):
    # Four compact uint64 columns instead of tens of thousands of Python objects.
    raw = inflate(data,MAX_BLOCK)
    cursor = 0

    def integer():
        nonlocal cursor
        value = 0
        for shift in range(0,63,7):
            if cursor >= len(raw):
                break
            n = raw[cursor]
            cursor += 1
            value |= (n & 127) << shift
            if n < 128:
                return value
        raise ValueError(INVALID)

    count = integer()
    if not 0 < count <= 131072:
        raise ValueError(INVALID)
    ids = array("Q")
    current = 0
    for i in range(count):
        delta = integer()
        current += delta
        if (i and not delta) or current >= 2**63:
            raise ValueError(INVALID)
        ids.append(current)
    runs = array("Q",(integer() for _ in range(count)))
    lengths = array("Q",(integer() for _ in range(count)))
    offsets = array("Q")
    for i in range(count):
        offset = integer()-1
        if offset < 0 and i:
            offset = offsets[-1]+lengths[i-1]
        if offset < 0 or offset >= 2**63:
            raise ValueError(INVALID)
        offsets.append(offset)
    if cursor != len(raw):
        raise ValueError(INVALID)
    return ids,runs,lengths,offsets


def validate_path(value):
    if (not isinstance(value,str) or not Path(value).is_absolute() or value.startswith(("//","\\\\"))
            or Path(value).suffix.lower() != ".pmtiles" or "\0" in value):
        raise ValueError("مسیر کامل یک فایل محلی .pmtiles را وارد کنید.")
    return Path(value)


def read_at(file, offset, length):
    if not 0 < length <= MAX_BLOCK:
        raise ValueError(INVALID)
    file.seek(offset)
    data = file.read(length)
    if len(data) != length:
        raise ValueError(INVALID)
    return data


class Archive:
    def __init__(self, value):
        self.path = validate_path(value)
        self.leaves = OrderedDict()
        self.lock = threading.Lock()
        try:
            if not self.path.is_file():
                raise OSError()
            with self.path.open("rb") as file:
                info = os.fstat(file.fileno())
                self.identity = (info.st_size,info.st_mtime_ns,info.st_ino)
                self.size = info.st_size
                first = read_at(file,0,127)
                if first[:8] != b"PMTiles\x03":
                    raise ValueError(INVALID)
                h = self.header = deserialize_header(first)
                if (h["tile_type"] != TileType.MVT or h["internal_compression"] != Compression.GZIP
                        or h["tile_compression"] != Compression.GZIP or not 0 <= h["min_zoom"] <= h["max_zoom"] <= 20):
                    raise ValueError(INVALID)
                for key in ("root","metadata","leaf_directory","tile_data"):
                    offset,length = h[key+"_offset"],h[key+"_length"]
                    if length and (offset<127 or offset+length > self.size):
                        raise ValueError(INVALID)
                self.root = directory(read_at(file,h["root_offset"],h["root_length"]))
                meta = json.loads(inflate(read_at(file,h["metadata_offset"],h["metadata_length"]),1024**2))
                layers = {layer["id"] for layer in meta["vector_layers"]}
                self.version = meta["version"]
                if (meta["name"] != "Protomaps Basemap" or not isinstance(self.version,str)
                        or not self.version.startswith("4.") or not {"roads","water","places"} <= layers):
                    raise ValueError(INVALID)
                self.full = (h["min_zoom"]==0 and h["max_zoom"]>=15 and h["min_lon_e7"] <= -1799999999
                             and h["max_lon_e7"] >= 1799999999 and h["min_lat_e7"] <= -850000000
                             and h["max_lat_e7"] >= 850000000
                             and h["addressed_tiles_count"] == (4**(h["max_zoom"]+1)-1)//3)
                self.key = hashlib.sha256(first+str(self.identity).encode()).hexdigest()[:24]
        except OSError:
            raise ValueError(MISSING) from None
        except (KeyError,TypeError,ValueError,RecursionError,OverflowError):
            raise ValueError(INVALID) from None

    def info(self):
        return dict(key=self.key, path=str(self.path), size=self.size, full=self.full, version=self.version,
                    min=self.header["min_zoom"], max=self.header["max_zoom"])

    def lookup(self, file, target):
        h = self.header
        columns = self.root
        for _ in range(4):
            ids,runs,lengths,offsets = columns
            i = bisect_right(ids,target)-1
            if i<0 or (runs[i] and target >= ids[i]+runs[i]):
                return None
            section = "tile_data" if runs[i] else "leaf_directory"
            if offsets[i]+lengths[i] > h[section+"_length"]:
                raise ValueError(INVALID)
            offset = h[section+"_offset"]+offsets[i]
            if runs[i]:
                return inflate(read_at(file,offset,lengths[i]),MAX_TILE)
            with self.lock:
                key = offset,lengths[i]
                if key not in self.leaves:
                    columns = directory(read_at(file,*key))
                    if len(self.leaves) >= 4:
                        self.leaves.popitem(last=False)
                    self.leaves[key] = columns
                self.leaves.move_to_end(key)
                columns = self.leaves[key]
        raise ValueError(INVALID)

    def tile(self,z,x,y):
        if not (0 <= z <= 20 and 0 <= x < 2**z and 0 <= y < 2**z):
            raise ValueError(INVALID)
        if not self.header["min_zoom"] <= z <= self.header["max_zoom"]:
            return None
        try:
            with self.path.open("rb") as file:
                info = os.fstat(file.fileno())
                if (info.st_size,info.st_mtime_ns,info.st_ino) != self.identity:
                    raise ValueError(MISSING)
                return self.lookup(file,zxy_to_tileid(z,x,y))
        except OSError:
            raise ValueError(MISSING) from None


class Planet:
    def __init__(self, directory):
        self.config = directory/"planet.json"
        self.archive = None
        self.error = ""
        self.lock = threading.Lock()
        self.workers = threading.BoundedSemaphore(4)
        if self.config.is_file():
            try:
                value = json.loads(self.config.read_bytes())
                if value:
                    self.archive = Archive(value)
            except (OSError, ValueError, RecursionError):
                self.error = MISSING

    def info(self):
        archive = self.archive
        return archive.info() if archive else dict(error=self.error)

    def select(self, value):
        with self.lock:
            selected = Archive(value) if value != "" else None
            temp = self.config.with_suffix(".tmp")
            temp.write_text(json.dumps(value), encoding="utf-8")
            temp.replace(self.config)
            self.archive = selected
            self.error = ""
            return self.info()

    def tile(self,key,z,x,y):
        archive = self.archive
        if not archive or key != archive.key:
            raise ValueError(MISSING)
        with self.workers:
            return archive.tile(z,x,y)


def choose():
    """Native picker keeps even a 130 GiB archive entirely out of browser uploads."""
    if os.name != "nt":
        raise ValueError("مسیر کامل فایل را وارد کنید.")
    import ctypes as ct
    from ctypes import wintypes as wt

    class FileName(ct.Structure):
        _fields_ = [
            ("size",wt.DWORD), ("owner",wt.HWND), ("instance",wt.HINSTANCE),
            ("filter",wt.LPCWSTR), ("custom",wt.LPWSTR), ("maxCustom",wt.DWORD),
            ("index",wt.DWORD), ("file",wt.LPWSTR), ("maxFile",wt.DWORD),
            ("fileTitle",wt.LPWSTR), ("maxTitle",wt.DWORD), ("initial",wt.LPCWSTR),
            ("title",wt.LPCWSTR), ("flags",wt.DWORD), ("offset",wt.WORD),
            ("extension",wt.WORD), ("defaultExt",wt.LPCWSTR), ("data",wt.LPARAM),
            ("hook",ct.c_void_p), ("template",wt.LPCWSTR), ("reserved",ct.c_void_p),
            ("reservedInt",wt.DWORD), ("flagsEx",wt.DWORD)]
    buf = ct.create_unicode_buffer(32768)
    args = FileName()
    args.size = ct.sizeof(args)
    args.file = ct.cast(buf,wt.LPWSTR)
    args.maxFile = len(buf)
    args.filter = "Protomaps (*.pmtiles)\0*.pmtiles\0\0"
    args.title = "انتخاب فایل نقشهٔ جهان"
    args.flags = 0x80000 | 0x1000 | 0x800 | 0x8
    return buf.value if ct.windll.comdlg32.GetOpenFileNameW(ct.byref(args)) else ""
