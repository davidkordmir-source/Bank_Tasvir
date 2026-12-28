"""Directional colour swatches in ordinary local tile containers."""
from contextlib import closing
import gzip
from io import BytesIO
import json
from pathlib import Path
import sqlite3

from PIL import Image, ImageDraw
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

from bank.tiles import HALF

# North visibly green or teal, south orange or violet. Unique east/west values.
PIXELS = [[(58, 160, 98), (26, 142, 172)], [(205, 125, 45), (155, 74, 144)]]


def blob(x, y, fmt="PNG", size=256):
    image = Image.new("RGB", (size, size), PIXELS[y][x])
    draw = ImageDraw.Draw(image)
    draw.text((10, 10), ("N" if not y else "S")+("E" if x else "W"), fill="white", font_size=25)
    with BytesIO() as data:
        image.save(data, fmt, quality=97, lossless=True)
        return data.getvalue()


def tree(path, scheme="xyz", fmt="PNG", size=256, meta=False):
    for x in range(2):
        col = path/"1"/str(x)
        col.mkdir(parents=True)
        for y in range(2):
            row = y if scheme == "xyz" else 1-y
            (col/(str(row)+"."+fmt.lower())).write_bytes(blob(x, y, fmt, size))
    if meta:
        (path/"metadata.json").write_text(json.dumps(dict(scheme=scheme, crs="EPSG:3857")))
    return path


def mb(path, scheme="tms", meta=True):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""CREATE TABLE metadata(name TEXT, value TEXT);
            CREATE TABLE tiles(zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB,
            PRIMARY KEY(zoom_level,tile_column,tile_row));""")
        if meta:
            db.execute("INSERT INTO metadata VALUES('scheme',?)", (scheme,))
        for x in range(2):
            for y in range(2):
                db.execute("INSERT INTO tiles VALUES(1,?,?,?)", (x, y if scheme=="xyz" else 1-y, blob(x, y)))
        db.commit()
    return path


def pm(path, fmt="PNG", compression=Compression.NONE):
    with write(path) as output:
        for x in range(2):
            for y in range(2):
                value = blob(x, y, fmt)
                if compression == Compression.GZIP:
                    value = gzip.compress(value)
                output.write_tile(zxy_to_tileid(1, x, y), value)
        output.finalize(dict(tile_type=TileType[fmt], tile_compression=compression),
                        dict(name="Public colour grid"))
    return path


def gpkg(path, names=("land",), epsg=3857):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""PRAGMA application_id=0x47504b47;
        PRAGMA user_version=10300;
        CREATE TABLE gpkg_spatial_ref_sys(srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY,
            organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT);
        CREATE TABLE gpkg_contents(table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE,
            description TEXT DEFAULT '',last_change DATETIME DEFAULT CURRENT_TIMESTAMP,
            min_x DOUBLE,min_y DOUBLE,max_x DOUBLE,max_y DOUBLE,srs_id INTEGER);
        CREATE TABLE gpkg_tile_matrix_set(table_name TEXT PRIMARY KEY,srs_id INTEGER NOT NULL,
            min_x DOUBLE NOT NULL,min_y DOUBLE NOT NULL,max_x DOUBLE NOT NULL,max_y DOUBLE NOT NULL);
        CREATE TABLE gpkg_tile_matrix(table_name TEXT,zoom_level INTEGER,matrix_width INTEGER,
            matrix_height INTEGER,tile_width INTEGER,tile_height INTEGER,pixel_x_size DOUBLE,pixel_y_size DOUBLE,
            PRIMARY KEY(table_name, zoom_level));""")
        db.execute("INSERT INTO gpkg_spatial_ref_sys VALUES('Web',?,'EPSG',?,'undefined',NULL)", (epsg, epsg))
        maxxy = HALF if epsg == 3857 else 85.
        for layer in names:
            db.execute("INSERT INTO gpkg_contents(table_name,data_type,srs_id) VALUES(?,'tiles',?)", (layer, epsg))
            db.execute("INSERT INTO gpkg_tile_matrix_set VALUES(?,?,?,?,?,?)",
                       (layer, epsg, -maxxy, -maxxy, maxxy, maxxy))
            db.execute("INSERT INTO gpkg_tile_matrix VALUES(?,1,2,2,256,256,?,?)", (layer, maxxy/256, maxxy/256))
            db.execute(f'CREATE TABLE "{layer}"(id INTEGER PRIMARY KEY,zoom_level INTEGER, tile_column INTEGER,'
                       'tile_row INTEGER, tile_data BLOB, UNIQUE(zoom_level, tile_column, tile_row))')
            for x in range(2):
                for y in range(2):
                    db.execute(f'INSERT INTO "{layer}" VALUES(NULL,1,?,?,?)', (x, y, blob(x, y)))
        db.commit()
    return path
