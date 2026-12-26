"""Small materialized counters and one-degree marker bins. All changes share the writer transaction."""
from . import quality

# A pin is useful for navigation but it does not georeference a raster.
FAILED = "(coalesce(geo_state,'')='failed' OR (geo_state IS NULL AND width IS NULL AND error IS NOT NULL))"
MISSING = f"""(NOT {FAILED} AND (manual IS 1 OR geo_state IN ('missing','invalid')
          OR lon IS NULL OR lat IS NULL OR coalesce(crs,'')='' OR outline IS NULL))"""
# The enum and the percentage are deliberately independent. Unknown is never zero.
KIND = "CASE WHEN cloud_pct IS NULL THEN 0 WHEN cloud_source='RGB' THEN 2 ELSE 1 END"
CELL = "CAST(lon+180 AS INTEGER)*181+CAST(lat+90 AS INTEGER)"
LIVE = "root_id>0 AND absent=0"
# Disconnection is a metadata operation, even for a root with millions of rows.
ACTIVE = "root_id NOT IN (SELECT root_id FROM paused_roots)"
LOCATED = f"{LIVE} AND lon IS NOT NULL AND lat IS NOT NULL"
FIELDS = "root_id,absent,favorite,size,geo_state,cloud_pct,cloud_source,lon,lat,crs,manual,outline,error,width"
GEO_FIELDS = "root_id,absent,lon,lat,country,iso,region"


def qualify(expr, prefix):
    import re
    return re.sub(r"\b(" + FIELDS.replace(",", "|") + r")\b", lambda match: prefix + "." + match[0], expr)


def tally(row, delta):
    return f"""INSERT INTO image_counts(root_id,missing,failed,kind,pct,n,stars,bytes)
        SELECT {row}.root_id, coalesce({qualify(MISSING, row)},0), {qualify(FAILED, row)},
               {qualify(KIND, row)}, CAST(coalesce({row}.cloud_pct,0) AS INTEGER),
               {delta}, {delta}*coalesce({row}.favorite,0), {delta}*coalesce({row}.size,0)
        WHERE {qualify(LIVE, row)}
        ON CONFLICT DO UPDATE SET n=n+excluded.n,stars=stars+excluded.stars,bytes=bytes+excluded.bytes;"""


# All changes within a scanner batch are coalesced. Appending does not rescan
# a cell, even if one million scenes were acquired over the same village.
ADD = f"""INSERT INTO geo_cells
    SELECT {qualify(CELL,'new')},new.root_id,coalesce(new.country,''),coalesce(new.iso,''),coalesce(new.region,''),
           1,new.lon,new.lat,new.lon,new.lat,new.lon,new.lat,new.id
      WHERE {qualify(LOCATED,'new')}
    ON CONFLICT DO UPDATE SET n=n+1,x=x+excluded.x,y=y+excluded.y,
        w=min(w,excluded.w),s=min(s,excluded.s),e=max(e,excluded.e),north=max(north,excluded.north);"""
DIRTY = f"""INSERT OR IGNORE INTO changed_cells SELECT {qualify(CELL,'old')}
             WHERE {qualify(LOCATED,'old')};"""
