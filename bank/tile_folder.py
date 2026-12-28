"""Read local z/x/y image trees without loading a manifest of every tile."""
from contextlib import contextmanager
import json
import os
import re
from xml.etree import ElementTree

from .safety import directory, regular_file
from .tiles import (BAD_MERCATOR, BAD_SCHEME, MAX_BLOB, Matrix, Pyramid, WORLD,
                    decode, mercator, to_degrees, web_bounds)

INVALID = "پوشهٔ اصلی کاشی‌های محلی z/x/y را انتخاب کنید. نام عددی پوشه‌ها و فایل‌های PNG، JPEG یا WebP لازم است."
BAD_META = "فرادادهٔ پوشهٔ کاشی معتبر یا یکتا نیست. شبکه، نوع ردیف و محدوده را بررسی کنید."
EXT = {".png":"PNG", ".jpg":"JPEG", ".jpeg":"JPEG", ".webp":"WEBP"}
SUFFIXES = tuple(EXT) + tuple(key.upper() for key in EXT)
NUMBER = re.compile(r"0|[1-9][0-9]{0,7}")
LIMIT = 8192
MAX_ENTRIES = 32768


def local_bytes(path, limit):
    """No templates or paths from metadata. Check the opened file and size."""
    item = regular_file(path)
    expected = item.lstat()
    if expected.st_size > limit or getattr(expected, "st_file_attributes", 0) & 0x400:
        raise ValueError(INVALID)
    with item.open("rb") as handle:
        actual = os.fstat(handle.fileno())
        if not os.path.samestat(expected, actual):
            raise ValueError(INVALID)
        value = handle.read(limit+1)
        if len(value) != expected.st_size or os.fstat(handle.fileno()).st_mtime_ns != expected.st_mtime_ns:
            raise ValueError(INVALID)
    return value


def metadata(root):
    # TileJSON URL templates, links and unrelated fields are intentionally unused.
    found = {}
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError(BAD_META)
        return obj
    for name in ("metadata.json", "tilejson.json", "tilemapresource.xml"):
        try:
            raw = local_bytes(root/name, 65536).decode("utf-8-sig")
        except FileNotFoundError:
            continue
        try:
            if name.endswith(".xml"):
                if "<!" in raw or "\x00" in raw:
                    raise ValueError(BAD_META)
                xml = ElementTree.fromstring(raw)
                if (xml.tag != "TileMap" or xml.findtext("SRS", "").strip().lower() not in
                        {"epsg:3857", "epsg:900913"} or
                        xml.find("TileSets") is None or xml.find("TileSets").get("profile") not in
                        {"global-mercator", "mercator"}):
                    raise ValueError(BAD_MERCATOR)
                data = {"scheme":"tms"}
            else:
                data = json.loads(raw, object_pairs_hook=unique)
                if not isinstance(data, dict):
                    raise ValueError(BAD_META)
                mercator(data)
                if "tilejson" in data and "scheme" not in data:
                    # TileJSON defines xyz as the default. Plain folders do not.
                    if not re.fullmatch(r"[23]\.\d{1,2}\.\d{1,2}", str(data["tilejson"])):
                        raise ValueError(BAD_META)
                    data["scheme"] = "xyz"
            for key in ("scheme", "bounds"):
                if key in data:
                    value = web_bounds(data[key]) if key == "bounds" else str(data[key]).lower()
                    if key in found and value != found[key]:
                        raise ValueError(BAD_META)
                    found[key] = value
        except (json.JSONDecodeError, ElementTree.ParseError, OverflowError, RecursionError) as exc:
            raise ValueError(BAD_META) from exc
    return found


def directories(path, limit, consume=None):
    with os.scandir(directory(path)) as entries:
        for i, entry in enumerate(entries):
            if consume is not None:
                consume()
            if i >= 4096 and limit == 25:
                raise ValueError(INVALID)
            if NUMBER.fullmatch(entry.name):
                n = int(entry.name)
                if n >= limit or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    raise ValueError(INVALID)
                yield n


def samples(root, z, budget):
    count = 2**z
    seen = set()
    remaining = MAX_ENTRIES

    def consume():
        # A tree of empty columns or ancillary files must not circumvent
        # the bound on actual image tiles during discovery.
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise ValueError(INVALID)

    for x in directories(root/str(z), count, consume):
        parent = directory(root/str(z)/str(x))
        with os.scandir(parent) as entries:
            for item in entries:
                consume()
                name, extension = os.path.splitext(item.name)
                if extension.lower() not in EXT:
                    continue
                if (not NUMBER.fullmatch(name) or int(name)>=count or extension not in SUFFIXES
                        or item.is_symlink() or not item.is_file(follow_symlinks=False)):
                    raise ValueError(INVALID)
                key = (x, int(name))
                if key in seen:
                    raise ValueError(INVALID)
                seen.add(key)
                yield x, int(name), extension
                if len(seen) >= budget:
                    return


class Folder(Pyramid):
    kind = "Map Tiles"
    folder = True

    def __init__(self, path, scheme, bounds=None):
        self.path = directory(path)
        meta = metadata(self.path)
        levels = sorted(directories(path, 25))
        if not levels:
            raise ValueError(INVALID)
        self.scheme = meta.get("scheme") if scheme == "auto" else scheme
        if self.scheme not in ("xyz", "tms"):
            raise ValueError(BAD_SCHEME)
        self.scheme_source = "metadata" if scheme == "auto" else "manual"
        known = web_bounds(bounds) if bounds is not None else meta.get("bounds")
        self.coverage = "manual" if bounds is not None else "metadata"
        matrices, boxes = [], []
        self.preferred = {}
        complete, remaining = True, LIMIT
        for z in levels:
            budget = 1 if known else max(1, remaining+1)
            rows = list(samples(path, z, budget))
            if not rows:
                continue
            x, y, extension = rows[0]
            self.preferred[z] = extension
            tile = decode(local_bytes(path/str(z)/str(x)/(str(y)+extension), MAX_BLOB), EXT[extension.lower()])
            if matrices and matrices[0].size != tile.width:
                raise ValueError("اندازهٔ کاشی باید در تمام سطوح یکی باشد.")
            matrices.append(Matrix.web(z, tile.width))
            if not known:
                remaining -= len(rows)
                if remaining < 0:
                    complete = False
                    continue
                xs, ys = zip(*[(x, 2**z-1-y if self.scheme == "tms" else y) for x, y, _ in rows])
                boxes.append(to_degrees(z, min(xs), min(ys), max(xs)+1, max(ys)+1))
        self.levels(matrices)
        if known:
            self.bounds = known
        elif complete:
            w, s, e, n = zip(*boxes)
            self.bounds, self.coverage = (min(w), min(s), max(e), max(n)), "tiles"
        elif boxes:
            self.bounds, self.coverage = boxes[0], "coarsest"
        else:
            self.bounds, self.coverage = WORLD, "world-fallback"

    @contextmanager
    def reader(self):
        def lookup(z, x, y):
            parent = self.path / str(z) / str(x)
            try:
                directory(parent)
            except FileNotFoundError:
                return None
            preferred = self.preferred[z]
            for ext in (preferred, *(v for v in SUFFIXES if v != preferred)):
                try:
                    blob = local_bytes(parent/(str(y)+ext), MAX_BLOB)
                except FileNotFoundError:
                    continue
                return decode(blob, EXT[ext.lower()])
            return None
        yield lookup
