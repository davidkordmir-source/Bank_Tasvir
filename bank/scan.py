"""One-shot imports and live reconciliation of the same registered folders."""

import os
import stat
import shutil
import sqlite3
from itertools import chain, islice
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

import rasterio

from . import districts, facets, batch, recovery
from .catalog import connection, save_images, sources
from .geo import OPTIONS, image_metadata
from . import image_files
from .safety import directory as check_directory, local_path, regular_file

BATCH = 128
INTERVAL = 2.0


def signature(info):
    # File IDs can exceed SQLite's signed 64-bit range, especially on Windows.
    key = f"{info.st_dev}:{info.st_ino}" if info.st_ino else ""
    return info.st_mtime_ns, info.st_size, key


class Inventory:
    """Spill large inventories to a private temporary SQLite file; never touch a share for scratch."""
    LIMIT = 16384

    def __init__(self):
        self.memory = {}
        self.disk = None

    def __setitem__(self, path, info):
        if self.disk is None and len(self.memory) < self.LIMIT:
            self.memory[path] = info
            return
        if self.disk is None:
            self.disk = sqlite3.connect("")
            self.disk.execute("PRAGMA cache_size=-8192")
            self.disk.execute("CREATE TABLE files(path TEXT PRIMARY KEY,t INTEGER,n INTEGER,k TEXT) WITHOUT ROWID")
            self.disk.executemany("INSERT INTO files VALUES(?,?,?,?)",
                                  ((p,*v) for p,v in self.memory.items()))
            self.memory.clear()
        self.disk.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)", (path,*info))

    def pop(self, path, default=None):
        if self.disk is None:
            return self.memory.pop(path, default)
        return self.disk.execute("DELETE FROM files WHERE path=? RETURNING t,n,k", (path,)).fetchone() or default

    def items(self):
        if self.disk is None:
            yield from self.memory.items()
        else:
            for path,t,n,k in self.disk.execute("SELECT * FROM files"):
                yield path,(t,n,k)

    def __len__(self):
        if self.disk is None:
            return len(self.memory)
        return self.disk.execute("SELECT count(*) FROM files").fetchone()[0]

    def __iter__(self):
        return (path for path,_ in self.items())

    def close(self):
        if self.disk is not None:
            self.disk.close()


def inventory(root, stop, detail=False):
    """A broken share is not an empty folder. Never infer removals from partial reads."""
    # Record missing-driver diagnostics too. Decoder opt-in is still enforced
    # before any proprietary stream is opened (wavelet.open_image).
    pending = [root]
    files = Inventory()
    warning = ""
    while pending and not stop.is_set():
        directory = pending.pop()
        try:
            # Recheck queued subfolders before descent in case a link replaced one.
            check_directory(directory, allow_share=True)
            with os.scandir(directory) as entries:
                for entry in entries:
                    if stop.is_set():
                        break
                    try:
                        if entry.is_symlink() or (os.name == "nt" and entry.is_junction()):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False) and image_files.candidate(entry.path):
                            # Windows directory listings omit file IDs. Verify them
                            # on occasional deeper passes, not on every SMB listing.
                            info = (os.stat(entry.path, follow_symlinks=False)
                                    if detail and os.name == "nt" else entry.stat(follow_symlinks=False))
                            if stat.S_ISREG(info.st_mode):
                                files[entry.path] = signature(info)
                    except (OSError, ValueError) as exc:
                        warning = str(exc)
        except (OSError, ValueError) as exc:
            if directory == root:
                raise
            warning = str(exc)
    return files, warning


