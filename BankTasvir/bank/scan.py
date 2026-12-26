"""One-shot imports and live reconciliation of the same registered folders."""

import os
import stat
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import rasterio

from . import districts
from .catalog import connection, save_images
from .geo import OPTIONS, image_metadata
from .safety import TIFF_EXTENSIONS as EXTENSIONS, directory as check_directory, local_path

BATCH = 128
INTERVAL = 2.0


def signature(info):
    # File IDs can exceed SQLite's signed 64-bit range, especially on Windows.
    key = f"{info.st_dev}:{info.st_ino}" if info.st_ino else ""
    return info.st_mtime_ns, info.st_size, key


def inventory(root, stop, detail=False):
    """A broken share is not an empty folder. Never infer removals from partial reads."""
    pending = [root]
    files = {}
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


def differences(db, root_id, files, stop, retry, warning):
    """Match paths first, then unambiguous moves within this root."""
    changes, identities, missing = [], [], set()
    candidates = {}
    skipped = errors = 0
    rows = db.execute("""SELECT id,path,mtime,size,file_key,absent,manual,date_source,
                         acquired IS NOT NULL current, error IS NOT NULL error, width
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
            changes.append((path, info, None))
        elif old["absent"]:
            changes.append((path, info, old))
        else:
            if old["file_key"] is None:
                identities.append((path, info[2], old["id"]))
            skipped += 1
            errors += old["error"]

    # On a quick Windows pass fetch IDs only for potential moves and legacy rows.
    if os.name == "nt" and candidates:
        for path in list(files):
            if stop.is_set():
                return
            if not files[path][2]:
                try:
                    files[path] = signature(os.stat(path, follow_symlinks=False))
                except OSError as exc:
                    warning = str(exc)
                    del files[path]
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
    counts = Counter(files.values())
    versions = Counter(info[:2] for info in files.values())
    for path, info in files.items():
        match = candidates.get(info) if counts[info] == 1 else None
        if not match and versions[info[:2]] == 1:
            # Pre-upgrade catalogs lack file IDs. Avoid guessing between duplicates.
            match = candidates.get((*info[:2], None))
        # A partial listing can hide an original that was merely copied.
        if not match:
            changes.append((path, info, None))
        elif not warning:
            moves.append((path, info, match))
    return moves + changes, missing, skipped, errors, warning


def apply_batch(db, moved, changed, stamp):
    """Commit without file I/O. Preserve concurrent edits to user-owned fields."""
    with db:
        db.execute("BEGIN IMMEDIATE")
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
                                mtime,size FROM images WHERE path=?""", (row["path"],)).fetchone()
            if old and not row.get("width"):
                # A partially written or temporarily locked file cannot replace
                # good metadata. Leave its old signature so the next pass retries.
                same = (old["mtime"], old["size"]) == (row["mtime"], row["size"])
                if old["width"] or (not old["absent"] and same):
                    continue
            if old and old["manual"]:
                for field in ("manual", "lon", "lat", "west", "east", "south", "north", "country", "region", "iso"):
                    row[field] = old[field]
                row.update(error=None, outline=None)
            ready.append(row)
        if ready:
            save_images(db, ready)
    return bool(moved or ready)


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
        self.offline = set()
        self.revision = 0

    def snapshot(self):
        with self.lock:
            return dict(self.state, revision=self.revision, offline=sorted(self.offline))

    def update(self, **fields):
        with self.lock:
            self.state.update(fields)

    def watch(self):
        """Start immediately on startup, without touching remote paths on the UI thread."""
        with connection(self.database) as db, self.lock:
            self.watching = True
            for row in db.execute("SELECT id,path FROM roots WHERE id>0"):
                self._watch(Path(row["path"]), row["id"])

    def _watch(self, root, root_id, delay=0):
        # A stalled SMB call on one root must not block other drives or shutdown.
        if self.watching and root_id not in self.watchers and not self.closed.is_set():
            self.root_locks.setdefault(root_id, threading.Lock())
            thread = threading.Thread(target=self._loop, args=(root, root_id, delay), daemon=True)
            self.watchers[root_id] = thread
            thread.start()

    def _loop(self, root, root_id, delay):
        pending = set()
        retry_at = time.monotonic() + 30
        while not self.closed.wait(delay):
            started = time.monotonic()
            retry = started >= retry_at
            if retry:
                retry_at = started + 30
            pending = self.run(root, root_id, pending, retry)
            # Back off for large archives and slow network filesystems.
            delay = max(INTERVAL, min(30, time.monotonic() - started))

    def close(self):
        with self.lock:
            self.closed.set()
            self.stop.set()
            threads = [*self.watchers.values(), self.worker]
        deadline = time.monotonic() + 1
        for thread in threads:
            if thread:
                thread.join(max(0, deadline - time.monotonic()))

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
                self.revision += added.rowcount
            self.stop.clear()
            self.state = dict(phase="running", folder=str(root), scanned=0, skipped=0, errors=0,
                              warning="", removed=0, started=time.time_ns())
            self.root_locks.setdefault(root_id, threading.Lock())
            self.worker = threading.Thread(target=self.run, args=(root, root_id), daemon=True)
            self.worker.start()
            self._watch(root, root_id, INTERVAL)

    def run(self, root, root_id, pending=None, retry=False):
        # Keep manual status and cancellation independent of silent live checks.
        manual = pending is None
        stop = self.stop if manual else self.closed
        with self.root_locks[root_id]:
            try:
                if stop.is_set():
                    return set()
                with connection(self.database) as db, rasterio.Env(**OPTIONS):
                    missing, warning = self.scan(db, root, root_id, stop, pending, retry)
                if not stop.is_set():
                    with self.lock:
                        if warning:
                            self.offline.add(str(root))
                        else:
                            self.offline.discard(str(root))
                        if manual:
                            self.state.update(phase="done", warning=warning)
                    return missing
            except Exception as exc:
                with self.lock:
                    self.offline.add(str(root))
                    if manual:
                        self.state.update(phase="failed", warning=str(exc))
            finally:
                if manual and stop.is_set():
                    self.update(phase="cancelled")
        return set()

    def scan(self, db, root, root_id, stop, pending, retry):
        manual = pending is None
        stamp = time.time_ns() // 100 * 100  # NTFS cache timestamps use 100 ns units.
        before = check_directory(root, allow_share=True).stat()
        files, warning = inventory(root, stop, detail=manual or retry)
        diff = differences(db, root_id, files, stop, retry, warning)
        if stop.is_set():
            return set(), ""
        changes, missing, skipped, errors, warning = diff
        if not os.path.samestat(before, check_directory(root, allow_share=True).stat()):
            raise OSError("پوشه هنگام بررسی تغییر کرد.")

        dirty = False
        scanned = skipped
        for offset in range(0, len(changes), BATCH):
            changed, moved = [], []
            for path, info, match in changes[offset:offset+BATCH]:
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
                db.execute("UPDATE roots SET last_scan=? WHERE id=?", (datetime.now().isoformat(), root_id))
            if removed:
                with self.lock:
                    self.revision += 1
        if manual:
            self.update(scanned=scanned, skipped=skipped, errors=errors, removed=len(removed))
        return missing - removed, warning
