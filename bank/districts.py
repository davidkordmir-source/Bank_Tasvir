"""Persistent polygon categories and many-to-many image membership. No raster I/O."""
import hashlib
import json
import unicodedata
from collections import defaultdict

import shapely as shp

from . import analysis, facets

SCHEMA = """
CREATE TABLE IF NOT EXISTS districts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE,
    geometry BLOB NOT NULL, signature TEXT NOT NULL, area REAL NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS district_bounds USING rtree(id,west,east,south,north);
CREATE TABLE IF NOT EXISTS district_images(
    district_id INTEGER NOT NULL REFERENCES districts(id) ON DELETE CASCADE,
    image_id INTEGER NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    coverage REAL NOT NULL, PRIMARY KEY(district_id,image_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS district_image_lookup ON district_images(image_id);
CREATE TRIGGER IF NOT EXISTS district_cleanup AFTER DELETE ON districts BEGIN
    DELETE FROM district_bounds WHERE id=old.id;
END;
CREATE TABLE IF NOT EXISTS measurements(
    image_id INTEGER NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    signature TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(image_id,signature)
);
CREATE TRIGGER IF NOT EXISTS invalidate_measurements AFTER UPDATE OF mtime,size,west ON images BEGIN
    DELETE FROM measurements WHERE image_id=old.id;
END;
"""
EXPIRED = "این دسته تغییر کرده است. دوباره آن را از فهرست انتخاب کنید."


def signature(region):
    return hashlib.sha256(shp.normalize(region.simplify(0)).wkb).hexdigest()


def remember(db, row, region, result):
    # The request can finish after a rescan. Never attach an old value to new metadata.
    db.execute("""INSERT OR REPLACE INTO measurements(image_id,signature,result)
        SELECT id,?,? FROM images WHERE id=? AND mtime=? AND size=?""",
        (signature(region), json.dumps(result), row["id"], row["mtime"], row["size"]))
    db.execute("""DELETE FROM measurements WHERE rowid IN
        (SELECT rowid FROM measurements ORDER BY rowid DESC LIMIT -1 OFFSET 4096)""")


def listing(db):
    return [dict(r) for r in db.execute("""SELECT districts.id,path,coalesce(n,0) count,
        'district:' || districts.id || ':' || signature AS key FROM districts
        LEFT JOIN (SELECT id,sum(n) n FROM district_sizes WHERE root_id NOT IN
            (SELECT root_id FROM paused_roots) GROUP BY id) USING(id) ORDER BY path""")]


def project(db, identifier):
    row = db.execute("SELECT * FROM districts WHERE id=?", (identifier,)).fetchone()
    if not row:
        raise ValueError(EXPIRED)
    return dict(key=f"district:{identifier}:{row['signature']}", path=row["path"],
                geometry=shp.geometry.mapping(shp.from_wkb(row["geometry"])),
                counts=facets.counts(db, identifier))


def resolve(db, key):
    _, identifier, stamp = key.split(":")
    row = db.execute("SELECT geometry FROM districts WHERE id=? AND signature=?",
                     (int(identifier), stamp)).fetchone()
    if not row:
        raise ValueError(EXPIRED)
    return shp.from_wkb(row[0])


def part(text):
    if not isinstance(text, str):
        raise ValueError("نام دسته باید متن باشد.")
    text = unicodedata.normalize("NFC", text.strip())
    if (not 1 <= len(text) <= 120 or text in {".",".."} or "/" in text or "\\" in text
            or not text.replace("‌", "").strip()
            or any(unicodedata.category(c) in {"Cc", "Cs", "Cf"} and c != "‌" for c in text)):
        raise ValueError("نام یا فیلد خالی، خیلی بلند یا دارای نویسهٔ نامعتبر است.")
    return text


def parents(parent):
    if not isinstance(parent, str) or len(parent) > 600:
        raise ValueError("مسیر والد نامعتبر است.")
    prefix = [part(p) for p in parent.split("/")] if parent.strip() else []
    if len(prefix) > 6:
        raise ValueError("حداکثر شش سطح والد دستی مجاز است.")
    return prefix


def group(layer, params):
    shapes, table = layer
    prefix = parents(params.get("parent", ""))
    keys = [params.get(k) for k in ("country", "city", "field") if params.get(k)]
    if len(set(keys)) != len(keys):
        raise ValueError("برای هر سطح فیلد متفاوتی انتخاب کنید.")
    columns = [table.column(k) for k in keys]
    if not params.get("field"):
        columns.append([part(params.get("name", ""))]*len(shapes))
    groups = defaultdict(list)
    for polygon, values in zip(shapes, zip(*columns, strict=True), strict=True):
        path = " / ".join(prefix + [part(v) for v in values])
        groups[path].append(polygon)
    return {path: shp.union_all(pieces) for path, pieces in groups.items()}


def overlap(geom, image, area):
    if not geom.intersects(image):
        return None
    shared = analysis.polygonal(geom.intersection(image))
    if shared.area > 0:
        return analysis.percent(shared, area)


