"""Read-only offline OpenStreetMap packages. No extraction, paths from URLs or TIFF access."""
import hashlib
import json
import math
import re
import zlib
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

import shapely as shp

from .geo import DATA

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
        if (entry.compress_type not in (ZIP_DEFLATED,ZIP_STORED) or entry.flag_bits & 1
                or entry.file_size > LIMIT or (entry.filename not in ("map.json","ODbL-1.0.txt")
                                               and not TILE.fullmatch(entry.filename))):
            raise ValueError(INVALID)
    data = json.loads(archive.read("map.json"))
    if (data["format"] != 1 or data["license"] != "ODbL-1.0" or data["levels"] != [8,10,12]
            or not isinstance(data["title"],str) or not 0 < len(data["title"]) <= 80
            or data["extent"]["type"] != "Polygon" or len(data["extent"]["coordinates"]) != 1):
        raise ValueError(INVALID)
    ring = data["extent"]["coordinates"][0]
    if not 4 <= len(ring) <= 2048 or not all(len(p)==2 and -180<=p[0]<=180 and -90<=p[1]<=90 for p in ring):
        raise ValueError(INVALID)
    polygon = shp.Polygon(ring)
    if not polygon.is_valid or not polygon.area or not math.isfinite(polygon.area):
        raise ValueError(INVALID)
    return data["title"], polygon


class Streets:
    def __init__(self, directory, app=None, data=DATA):
        self.packs = {}
        self.maps = []
        self.errors = 0
        app = app or Path(__file__).resolve().parents[1]
        # Optional country packages take precedence over a bundled city inset.
        for root in (directory/"maps", app, data):
            for path in sorted(root.glob("*.btmap")):
                if len(self.packs) >= 12:
                    self.errors += 1
                    return
                archive = None
                try:
                    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_SIZE:
                        raise ValueError(INVALID)
                    archive = ZipFile(path)
                    title, geom = manifest(archive)
                    if any(other.covers(geom) for _,other in self.packs.values()):
                        continue
                    stamp = f"{path.name}:{path.stat().st_mtime_ns}:{path.stat().st_size}"
                    key = hashlib.sha256(stamp.encode()+archive.read("map.json")).hexdigest()[:20]
                    self.maps.append(dict(id=key,title=title,ring=list(geom.exterior.coords)))
                    self.packs[key] = (archive, geom)
                    archive = None
                except (OSError, BadZipFile, RuntimeError, ValueError, IndexError, KeyError, TypeError,
                        RecursionError, OverflowError, EOFError, zlib.error, shp.errors.GEOSException):
                    self.errors += 1
                finally:
                    if archive:
                        archive.close()

    def tile(self, key, name):
        if key not in self.packs or not TILE.fullmatch(name):
            raise ValueError(INVALID)
        archive = self.packs[key][0]
        if name not in archive.NameToInfo:
            return b"[]"
        try:
            return archive.read(name)
        except (BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
            raise ValueError(INVALID) from exc

    def close(self):
        for archive,_ in self.packs.values():
            archive.close()
