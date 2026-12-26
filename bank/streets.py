"""Read-only offline OpenStreetMap packages. No extraction, paths from URLs or TIFF access."""
import hashlib
import json
import math
import re
import stat
import threading
import zlib
from contextlib import ExitStack
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

import shapely as shp

from .geo import DATA
from .safety import check_zip_directory, directory as check_directory, regular_file

LIMIT = 8 * 1024**2
MAX_SIZE = 100 * 1024**2
TILE = re.compile(r"(8|10|12)/[0-9]{1,4}/[0-9]{1,4}\.json")
INVALID = "بستهٔ خیابان‌ها معتبر نیست."


def manifest(archive):
    entries = archive.infolist()
    if (not 3 <= len(entries) <= 60000 or len(entries) != len(archive.NameToInfo)
            or archive.getinfo("map.json").file_size > 65536
            or sum(e.file_size for e in entries) > 1024**3):
        raise ValueError(INVALID)
    for entry in entries:
        if (entry.orig_filename != entry.filename or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                or entry.file_size > 200*max(1, entry.compress_size)
                or entry.compress_type not in (ZIP_DEFLATED,ZIP_STORED) or entry.flag_bits & 1
                or entry.file_size > LIMIT or (entry.filename not in ("map.json","ODbL-1.0.txt")
                                               and not TILE.fullmatch(entry.filename))):
            raise ValueError(INVALID)
    data = json.loads(archive.read("map.json"))
    if (data["format"] != 1 or data["license"] != "ODbL-1.0" or data["levels"] != [8,10,12]
            or not isinstance(data["title"],str) or not 0 < len(data["title"]) <= 80
            or data["extent"]["type"] != "Polygon" or len(data["extent"]["coordinates"]) != 1):
        raise ValueError(INVALID)
    ring = data["extent"]["coordinates"][0]
    if (not 4 <= len(ring) <= 2048 or ring[0] != ring[-1]
            or not all(len(p)==2 and -180<=p[0]<=180 and -90<=p[1]<=90 for p in ring)):
        raise ValueError(INVALID)
    polygon = shp.Polygon(ring)
    if not polygon.is_valid or not polygon.area or not math.isfinite(polygon.area):
        raise ValueError(INVALID)
    return data["title"], polygon


class Streets:
    def __init__(self, directory, app=None, data=DATA):
        self.files = ExitStack()
        self.workers = threading.BoundedSemaphore(2)
        self.packs = {}
        self.maps = []
        self.errors = 0
        app = app or Path(__file__).resolve().parents[1]
        # Optional country packages take precedence over a bundled city inset.
        for root in (directory/"maps", app, data):
            try:
                paths = sorted(check_directory(root.absolute()).glob("*.btmap"))
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                self.errors += 1
                continue
            for path in paths:
                if len(self.packs) >= 12:
                    self.errors += 1
                    return
                pending = ExitStack()
                try:
                    path = regular_file(path, suffixes={".btmap"})
                    if path.stat().st_size > MAX_SIZE:
                        raise ValueError(INVALID)
                    stream = pending.enter_context(path.open("rb"))
                    check_zip_directory(stream, 60000, 8*1024**2)
                    archive = pending.enter_context(ZipFile(stream))
                    title, geom = manifest(archive)
                    if any(other.covers(geom) for _,other in self.packs.values()):
                        continue
                    stamp = f"{path.name}:{path.stat().st_mtime_ns}:{path.stat().st_size}"
                    key = hashlib.sha256(stamp.encode()+archive.read("map.json")).hexdigest()[:20]
                    self.maps.append(dict(id=key,title=title,ring=list(geom.exterior.coords)))
                    self.packs[key] = (archive, geom)
                    self.files.enter_context(pending.pop_all())
                except (OSError, BadZipFile, RuntimeError, ValueError, IndexError, KeyError, TypeError,
                        RecursionError, OverflowError, EOFError, zlib.error, shp.errors.GEOSException):
                    self.errors += 1
                finally:
                    pending.close()

    def tile(self, key, name, *, decoded=False):
        if key not in self.packs or not TILE.fullmatch(name):
            raise ValueError(INVALID)
        archive = self.packs[key][0]
        if name not in archive.NameToInfo:
            return [] if decoded else b"[]"
        with self.workers:
            return self._read(archive, name, decoded)

    @staticmethod
    def _read(archive, name, decoded):
        try:
            data = archive.read(name)
            # Bound small-object amplification before decoding the JSON tree.
            if data.count(b"[") > 300000 or data.count(b",") > 1300000:
                raise ValueError(INVALID)
            features = json.loads(data.decode("utf-8"))
            if not isinstance(features, list) or len(features) > 100000:
                raise ValueError(INVALID)
            points = 0
            for kind, label, lines in features:
                if (type(kind) is not int or not 0 <= kind <= 16 or not isinstance(label, str)
                        or len(label) > 512 or not lines):
                    raise ValueError(INVALID)
                for line in lines:
                    points += len(line)//2
                    if (not line or len(line)%2 or points > 500000 or
                            any(type(v) is not int or abs(v) > 360000000 for v in line)):
                        raise ValueError(INVALID)
            return features if decoded else data
        except (BadZipFile, RuntimeError, EOFError, zlib.error, TypeError, ValueError, RecursionError) as exc:
            raise ValueError(INVALID) from exc

    def close(self):
        self.files.close()
