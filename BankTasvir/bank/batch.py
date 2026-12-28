"""One local, durable, cooperative raster queue per application profile.

The queue lives outside the catalog backup. No restored or interrupted work
runs without an explicit resume. Inputs are immutable version snapshots, not
paths from a request. Partial outputs are private and never replace files.
"""
from contextlib import ExitStack, contextmanager
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time

import numpy as np
import rasterio
from rasterio.windows import Window

from . import calculator, catalog, studio, provenance, duplicates
from .safety import directory, local_output, open_raster, regular_file


LIMIT = 2000
TILE = 256
RESERVE = 64*1024**2
BAD = "درخواست صف پردازش معتبر نیست."
STALE = "کاتالوگ عوض شده است. این کار را از تصاویر فعلی دوباره بسازید."
COLUMNS = "id,name,path,mtime,size,file_key,root_id"
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL UNIQUE, generation TEXT NOT NULL,
 phase TEXT NOT NULL, formula TEXT NOT NULL, format TEXT NOT NULL,
 total INTEGER NOT NULL, done INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS items(
 job INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
 n INTEGER NOT NULL, image_id INTEGER NOT NULL, name TEXT NOT NULL,
 path TEXT NOT NULL,mtime INTEGER,size INTEGER,file_key TEXT,root_id INTEGER NOT NULL,
 result TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', PRIMARY KEY(job,n)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS waiting ON items(job,n) WHERE result='' AND error='';
"""


class Interrupted(Exception):
    """The next invocation restarts the unfinished file from the beginning."""


def generation(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='profile_state'").fetchone():
        row = db.execute("SELECT v FROM profile_state WHERE k='generation'").fetchone()
        if row:
            return str(row[0])
    # Isolated fixtures may use SCHEMA without catalog.initialize().
    path = db.execute("PRAGMA database_list").fetchone()[2]
    stat = Path(path).stat()
    return f"{stat.st_dev}:{stat.st_ino}"


def destinations(db,folder):
    for (name,) in db.execute("SELECT path FROM roots WHERE id>0"):
        root = Path(name)
        if folder.is_relative_to(root) or root.is_relative_to(folder):
            raise ValueError("پوشهٔ خروجی پردازش باید بیرون از پوشه‌های متصل باشد.")


def snapshot(database,folder,body):
    """Resolve the smart set at submission, never by rereading it on resume."""
    if body.get("format") not in ("tif","json"):
        raise ValueError(BAD)
    expression = calculator.Formula(body.get("formula"))
    ids,collection = body.get("ids"),body.get("collection")
    if (ids is None)==(collection is None):
        raise ValueError(BAD)
    with catalog.connection(database) as db:
        db.execute("BEGIN")
        destinations(db,folder)
        version = generation(db)
        if ids is not None:
            if not isinstance(ids,list) or not 1<=len(ids)<=LIMIT:
                raise ValueError("بین یک تا ۲۰۰۰ تصویر انتخاب کنید.")
            if any(type(i) is not int or not 1<=i<2**63 for i in ids):
                raise ValueError(BAD)
            ids = list(dict.fromkeys(ids))
            rows = []
            for start in range(0,len(ids),300):
                group = ids[start:start+300]
                keys = ",".join("?"*len(group))
                rows.extend(db.execute(f"SELECT {COLUMNS} FROM images WHERE id IN ({keys}) AND {studio.ACTIVE}",group))
            if len(rows)!=len(ids):
                raise ValueError(calculator.CHANGED)
            by_id = {row["id"]:row for row in rows}
            rows = [by_id[i] for i in ids]
        else:
            if type(collection) is not int or not 1<=collection<2**63:
                raise ValueError(BAD)
            row = db.execute("SELECT filters FROM smart_sets WHERE id=?",(collection,)).fetchone()
            if not row:
                raise ValueError("مجموعهٔ هوشمند یافت نشد.")
            filters = json.loads(row[0])
            if key := filters.get("project"):
                identifier = int(key.split(":")[1])
                row = db.execute("SELECT signature FROM districts WHERE id=?",(identifier,)).fetchone()
                if not row:
                    raise ValueError("منطقهٔ این مجموعه حذف شده است.")
                filters["project"] = f"district:{identifier}:{row[0]}"
            filters = studio.filters(db,filters)
            if filters.get("project"):
                filters.pop("bbox",None)  # Match the saved district view.
            where,args = catalog.criteria(filters)
            rows = db.execute(f"SELECT {COLUMNS} FROM images WHERE {where} LIMIT ?",(*args,LIMIT+1)).fetchall()
            if not rows:
                raise ValueError("مجموعهٔ انتخابی تصویر فعالی ندارد.")
            if len(rows)>LIMIT:
                raise ValueError("مجموعه بیش از ۲۰۰۰ تصویر دارد. فیلترها را محدودتر کنید.")
    return version,expression.text,rows


def verify(db,job,item):
    if generation(db)!=job["generation"]:
        raise ValueError(STALE)
    row = calculator.active(db,item["image_id"])
    if not calculator.same(item,row):
        raise ValueError(calculator.CHANGED)
    return row


class Stats:
    """Merge per-tile means and variances without accumulating pixels."""
    def __init__(self):
        self.n = 0
        self.low,self.high = math.inf,-math.inf
        self.mean = self.m2 = 0.

    def add(self,values):
        sample = values[np.isfinite(values)]
        if not sample.size:
            return
        n = sample.size
        mean = float(sample.mean())
        delta = mean-self.mean
        self.low = min(self.low,float(sample.min()))
        self.high = max(self.high,float(sample.max()))
        self.m2 += float(sample.var())*n + delta*delta*(self.n*n/(self.n+n))
        self.mean += delta*(n/(self.n+n))
        self.n += n
        if not math.isfinite(self.m2) or not math.isfinite(self.mean):
            raise ValueError("دامنهٔ اعداد برای محاسبهٔ آمار بسیار بزرگ است.")

    def result(self):
        if not self.n:
            raise ValueError("برای این فرمول پیکسل معتبری پیدا نشد.")
        return dict(valid=self.n,min=self.low,max=self.high,mean=self.mean,stddev=math.sqrt(self.m2/self.n))


def render(row,formula,fmt,target,progress):
    """Write a single temporary result in original-grid tiles using bounded memory."""
    expr = calculator.Formula(formula)
    if fmt not in ("tif","json"):
        raise ValueError(BAD)
    with ExitStack() as stack:
        path,stamp = calculator.source_version(row)
        ds = stack.enter_context(open_raster(path,sidecars=True))
        expr.check(ds)
        count = ds.width*ds.height
        if count>2**32:
            raise ValueError("برای هر فایل حداکثر ۴٬۲۹۴٬۹۶۷٬۲۹۶ پیکسل مجاز است.")
        writer = None
        if fmt=="tif":
            if (row["geo_state"]!="native" or not ds.crs or ds.transform.is_identity
                    or not ds.transform.determinant):
                raise ValueError("خروجی GeoTIFF به مختصات معتبر داخل فایل نیاز دارد.")
            if shutil.disk_usage(target.parent).free < RESERVE+count*4:
                raise ValueError("فضای کافی برای خروجی این فایل موجود نیست.")
            writer = stack.enter_context(rasterio.open(
                target,"w",driver="GTiff",width=ds.width,height=ds.height,count=1,
                dtype="float32",nodata=np.nan,crs=ds.crs,transform=ds.transform,tiled=True,
                blockxsize=TILE,blockysize=TILE,compress="deflate",BIGTIFF="IF_SAFER"))
            writer.set_band_description(1,formula)
            writer.update_tags(FORMULA=formula,SOURCE_CATALOG_ID=str(row["id"]),
                               SOURCE_BASENAME=row["name"],SAMPLE_KIND="raw")
            if row["acquired"]:
                writer.update_tags(DATE_ACQUIRED=row["acquired"])
        stats = Stats()
        total = math.ceil(ds.width/TILE)*math.ceil(ds.height/TILE)
        completed = 0
        for y in range(0,ds.height,TILE):
            for x in range(0,ds.width,TILE):
                progress(completed/total)
                window = Window(x,y,min(TILE,ds.width-x),min(TILE,ds.height-y))
                values = expr.read(ds,window)
                if writer:
                    if np.any(np.abs(values)>np.finfo("float32").max):
                        raise ValueError("نتیجه از دامنهٔ Float32 بزرگ‌تر است.")
                    writer.write(values.astype("float32"),1,window=window)
                    if completed%128==0 and shutil.disk_usage(target.parent).free<RESERVE:
                        raise ValueError("فضای آزاد دیسک کافی نیست.")
                stats.add(values)
                completed += 1
        result = stats.result()
        if not writer:
            data = dict(result,source=row["name"],id=row["id"],formula=formula,
                        width=ds.width,height=ds.height,nodata=count-stats.n,samples="raw")
            with target.open("x",encoding="utf-8") as f:
                json.dump(data,f,ensure_ascii=False,allow_nan=False,indent=2)
    progress(1.)
    if calculator.source_version(row)[1]!=stamp:
        raise ValueError(calculator.CHANGED)


def subfolder(base,token):
    if not isinstance(token,str) or not re.fullmatch("[0-9a-f]{24}",token):
        raise ValueError(BAD)
    return base/("run-"+token)


def publish(source,destination):
    """Atomic no-replace publish, even when a previous run was interrupted."""
    regular_file(source)
    local_output(destination)
    if os.name=="nt":
        os.rename(source,destination)  # Windows forbids overwriting in rename().
    else:
        os.link(source,destination,follow_symlinks=False)


class Queue:
    def __init__(self,database):
        self.database = database
        base = Path(database).absolute().parent
        self.path = base/"batch.sqlite"
        self.directory = base/"Exports"
        self.lock = threading.RLock()
        self.thread = self.guard = None
        self.interrupt = threading.Event()
        self.current = None
        self.ready = self.closed = False
        self.error = ""

    @contextmanager
    def ownership(self):
        # The web and desktop processes can share a catalog. Only one may
        # advance the queue or mark abandoned jobs paused. An independent
        # SQLite reservation survives thread switches and dies with the OS
        # process, without blocking catalog scans or holding the queue DB.
        if self.guard is None:
            path = local_output(self.path.parent/".batch-session")
            for suffix in ("-journal","-wal","-shm"):
                local_output(Path(str(path)+suffix))
            guard = sqlite3.connect(path,timeout=0,check_same_thread=False)
            try:
                guard.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                guard.close()
                raise ValueError("صف در پنجرهٔ دیگری فعال است یا قفل آن در دسترس نیست.") from exc
            self.guard = guard
        try:
            yield
        finally:
            if self.thread is None:
                self.retire()

    def retire(self):
        self.thread = None
        if self.guard is not None:
            self.guard.close()
            self.guard = None

    def init(self,db):
        if not self.ready:
            db.executescript(SCHEMA)
            self.ready = True
        if self.thread is None:
            # Never start unattended writes after restart or catalog restore.
            db.execute("UPDATE jobs SET phase='paused' WHERE phase IN ('running','queued')")
            db.commit()

    def close(self):
        with self.lock:
            self.closed = True
            self.interrupt.set()
            if self.guard is not None:
                try:
                    with catalog.connection(self.path) as db:
                        db.execute("UPDATE jobs SET phase='paused' WHERE phase IN ('running','queued')")
                except (sqlite3.Error,OSError,ValueError):
                    pass  # Reopening an interrupted queue also marks it paused.
            thread = self.thread
        if thread:
            thread.join(1)

    def start(self,db,submitted,fmt):
        version,formula,rows = submitted
        if db.execute("SELECT count(*) FROM jobs").fetchone()[0]>=50:
            raise ValueError("صف پر است. سابقهٔ پردازش‌های پایان‌یافته را پاک کنید.")
        directory(self.directory.parent)
        self.directory.mkdir(mode=0o700,exist_ok=True)
        directory(self.directory)
        token = secrets.token_hex(12)
        subfolder(self.directory,token).mkdir(mode=0o700)
        job = db.execute("""INSERT INTO jobs(token,generation,phase,formula,format,total)
                       VALUES(?,?,'queued',?,?,?)""",(token,version,formula,fmt,len(rows))).lastrowid
        db.executemany("""INSERT INTO items(job,n,image_id,name,path,mtime,size,file_key,root_id)
                      VALUES(?,?,?,?,?,?,?,?,?)""",((job,i,*row) for i,row in enumerate(rows)))

    def control(self,db,action,identifier):
        if type(identifier) is not int or not 1<=identifier<2**63:
            raise ValueError(BAD)
        row = db.execute("SELECT phase,generation FROM jobs WHERE id=?",(identifier,)).fetchone()
        if not row:
            raise ValueError(BAD)
        if action=="resume" and row["phase"]=="paused":
            with catalog.connection(self.database) as source:
                if generation(source)!=row["generation"]:
                    raise ValueError(STALE)
            db.execute("UPDATE jobs SET phase='queued' WHERE id=?",(identifier,))
        elif action in ("pause","cancel") and row["phase"] in ("running","queued","paused"):
            if self.current and self.current[0]==identifier:
                self.interrupt.set()
            db.execute("UPDATE jobs SET phase=? WHERE id=?",
                       ("paused" if action=="pause" else "cancelled",identifier))

    def status(self,db):
        jobs = []
        for record in db.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 50"):
            row = dict(record)
            row["output"] = str(subfolder(self.directory,row.pop("token")))
            row.pop("generation")
            row["current"] = ""
            fraction = 0.
            if self.current and row["id"]==self.current[0] and row["phase"]=="running":
                _,row["current"],fraction = self.current
            row["progress"] = round(100*(row["done"]+row["failed"]+fraction)/row["total"],2)
            jobs.append(row)
        return dict(directory=str(self.directory),jobs=jobs,error=self.error)

    def request(self,body):
        action = body.get("action")
        submitted = snapshot(self.database,self.directory,body) if action=="start" else None
        with self.lock,self.ownership():
            if self.closed:
                raise ValueError("صف بسته شده است.")
            with catalog.connection(self.path) as db:
                self.init(db)
                if action=="start":
                    self.start(db,submitted,body["format"])
                elif action=="clear":
                    db.execute("DELETE FROM jobs WHERE phase IN ('cancelled','done','failed')")
                elif action in ("pause","cancel","resume"):
                    self.control(db,action,body.get("id"))
                elif action!="status":
                    raise ValueError(BAD)
                result = self.status(db)
            if action in ("start","resume") and self.thread is None:
                self.error = ""
                self.thread = threading.Thread(target=self.worker,daemon=True)
                try:
                    self.thread.start()
                except RuntimeError:
                    self.retire()
                    raise
            return result

    def worker(self):
        while True:
            try:
                with self.lock:
                    if self.closed:
                        self.retire()
                        return
                    with catalog.connection(self.path) as db:
                        row = db.execute("""SELECT * FROM jobs WHERE phase IN ('queued','running')
                                         ORDER BY id LIMIT 1""").fetchone()
                        if not row:
                            self.retire()
                            return
                        job = dict(row)
                        next_item = db.execute("""SELECT * FROM items WHERE job=? AND result=''
                                      AND error='' ORDER BY n LIMIT 1""",(job["id"],)).fetchone()
                        if not next_item:
                            db.execute("UPDATE jobs SET phase=? WHERE id=?",
                                       ("failed" if job["failed"] else "done",job["id"]))
                            continue
                        item = dict(next_item)
                        db.execute("UPDATE jobs SET phase='running' WHERE id=?",(job["id"],))
                    self.interrupt = threading.Event()
                    self.current = (job["id"],item["name"],0.)
                receipt = provenance.Receipt(self.database, "batch", dict(job, ids=[item["image_id"]]))
                receipt.inputs[0]["name"] = provenance.leaf(item["name"])
                phase = "failed"
                try:
                    self.process(job, item, receipt)
                    phase = "done"
                except Interrupted:
                    with catalog.connection(self.path) as db:
                        state = db.execute("SELECT phase FROM jobs WHERE id=?", (job["id"],)).fetchone()
                        phase = "cancelled" if not state or state[0] == "cancelled" else "paused"
                except Exception as exc:
                    self.finish(job,item,error=str(exc)[:300] or "پردازش تصویر ممکن نشد.")
                finally:
                    warning = receipt.finish(phase)
                    with self.lock:
                        if warning:
                            self.error = warning
                        self.current = None
            except Exception:
                with self.lock:
                    self.retire()
                    self.error = "صف پردازش متوقف شد. سلامت پایگاه داده و فضای دیسک را بررسی کنید."
                return

    def process(self,job,item,receipt):
        folder = directory(subfolder(self.directory,job["token"]))
        previous = time.monotonic()
        with catalog.connection(self.database) as db:
            destinations(db,self.directory)
            row = verify(db,job,item)

            def checkpoint(progress):
                nonlocal previous
                if self.interrupt.is_set():
                    raise Interrupted
                self.current = (job["id"],item["name"],progress)
                if time.monotonic()-previous>.5:
                    verify(db,job,item)
                    previous = time.monotonic()

            with tempfile.TemporaryDirectory(prefix=".work-",dir=folder) as temp:
                staging = directory(Path(temp))/"output.part"
                # Reuse a catalog SHA when present. Avoid a second full pass over
                # multi-GB inputs otherwise. Unknown digests remain explicitly null.
                sha = provenance.digest(row["digest"])
                if not sha and row["size"] <= 64 * 1024**2:
                    sha = duplicates.digest(row, self.interrupt)
                receipt.inputs[0]["sha256"] = sha
                checkpoint(0.)
                render(row,job["formula"],job["format"],staging,checkpoint)
                from .orthophoto import checksum
                sha = checksum(staging, lambda: checkpoint(1.))
                # Serialize only the final check and atomic commit against
                # source disconnects. All raster reads run outside this lock.
                db.execute("BEGIN IMMEDIATE")
                verify(db,job,item)
                destinations(db,self.directory)
                name = self.finish(job,item,staging=staging)
                if not name:
                    raise Interrupted
                receipt.folder = folder.name
                receipt.output(name, sha)

    def finish(self,job,item,*,staging=None,error=""):
        with self.lock:
            if self.interrupt.is_set():
                return
            result = ""
            if staging:
                folder = directory(subfolder(self.directory,job["token"]))
                stem = re.sub(r"[^\w-]", "_", Path(item["name"]).stem)[:32]
                result = f"{item['n']+1:04d}-{item['image_id']}-{stem}.{job['format']}"
                publish(staging,folder/result)
            with catalog.connection(self.path) as db:
                db.execute("UPDATE items SET result=?,error=? WHERE job=? AND n=?",
                           (result,error,job["id"],item["n"]))
                if error:
                    db.execute("UPDATE jobs SET failed=failed+1,error=? WHERE id=?",
                               (item["name"]+" • "+error,job["id"]))
                else:
                    db.execute("UPDATE jobs SET done=done+1 WHERE id=?",(job["id"],))
            self.current = None
            return result
