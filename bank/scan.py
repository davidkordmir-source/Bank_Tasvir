import os
import threading
import time
from datetime import datetime
from pathlib import Path

import rasterio

from .catalog import connection, save_images
from .geo import OPTIONS, image_metadata

EXTENSIONS = {".tif", ".tiff", ".btf", ".tf8", ".geotiff"}
BATCH = 128


class Scanner:
    def __init__(self, path, atlas):
        self.database = path
        self.atlas = atlas
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.state = {"phase": "idle"}
        self.worker = None

    def snapshot(self):
        with self.lock:
            return self.state.copy()

    def update(self, **fields):
        with self.lock:
            self.state.update(fields)

    def start(self, path):
        if not path or not Path(path).is_absolute():
            raise ValueError("مسیر کامل یک پوشه را وارد کنید.")
        root = Path(path).resolve()
        if not root.is_dir():
            raise ValueError("پوشه در دسترس نیست. مسیر و اتصال درایو را بررسی کنید.")
        with self.lock:
            if self.state["phase"] == "running":
                raise ValueError("بررسی پوشه دیگری در حال انجام است.")
            with connection(self.database) as db:
                for folder in db.execute("SELECT id,path FROM roots WHERE id>0"):
                    other = Path(folder["path"])
                    if other == root:
                        root = other
                        break
                    if root.is_relative_to(other) or other.is_relative_to(root):
                        raise ValueError("این پوشه با یکی از پوشه‌های ثبت‌شده هم‌پوشانی دارد.")
                db.execute("INSERT OR IGNORE INTO roots(path) VALUES(?)", (str(root),))
                root_id = db.execute("SELECT id FROM roots WHERE path=?", (str(root),)).fetchone()[0]
            self.stop.clear()
            self.state = dict(phase="running", folder=str(root), scanned=0, skipped=0, errors=0,
                              warning="", removed=0, started=time.time_ns())
            self.worker = threading.Thread(target=self.run, args=(root, root_id), daemon=True)
            self.worker.start()

    def run(self, root, root_id):
        try:
            with connection(self.database) as db, rasterio.Env(**OPTIONS):
                self.scan(db, root, root_id)
        except Exception as exc:
            self.update(phase="failed", warning=str(exc))

    def scan(self, db, root, root_id):
        # Commit in batches. File I/O is outside the database write transactions.
        stamp = self.state["started"]
        scanned = skipped = errors = 0
        changed, known = [], []
        warning = ""

        def record_failure(exc):
            nonlocal warning
            warning = str(exc)
            self.update(warning=warning)

        def flush():
            with db:
                if known:
                    db.executemany("UPDATE images SET seen=? WHERE id=?", known)
                if changed:
                    save_images(db, changed)
            known.clear()
            changed.clear()
            self.update(scanned=scanned, skipped=skipped, errors=errors)

        for directory, subfolders, files in os.walk(root, onerror=record_failure):
            if self.stop.is_set():
                break
            if os.name == "nt":
                subfolders[:] = [f for f in subfolders if not os.path.isjunction(os.path.join(directory, f))]
            for filename in files:
                if self.stop.is_set():
                    break
                if os.path.splitext(filename)[1].lower() not in EXTENSIONS:
                    continue
                path = Path(directory, filename)
                try:
                    if path.is_symlink():
                        continue
                    info = path.stat()
                    file_date = datetime.fromtimestamp(info.st_mtime).date().isoformat()
                except (OSError, OverflowError, ValueError) as exc:
                    record_failure(exc)
                    continue
                old = db.execute("SELECT id,mtime,size,error,date_source,acquired,manual FROM images WHERE path=?",
                                 (str(path),)).fetchone()
                # Refresh legacy metadata once, preserving manual points.
                if (old and ((old["date_source"] and old["acquired"] is not None) or old["manual"]) and
                        old["mtime"] == info.st_mtime_ns and old["size"] == info.st_size):
                    known.append((stamp, old["id"]))
                    skipped += 1
                    errors += int(bool(old["error"]))
                else:
                    meta = image_metadata(path, self.atlas)
                    errors += int(bool(meta.get("error")))
                    meta.setdefault("date", file_date)
                    meta.setdefault("date_source", "mtime")
                    changed.append(dict(**meta, name=filename, path=str(path), size=info.st_size,
                                        mtime=info.st_mtime_ns, root_id=root_id, seen=stamp))
                scanned += 1
                if scanned % BATCH == 0:
                    flush()
                elif scanned % 10 == 0:
                    self.update(scanned=scanned, skipped=skipped, errors=errors)
        flush()
        removed = 0
        # A cancelled or partially inaccessible tree cannot establish deletions.
        if self.stop.is_set():
            self.update(phase="cancelled")
            return
        if not warning and root.is_dir():
            with db:
                removed = db.execute("DELETE FROM images WHERE root_id=? AND seen<>?", (root_id, stamp)).rowcount
                db.execute("UPDATE roots SET last_scan=? WHERE id=?", (datetime.now().isoformat(), root_id))
        self.update(phase="done", removed=removed)
