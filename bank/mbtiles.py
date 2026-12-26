"""Read-only raster MBTiles. The archive is data, never executable SQL or URLs."""

import io
import math
import sqlite3
import time
from contextlib import contextmanager

import numpy as np
from PIL import Image
from rasterio.transform import from_bounds

from .basemap import display, extent, intersection
from .safety import regular_file

MAX_LAT = 85.0511287798066
HALF = 20037508.342789244
MAX_BLOB = 4 * 1024**2
INVALID = "بستهٔ MBTiles باید دارای جدول‌های عادی و کاشی تصویری PNG، JPEG یا WebP باشد."


@contextmanager
def database(path):
    db = sqlite3.connect(regular_file(path).as_uri()+"?mode=ro&immutable=1", uri=True, timeout=1)
    try:
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BLOB+4096)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 16384)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 64)
        db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 32)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA cache_size=-2048")
        deadline = time.monotonic()+2
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
        tables = {row[1] for row in db.execute("PRAGMA main.table_list") if row[2] == "table"}
        if not {"metadata", "tiles"} <= tables:
            raise ValueError(INVALID)

        def authorize(operation, table, column, schema, origin):
            if origin is None and (operation == sqlite3.SQLITE_SELECT or
                                   operation == sqlite3.SQLITE_READ and table in {"tiles", "metadata"}):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        db.set_authorizer(authorize)
        yield db
    except sqlite3.Error as exc:
        raise ValueError(INVALID) from exc
    finally:
        db.close()


def decode(blob):
    if not isinstance(blob, bytes) or len(blob) > MAX_BLOB:
        raise ValueError(INVALID)
    try:
        with Image.open(io.BytesIO(blob), formats=["PNG", "JPEG", "WEBP"]) as tile:
            if (tile.size not in {(256, 256), (512, 512)} or getattr(tile, "is_animated", False)):
                raise ValueError(INVALID)
            return tile.convert("RGBA")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError(INVALID) from exc


def cell(view, n):
    w, s, e, north = view

    def y(lat):
        return (1-math.asinh(math.tan(math.radians(lat)))/math.pi) * n/2

    return (max(0, math.floor((w+180)*n/360)), max(0, math.floor(y(north))),
            min(n, math.ceil((e+180)*n/360)), min(n, math.ceil(y(s))))


class Tiles:
    kind = "MBTiles"

    def __init__(self, path):
        self.path = path
        with database(path) as db:
            meta = {}
            for key, value in db.execute("SELECT name,value FROM metadata LIMIT 256"):
                if not isinstance(key, str) or not isinstance(value, str):
                    raise ValueError(INVALID)
                if key in {"format", "bounds", "scheme", "minzoom", "maxzoom"}:
                    if key in meta or len(value) > 256:
                        raise ValueError(INVALID)
                    meta[key] = value
            if meta.get("format", "").lower() not in {"png", "jpg", "jpeg", "webp", ""}:
                raise ValueError(INVALID)
            scheme = meta.get("scheme", "tms").lower()
            if scheme not in {"tms", "xyz"}:
                raise ValueError(INVALID)
            self.invert = scheme == "tms"
            world = (-180, -MAX_LAT, 180, MAX_LAT)
            self.bounds = world
            if "bounds" in meta:
                self.bounds = extent(intersection(extent(list(map(float, meta["bounds"].split(",")))), world))
            first = db.execute("SELECT zoom_level,tile_data FROM tiles ORDER BY zoom_level LIMIT 1").fetchone()
            if not first:
                raise ValueError(INVALID)
            self.size = decode(first[1]).width
            self.low = first[0]
            self.high = db.execute("SELECT zoom_level FROM tiles ORDER BY zoom_level DESC LIMIT 1").fetchone()[0]
            if not (type(self.low) is type(self.high) is int and 0 <= self.low <= self.high <= 24):
                raise ValueError(INVALID)

    def render(self, view, width, height, stop):
        area = intersection(view, self.bounds)
        if not area:
            return None
        target = math.ceil(math.log2(360*width/(self.size*(view[2]-view[0]))))
        with database(self.path) as db:
            for z in range(max(self.low, min(self.high, target)), self.low-1, -1):
                count = 2**z
                x0, y0, x1, y1 = cell(area, count)
                pixels = (x1-x0)*(y1-y0)*self.size**2
                if pixels <= 0 or pixels > 12*1024**2 or (x1-x0)*(y1-y0) > 128:
                    continue
                mosaic = None
                for x in range(x0, x1):
                    for y in range(y0, y1):
                        if stop.is_set():
                            return None
                        row = db.execute("""SELECT tile_data FROM tiles WHERE zoom_level=?
                                            AND tile_column=? AND tile_row=? LIMIT 1""",
                                         (z, x, count-1-y if self.invert else y)).fetchone()
                        if row is None:
                            continue
                        tile = decode(row[0])
                        if tile.width != self.size:
                            raise ValueError(INVALID)
                        if mosaic is None:
                            mosaic = Image.new("RGBA", ((x1-x0)*self.size, (y1-y0)*self.size))
                        mosaic.paste(tile, ((x-x0)*self.size, (y-y0)*self.size))
                if mosaic is not None:
                    step = 2*HALF/count
                    transform = from_bounds(x0*step-HALF, HALF-y1*step, x1*step-HALF, HALF-y0*step,
                                            mosaic.width, mosaic.height)
                    return display(np.moveaxis(np.asarray(mosaic), 2, 0), transform, "EPSG:3857",
                                   view, width, height)
        return None
