"""Read the core raster tile subset of a closed GeoPackage, without GDAL SQL."""
from contextlib import contextmanager
import math
import re

from .basemap import extent, intersection
from .mbtiles import database
from .tiles import HALF, Matrix, Pyramid, decode

SCHEMA = ("gpkg_contents", "gpkg_spatial_ref_sys", "gpkg_tile_matrix_set", "gpkg_tile_matrix")
INVALID = "GeoPackage باید لایهٔ کاشی تصویری عادی با شبکهٔ معتبر EPSG:3857 یا EPSG:4326 داشته باشد."
CHOOSE = "چند لایهٔ کاشی پیدا شد. لایهٔ تصویری را انتخاب کنید."


def identifier(name):
    if (not isinstance(name, str) or not re.fullmatch(r"[\w .-]{1,128}", name) or
            name.strip() != name or name.lower().startswith(("sqlite_", "gpkg_"))):
        raise ValueError(INVALID)
    return '"' + name + '"'


def layers(path):
    with database(path, SCHEMA, INVALID, gpkg=True) as db:
        names = [name for name, in db.execute(
            "SELECT table_name FROM gpkg_contents WHERE data_type='tiles' LIMIT 65")]
    if not 0 < len(names) <= 64:
        raise ValueError(INVALID)
    for name in names:
        identifier(name)
    if len(set(names)) != len(names):
        raise ValueError(INVALID)
    return sorted(names)


def numbers(values):
    if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
        raise ValueError(INVALID)
    return values


def bounds(raw, code):
    w, s, e, n = numbers(raw)
    if code == 3857:
        if max(map(abs, raw)) > HALF+.02:
            raise ValueError(INVALID)
        def lat(y):
            return math.degrees(math.atan(math.sinh(math.pi*y/HALF)))
        return extent((max(-180., 180*w/HALF), lat(s), min(180., 180*e/HALF), lat(n)))
    return extent(raw)


class GeoPackage(Pyramid):
    kind = "GeoPackage"

    def __init__(self, path, layer=None):
        self.path = path
        registered = layers(path)
        if not layer and len(registered) != 1:
            raise ValueError(CHOOSE)
        self.layer = layer or registered[0]
        if self.layer not in registered:
            raise ValueError(INVALID)
        table = identifier(self.layer)
        with database(path, (*SCHEMA, self.layer), INVALID, gpkg=True) as db:
            items = db.execute("""SELECT s.organization, s.organization_coordsys_id,
              m.min_x,m.min_y,m.max_x,m.max_y,c.min_x,c.min_y,c.max_x,c.max_y
              FROM gpkg_contents c JOIN gpkg_tile_matrix_set m ON m.table_name=c.table_name
              JOIN gpkg_spatial_ref_sys s ON s.srs_id=m.srs_id AND s.srs_id=c.srs_id
              WHERE c.data_type='tiles' AND c.table_name=? LIMIT 2""", (self.layer,)).fetchall()
            if len(items) != 1:
                raise ValueError(INVALID)
            org, code, *coordinates = items[0]
            if str(org).upper() != "EPSG" or type(code) is not int or code not in (3857, 4326):
                raise ValueError(INVALID)
            self.epsg = code
            w, s, e, n = numbers(coordinates[:4])
            area = bounds(coordinates[:4], code)
            if any(v is not None for v in coordinates[4:]):
                area = intersection(area, bounds(coordinates[4:], code))
            self.bounds = extent(area)
            levels = []
            for z, cols, rows, width, height, sx, sy in db.execute("""SELECT zoom_level,matrix_width,matrix_height,
                    tile_width,tile_height,pixel_x_size,pixel_y_size FROM gpkg_tile_matrix
                    WHERE table_name=? ORDER BY zoom_level LIMIT 33""", (self.layer,)):
                numbers([sx, sy])
                if (not all(type(v) is int for v in (z, cols, rows, width, height))
                        or not 0 <= z <= 30 or not 0 < min(rows, cols) <= max(rows, cols) <= 2**30
                        or width != height or width not in (256, 512) or min(sx, sy) <= 0
                        or not math.isclose(cols*width*sx, e-w, rel_tol=1e-6)
                        or not math.isclose(rows*height*sy, n-s, rel_tol=1e-6)):
                    raise ValueError(INVALID)
                tile = db.execute(f"SELECT tile_column,tile_row,tile_data FROM {table} WHERE zoom_level=? LIMIT 1",
                                  (z,)).fetchone()
                if not tile:
                    continue
                x, y, blob = tile
                if (type(x) is not int or type(y) is not int or not 0<=x<cols or not 0<=y<rows or
                        decode(blob).width != width or levels and (levels[-1].z>=z or
                        levels[-1].dx/levels[-1].size<=sx or levels[-1].size!=width)):
                    raise ValueError(INVALID)
                levels.append(Matrix(z, cols, rows, width, w, n, sx*width, sy*height))
            self.levels(levels)

    @contextmanager
    def reader(self):
        with database(self.path, (*SCHEMA, self.layer), INVALID, gpkg=True) as db:
            table = identifier(self.layer)
            def lookup(z, x, y):
                result = db.execute(f"""SELECT tile_data FROM {table} WHERE zoom_level=? AND tile_column=?
                                     AND tile_row=? LIMIT 2""", (z, x, y)).fetchall()
                if len(result) > 1:
                    raise ValueError(INVALID)
                return decode(result[0][0]) if result else None
            yield lookup
