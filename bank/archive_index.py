"""Local review state and acquisition indexes, independent of scan timestamps."""
from .facets import ACTIVE, LIVE, reliable

COLUMNS = {"sensor": "TEXT", "digest": "TEXT", "reviewed": "INTEGER NOT NULL DEFAULT 0",
           "added": "INTEGER NOT NULL DEFAULT 0"}
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS smart_sets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE,filters TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS board(
    id INTEGER PRIMARY KEY AUTOINCREMENT,image_id INTEGER UNIQUE REFERENCES images(id) ON DELETE CASCADE,
    mtime INTEGER,size INTEGER,file_key TEXT,note TEXT NOT NULL DEFAULT '',marks TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS bookmarks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE,bounds TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS timeline ON images(acquired,id,root_id) WHERE {LIVE};
CREATE INDEX IF NOT EXISTS undated_last ON images(coalesce(nullif(acquired,''),'~'),id,root_id) WHERE {LIVE};
CREATE INDEX IF NOT EXISTS by_sensor ON images(sensor COLLATE NOCASE,acquired,root_id) WHERE {LIVE};
CREATE INDEX IF NOT EXISTS recently_added ON images(added,root_id) WHERE {LIVE} AND added>0;
CREATE INDEX IF NOT EXISTS reviewed_rows ON images(root_id,id) WHERE {LIVE} AND reviewed=1;
CREATE INDEX IF NOT EXISTS same_size ON images(size,root_id) WHERE {LIVE};
CREATE INDEX IF NOT EXISTS by_digest ON images(digest,root_id) WHERE {LIVE} AND digest IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS reset_review AFTER UPDATE OF mtime,size,file_key ON images
    WHEN (old.reviewed=1 OR old.digest IS NOT NULL) AND
         (new.mtime IS NOT old.mtime OR new.size IS NOT old.size OR
           (old.file_key>'' AND new.file_key>'' AND new.file_key!=old.file_key))
    BEGIN UPDATE images SET digest=NULL,reviewed=0 WHERE id=new.id; END;
"""

GROUPS = f"""SELECT digest,count(*) n FROM images INDEXED BY by_digest
          WHERE {LIVE} AND digest IS NOT NULL AND {ACTIVE} GROUP BY digest HAVING count(*)>1"""


def decorate(db, item):
    item["mappable"] = reliable(item) and bool(item.get("available", True))
    digest = item.pop("digest", None)
    item["sensor"] = item.get("sensor") or None
    item["reviewed"] = bool(item.get("reviewed"))
    n = db.execute(f"""SELECT count(*) FROM images WHERE {LIVE} AND {ACTIVE}
                           AND digest=?""", (digest,)).fetchone()[0] if digest else 0
    item["copies"] = n if n > 1 else 0
    return item
