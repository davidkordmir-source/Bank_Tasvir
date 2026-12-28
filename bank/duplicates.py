"""Explicit, cancellable full-file comparison. No source is ever modified."""
import hashlib
import os
import sqlite3
import threading

from .catalog import connection
from .facets import LIVE, ACTIVE
from .safety import IMAGE_EXTENSIONS, regular_file


def matches(row, info):
    return (info.st_mtime_ns == row["mtime"] and info.st_size == row["size"]
            and (not row["file_key"] or row["file_key"] == f"{info.st_dev}:{info.st_ino}"))


def checked_path(row):
    path = regular_file(row["path"], allow_share=True, suffixes=IMAGE_EXTENSIONS)
    if not matches(row, path.stat()):
        raise ValueError("تصویر تغییر کرده است. منتظر همگام‌سازی بمانید.")
    return path


def digest(row, stop):
    path = checked_path(row)
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        if not matches(row, os.fstat(stream.fileno())):
            raise ValueError
        remaining = row["size"]
        while remaining:
            if stop.is_set():
                return None
            block = stream.read(min(remaining, 1024**2))
            if not block:
                raise ValueError
            checksum.update(block)
            remaining -= len(block)
        if not matches(row, os.fstat(stream.fileno())) or not matches(row, path.stat()):
            raise ValueError
    return checksum.hexdigest()


class DuplicateJob:
    def __init__(self, scanner):
        self.scanner = scanner
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.checked = self.errors = 0

    def snapshot(self):
        with self.lock:
            return dict(running=bool(self.thread and self.thread.is_alive()),
                        checked=self.checked, errors=self.errors)

    def start(self):
        with self.lock:
            if self.scanner.closed.is_set() or self.thread and self.thread.is_alive():
                return
            self.stop.clear()
            self.checked = self.errors = 0
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

    def run(self):
        try:
            with connection(self.scanner.database) as db:
                last = 0
                ceiling = db.execute("SELECT max(id) FROM images").fetchone()[0] or 0
                db.set_progress_handler(self.stop.is_set, 5000)
                while last < ceiling and not self.stop.is_set():
                    # Advance through the catalog once. Each probe uses the
                    # size index, even when a million distinct sizes exist.
                    rows = db.execute(f"""SELECT id,path,size,mtime,file_key,root_id FROM images AS a
                        WHERE id>? AND id<=? AND {LIVE} AND {ACTIVE} AND digest IS NULL AND EXISTS(
                            SELECT 1 FROM images AS b INDEXED BY same_size
                            WHERE b.size=a.size AND b.id!=a.id AND {LIVE} AND {ACTIVE})
                        ORDER BY id LIMIT 32""",(last,ceiling)).fetchall()
                    if not rows:
                        break
                    ready = []
                    for row in rows:
                        if self.stop.is_set():
                            break
                        last = row["id"]
                        if db.execute("SELECT 1 FROM paused_roots WHERE root_id=?", (row["root_id"],)).fetchone():
                            continue
                        try:
                            value = digest(row, self.stop)
                            if value:
                                ready.append((value,last,row["mtime"],row["size"],row["file_key"],row["path"]))
                        except (ValueError, OSError):
                            self.errors += 1
                        self.checked += 1
                    with db:
                        db.executemany(f"""UPDATE images SET digest=? WHERE id=? AND mtime=? AND size=?
                            AND file_key IS ? AND path=? AND {LIVE} AND {ACTIVE}""", ready)
        except sqlite3.Error:
            if not self.stop.is_set():
                self.errors += 1
        finally:
            self.scanner.notify()
