"""PMTiles v3 PNG, JPEG or WebP base layers, independent of the MVT overlay."""
from bisect import bisect_right
from contextlib import contextmanager
import json
import os

from pmtiles.tile import Compression, TileType, deserialize_header, tileid_to_zxy, zxy_to_tileid

from . import planet
from .safety import regular_file
from .tiles import MAX_BLOB, Matrix, Pyramid, decode, mercator, web_bounds

INVALID = "این PMTiles باید نسخهٔ ۳ تصویری با PNG، JPEG یا WebP و فشرده‌سازی داخلی gzip یا بدون فشرده‌سازی باشد."
VECTOR = "این PMTiles برداری است. برای Protomaps v4 از «نقشهٔ برداری» استفاده کنید."
TYPES = {TileType.PNG:"PNG", TileType.JPEG:"JPEG", TileType.WEBP:"WEBP"}


class PMTiles(Pyramid):
    kind = "PMTiles v3"
    coverage = "header"

    def __init__(self, path):
        self.path = path
        try:
            self.parse()
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError) as exc:
            if str(exc) == VECTOR:
                raise
            raise ValueError(INVALID) from exc

    def parse(self):
        with regular_file(self.path).open("rb") as file:
            st = os.fstat(file.fileno())
            self.identity = st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns
            header = planet.read_at(file, 0, 127)
            if header[:8] != b"PMTiles\x03":
                raise ValueError(INVALID)
            h = self.header = deserialize_header(header)
            if h["tile_type"] == TileType.MVT:
                raise ValueError(VECTOR)
            self.format = TYPES[h["tile_type"]]
            if (not 0 <= h["min_zoom"] <= h["max_zoom"] <= 24 or
                    any(h[key] not in (Compression.NONE, Compression.GZIP)
                        for key in ("internal_compression", "tile_compression"))):
                raise ValueError(INVALID)
            self.compressed = h["internal_compression"] == Compression.GZIP
            self.gzip_tiles = h["tile_compression"] == Compression.GZIP
            occupied = []
            for name in ("root", "metadata", "leaf_directory", "tile_data"):
                pos, count = h[name+"_offset"], h[name+"_length"]
                if not count and name in ("metadata", "leaf_directory"):
                    continue
                if (pos < 127 or not count or pos+count > st.st_size or
                        any(pos < b and pos+count > a for a, b in occupied)):
                    raise ValueError(INVALID)
                occupied.append((pos, pos+count))
            if h["metadata_length"]:
                raw = planet.read_at(file, h["metadata_offset"], h["metadata_length"])
                raw = planet.inflate(raw, 1024**2) if self.compressed else raw
                if len(raw) > 1024**2:
                    raise ValueError(INVALID)
                meta = json.loads(raw)
                if not isinstance(meta, dict) or meta.get("scheme", "xyz") != "xyz":
                    raise ValueError(INVALID)
                mercator(meta)
            self.bounds = web_bounds([h[k+"_e7"]/1e7 for k in ("min_lon", "min_lat", "max_lon", "max_lat")])
            self.root = planet.directory(planet.read_at(file, h["root_offset"], h["root_length"]), self.compressed)
            first = self.root[0][0]
            z, _, _ = tileid_to_zxy(first)
            if z != h["min_zoom"]:
                raise ValueError(INVALID)
            image = self.lookup(file, first, {})
            if image is None:
                raise ValueError(INVALID)
            self.levels(Matrix.web(i, image.width) for i in range(z, h["max_zoom"]+1))

    def lookup(self, stream, target, leaves):
        columns = self.root
        for _ in range(4):
            ids, runs, lengths, offsets = columns
            i = bisect_right(ids, target)-1
            if i < 0 or (runs[i] and target >= ids[i]+runs[i]):
                return None
            section = "tile_data" if runs[i] else "leaf_directory"
            if offsets[i]+lengths[i] > self.header[section+"_length"]:
                raise ValueError(INVALID)
            key = self.header[section+"_offset"]+offsets[i], lengths[i]
            if runs[i]:
                blob = planet.read_at(stream, *key)
                return decode(planet.inflate(blob, MAX_BLOB) if self.gzip_tiles else blob, self.format)
            if key not in leaves:
                if len(leaves) >= 4:
                    leaves.pop(next(iter(leaves)))
                leaves[key] = planet.directory(planet.read_at(stream, *key), self.compressed)
            columns = leaves[key]
        raise ValueError(INVALID)

    @contextmanager
    def reader(self):
        with regular_file(self.path).open("rb") as stream:
            st = os.fstat(stream.fileno())
            if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) != self.identity:
                raise ValueError(INVALID)
            leaves = {}
            yield lambda z, x, y: self.lookup(stream, zxy_to_tileid(z, x, y), leaves)