GROUP = f"""SELECT {CELL} cell, root_id, coalesce(country,''),coalesce(iso,''),coalesce(region,''),
        count(*),sum(lon),sum(lat),min(lon),min(lat),max(lon),max(lat),min(id)
        FROM images WHERE {LOCATED}"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS paused_roots(
    root_id INTEGER PRIMARY KEY REFERENCES roots(id) ON DELETE CASCADE CHECK(root_id>0)
);
CREATE TABLE IF NOT EXISTS screening(id INTEGER PRIMARY KEY CHECK(id=1), threshold INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS image_counts(
    root_id INTEGER, missing INTEGER, failed INTEGER, kind INTEGER, pct INTEGER,
    n INTEGER, stars INTEGER, bytes INTEGER,
    PRIMARY KEY(root_id,missing,failed,kind,pct)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS geo_cells(
    cell INTEGER,root_id INTEGER,country TEXT,iso TEXT,region TEXT,n INTEGER,x REAL,y REAL,
    w REAL,s REAL,e REAL,north REAL,example INTEGER,
    PRIMARY KEY(cell,root_id,country,iso,region)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS changed_cells(cell INTEGER PRIMARY KEY);
CREATE INDEX IF NOT EXISTS cell_index ON images({CELL}) WHERE {LOCATED};
CREATE INDEX IF NOT EXISTS active_recent ON images(date,id) WHERE {LIVE};
CREATE INDEX IF NOT EXISTS cloud_index ON images(date,id,cloud_pct) WHERE {LIVE} AND cloud_source!='RGB' AND cloud_pct IS NOT NULL;
CREATE INDEX IF NOT EXISTS rgb_index ON images(date,id,cloud_pct) WHERE {LIVE} AND cloud_source='RGB';
CREATE INDEX IF NOT EXISTS unknown_index ON images(date,id) WHERE {LIVE} AND cloud_pct IS NULL;
CREATE INDEX IF NOT EXISTS missing_index ON images(date,id) WHERE {LIVE} AND {MISSING};
CREATE INDEX IF NOT EXISTS failed_index ON images(date,id) WHERE {LIVE} AND {FAILED};
CREATE TRIGGER IF NOT EXISTS tally_add AFTER INSERT ON images BEGIN {tally('new',1)} {ADD} END;
CREATE TRIGGER IF NOT EXISTS tally_remove AFTER DELETE ON images BEGIN {tally('old',-1)} {DIRTY} END;
CREATE TRIGGER IF NOT EXISTS tally_change AFTER UPDATE OF {FIELDS} ON images BEGIN
    {tally('old',-1)} {tally('new',1)}
END;
CREATE TRIGGER IF NOT EXISTS geo_change AFTER UPDATE OF {GEO_FIELDS} ON images
    WHEN {" OR ".join(f"old.{key} IS NOT new.{key}" for key in GEO_FIELDS.split(","))}
    BEGIN {DIRTY} {ADD} END;
CREATE TABLE IF NOT EXISTS district_sizes(
    id INTEGER,root_id INTEGER,n INTEGER NOT NULL, PRIMARY KEY(id,root_id)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS size_add AFTER INSERT ON district_images BEGIN
    INSERT INTO district_sizes SELECT new.district_id,root_id,1 FROM images WHERE id=new.image_id
    ON CONFLICT DO UPDATE SET n=n+1;
END;
CREATE TRIGGER IF NOT EXISTS size_remove AFTER DELETE ON district_images BEGIN
    UPDATE district_sizes SET n=n-1 WHERE id=old.district_id AND root_id=(
        SELECT root_id FROM images WHERE id=old.image_id);
END;
CREATE TRIGGER IF NOT EXISTS before_image_delete BEFORE DELETE ON images BEGIN
    DELETE FROM district_images WHERE image_id=old.id;
END;
CREATE TRIGGER IF NOT EXISTS size_cleanup AFTER DELETE ON districts BEGIN
    DELETE FROM district_sizes WHERE id=old.id;
END;
"""


def initialize(db):
    if db.execute("SELECT 1 FROM screening").fetchone():
        return
    # First upgrade of a populated pre-0.14 catalog. No TIFF reads.
    db.execute("BEGIN IMMEDIATE")
    if not db.execute("INSERT OR IGNORE INTO screening VALUES(1,?)", (quality.DEFAULT,)).rowcount:
        return
    db.execute("DELETE FROM image_counts")
    db.execute(f"""INSERT INTO image_counts SELECT root_id,coalesce({MISSING},0),{FAILED},{KIND},
                CAST(coalesce(cloud_pct,0) AS INTEGER),count(*),sum(coalesce(favorite,0)),sum(coalesce(size,0))
                FROM images WHERE {LIVE} GROUP BY 1,2,3,4,5""")
    db.execute("DELETE FROM geo_cells")
    db.execute("INSERT INTO geo_cells " + GROUP + " GROUP BY 1,2,3,4,5")
    db.execute("DELETE FROM changed_cells")
    db.execute("""INSERT OR REPLACE INTO district_sizes
                  SELECT district_id,root_id,count(*) FROM district_images JOIN images ON id=image_id GROUP BY 1,2""")


