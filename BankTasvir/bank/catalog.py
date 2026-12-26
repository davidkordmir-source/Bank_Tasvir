"""Persistent catalog. A source folder with ID 0 isolates the synthetic examples."""

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from . import analysis, districts
from .safety import local_output

PAGE_SIZE = 24
FIELDS = ("name", "path", "size", "mtime", "date", "width", "height", "bands", "dtype", "crs",
          "resolution", "lon", "lat", "west", "south", "east", "north", "country", "region",
          "iso", "error", "manual", "root_id", "seen", "sample", "date_source", "outline", "acquired", "file_key")
SORTS = {"recent": "date DESC, id DESC", "oldest": "date, id",
         "size": "size DESC, id", "name": "name COLLATE NOCASE, id"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS roots (
    id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, last_scan TEXT
);
INSERT OR IGNORE INTO roots(id,path) VALUES(0,'');
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT, root_id INTEGER NOT NULL REFERENCES roots(id),
    path TEXT NOT NULL UNIQUE, name TEXT NOT NULL, size INTEGER, mtime INTEGER, date TEXT,
    width INTEGER, height INTEGER, bands INTEGER, dtype TEXT, crs TEXT, resolution REAL,
    lon REAL, lat REAL, west REAL, south REAL, east REAL, north REAL,
    country TEXT, region TEXT, iso TEXT, error TEXT, manual INTEGER,
    seen INTEGER, sample INTEGER, favorite INTEGER DEFAULT 0, date_source TEXT, outline TEXT, acquired TEXT,
    file_key TEXT, absent INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS no_position ON images(id)
    WHERE root_id>0 AND (west IS NULL OR manual=1 OR crs IS NULL OR crs='');
CREATE INDEX IF NOT EXISTS geography ON images(country,region);
CREATE INDEX IF NOT EXISTS dates ON images(date);
CREATE INDEX IF NOT EXISTS source ON images(root_id);
CREATE INDEX IF NOT EXISTS favorites ON images(favorite);
CREATE VIRTUAL TABLE IF NOT EXISTS footprints USING rtree(part,west,east,south,north,+image_id);
CREATE TRIGGER IF NOT EXISTS cleanup AFTER DELETE ON images BEGIN
    DELETE FROM footprints WHERE part IN (old.id*2, old.id*2+1);
END;
"""
# One row normally, two for an image that crosses the antimeridian.
PARTS = """
    INSERT INTO footprints SELECT new.id*2, new.west,
        CASE WHEN new.east < new.west THEN 180 ELSE new.east END, new.south, new.north, new.id
        WHERE new.west IS NOT NULL;
    INSERT INTO footprints SELECT new.id*2+1, -180, new.east, new.south, new.north, new.id
        WHERE new.east < new.west;
"""
SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS add_bounds AFTER INSERT ON images BEGIN {PARTS} END;
CREATE TRIGGER IF NOT EXISTS update_bounds AFTER UPDATE OF west ON images BEGIN
    DELETE FROM footprints WHERE part IN (new.id*2, new.id*2+1);
    {PARTS}
END;
"""
SCHEMA += districts.SCHEMA
UPSERT = f"""
    INSERT INTO images({','.join(FIELDS)}) VALUES({','.join('?' for _ in FIELDS)})
    ON CONFLICT(path) DO UPDATE SET absent=0, {','.join(f'{key}=excluded.{key}' for key in FIELDS)}
"""


def save_images(db, rows):
    rows = list(rows)
    db.executemany(UPSERT, (tuple(row.get(field) for field in FIELDS) for row in rows))
    districts.refresh(db, rows)


def seed_examples(db, atlas):
    if db.execute("SELECT 1 FROM images WHERE root_id=0 LIMIT 1").fetchone():
        return
    examples = [
        ("دلتای سفیدرود", 49.95, 37.25), ("دشت لوت", 58.27, 30.50),
        ("جزیره قشم", 55.62, 26.74), ("رشته‌کوه هیمالیا", 86.75, 27.84),
        ("رود نیل", 31.35, 30.03), ("دریاچه وان", 43.38, 38.50),
        ("مزارع کانزاس", -101.4, 39.58), ("تنگه بسفر", 29.05, 41.01),
        ("دریاچه نمک", 66.9, 50.02), ("دلتای آمازون", -49.3, -1.80),
        ("کوه‌های مک‌دانل", 134.5, -23.6), ("رودهای یخچالی", -18.3, 63.9)
    ]
    rows = []
    for i, (name, x, y) in enumerate(examples):
        country, region, iso = atlas.locate(x, y)
        rows.append(dict(root_id=0, sample=i, name=name, path=f"sample:{i}",
                         date=(date(2025, 6, 25) - timedelta(days=i * 13)).isoformat(),
                         lon=x, lat=y, west=x-.2, east=x+.2, south=y-.15, north=y+.15,
                         country=country, region=region, iso=iso))
    save_images(db, rows)
    db.execute("UPDATE images SET favorite=1 WHERE sample IN (1,5,7)")


@contextmanager
def connection(path):
    if path != ":memory:":
        path = local_output(Path(path).absolute())
        for suffix in ("-journal", "-wal", "-shm"):
            local_output(Path(str(path) + suffix))
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
    finally:
        db.close()


def initialize(path, atlas):
    with connection(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        columns = {r["name"] for r in db.execute("PRAGMA table_info(images)")}
        for name in ("date_source", "outline", "acquired", "file_key"):
            if name not in columns:
                db.execute(f"ALTER TABLE images ADD COLUMN {name} TEXT")
        if "absent" not in columns:
            db.execute("ALTER TABLE images ADD COLUMN absent INTEGER NOT NULL DEFAULT 0")
        seed_examples(db, atlas)


def summary(db, demo):
    where = "root_id=0" if demo else "root_id>0 AND absent=0"
    counts = db.execute(f"""SELECT count(*) total, coalesce(sum(favorite),0) favorites,
                              count(*)-count(lon) missing, coalesce(sum(size),0) size
                              FROM images WHERE {where}""").fetchone()
    regions = db.execute(f"""SELECT country, iso, region, count(*) count, min(lon) w, min(lat) s,
                            max(lon) e, max(lat) n
                            FROM images WHERE {where} AND country IS NOT NULL
                            GROUP BY country, region, iso ORDER BY count DESC, region""")
    roots = db.execute("""SELECT roots.*,count(images.id) count FROM roots
                          LEFT JOIN images ON roots.id=images.root_id AND images.absent=0
                          WHERE roots.id>0 GROUP BY roots.id""")
    return dict(**counts, districts=[] if demo else districts.listing(db), regions=list(map(dict, regions)), roots=list(map(dict, roots)))


def parse_bounds(raw):
    coords = list(map(float, raw.split(",")))
    if len(coords) != 4:
        raise ValueError("محدوده نامعتبر است.")
    w, s, e, n = coords
    if not (-180 <= w <= 180 and -180 <= e <= 180 and -90 <= s <= n <= 90):
        raise ValueError("محدوده نامعتبر است.")
    return coords


def criteria(params):
    clauses = ["root_id=0" if params.get("demo") == "1" else "root_id>0 AND absent=0"]
    values = []
    if params.get("view") == "favorites":
        clauses.append("favorite=1")
    if params.get("view") == "missing":
        clauses.append("lon IS NULL")
    for field in ("country", "region", "root_id"):
        if params.get(field):
            clauses.append(field + "=?")
            values.append(params[field])
    if query := params.get("q", "").strip():
        clauses.append("""(instr(lower(name), lower(?)) OR instr(country, ?) OR instr(region, ?)
                          OR instr(lower(crs), lower(?)) OR instr(lower(path), lower(?)))""")
        values.extend([query] * 5)
    for key, op in (("from", ">="), ("to", "<=")):
        if params.get(key):
            clauses.append("date" + op + "?")
            values.append(date.fromisoformat(params[key]).isoformat())
    if params.get("bands") == "single":
        clauses.append("bands=1")
    if params.get("bands") == "multi":
        clauses.append("bands>1")
    if params.get("project","").startswith("district:"):
        clauses.append("id IN (SELECT image_id FROM district_images WHERE district_id=?)")
        values.append(int(params["project"].split(":")[1]))
    if params.get("_selected") is True:
        clauses.append("id IN (SELECT image_id FROM selected)")
    elif raw := params.get("bbox"):
        w, s, e, n = parse_bounds(raw)
        overlap = "east>=? AND west<=?" if w <= e else "(east>=? OR west<=?)"
        clauses.append(f"""id IN (SELECT image_id FROM footprints
                         WHERE {overlap} AND north>=? AND south<=?)""")
        values.extend((w, e, s, n))
    return " AND ".join(clauses), values


def candidates(db, params, region, viewport=None):
    bounds = params.get("bbox") if not params.get("project") else None
    where, args = criteria({**params, "bbox": bounds or ",".join(map(str, region.bounds))})
    if viewport:
        w, s, e, n = parse_bounds(viewport)
        where += " AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?"
        args.extend((w, e, s, n))
    rows = db.execute(f"""SELECT id, west, south, east, north, outline, manual, lon, lat,
                          date, date_source, sample, resolution FROM images WHERE {where}""", args)
    return analysis.intersections(rows, region)


def select_area(db, params, region, *, viewport=None):
    """Materialize once per request so map, export and pagination agree."""
    if params.get("project","").startswith("district:"):
        return  # The persistent join already has geometric percentages.
    total = analysis.area(region)
    if total <= 0:
        raise ValueError("محدوده باید مساحت مثبت داشته باشد.")
    db.execute("CREATE TEMP TABLE selected(image_id INTEGER PRIMARY KEY, coverage REAL)")
    db.executemany("INSERT INTO selected VALUES (?,?)", (
        (row["id"], analysis.percent(geom, total) if geom is not None and not viewport else None)
        for row, geom in candidates(db, params, region, viewport)))
    params["_selected"] = True


def results(db, params):
    where, args = criteria(params)
    order = SORTS.get(params.get("sort"), SORTS["recent"])
    source = "images"
    if params.get("project","").startswith("district:"):
        district_id = int(params["project"].split(":")[1])
        source += f" JOIN district_images ON images.id=image_id AND district_id={district_id}"
    elif params.get("_selected") is True:
        source += " JOIN selected ON images.id=selected.image_id"
    if source != "images" and params.get("sort") == "best":
        order = """round(coverage, 8) DESC, coalesce(resolution,0)<=0, resolution,
                       CASE WHEN date_source='tiff' OR sample IS NOT NULL THEN date END DESC, id"""
    count = db.execute(f"SELECT count(*) FROM images WHERE {where}", args).fetchone()[0]
    pages = max(1, math.ceil(count / PAGE_SIZE))
    page = max(1, min(int(params.get("page", 1)), pages))
    records = db.execute(f"SELECT * FROM {source} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                         [*args, PAGE_SIZE, (page-1)*PAGE_SIZE])
    items = list(map(dict, records))
    for item in items:
        item["has_outline"] = bool(item.pop("outline"))
        if params.get("project","").startswith("district:"):
            stamp = params["project"].split(":")[2]
            result = db.execute("SELECT result FROM measurements WHERE image_id=? AND signature=?",
                                (item["id"],stamp)).fetchone()
            if result:
                item["measurement"] = dict(json.loads(result[0]), project=params["project"])
    return dict(count=count, page=page, pages=pages, items=items)


def markers(db, params):
    where, args = criteria(params)
    step = max(0.00001, min(90, float(params["step"])))
    w, s, e, n = parse_bounds(params["viewport"])
    sql = f"""SELECT count(*) count, min(id) id, avg(lon) lon, avg(lat) lat,
                     min(lon) AS min_lon, max(lon) AS max_lon, min(lat) AS min_lat, max(lat) AS max_lat,
                     min(name) name, min(sample) sample
              FROM images WHERE {where} AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?
              GROUP BY CAST((lon+180)/? AS INTEGER), CAST((lat+90)/? AS INTEGER)
              ORDER BY count DESC LIMIT 1500"""
    return list(map(dict, db.execute(sql, [*args, w, e, s, n, step, step])))


def set_location(db, atlas, image_id, lon, lat):
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("طول یا عرض جغرافیایی معتبر نیست.")
    country, region, iso = atlas.locate(lon, lat)
    changed = db.execute("""UPDATE images SET lon=?, lat=?, west=?, east=?, south=?, north=?,
                            country=?, region=?, iso=?, manual=1, error=NULL
                            WHERE id=? AND root_id>0 AND absent=0 AND width>0 AND (lon IS NULL OR manual=1)""",
                         (lon, lat, lon, lon, lat, lat, country, region, iso, image_id))
    if not changed.rowcount:
        raise ValueError("موقعیت این فایل قابل ویرایش نیست.")