def existing(db, geom, area, check=lambda: None):
    west, south, east, north = geom.bounds
    rows = db.execute("""SELECT id,outline FROM images WHERE id IN
        (SELECT image_id FROM footprints WHERE east>? AND west<? AND north>? AND south<?)
        AND root_id>0 AND absent=0 AND NOT coalesce(manual,0) AND error IS NULL AND crs!='' AND outline IS NOT NULL""",
        (west, east, south, north))
    shp.prepare(geom)
    for index, row in enumerate(rows):
        if index % 64 == 0:
            check()
        value = overlap(geom, shp.from_geojson(row["outline"]), area)
        if value is not None:
            yield row["id"], value


def _index(db, identifier, geom, area, check):
    w,s,e,n = geom.bounds
    db.execute("INSERT OR REPLACE INTO district_bounds VALUES(?,?,?,?,?)", (identifier,w,e,s,n))
    db.execute("DELETE FROM district_images WHERE district_id=?", (identifier,))
    # Stream matches to SQLite. Publication is atomic, including cancellation.
    db.executemany("INSERT INTO district_images VALUES(?,?,?)",
                   ((identifier, image_id, value) for image_id, value in existing(db, geom, area, check)))


def create(db, layer, params, check=lambda: None):
    return _save(db, group(layer, params), params.get("replace") is True, check)


def _save(db, groups, replace, check):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    identifiers = []
    for path, geom in groups.items():
        check()
        area = analysis.area(geom)
        if not area > 0:
            raise ValueError("چندضلعی بدون مساحت است.")
        stamp = signature(geom)
        old = db.execute("SELECT id,signature FROM districts WHERE path=?", (path,)).fetchone()
        if old and old["signature"] == stamp:
            identifiers.append(old["id"])
            continue
        if old and not replace:
            raise ValueError(f"مسیر «{path}» با مرز دیگری موجود است. نام را تغییر دهید یا جایگزینی را تأیید کنید.")
        identifier = db.execute("""INSERT INTO districts(path,geometry,signature,area) VALUES(?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET geometry=excluded.geometry,signature=excluded.signature,
            area=excluded.area RETURNING id""", (path, geom.wkb, stamp, area)).fetchone()[0]
        identifiers.append(identifier)
        _index(db, identifier, geom, area, check)
    check()
    return dict(count=len(identifiers), first=project(db, identifiers[0]))


def edit(db, params, region=None, stop=None):
    """Create, rename, redraw or remove one named area. The caller owns the transaction."""
    def check():
        if stop is not None and stop.is_set():
            raise ValueError("تغییر محدوده متوقف شد.")

    check()
    action = params.get("action")
    if action not in ("create", "rename", "reshape", "delete"):
        raise ValueError("عملیات دسته نامعتبر است.")
    if action in ("create", "reshape"):
        if (region is None or region.geom_type not in ("Polygon", "MultiPolygon")
                or not region.is_valid or region.is_empty or not region.area
                or not shp.box(-180, -90, 180, 90).covers(region)):
            raise ValueError("ابتدا روی نقشه یک محدوده با مساحت مثبت انتخاب کنید.")
    if action in ("create", "rename"):
        path = " / ".join(parents(params.get("parent","")) + [part(params.get("name"))])
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if action == "create":
        return _save(db, {path:region}, False, check)["first"]
    key = params.get("target", "")
    if not isinstance(key, str) or not key.startswith("district:"):
        raise ValueError(EXPIRED)
    resolve(db, key)
    identifier = int(key.split(":")[1])
    old = db.execute("SELECT path FROM districts WHERE id=?", (identifier,)).fetchone()[0]
    if old != params.get("oldPath"):
        raise ValueError(EXPIRED)
    if action == "delete":
        db.execute("DELETE FROM districts WHERE id=?", (identifier,))
        check()
        return {"deleted": identifier}
    if action == "rename":
        if db.execute("SELECT 1 FROM districts WHERE path=? AND id!=?", (path, identifier)).fetchone():
            raise ValueError("این نام در همین مسیر وجود دارد.")
        db.execute("UPDATE districts SET path=? WHERE id=?", (path, identifier))
    else:
        return _save(db, {old:region}, True, check)["first"]
    check()
    return project(db, identifier)


def refresh(db, rows):
    """Only changed images, using the reverse spatial index; unchanged scans skip this."""
    if not db.execute("SELECT 1 FROM districts LIMIT 1").fetchone():
        return
    for row in rows:
        image_id = db.execute("SELECT id FROM images WHERE path=?", (row["path"],)).fetchone()[0]
        db.execute("DELETE FROM district_images WHERE image_id=?", (image_id,))
        if (not row.get("outline") or not row.get("crs") or row.get("manual")
                or row.get("error") or not row.get("root_id")):
            continue
        w,s,e,n = (row[k] for k in ("west","south","east","north"))
        bounds = "east>? AND west<?" if w <= e else "(east>? OR west<?)"
        items = db.execute(f"""SELECT id,geometry,area FROM districts WHERE id IN
            (SELECT id FROM district_bounds WHERE {bounds} AND north>? AND south<?)""", (w,e,s,n))
        image = None
        for item in items:
            if image is None:
                image = shp.from_geojson(row["outline"])
            value = overlap(shp.from_wkb(item["geometry"]), image, item["area"])
            if value is not None:
                db.execute("INSERT INTO district_images VALUES(?,?,?)", (item["id"],image_id,value))
