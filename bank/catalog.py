"""Persistent catalog. A source folder with ID 0 isolates the synthetic examples."""

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from . import analysis, districts, facets, archive_index, recovery
from .safety import local_output

PAGE_SIZE = 24
FIELDS = ("name", "path", "size", "mtime", "date", "width", "height", "bands", "dtype", "crs",
          "resolution", "lon", "lat", "west", "south", "east", "north", "country", "region",
          "iso", "error", "manual", "root_id", "seen", "sample", "date_source", "outline", "acquired", "file_key",
          "geo_state", "cloud_pct", "cloud_source", "nearby", "distance_m", "sensor")
SORTS = {"timeline": "coalesce(nullif(acquired,''),'~'), id", "newest": "acquired DESC, id DESC",
         "recent": "date DESC, id DESC", "oldest": "date, id",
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
    file_key TEXT, geo_state TEXT, cloud_pct REAL, cloud_source TEXT, nearby TEXT, distance_m REAL, sensor TEXT, digest TEXT, reviewed INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0, absent INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0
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
BASE_SCHEMA = SCHEMA + districts.SCHEMA
PREVIOUS_SCHEMA = BASE_SCHEMA + facets.SCHEMA + archive_index.SCHEMA + recovery.SCHEMA + """
CREATE TABLE IF NOT EXISTS scan_progress(
    root_id INTEGER PRIMARY KEY REFERENCES roots(id), identity TEXT NOT NULL, total INTEGER NOT NULL,
    completed INTEGER NOT NULL, skipped INTEGER NOT NULL, ready INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_work(
    seq INTEGER PRIMARY KEY, root_id INTEGER NOT NULL REFERENCES scan_progress(root_id) ON DELETE CASCADE,
    path TEXT NOT NULL, mtime INTEGER NOT NULL, size INTEGER NOT NULL, file_key TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS scan_order ON scan_work(root_id,seq);
"""
# Projects and receipts are additive. No triggers or indexes on the image
# table, and no catalog-wide fingerprint pass on upgrade or launch.
SCHEMA = PREVIOUS_SCHEMA + """
CREATE TABLE IF NOT EXISTS work_projects(
    id TEXT PRIMARY KEY, title TEXT NOT NULL, revision INTEGER NOT NULL,
    created TEXT NOT NULL, modified TEXT NOT NULL, images INTEGER NOT NULL,
    outputs INTEGER NOT NULL, document TEXT NOT NULL, bindings TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS projects_recent ON work_projects(modified DESC,id);
CREATE TABLE IF NOT EXISTS processing_runs(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, tool TEXT NOT NULL,
    version TEXT NOT NULL, started TEXT NOT NULL, finished TEXT NOT NULL, phase TEXT NOT NULL,
    label TEXT NOT NULL, record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS processing_files(
    run INTEGER NOT NULL REFERENCES processing_runs(seq) ON DELETE CASCADE,
    role TEXT NOT NULL, image INTEGER, sha256 TEXT
);
CREATE INDEX IF NOT EXISTS history_image ON processing_files(image,run DESC) WHERE image IS NOT NULL;
CREATE INDEX IF NOT EXISTS history_digest ON processing_files(sha256,role,run DESC) WHERE sha256 IS NOT NULL;
"""
UPSERT = f"""
    INSERT INTO images({','.join(FIELDS)},added) VALUES({','.join('?' for _ in FIELDS)},unixepoch())
    ON CONFLICT(path) DO UPDATE SET absent=0, {','.join(f'{key}=excluded.{key}' for key in FIELDS)}
"""


def save_images(db, rows):
    rows = list(rows)
    db.executemany(UPSERT, (tuple(row.get(field) for field in FIELDS) for row in rows))
    districts.refresh(db, rows)
    facets.flush(db)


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
    recovery.apply_pending(path)
    if str(path) != ":memory:" and local_output(Path(path).absolute()).exists():
        with connection(path) as old:
            names = {r[0] for r in old.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name IN ('images','work_projects')")}
        # Never change an existing catalog when the safety copy fails. Snapshot
        # through SQLite so committed WAL pages are included, even on restart.
        if names == {"images"}:
            recovery.snapshot(path, recovery.base_folder(path), "پیش از ارتقا به ۱٫۲٫۴")
    with connection(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(images)")}
        for name in ("date_source", "outline", "acquired", "file_key", "geo_state", "cloud_source", "nearby"):
            if columns and name not in columns:
                db.execute(f"ALTER TABLE images ADD COLUMN {name} TEXT")
        if columns and "distance_m" not in columns:
            db.execute("ALTER TABLE images ADD COLUMN distance_m REAL")
        if columns and "cloud_pct" not in columns:
            db.execute("ALTER TABLE images ADD COLUMN cloud_pct REAL")
        if columns and "absent" not in columns:
            db.execute("ALTER TABLE images ADD COLUMN absent INTEGER NOT NULL DEFAULT 0")
        for name, definition in archive_index.COLUMNS.items():
            if columns and name not in columns:
                db.execute(f"ALTER TABLE images ADD COLUMN {name} {definition}")
        # Keep the migration marker (the column), partial indexes, triggers and
        # cached counts in one transaction. An interruption can safely restart.
        upgrade = bool(columns and "hidden" not in columns)
        if upgrade:
            indexes = ("cell_index active_recent cloud_index rgb_index unknown_index missing_index "
                       "failed_index timeline undated_last by_sensor recently_added reviewed_rows same_size by_digest")
            migration = "BEGIN IMMEDIATE; ALTER TABLE images ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;"
            migration += "".join(f"DROP INDEX IF EXISTS {name};" for name in indexes.split())
            migration += "".join(f"DROP TRIGGER IF EXISTS {name};" for name in
                                 ("tally_add","tally_remove","tally_change","geo_change"))
            db.executescript(migration + SCHEMA)
        else:
            db.executescript("BEGIN IMMEDIATE;" + SCHEMA)
        facets.initialize(db, rebuild=upgrade)
        seed_examples(db, atlas)
        db.execute("INSERT OR IGNORE INTO profile_state VALUES('generation', lower(hex(randomblob(16))))")


def sources(db):
    return [dict(row) for row in db.execute("""SELECT roots.*,coalesce(sum(n),0) count, coalesce(sum(bytes),0) size,
        id NOT IN (SELECT root_id FROM paused_roots) enabled FROM roots
        LEFT JOIN image_counts ON id=root_id WHERE id>0 AND id NOT IN (SELECT root_id FROM removed_roots) GROUP BY id ORDER BY id""")]


def summary(db, demo):
    if not demo:
        counts = facets.counts(db)
        regions = db.execute(f"""SELECT country,iso,region,sum(n) count,min(w) w,min(s) s,
                               max(e) e,max(north) n FROM geo_cells WHERE country!='' AND {facets.ACTIVE}
                               GROUP BY country,region,iso ORDER BY count DESC,region""")
        roots = sources(db)
        return dict(**counts, districts=districts.listing(db), regions=list(map(dict,regions)),
                    roots=roots)
    where = "root_id=0"
    counts = db.execute(f"""SELECT count(*) total, coalesce(sum(favorite),0) favorites,
                              count(*)-count(lon) missing, coalesce(sum(size),0) size
                              FROM images WHERE {where}""").fetchone()
    regions = db.execute(f"""SELECT country, iso, region, count(*) count, min(lon) w, min(lat) s,
                            max(lon) e, max(lat) n
                            FROM images WHERE {where} AND country IS NOT NULL
                            GROUP BY country, region, iso ORDER BY count DESC, region""")
    return dict(**counts, hidden=0, districts=[], regions=list(map(dict, regions)), roots=sources(db))


def parse_bounds(raw):
    coords = list(map(float, raw.split(",")))
    if len(coords) != 4:
        raise ValueError("محدوده نامعتبر است.")
    w, s, e, n = coords
    if not (-180 <= w <= 180 and -180 <= e <= 180 and -90 <= s <= n <= 90):
        raise ValueError("محدوده نامعتبر است.")
    return coords


def criteria(params):
    clauses = ["root_id=0"] if params.get("demo") == "1" else [facets.LIVE, facets.ACTIVE]
    values = []
    if params.get("view") == "hidden":
        clauses = [facets.HIDDEN, facets.ACTIVE] if params.get("demo")!="1" else ["0"]
    if params.get("demo")!="1" and (params.get("bbox") or params.get("project") or params.get("_selected")
                                     or params.get("country") or params.get("region")):
        clauses.append(facets.LOCATED)
    if params.get("view") == "favorites":
        clauses.append("favorite=1")
    view = params.get("view")
    if view == "duplicates":
        clauses.append(f"digest IS NOT NULL AND digest IN (SELECT digest FROM ({archive_index.GROUPS}))")
    if params.get("review") in ("done", "pending"):
        clauses.append("reviewed=1" if params["review"]=="done" else "reviewed=0")
    if params.get("sensor"):
        clauses.append("sensor=? COLLATE NOCASE")
        values.append(params["sensor"].strip())
    for key, field, maximum in (("max_cloud","cloud_pct",100), ("max_resolution","resolution",1e7)):
        if params.get(key) not in ("",None):
            limit = float(params[key])
            if not 0 <= limit <= maximum:
                raise ValueError("آستانهٔ فیلتر نامعتبر است.")
            clauses.append(field+"<=?")
            values.append(limit)
    for key, op in (("acquired_from", ">="), ("acquired_to", "<=")):
        if params.get(key):
            clauses.append("acquired>'' AND acquired" + op + "?")
            values.append(date.fromisoformat(params[key]).isoformat())
    if view == "missing":
        clauses.append("lon IS NULL" if params.get("demo") == "1" else facets.MISSING)
    if view == "failed":
        clauses.append(facets.FAILED)
    if view == "unknown":
        clauses.append("cloud_pct IS NULL")
    if view in ("cloudy", "estimated"):
        clauses.append("cloud_pct >= (SELECT threshold FROM screening WHERE id=1)")
        clauses.append("cloud_source='RGB'" if view == "estimated" else "cloud_source!='RGB'")
    for field in ("country", "region", "root_id"):
        if params.get(field):
            clauses.append(field + "=?")
            values.append(params[field])
    if query := params.get("q", "").strip():
        clauses.append("""(instr(lower(name), lower(?)) OR instr(country, ?) OR instr(region, ?)
                          OR instr(lower(crs), lower(?)) OR instr(lower(path), lower(?)) OR instr(lower(nearby), lower(?))
                          OR instr(lower(sensor),lower(?)) OR instr(lower(dtype),lower(?)))""")
        values.extend([query] * 8)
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
    if params.get("project", "").startswith("district:"):
        where, args = criteria({**params, "bbox": ""})
    else:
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


def unfiltered(params):
    return (params.get("view") in ("", "all", None) and params.get("demo") != "1"
            and not any(params.get(k) not in (None,"") for k in ("bbox","project","_selected","country","region",
                                                "root_id","q","from","to","bands","sensor","review",
                                                "max_cloud","max_resolution","acquired_from","acquired_to")))


def results(db, params):
    where, args = criteria(params)
    order = SORTS.get(params.get("sort"), SORTS["recent"])
    source = "images"
    simple = unfiltered(params)
    if simple and params.get("sort") in ("timeline", "newest"):
        source = "images INDEXED BY " + ("timeline" if params["sort"]=="newest" else "undated_last")
    if params.get("project","").startswith("district:"):
        district_id = int(params["project"].split(":")[1])
        # Drive from the small membership index, never from a million-row date
        # index to find a handful of scenes. Avoid building a second copy of the ID set.
        source = "district_images CROSS JOIN images ON images.id=image_id"
        where, args = criteria({**params, "project":"", "bbox":""})
        where += " AND district_id=?"
        args.append(district_id)
    elif params.get("_selected") is True:
        source = "selected CROSS JOIN images ON images.id=selected.image_id"
        where, args = criteria({**params, "_selected":False, "bbox":""})
    if source != "images" and params.get("sort") == "best":
        order = """round(coverage, 8) DESC, coalesce(resolution,0)<=0, resolution,
                       CASE WHEN date_source='tiff' OR sample IS NOT NULL THEN date END DESC, id"""
    view = params.get("view") or "all"
    if view in ("all","favorites","missing","failed","unknown","estimated","cloudy") and unfiltered({**params,"view":"all"}):
        count = facets.counts(db)["total" if view=="all" else view]
        if view=="all" and order in (SORTS["recent"], SORTS["oldest"]):
            source = "images INDEXED BY active_recent"
    else:
        count = db.execute(f"SELECT count(*) FROM {source} WHERE {where}", args).fetchone()[0]
    if count==0:
        return dict(count=0,page=1,pages=1,items=[])
    pages = max(1, math.ceil(count / PAGE_SIZE))
    page = max(1, min(int(params.get("page", 1)), pages))
    # Skip through only the index on deep acquisition pages before reading full rows.
    query = f"SELECT * FROM {source} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?"
    if simple and params.get("sort") in ("timeline", "newest"):
        query = f"SELECT * FROM images WHERE id IN ({query.replace('SELECT *','SELECT id',1)}) ORDER BY {order}"
    records = db.execute(query, [*args, PAGE_SIZE, (page-1)*PAGE_SIZE])
    items = list(map(dict, records))
    for item in items:
        archive_index.decorate(db,item)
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
    if params.get("demo") != "1":
        where += f" AND {facets.LOCATED}"
    step = max(0.00001, min(90, float(params["step"])))
    w, s, e, n = parse_bounds(params["viewport"])
    if unfiltered(params) and step >= 1:
        return facets.coarse(db, w, s, e, n, max(1, int(step)))
    if not params.get("project") and not params.get("_selected") and not params.get("bbox") and (e-w)*(n-s)<4000:
        # Footprints normally contain the scene centre. The centre index also
        # handles synthetic catalogues and curved projections.
        if params.get("demo") != "1" and (int(e)-int(w)+3)*(int(n)-int(s)+3) <= 3000:
            cells = [x*181+y for x in range(int(w+180),int(e+180)+1)
                     for y in range(int(s+90),int(n+90)+1)]
            where += f" AND {facets.CELL} IN (" + ",".join("?"*len(cells)) + ")"
            args.extend(cells)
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
                            WHERE id=? AND root_id>0 AND absent=0 AND hidden=0 AND root_id NOT IN (SELECT root_id FROM paused_roots) AND width>0 AND (lon IS NULL OR manual=1)""",
                         (lon, lat, lon, lon, lat, lat, country, region, iso, image_id))
    facets.flush(db)
    if not changed.rowcount:
        raise ValueError("موقعیت این فایل قابل ویرایش نیست.")
