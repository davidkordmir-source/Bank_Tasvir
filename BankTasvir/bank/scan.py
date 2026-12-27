"""One-shot imports and live reconciliation of the same registered folders."""

import os
import stat
import shutil
import sqlite3
from itertools import chain, islice
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import rasterio

from . import districts, facets
from .catalog import connection, save_images
from .geo import OPTIONS, image_metadata
from .safety import TIFF_EXTENSIONS as EXTENSIONS, directory as check_directory, local_path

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

    def __iter__(self):
        return (path for path,_ in self.items())

    def close(self):
        if self.disk is not None:
            self.disk.close()


def inventory(root, stop, detail=False):
    """A broken share is not an empty folder. Never infer removals from partial reads."""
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
                        elif os.path.splitext(entry.name)[1].lower() in EXTENSIONS:
                            # Windows directory listings omit file IDs. Verify them
                            # on occasional deeper passes, not on every SMB listing.
                            info = (os.stat(entry.path, follow_symlinks=False)
                                    if detail and os.name == "nt" else entry.stat(follow_symlinks=False))
                            if stat.S_ISREG(info.st_mode):
                                files[entry.path] = signature(info)
                    except OSError as exc:
                        warning = str(exc)
        except (OSError, ValueError) as exc:
            if directory == root:
                raise
            warning = str(exc)
    return files, warning