def differences(db, root_id, files, stop, retry, warning, updates, temp):
    """Match paths first, then unambiguous moves within this root."""
    # Renaming a whole subtree must not retain millions of full catalog
    # rows or paths. Scratch tables are private, file-backed and disposable.
    temp.row_factory = sqlite3.Row
    temp.executescript("""
        PRAGMA cache_size=-8192;
        CREATE TABLE old(t,n,k,id,absent,error,PRIMARY KEY(t,n,k));
        CREATE TABLE potential(t,n,k,path,PRIMARY KEY(t,n,k)) WITHOUT ROWID;
        CREATE TABLE versions(t,n,hits,PRIMARY KEY(t,n)) WITHOUT ROWID;
        CREATE TABLE returning_files(path,k,id,absent,error,file_key);
        CREATE TABLE identities(path,k,id);
        CREATE TABLE occupied(owner INTEGER UNIQUE,path,t,n,k,PRIMARY KEY(t,n,k)) WITHOUT ROWID;
    """)
    missing = set()
    candidates = False
    skipped = errors = 0
    rows = db.execute("""SELECT id,path,mtime,size,file_key,absent,manual,date_source,
                         acquired IS NOT NULL current, error IS NOT NULL error, width, cloud_source, sensor, geo_state
                         FROM images WHERE root_id=?""", (root_id,))
    for old in rows:
        if stop.is_set():
            return
        path = old["path"]
        info = files.pop(path, None)
        version = old["mtime"], old["size"]
        same = (info is not None and info[:2] == version and
                (not info[2] or not old["file_key"] or info[2] == old["file_key"]))
        if info is None or (not same and old["file_key"]):
            # A renamed file can be replaced at its original path in the same pass.
            if None not in version:
                candidates = True
                temp.execute("""INSERT INTO old VALUES(?,?,?,?,?,?)
                             ON CONFLICT(t,n,k) DO UPDATE SET id=NULL""",
                             (*version,old["file_key"] if old["file_key"] is not None else -1,
                              old["id"],old["absent"],old["error"]))
        if info is None:
            if not old["absent"]:
                missing.add(old["id"])
            continue
        if not same and not old["absent"] and old["file_key"]:
            # A replacement can be another known file under a different name.
            # Windows directory entries often omit IDs outside a deep scan.
            if os.name=="nt" and not info[2]:
                try:
                    info = signature(os.stat(path,follow_symlinks=False))
                except OSError as exc:
                    warning = str(exc)
                    continue
            if info[2] and info[2]!=old["file_key"]:
                temp.execute("""INSERT INTO occupied VALUES(?,?,?,?,?)
                              ON CONFLICT(t,n,k) DO UPDATE SET owner=NULL""",(old["id"],path,*info))
        complete = old["manual"] or old["date_source"] and old["current"]
        if not same or not complete or (retry and not old["width"]) or (old["width"] and old["geo_state"]=="failed"):
            updates[path] = info
        elif old["absent"]:
            temp.execute("INSERT INTO returning_files VALUES(?,?,?,?,?,?)",
                         (path,info[2],old["id"],old["absent"],old["error"],old["file_key"]))
        elif old["cloud_source"] is None or old["sensor"] is None:
            # Metadata upgrade pass only. The stored version avoids reading the raster again next pass.
            updates[path] = info
        else:
            if old["file_key"] is None:
                temp.execute("INSERT INTO identities VALUES(?,?,?)",(path,info[2],old["id"]))
            skipped += 1
            errors += old["error"]

    identities = temp.execute("SELECT * FROM identities")
    while entries := identities.fetchmany(2048):
        keys = []
        for path,key,identifier in entries:
            if stop.is_set():
                return
            if os.name == "nt" and not key:
                try:
                    key = signature(os.stat(path, follow_symlinks=False))[2]
                except OSError as exc:
                    warning = str(exc)
                    continue
            keys.append((key, identifier))
        with db:
            db.executemany("UPDATE images SET file_key=? WHERE id=?", keys)

    # The normal case (including first import) streams new files directly.
    # Only signatures of possible moves need a uniqueness count.
    if candidates:
        for path, info in files.items():
            if stop.is_set():
                return
            if not temp.execute("SELECT 1 FROM old WHERE t=? AND n=? LIMIT 1",info[:2]).fetchone():
                continue
            if os.name == "nt" and not info[2]:
                try:
                    info = signature(os.stat(path, follow_symlinks=False))
                except OSError as exc:
                    warning = str(exc)
                    continue
            temp.execute("""INSERT INTO potential VALUES(?,?,?,?)
                          ON CONFLICT(t,n,k) DO UPDATE SET path=NULL""",(*info,path))
            temp.execute("""INSERT INTO versions VALUES(?,?,1)
                          ON CONFLICT(t,n) DO UPDATE SET hits=hits+1""",info[:2])

    def matched():
        for t,n,key,path in temp.execute("SELECT * FROM potential WHERE path IS NOT NULL"):
            if stop.is_set():
                return
            item = temp.execute("SELECT id,absent,error,k file_key FROM old WHERE t=? AND n=? AND k=?",
                                (t,n,key)).fetchone()
            if not item:
                # A pre-file-ID catalog may only use a unique time and size pair.
                item = temp.execute("""SELECT id,absent,error,NULL file_key FROM old JOIN versions USING(t,n)
                                    WHERE t=? AND n=? AND k=-1 AND hits=1""",(t,n)).fetchone()
            if item and item["id"] is not None:
                files.pop(path)
                if not warning:
                    yield path,(t,n,key),item
        for item in temp.execute("SELECT * FROM returning_files"):
            if stop.is_set():
                return
            yield item["path"],(None,None,item["k"]),item

    return matched(), missing, skipped, errors, warning