def flush(db):
    """Refresh only bins containing moved or removed centres."""
    if db.execute("SELECT 1 FROM changed_cells LIMIT 1").fetchone():
        db.execute("DELETE FROM geo_cells WHERE cell IN (SELECT cell FROM changed_cells)")
        db.execute("INSERT INTO geo_cells " + GROUP +
                   f" AND {CELL} IN (SELECT cell FROM changed_cells) GROUP BY 1,2,3,4,5")
        db.execute("DELETE FROM changed_cells")


def counts(db, district=None):
    threshold = quality.threshold(db)
    if district:
        table = f"""(SELECT 1 n,coalesce(favorite,0) stars,size bytes,{KIND} kind,cloud_pct pct,
                    0 missing,0 failed FROM district_images CROSS JOIN images ON id=image_id
                    WHERE district_id=? AND {LIVE} AND {ACTIVE})"""
        args = [threshold, threshold, district]
    else:
        table, args = f"image_counts WHERE {ACTIVE}", [threshold, threshold]
    row = db.execute(f"""SELECT sum(n) total,sum(stars) favorites,sum(n*missing) missing,
         sum(n*failed) failed,sum(bytes) size,sum(n*(kind=0)) unknown,
         sum(n*(kind=1 AND pct>=?)) cloudy,sum(n*(kind=2 AND pct>=?)) estimated FROM {table}""", args).fetchone()
    return {**{key: row[key] or 0 for key in row.keys()}, "threshold": threshold}


def coarse(db, w, s, e, n, step):
    """Use pre-aggregated whole cells, and exact centres for clipped edge cells."""
    bins = db.execute(f"""SELECT cell, sum(n),sum(x),sum(y),min(w),min(s),max(e),max(north),min(example) FROM geo_cells WHERE {ACTIVE}
                       GROUP BY cell HAVING max(e)>=? AND min(w)<=? AND max(north)>=? AND min(s)<=?""", (w,e,s,n))
    groups, edges = {}, set()

    def add(count, x, y, left, bottom, right, top, identifier):
        key = int((left+180)/step), int((bottom+90)/step)
        old = groups.get(key)
        if old:
            old[0] += count
            old[1] += x
            old[2] += y
            old[3:7] = min(old[3],left), min(old[4],bottom), max(old[5],right), max(old[6],top)
        else:
            groups[key] = [count,x,y,left,bottom,right,top,identifier]

    for cell, size, x, y, left, bottom, right, top, identifier in bins:
        if left >= w and bottom >= s and right <= e and top <= n:
            add(size,x,y,left,bottom,right,top,identifier)
        else:
            edges.add(cell)
    for cell in edges:
        for row in db.execute(f"""SELECT id,lon,lat FROM images INDEXED BY cell_index
                WHERE {LOCATED} AND {ACTIVE} AND {CELL}=? AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?""",
                (cell,w,e,s,n)):
            identifier, lon, lat = row
            add(1,lon,lat,lon,lat,lon,lat,identifier)
    result = []
    for count,x,y,left,bottom,right,top,identifier in sorted(groups.values(),key=lambda v:-v[0])[:1500]:
        name = db.execute("SELECT name FROM images WHERE id=?", (identifier,)).fetchone()[0] if count==1 else ""
        result.append(dict(count=count,id=identifier,lon=x/count,lat=y/count,min_lon=left,min_lat=bottom,
                           max_lon=right,max_lat=top,sample=None,name=name))
    return result
