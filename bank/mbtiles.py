"""Read-only local SQLite tile packages. No SQL views, URLs or attached databases."""
from contextlib import contextmanager
import sqlite3
import time

from .safety import regular_file
from .tiles import BAD_SCHEME, MAX_BLOB, Matrix, Pyramid, WORLD, decode, mercator, to_degrees, web_bounds

INVALID = "بستهٔ MBTiles باید جدول‌های عادی tiles و metadata و کاشی تصویری PNG، JPEG یا WebP داشته باشد."


@contextmanager
def database(path, required=("tiles", "metadata"), error=INVALID, gpkg=False):
    # Immutable databases must be complete, checkpointed snapshots.
    path = regular_file(path)
    for suffix in ("-wal", "-journal"):
        if path.with_name(path.name+suffix).exists():
            raise ValueError("بستهٔ کاشی در حال ویرایش یا ناتمام است. ابتدا یک کپی مستقل و بسته‌شده بسازید.")
    try:
        db = sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True, timeout=1)
    except sqlite3.Error as exc:
        raise ValueError(error) from exc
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
        names = set(required)
        if gpkg and db.execute("PRAGMA application_id").fetchone()[0] not in (0x47504b47, 0x47503130, 0x47503131):
            raise ValueError(error)
        tables = {row[1] for row in db.execute("PRAGMA main.table_list") if row[2] == "table" and row[1] in names}
        if tables != names:
            raise ValueError(error)

        def authorize(operation, table, column, schema, origin):
            if origin is None and (operation == sqlite3.SQLITE_SELECT or
                                   operation == sqlite3.SQLITE_READ and table in names and schema == "main"):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        db.set_authorizer(authorize)
        yield db
    except sqlite3.Error as exc:
        raise ValueError(error) from exc
    finally:
        db.close()


class Tiles(Pyramid):
    kind = "MBTiles"

    def __init__(self, path, scheme="auto"):
        self.path = path
        with database(path) as db:
            meta = {}
            for i, (key, value) in enumerate(db.execute("SELECT name,value FROM metadata LIMIT 257")):
                if i == 256 or not isinstance(key, str) or not isinstance(value, str):
                    raise ValueError(INVALID)
                key = key.lower()
                if key in {"format", "bounds", "scheme", "crs", "srs", "projection"}:
                    if key in meta or len(value) > 256:
                        raise ValueError(INVALID)
                    meta[key] = value.strip()
            fmt = meta.get("format", "").lower()
            if fmt not in {"png", "jpg", "jpeg", "webp", ""}:
                raise ValueError(INVALID)
            self.format = "JPEG" if fmt == "jpg" else fmt.upper() or None
            mercator(meta)
            declared = meta.get("scheme", "").lower()
            self.scheme = scheme if scheme != "auto" else declared or "tms"
            self.scheme_source = "manual" if scheme != "auto" else "metadata" if declared else "standard"
            if self.scheme not in {"tms", "xyz"}:
                raise ValueError(BAD_SCHEME)
            first = db.execute("SELECT zoom_level,tile_column,tile_row,tile_data FROM tiles ORDER BY zoom_level LIMIT 1").fetchone()
            if not first:
                raise ValueError(INVALID)
            low, x, y, blob = first
            size = decode(blob, self.format).width
            high = db.execute("SELECT zoom_level FROM tiles ORDER BY zoom_level DESC LIMIT 1").fetchone()[0]
            if not (type(low) is type(high) is type(x) is type(y) is int and
                    0 <= low <= high <= 24 and 0 <= x < 2**low and 0 <= y < 2**low):
                raise ValueError(INVALID)
            self.levels(Matrix.web(z, size) for z in range(low, high+1) if db.execute(
                "SELECT zoom_level FROM tiles WHERE zoom_level=? LIMIT 1", (z,)).fetchone())
            if "bounds" in meta:
                self.bounds = web_bounds(meta["bounds"])
            else:
                # The least detailed populated matrix is a useful initial fit.
                rows = db.execute("SELECT tile_column,tile_row FROM tiles WHERE zoom_level=? LIMIT 4097", (low,)).fetchall()
                if len(rows) > 4096:
                    self.bounds, self.coverage = WORLD, "world-fallback"
                else:
                    n = 2**low
                    if any(type(a) is not int or not 0 <= a < n for xy in rows for a in xy):
                        raise ValueError(INVALID)
                    xs, ys = zip(*[(x, n-1-y if self.invert else y) for x, y in rows])
                    self.bounds = to_degrees(low, min(xs), min(ys), max(xs)+1, max(ys)+1)
                    self.coverage = "coarsest"

    @contextmanager
    def reader(self):
        with database(self.path) as db:
            def lookup(z, x, y):
                data = db.execute("""SELECT tile_data FROM tiles WHERE zoom_level=?
                                    AND tile_column=? AND tile_row=? LIMIT 2""", (z, x, y)).fetchall()
                if len(data) > 1:
                    raise ValueError(INVALID)
                return decode(data[0][0], self.format) if data else None
            yield lookup