def rotations(db, temp, updates, stamp, stop):
    """Exchange paths atomically only for closed cycles of unique, unchanged files.

    A filename swap leaves no *new* path. Ordinary path upserts in this case
    would attach pins, reviews and annotations to the wrong images. Walk the
    one-to-one links on the scratch database so memory stays bounded.
    """
    temp.execute("CREATE TABLE rotation(id INTEGER PRIMARY KEY,path,error)")
    while first := temp.execute("SELECT owner FROM occupied WHERE owner IS NOT NULL LIMIT 1").fetchone():
        if stop.is_set():
            return
        start = owner = first[0]
        temp.execute("DELETE FROM rotation")
        while target := temp.execute("DELETE FROM occupied WHERE owner=? RETURNING path,t,n,k",(owner,)).fetchone():
            if stop.is_set():
                return
            source = temp.execute("""SELECT id,error FROM old WHERE t=? AND n=? AND k=? AND absent=0
                                      AND id IS NOT NULL AND NOT EXISTS
                                      (SELECT 1 FROM potential p WHERE p.t=old.t AND p.n=old.n AND p.k=old.k)""",
                                  target[1:]).fetchone()
            if not source:
                break
            owner = source["id"]
            temp.execute("INSERT INTO rotation VALUES(?,?,?)",(owner,target["path"],source["error"]))
            if owner==start:
                # The placeholders only exist inside this transaction and
                # cannot collide with an absolute path. No files are renamed.
                db.execute("SAVEPOINT exchange_paths")
                try:
                    db.executemany("UPDATE images SET path=':exchange:'||id WHERE id=?",
                                   temp.execute("SELECT id FROM rotation"))
                    for identifier,path in temp.execute("SELECT id,path FROM rotation"):
                        if stop.is_set():
                            raise InterruptedError
                        db.execute("UPDATE images SET path=?,name=?,seen=? WHERE id=?",
                                   (path,os.path.basename(path),stamp,identifier))
                        updates.pop(path)
                except BaseException:
                    db.execute("ROLLBACK TO exchange_paths")
                    raise
                finally:
                    db.execute("RELEASE exchange_paths")
                yield temp.execute("SELECT count(*),sum(error) FROM rotation").fetchone()
                break