def differences(db, root_id, files, stop, retry, warning, updates):
    """Match paths first, then unambiguous moves within this root."""
    changes, identities, missing = [], [], set()
    candidates = {}
    skipped = errors = 0
    rows = db.execute("""SELECT id,path,mtime,size,file_key,absent,manual,date_source,
                         acquired IS NOT NULL current, error IS NOT NULL error, width, cloud_source, sensor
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
            key = (*version, old["file_key"])
            candidates[key] = None if key in candidates else old
        if info is None:
            if not old["absent"]:
                missing.add(old["id"])
            continue
        complete = old["manual"] or old["date_source"] and old["current"]
        if not same or not complete or (retry and not old["width"]):
            updates[path] = info
        elif old["absent"]:
            changes.append((path, info, old))
        elif old["cloud_source"] is None or old["sensor"] is None:
            # Metadata upgrade pass only. The stored version avoids reading the raster again next pass.
            updates[path] = info
        else:
            if old["file_key"] is None:
                identities.append((path, info[2], old["id"]))
            skipped += 1
            errors += old["error"]

    if identities:
        keys = []
        for path, key, identifier in identities:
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

    moves = []
    # The normal case (including first import) streams new files directly.
    # Only signatures of possible moves need a uniqueness count.
    if candidates:
        versions = {item[:2] for item in candidates}
        counts, seen = Counter(), Counter()
        potential = []
        for path, info in files.items():
            if stop.is_set():
                return
            if info[:2] not in versions:
                continue
            if os.name == "nt" and not info[2]:
                try:
                    info = signature(os.stat(path, follow_symlinks=False))
                except OSError as exc:
                    warning = str(exc)
                    continue
            potential.append((path,info))
            counts[info] += 1
            seen[info[:2]] += 1
        for path,info in potential:
            match = candidates.get(info) if counts[info] == 1 else None
            if not match and seen[info[:2]] == 1:
                match = candidates.get((*info[:2], None))
            if match:
                files.pop(path)
                if not warning:
                    moves.append((path,info,match))
    incoming = ((p,v,None) for p,v in chain(updates.items(), files.items()))
    return chain(moves, changes, incoming), missing, skipped, errors, warning


def apply_batch(db, moved, changed, stamp):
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
        self.storage = {}
        from .duplicates import DuplicateJob
        self.duplicates = DuplicateJob(self)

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
            self.closed.set()
            self.duplicates.stop.set()
            for cancel in self.interrupts.values():
                cancel.set()
            self.stop.set()
            threads = [*self.watchers.values(), self.worker, self.duplicates.thread]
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

    def enable(self, identifier, enabled):
        if type(identifier) is not int or identifier <= 0 or type(enabled) is not bool:
            raise ValueError("پوشهٔ معتبر انتخاب کنید.")
        with self.lock:
            with connection(self.database) as db:
                item = db.execute("SELECT path FROM roots WHERE id=?", (identifier,)).fetchone()
                if not item:
                    raise ValueError("پوشهٔ انتخابی پیدا نشد.")
                path = item["path"]
                if enabled:
                    db.execute("DELETE FROM paused_roots WHERE root_id=?", (identifier,))
                else:
                    db.execute("INSERT OR IGNORE INTO paused_roots VALUES(?)", (identifier,))
            if enabled:
                self._watch(Path(path),identifier)
            else:
                if event := self.interrupts.pop(identifier,None):
                    event.set()
                self.watchers.pop(identifier,None)
                if self.state.get("folder")==path and self.state["phase"]=="running":
                    self.stop.set()
                self.offline.discard(path)
                self.active.discard(identifier)
            self.revision += 1
        return {"enabled":enabled}

    def start(self, path):
        root = local_path(path, allow_share=True)
        # Rechecking a saved share must not block Qt while the host is offline.
        with connection(self.database) as db:
            registered = db.execute("SELECT 1 FROM roots WHERE path=?", (str(root),)).fetchone()
        if not registered:
            try:
                root = check_directory(root, allow_share=True).resolve()
            except OSError:
                raise ValueError("پوشه در دسترس نیست. مسیر و اتصال درایو را بررسی کنید.") from None
        with self.lock:
            if self.state["phase"] == "running" or self.closed.is_set():
                raise ValueError("بررسی پوشه دیگری در حال انجام است.")
            with connection(self.database) as db:
                for folder in db.execute("SELECT id,path FROM roots WHERE id>0"):
                    other = Path(folder["path"])
                    if other == root:
                        root = other
                        break
                    if root.is_relative_to(other) or other.is_relative_to(root):
                        raise ValueError("این پوشه با یکی از پوشه‌های ثبت‌شده هم‌پوشانی دارد.")
                added = db.execute("INSERT OR IGNORE INTO roots(path) VALUES(?)", (str(root),))
                root_id = db.execute("SELECT id FROM roots WHERE path=?", (str(root),)).fetchone()[0]
                if db.execute("SELECT 1 FROM paused_roots WHERE root_id=?",(root_id,)).fetchone():
                    raise ValueError("ابتدا در مدیریت پوشه‌ها این پوشه را دوباره وصل کنید.")
                self.revision += added.rowcount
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
                with connection(self.database) as db, rasterio.Env(**OPTIONS):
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
                if manual and stop.is_set():
                    self.update(phase="cancelled")
        return set()

    def scan(self, db, root, root_id, stop, pending, retry):
        manual = pending is None
        stamp = time.time_ns() // 100 * 100  # NTFS cache timestamps use 100 ns units.
        before = check_directory(root, allow_share=True).stat()
        files, warning = inventory(root, stop, detail=manual or retry)
        updates = Inventory()
        try:
            return self.reconcile(db, root, root_id, stop, pending, retry, stamp, before, files, warning, updates)
        finally:
            files.close()
            updates.close()

    def reconcile(self, db, root, root_id, stop, pending, retry, stamp, before, files, warning, updates):
        manual = pending is None
        diff = differences(db, root_id, files, stop, retry, warning, updates)
        if stop.is_set():
            return set(), ""
        changes, missing, skipped, errors, warning = diff
        if not os.path.samestat(before, check_directory(root, allow_share=True).stat()):
            raise OSError("پوشه هنگام بررسی تغییر کرد.")

        dirty = False
        scanned = skipped
        while batch := list(islice(changes, BATCH)):
            changed, moved = [], []
            for path, info, match in batch:
                if stop.is_set():
                    return set(), ""
                scanned += 1
                if match is not None:
                    # Updating just the path keeps the ID, manual point, measurements and favorite.
                    moved.append((path, os.path.basename(path), info[2] or match["file_key"], match))
                    missing.discard(match["id"])
                    errors += match["error"]
                    continue
                try:
                    meta = image_metadata(path, self.atlas)
                    current = os.stat(path, follow_symlinks=False)
                    file_date = datetime.fromtimestamp(current.st_mtime).date().isoformat()
                except (OSError, OverflowError, ValueError) as exc:
                    warning = str(exc)
                    continue
                mtime, size, key = signature(current)
                if (mtime, size) != info[:2] or info[2] and key != info[2]:
                    continue  # Still copying. Retry automatically on the next pass.
                errors += int(bool(meta.get("error")))
                meta.setdefault("date", file_date)
                meta.setdefault("date_source", "mtime")
                changed.append(dict(**meta, name=os.path.basename(path), path=path, size=size,
                                    mtime=mtime, file_key=key, root_id=root_id, seen=stamp))
                if manual and scanned % 10 == 0:
                    self.update(scanned=scanned, skipped=skipped, errors=errors)

            if stop.is_set():
                return set(), ""
            if (changed or moved) and apply_batch(db, moved, changed, stamp):
                dirty = True
                with self.lock:
                    self.revision += 1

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
                    ids = [(i,) for i in removed]
                    db.executemany("UPDATE images SET absent=1 WHERE id=?", ids)
                    db.executemany("DELETE FROM district_images WHERE image_id=?", ids)
                    facets.flush(db)
                db.execute("UPDATE roots SET last_scan=? WHERE id=?", (datetime.now().isoformat(), root_id))
            if removed:
                with self.lock:
                    self.revision += 1
        if manual:
            self.update(scanned=scanned, skipped=skipped, errors=errors, removed=len(removed))
        return missing - removed, warning