def apply_batch(db, moved, changed, stamp, checkpoint=None):
    """Commit without file I/O. Preserve concurrent edits to user-owned fields."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        ready_quality = False
        restored = []
        for path, name, key, old in moved:
            db.execute("UPDATE images SET path=?,name=?,file_key=?,seen=?,absent=0 WHERE id=?",
                       (path, name, key, stamp, old["id"]))
            if old["absent"]:
                restored.append(dict(db.execute("SELECT * FROM images WHERE id=?", (old["id"],)).fetchone()))
        if restored:
            districts.refresh(db, restored)
        ready = []
        for row in changed:
            old = db.execute("""SELECT manual,lon,lat,west,east,south,north,country,region,iso,width,absent,
                                mtime,size,file_key,cloud_source,sensor,date_source,acquired FROM images WHERE path=?""", (row["path"],)).fetchone()
            if old and not row.get("width"):
                # A partially written or temporarily locked file cannot replace
                # good metadata. Leave its old signature so the next pass retries.
                same = (old["mtime"], old["size"]) == (row["mtime"], row["size"])
                if old["width"]:
                    # While copying/replacing a previously readable raster, keep
                    # its original metadata but never display stale geometry.
                    if db.execute("""UPDATE images SET geo_state='failed',error=?
                            WHERE path=? AND geo_state IS NOT 'failed'""",
                            ("نسخهٔ فعلی خوانده نشد. همگام‌سازی دوباره تلاش می‌کند.",row["path"])).rowcount:
                        db.execute("DELETE FROM district_images WHERE image_id=(SELECT id FROM images WHERE path=?)",
                                   (row["path"],))
                        ready_quality = True
                    continue
                if not old["absent"] and same:
                    if old["cloud_source"] is None or old["sensor"] is None:
                        db.execute("""UPDATE images SET geo_state='failed',cloud_source='unknown',sensor=''
                                      WHERE path=?""",(row["path"],))
                        ready_quality = True
                    continue
            if (old and not old["absent"] and (old["cloud_source"] is None or old["sensor"] is None)
                    and (old["manual"] or old["date_source"] and old["acquired"] is not None)
                    and (old["mtime"],old["size"]) == (row["mtime"],row["size"])
                    and (not old["file_key"] or old["file_key"] == row["file_key"])):
                # Backfill without resetting measurements, favourites, pins or dates.
                db.execute("""UPDATE images SET sensor=?,cloud_pct=?,cloud_source=?,geo_state=?,file_key=?,nearby=?,distance_m=?
                              WHERE path=?""", (row.get("sensor",""),row.get("cloud_pct"),row["cloud_source"],
                              row["geo_state"],row["file_key"],row.get("nearby"),row.get("distance_m"),row["path"]))
                ready_quality = True
                continue
            if old and old["manual"]:
                for field in ("manual", "lon", "lat", "west", "east", "south", "north", "country", "region", "iso"):
                    row[field] = old[field]
                row.update(error=None, outline=None, nearby=None, distance_m=None)
            ready.append(row)
        if ready:
            save_images(db, ready)
        facets.flush(db)
        if checkpoint:
            root_id,seq,completed = checkpoint
            # The next position and its metadata are committed together.
            db.execute("DELETE FROM scan_work WHERE root_id=? AND seq<=?",(root_id,seq))
            db.execute("UPDATE scan_progress SET completed=? WHERE root_id=?",(completed,root_id))
    return bool(moved or ready or ready_quality)


class Scanner:
    def __init__(self, path, atlas):
        self.database = path
        self.atlas = atlas
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.state = {"phase": "idle"}
        self.worker = None
        self.closed = threading.Event()
        self.watching = False
        self.watchers = {}
        self.root_locks = {}
        self.interrupts = {}
        self.active = set()
        self.offline = set()
        self.revision = 0
        self.recycle_pending = None
        self.storage = {}
        from .duplicates import DuplicateJob
        self.duplicates = DuplicateJob(self)
        self.batch = batch.Queue(self.database)
        self.tracking = {}
        self.maintenance = recovery.Maintenance(self)
        from .orthophoto import Service
        self.ortho = Service(self)
        from .resolution import Service as ResolutionService
        self.resolution = ResolutionService(self)
        from .projects import Manager
        self.project_manager = Manager(self)

    def track(self,identifier,**values):
        with self.lock:
            self.tracking.setdefault(identifier,{}).update(values)

    def progress(self):
        with connection(self.database) as db:
            rows = sources(db)
            saved = {r["root_id"]:r for r in db.execute("SELECT * FROM scan_progress WHERE ready")}
        result = []
        with self.lock:
            for row in rows:
                identifier = row["id"]
                entry = dict(id=identifier,path=row["path"],enabled=bool(row["enabled"]),phase="idle",
                             total=row["count"],completed=row["count"],skipped=0,resumed=False)
                entry.update(self.tracking.get(identifier,{}))
                if identifier in saved:
                    entry.update({k:saved[identifier][k] for k in ("total","completed","skipped")})
                    if identifier not in self.active:
                        entry["phase"] = "interrupted"
                if not entry["enabled"]:
                    entry["phase"] = "paused"
                elif row["path"] in self.offline:
                    entry["phase"] = "offline"
                result.append(entry)
        return result

    def notify(self):
        with self.lock:
            self.revision += 1

    def snapshot(self):
        with self.lock:
            return dict(self.state, revision=self.revision, offline=sorted(self.offline), checking=sorted(self.active))

    def update(self, **fields):
        with self.lock:
            self.state.update(fields)

    def watch(self):
        """Start immediately on startup, without touching remote paths on the UI thread."""
        with connection(self.database) as db, self.lock:
            self.watching = True
            for row in db.execute("SELECT id,path FROM roots WHERE id>0 AND id NOT IN (SELECT root_id FROM paused_roots)"):
                self._watch(Path(row["path"]), row["id"])

    def _watch(self, root, root_id, delay=0):
        # A stalled SMB call on one root must not block other drives or shutdown.
        if self.watching and root_id not in self.watchers and not self.closed.is_set():
            self.root_locks.setdefault(root_id, threading.Lock())
            cancel = self.interrupts[root_id] = threading.Event()
            thread = threading.Thread(target=self._loop, args=(root, root_id, delay, cancel), daemon=True)
            self.watchers[root_id] = thread
            thread.start()

    def _loop(self, root, root_id, delay, cancel):
        pending = set()
        retry_at = time.monotonic() + 30
        while not cancel.wait(delay):
            started = time.monotonic()
            retry = started >= retry_at
            if retry:
                retry_at = started + 30
            pending = self.run(root, root_id, pending, retry, cancel)
            # Back off for large archives and slow network filesystems.
            delay = max(INTERVAL, min(30, time.monotonic() - started))

    def close(self):
        with self.lock:
            if self.closed.is_set():
                return
            self.closed.set()
            self.duplicates.stop.set()
            for cancel in self.interrupts.values():
                cancel.set()
            self.stop.set()
            threads = [*self.watchers.values(), self.worker, self.duplicates.thread]
        self.ortho.close()
        self.resolution.close()
        self.batch.close()
        self.maintenance.close()
        deadline = time.monotonic() + 1
        for thread in threads:
            if thread:
                thread.join(max(0, deadline - time.monotonic()))

    def connect_many(self, paths):
        """Validate an entire batch before registration. Existing sources stay independent."""
        if not isinstance(paths, list) or not 1 <= len(paths) <= 64:
            raise ValueError("در هر نوبت یک تا ۶۴ پوشه را وارد کنید.")
        selected = {}
        for path in paths:
            if not isinstance(path, str):
                raise ValueError("مسیر پوشه معتبر نیست.")
            value = local_path(path.strip().strip('"'), allow_share=True)
            try:
                root = check_directory(value, allow_share=True).resolve()
            except OSError as exc:
                raise ValueError(f"پوشه در دسترس نیست • {value}") from exc
            selected[root] = None
        with self.lock:
            if self.closed.is_set():
                raise ValueError("برنامه در حال بسته شدن است.")
            with connection(self.database) as db:
                db.execute("BEGIN IMMEDIATE")
                existing = {Path(r["path"]): r["id"] for r in db.execute("SELECT id,path FROM roots WHERE id>0")}
                for root in selected:
                    if root in existing:
                        selected[root] = existing[root]
                    else:
                        if any(root.is_relative_to(p) or p.is_relative_to(root) for p in existing):
                            raise ValueError(f"هم‌پوشانی با پوشهٔ ثبت‌شده • {root}")
                        selected[root] = existing[root] = db.execute(
                            "INSERT INTO roots(path) VALUES(?)", (str(root),)).lastrowid
                    db.execute("DELETE FROM paused_roots WHERE root_id=?", (selected[root],))
            for root,identifier in selected.items():
                self._watch(root,identifier)
            self.revision += 1
        return {"connected":len(selected)}

    def remove_source(self, identifier, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("برداشتن پوشه از فهرست را تأیید کنید. فایل‌ها دست‌نخورده می‌مانند.")
        return self._configure_source(identifier, False, remove=True)

    def enable(self, identifier, enabled):
        return self._configure_source(identifier, enabled)

    def _configure_source(self, identifier, enabled, remove=False):
        if type(identifier) is not int or identifier <= 0 or type(enabled) is not bool:
            raise ValueError("پوشهٔ معتبر انتخاب کنید.")
        with self.lock:
            with connection(self.database) as db:
                db.execute("BEGIN IMMEDIATE")
                item = db.execute("""SELECT path FROM roots WHERE id=? AND
                                  id NOT IN (SELECT root_id FROM removed_roots)""", (identifier,)).fetchone()
                if not item:
                    raise ValueError("پوشهٔ انتخابی پیدا نشد.")
                path = item["path"]
                if enabled:
                    db.execute("DELETE FROM paused_roots WHERE root_id=?", (identifier,))
                else:
                    db.execute("INSERT OR IGNORE INTO paused_roots VALUES(?)", (identifier,))
                    if remove:
                        # Keep a dormant identity for notes and other user state.
                        # Removing the pause on explicit re-add cascades to this tombstone.
                        db.execute("INSERT INTO removed_roots VALUES(?)", (identifier,))
                        db.execute("DELETE FROM scan_progress WHERE root_id=?", (identifier,))
                        self.tracking.pop(identifier, None)
                        self.storage.pop(identifier, None)
            if enabled:
                self._watch(Path(path),identifier)
            else:
                self.recycle_pending = None
                if event := self.interrupts.pop(identifier,None):
                    event.set()
                self.watchers.pop(identifier,None)
                if self.state.get("folder")==path and self.state["phase"]=="running":
                    self.stop.set()
                self.offline.discard(path)
                self.active.discard(identifier)
            self.revision += 1
        return {"removed": True} if remove else {"enabled":enabled}

    def start(self, path):
        root = local_path(path, allow_share=True)
        # Rechecking a saved share must not block Qt while the host is offline.
        with connection(self.database) as db:
            registered = db.execute("""SELECT 1 FROM roots WHERE path=?
                                    AND id NOT IN (SELECT root_id FROM removed_roots)""",(str(root),)).fetchone()
        if not registered:
            try:
                root = check_directory(root, allow_share=True).resolve()
            except OSError:
                raise ValueError("پوشه در دسترس نیست. مسیر و اتصال درایو را بررسی کنید.") from None
        with self.lock:
            if self.state["phase"] == "running" or self.closed.is_set():
                raise ValueError("بررسی پوشه دیگری در حال انجام است.")
            with connection(self.database) as db:
                db.execute("BEGIN IMMEDIATE")
                for folder in db.execute("SELECT id,path FROM roots WHERE id>0"):
                    other = Path(folder["path"])
                    if other == root:
                        root = other
                        break
                    if root.is_relative_to(other) or other.is_relative_to(root):
                        raise ValueError("این پوشه با یکی از پوشه‌های ثبت‌شده هم‌پوشانی دارد.")
                added = db.execute("INSERT OR IGNORE INTO roots(path) VALUES(?)", (str(root),))
                root_id = db.execute("SELECT id FROM roots WHERE path=?", (str(root),)).fetchone()[0]
                restored = db.execute("""DELETE FROM paused_roots WHERE root_id=?
                                      AND root_id IN (SELECT root_id FROM removed_roots)""", (root_id,))
                if db.execute("SELECT 1 FROM paused_roots WHERE root_id=?",(root_id,)).fetchone():
                    raise ValueError("ابتدا در مدیریت پوشه‌ها این پوشه را دوباره وصل کنید.")
                self.revision += added.rowcount + restored.rowcount
            self.stop.clear()
            self.state = dict(phase="running", folder=str(root), scanned=0, skipped=0, errors=0,
                              warning="", removed=0, started=time.time_ns())
            self.root_locks.setdefault(root_id, threading.Lock())
            self.worker = threading.Thread(target=self.run, args=(root, root_id), daemon=True)
            self.worker.start()
            self._watch(root, root_id, INTERVAL)

    def run(self, root, root_id, pending=None, retry=False, event=None):
        # Keep manual status and cancellation independent of silent live checks.
        manual = pending is None
        stop = self.stop if manual else (event or self.closed)
        with self.root_locks[root_id]:
            try:
                if stop.is_set():
                    return set()
                with self.lock:
                    if not stop.is_set():
                        self.active.add(root_id)
                # A second local process may browse the same profile. Only one
                # reader of a particular durable work queue can advance it.
                try:
                    guard = recovery.lease(self.database,True,scan_root=root_id)
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode!=sqlite3.SQLITE_BUSY:
                        raise
                    if manual:
                        self.update(phase="failed",warning="بررسی این پوشه در پنجرهٔ دیگری در حال اجرا است.")
                    return set()
                with closing(guard), connection(self.database) as db, rasterio.Env(**OPTIONS):
                    if db.execute("SELECT 1 FROM paused_roots WHERE root_id=?",(root_id,)).fetchone():
                        return set()
                    missing, warning = self.scan(db, root, root_id, stop, pending, retry)
                if not stop.is_set() and not warning and (
                        time.monotonic()-self.storage.get(root_id,(-100,))[0] > 60):
                    try:
                        usage = shutil.disk_usage(root)
                        self.storage[root_id] = (time.monotonic(),usage.free,usage.total)
                    except OSError:
                        self.storage.pop(root_id,None)
                if not stop.is_set():
                    with self.lock:
                        if stop.is_set():
                            return set()
                        if warning:
                            self.offline.add(str(root))
                        else:
                            self.offline.discard(str(root))
                        if manual:
                            self.state.update(phase="done", warning=warning)
                    return missing
            except Exception as exc:
                with self.lock:
                    if not stop.is_set():
                        self.offline.add(str(root))
                    if manual:
                        self.state.update(phase="failed", warning=str(exc))
            finally:
                with self.lock:
                    self.active.discard(root_id)
                    if stop.is_set():
                        self.tracking.setdefault(root_id,{})["phase"] = "interrupted"
                if manual and stop.is_set():
                    self.update(phase="cancelled")
        return set()

    def scan(self, db, root, root_id, stop, pending, retry):
        manual = pending is None
        stamp = time.time_ns() // 100 * 100  # NTFS cache timestamps use 100 ns units.
        before = check_directory(root, allow_share=True).stat()
        state = db.execute("SELECT * FROM scan_progress WHERE root_id=?",(root_id,)).fetchone()
        if state:
            # Never use an old enumeration for deletions. Drain only verified
            # pending reads, then enumerate afresh to detect moves and new files.
            if state["ready"] and state["identity"]==signature(before)[2]:
                self.track(root_id,resumed=True,phase="indexing")
                self.drain(db,root,root_id,stamp,stop,manual,dict(state),resume=True)
                if stop.is_set():
                    return set(),""
            with db:
                db.execute("DELETE FROM scan_progress WHERE root_id=?",(root_id,))
        self.track(root_id,phase="listing")
        files, warning = inventory(root, stop, detail=manual or retry)
        updates = Inventory()
        try:
            with closing(sqlite3.connect("")) as temp:
                return self.reconcile(db, root, root_id, stop, pending, retry, stamp, before,
                                      files, warning, updates, temp)
        finally:
            files.close()
            updates.close()

    def reconcile(self, db, root, root_id, stop, pending, retry, stamp, before, files, warning, updates, temp):
        manual = pending is None
        diff = differences(db, root_id, files, stop, retry, warning, updates, temp)
        if stop.is_set():
            return set(), ""
        changes, missing, skipped, errors, warning = diff
        if not os.path.samestat(before, check_directory(root, allow_share=True).stat()):
            raise OSError("پوشه هنگام بررسی تغییر کرد.")

        scanned = skipped
        dirty = False
        while portion := list(islice(changes, BATCH)):
            if stop.is_set():
                return set(),""
            moved = []
            for path,info,match in portion:
                moved.append((path, os.path.basename(path), info[2] or match["file_key"], match))
                missing.discard(match["id"])
                errors += match["error"]
            scanned += len(moved)
            if apply_batch(db,moved,[],stamp):
                dirty = True
                self.notify()

        if warning:
            # An unseen path may complete a move. Defer replacement of known
            # identities until the next successful inventory.
            for (path,) in temp.execute("SELECT path FROM occupied"):
                if stop.is_set():
                    return set(),""
                updates.pop(path)
        else:
            for moved, failed in rotations(db,temp,updates,stamp,stop):
                scanned += moved
                errors += failed
                dirty = True
                self.notify()
        if stop.is_set():
            return set(),""
        incoming = chain(updates.items(),files.items())
        count = len(updates)+len(files)
        status = dict(total=scanned+count,completed=scanned,skipped=skipped,errors=errors,warning=warning)
        self.track(root_id,phase="indexing",total=status["total"],completed=scanned,skipped=skipped)
        if count>BATCH:
            if not self.enqueue(db,root_id,signature(before)[2],incoming,status,stop):
                return set(),""
            dirty |= self.drain(db,root,root_id,stamp,stop,manual,status)
            if not stop.is_set():
                with db:
                    db.execute("DELETE FROM scan_progress WHERE root_id=?",(root_id,))
        elif count:
            dirty |= self.process(db,root,root_id,stamp,stop,manual,status,incoming)
        scanned,errors,warning = status["completed"],status["errors"],status["warning"]

        # A transient empty listing must not clear a share. Require two complete
        # background inventories for removals and retain metadata for returns.
        if warning:
            missing.clear()
        removed = missing if manual else missing.intersection(pending)
        if stop.is_set():
            return set(), ""
        if not os.path.samestat(before, check_directory(root, allow_share=True).stat()):
            raise OSError("پوشه هنگام بررسی تغییر کرد.")
        if not warning and (manual or removed or dirty):
            with db:
                if removed:
                    db.executemany("UPDATE images SET absent=1 WHERE id=?", ((i,) for i in removed))
                    db.executemany("DELETE FROM district_images WHERE image_id=?", ((i,) for i in removed))
                    facets.flush(db)
                db.execute("UPDATE roots SET last_scan=? WHERE id=?", (datetime.now().isoformat(), root_id))
            if removed:
                with self.lock:
                    self.revision += 1
        if manual:
            self.update(scanned=scanned, skipped=skipped, errors=errors, removed=len(removed))
        self.track(root_id,phase="done",completed=scanned)
        return missing - removed, warning

    @staticmethod
    def enqueue(db,root_id,identity,incoming,status,stop):
        """A partial enumeration has no authority until the ready marker commits."""
        with db:
            db.execute("INSERT INTO scan_progress VALUES(?,?,?,?,?,0)",
                       (root_id,identity,status["total"],status["completed"],status["skipped"]))
        while entries := list(islice(incoming,2048)):
            if stop.is_set():
                return False
            with db:
                db.executemany("INSERT INTO scan_work(root_id,path,mtime,size,file_key) VALUES(?,?,?,?,?)",
                               ((root_id,p,*info) for p,info in entries))
        with db:
            db.execute("UPDATE scan_progress SET ready=1 WHERE root_id=?",(root_id,))
        return True

    def drain(self,db,root,root_id,stamp,stop,manual,status,resume=False):
        dirty = False
        status.setdefault("errors",0)
        status.setdefault("warning","")
        while not stop.is_set():
            rows = db.execute("""SELECT seq,path,mtime,size,file_key FROM scan_work
                                 WHERE root_id=? ORDER BY seq LIMIT ?""",(root_id,BATCH)).fetchall()
            if not rows:
                break
            dirty |= self.process(db,root,root_id,stamp,stop,manual,status,
                                  ((r[1],r[2:]) for r in rows),rows[-1][0],resume)
        return dirty

    def process(self,db,root,root_id,stamp,stop,manual,status,entries,seq=None,resume=False):
        changed = []
        for path,info in entries:
            if stop.is_set():
                return False
            status["completed"] += 1
            try:
                if resume:
                    candidate = local_path(path,allow_share=True)
                    if not candidate.is_relative_to(root):
                        continue
                    if not image_files.candidate(candidate):
                        continue
                    actual = signature(regular_file(candidate,allow_share=True).stat())
                    if actual[:2]!=info[:2] or info[2] and info[2]!=actual[2]:
                        continue
                meta = image_files.metadata(path, self.atlas, image_metadata)
                current = os.stat(path, follow_symlinks=False)
                file_date = datetime.fromtimestamp(current.st_mtime).date().isoformat()
            except (OSError, OverflowError, ValueError) as exc:
                status["warning"] = str(exc)
                continue
            mtime,size,key = signature(current)
            if (mtime,size)!=info[:2] or info[2] and key!=info[2]:
                continue  # Still copying. Retry automatically on the next pass.
            status["errors"] += int(bool(meta.get("error")))
            meta.setdefault("date",file_date)
            meta.setdefault("date_source","mtime")
            changed.append(dict(**meta,name=os.path.basename(path),path=path,size=size,
                                mtime=mtime,file_key=key,root_id=root_id,seen=stamp))
            if manual and status["completed"]%10==0:
                self.update(scanned=status["completed"], skipped=status["skipped"],errors=status["errors"])
        if stop.is_set():
            return False
        checkpoint = (root_id,seq,status["completed"]) if seq is not None else None
        modified = apply_batch(db,[],changed,stamp,checkpoint)
        if modified:
            self.notify()
        self.track(root_id,completed=status["completed"])
        return modified
