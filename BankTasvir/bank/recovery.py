"""Portable catalog snapshots. The local profile is the only writable destination."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import threading

from .safety import directory, local_output, local_path, regular_file

HEADER = 2048
MAGIC = b"BankTasvir Catalog 1\n"
BLOCK = 1024**2
BAD = "ساختار یا جمع کنترلی پشتیبان معتبر نیست."
FORMAT_ERROR = "پشتیبان با ساختار این نسخهٔ برنامه سازگار نیست."
ID = re.compile(r"[0-9a-f]{32}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS profile_state(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS panel_layouts(
    kind TEXT NOT NULL, name TEXT NOT NULL, config TEXT NOT NULL,
    PRIMARY KEY(kind,name)
) WITHOUT ROWID;
"""


def layouts(db,kind,body=None):
    if body is None:
        return {"layouts":[dict(r) for r in db.execute(
            "SELECT name,config FROM panel_layouts WHERE kind=? ORDER BY name",(kind,))]}
    items = body["layouts"]
    if not isinstance(items,list) or len(items)>10:
        raise ValueError("تا ده چیدمان را می‌توانید ذخیره کنید.")
    checked = {}
    for entry in items:
        name,config = entry["name"],entry["config"]
        if not (isinstance(name,str) and 1<=len(name.strip())<=60 and isinstance(config,str)
                and len(config)<=(2048 if kind=="web" else 65536) and "\0" not in name+config
                and name.strip() not in checked):
            raise ValueError("نام یا محتوای چیدمان معتبر نیست.")
        if kind=="web":
            json.loads(config)
        checked[name.strip()] = config
    db.execute("DELETE FROM panel_layouts WHERE kind=?",(kind,))
    db.executemany("INSERT INTO panel_layouts VALUES(?,?,?)",((kind,n,c) for n,c in checked.items()))
    return {"ok":True}


def atomic_json(path, data):
    path = local_output(path)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        temp = Path(out.name)
        out.write(json.dumps(data).encode())
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path):
    try:
        with regular_file(path).open("rb") as f:
            encoded = f.read(4097)
            if len(encoded)>4096:
                raise ValueError(BAD)
            data = json.loads(encoded)
            if not isinstance(data,dict):
                raise ValueError(BAD)
            return data
    except FileNotFoundError:
        return {}


def base_folder(database):
    folder = Path(database).absolute().parent/"Backups"
    directory(folder.parent)
    folder.mkdir(exist_ok=True)
    return directory(folder)


def location(folder,identifier):
    if not isinstance(identifier,str) or not ID.fullmatch(identifier):
        raise ValueError(BAD)
    return local_output(folder/(identifier+".btcatalog"))


def header(stream, identifier):
    block = stream.read(HEADER)
    if len(block)!=HEADER or not block.startswith(MAGIC):
        raise ValueError(BAD)
    data = json.loads(block[len(MAGIC):].rstrip(b"\0"))
    size = os.fstat(stream.fileno()).st_size
    if not (isinstance(data,dict) and data.get("id")==identifier and
            isinstance(data.get("name"),str) and 1<=len(data["name"])<=100 and
            isinstance(data.get("date"),str) and len(data["date"])==19 and
            isinstance(data.get("sha256"),str) and re.fullmatch("[a-f0-9]{64}",data["sha256"])
            and data.get("size")==size and size>HEADER):
        raise ValueError(BAD)
    datetime.fromisoformat(data["date"])
    return data


def listing(folder):
    results = []
    invalid = 0
    for path in directory(folder).glob("*.btcatalog"):
        try:
            with regular_file(location(folder,path.stem)).open("rb") as src:
                results.append(header(src,path.stem))
        except (OSError,ValueError,TypeError,OverflowError,RecursionError):
            invalid += 1
    return sorted(results,key=lambda r:r["date"],reverse=True), invalid


def progress(_):
    pass


def stream_copy(src,dest,length,update):
    h = hashlib.sha256()
    done = 0
    while done<length:
        chunk = src.read(min(BLOCK,length-done))
        if not chunk:
            raise ValueError(BAD)
        dest.write(chunk)
        h.update(chunk)
        done += len(chunk)
        update(done/length)
    return h.hexdigest()


def snapshot(database,folder,name,update=progress):
    from . import catalog
    identifier = secrets.token_hex(16)
    destination = location(folder,identifier)
    # A read transaction pins a consistent WAL end mark. Continuous indexing
    # cannot restart the backup from page one on every committed batch.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        raw = Path(tmp)/"copy.sqlite"
        packed = Path(tmp)/"archive"
        with catalog.connection(database) as db, catalog.connection(raw) as out:
            db.execute("BEGIN")
            db.execute("SELECT id FROM roots LIMIT 1").fetchone()
            db.backup(out,pages=512,progress=lambda _,left,n:update(55*(n-left)/max(1,n)))
            out.execute("PRAGMA journal_mode=DELETE")
        with raw.open("rb") as src, packed.open("xb") as dest:
            length = raw.stat().st_size
            dest.write(b"\0"*HEADER)
            digest = stream_copy(src,dest,length,lambda x:update(55+44*x))
            meta = dict(id=identifier,name=name,size=length+HEADER,sha256=digest,
                        date=datetime.now().isoformat(timespec="seconds"))
            data = MAGIC+json.dumps(meta,ensure_ascii=False).encode()
            if len(data)>HEADER:
                raise ValueError(BAD)
            dest.seek(0)
            dest.write(data)
            dest.flush()
            os.fsync(dest.fileno())
        update(99)
        os.replace(packed,destination)
    return meta


def schema(db):
    result = {}
    for kind,name,sql in db.execute("SELECT type,name,sql FROM sqlite_schema WHERE sql IS NOT NULL"):
        value = " ".join(sql.split())
        if kind=="table" and name=="images":
            # SQLite appends ALTERed columns at the end on upgraded profiles.
            start,_,body = value.partition("(")
            value = (start.strip(),sorted(c.strip() for c in body[:-1].split(",")))
        result[(kind,name)] = value
    return result


def check_paths(db,update):
    """Validate path relationships lexically, without touching any restored share."""
    roots = {}
    paths = set()
    for identifier,raw in db.execute("SELECT id,path FROM roots WHERE id!=0 ORDER BY id"):
        root = local_path(raw,allow_share=True)
        if identifier<1 or root in paths:
            raise ValueError(BAD)
        roots[identifier] = root
        paths.add(root)
    # Enforce the same disjoint roots as Scanner.connect_many, regardless
    # of insertion order or a source being paused in the snapshot.
    if any(parent in paths for root in paths for parent in root.parents):
        raise ValueError(BAD)
    # Apply the source index per root. Check containment in SQLite for the
    # common case, then use platform-aware rules for unusual/legacy spellings.
    for identifier,root in roots.items():
        prefix = os.path.join(str(root),"")
        for (value,) in db.execute("""SELECT path FROM images WHERE root_id=? AND
                (substr(path,1,length(?))!=? OR instr(path,'..') OR instr(path,char(0)) OR path=?)""",
                (identifier,prefix,prefix,str(root))):
            path = local_path(value,allow_share=True)
            if path==root or not path.is_relative_to(root):
                raise ValueError(BAD)
    update(94)
    for (value,) in db.execute("SELECT path FROM images WHERE root_id=0"):
        if not re.fullmatch(r"sample:[0-9]+",value):
            raise ValueError(BAD)
    for row in db.execute("SELECT kind,config FROM panel_layouts"):
        if row["kind"] not in ("web","native") or not isinstance(row["config"],str) or len(row["config"])>65536:
            raise ValueError(BAD)


def verify(db,update):
    from . import catalog
    db.execute("PRAGMA trusted_schema=OFF")
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,64*BLOCK)
    with catalog.connection(":memory:") as template:
        template.executescript(catalog.SCHEMA)
        current = schema(db)
        if current != schema(template):
            # Also accept the exact published 0.19/0.20 and 0.18.1 schemas.
            # Restored roots are paused before the additive migration.
            import hashlib
            import json
            fingerprint = hashlib.sha256(json.dumps(sorted(current.items()), sort_keys=True).encode()).hexdigest()
            with catalog.connection(":memory:") as previous:
                previous.executescript(catalog.PREVIOUS_SCHEMA)
                compatible = current == schema(previous)
            if not compatible and fingerprint != "ece6d5ff7f68804f09bcf075b0266a1f0ee7b6ef6250920138b72ce8c3c014b5":
                raise ValueError(FORMAT_ERROR)
    # No imported triggers, views or extensions. The known RTree tables are
    # required by the catalog triggers when writing paused sources below.
    db.execute("PRAGMA trusted_schema=ON")
    db.set_progress_handler(lambda: (update(88),0)[1],100000)
    try:
        if (db.execute("PRAGMA quick_check(1)").fetchone()[0]!="ok" or
                db.execute("PRAGMA foreign_key_check").fetchone() or
                db.execute("SELECT rtreecheck('footprints'),rtreecheck('district_bounds')").fetchone()[:]!=("ok","ok")):
            raise ValueError(BAD)
    finally:
        db.set_progress_handler(None,0)
    db.set_progress_handler(lambda: (update(94),0)[1],100000)
    try:
        check_paths(db,update)
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='work_projects'").fetchone():
            from . import project_file
            try:
                project_file.check_catalog(db)
            except (ValueError, KeyError, TypeError, RecursionError, AttributeError, OverflowError):
                raise ValueError(BAD) from None
    finally:
        db.set_progress_handler(None,0)
    update(96)


def unpack(folder,identifier,raw,update=progress):
    from . import catalog
    with regular_file(location(folder,identifier)).open("rb") as src, raw.open("xb") as dst:
        meta = header(src,identifier)
        digest = stream_copy(src,dst,meta["size"]-HEADER,lambda x:update(x*82))
        if digest!=meta["sha256"] or src.read(1):
            raise ValueError(BAD)
    with catalog.connection(raw) as db:
        verify(db,update)
    return digest


def lease(database,exclusive=False,*,scan_root=None):
    """Separate reader lock survives the scanner lifetime, never pinning the catalog WAL."""
    name = ".catalog-session" if scan_root is None else f".scan-{int(scan_root)}"
    path = local_output(Path(database).absolute().parent/name)
    for suffix in ("-journal","-wal","-shm"):
        local_output(Path(str(path)+suffix))
    guard = sqlite3.connect(path,timeout=1 if scan_root is None else .05,check_same_thread=False)
    try:
        guard.execute("BEGIN EXCLUSIVE" if exclusive else "BEGIN")
        guard.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        return guard
    except Exception:
        guard.close()
        raise


def apply_pending(database):
    """Only before opening the workspace. SQLite's backup API commits or rolls back atomically."""
    from . import catalog
    if str(database)==":memory:":
        return
    root = Path(database).absolute().parent
    request = root/"restore.json"
    if not local_output(request).exists():
        return
    guard = lease(database,True)
    try:
        data = read_json(request)
        folder = base_folder(database)
        identifier = data["id"]
        token = data["token"]
        previous = False
        if local_output(Path(database).absolute()).exists():
            with catalog.connection(database) as old:
                if old.execute("SELECT 1 FROM sqlite_schema WHERE name='profile_state'").fetchone():
                    if old.execute("SELECT 1 FROM profile_state WHERE k='generation' AND v=?",(token,)).fetchone():
                        request.unlink()
                        return
                previous = True
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            raw = Path(tmp)/"verified.sqlite"
            if unpack(folder,identifier,raw)!=data["sha256"]:
                raise ValueError(BAD)
            if previous:
                snapshot(database,folder,"نسخهٔ ایمنی پیش از بازیابی")
            with catalog.connection(raw) as src:
                with src:
                    src.execute("INSERT OR IGNORE INTO paused_roots SELECT id FROM roots WHERE id>0")
                    src.execute("INSERT OR REPLACE INTO profile_state VALUES('generation',?)",(token,))
                    src.execute("DELETE FROM scan_work")
                    src.execute("DELETE FROM scan_progress")
                with catalog.connection(database) as dest:
                    src.backup(dest,pages=1024)
        request.unlink()
        atomic_json(root/"last-restore.json",{"phase":"done","message":"کاتالوگ بازیابی شد. پوشه‌های مورد اعتماد را دوباره وصل کنید."})
    except (OSError,sqlite3.Error,ValueError,TypeError,KeyError,RecursionError) as exc:
        # Never strand the user outside a good catalog after a corrupted copy.
        if request.exists():
            os.replace(request,local_output(root/"restore-failed.json"))
        atomic_json(root/"last-restore.json",{"phase":"error","message":f"بازیابی انجام نشد • {str(exc)[:240]}"})
    finally:
        guard.close()


class Cancelled(Exception):
    pass


class Maintenance:
    def __init__(self,scanner):
        self.scanner = scanner
        self.database = Path(scanner.database).absolute()
        self.pending = self.database.parent/"restore.json"
        self.folder = base_folder(self.database)
        self.guard = lease(self.database)
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.job = dict(phase="idle",progress=0,action="",message="")
        status = self.database.parent/"last-restore.json"
        # This is only a receipt. A damaged receipt must not block the
        # workspace or trigger another restore of an otherwise sound catalog.
        try:
            if local_output(status).exists():
                result = read_json(status)
                if (result.get("phase") not in ("done","error") or
                        not isinstance(result.get("message"),str)):
                    raise ValueError(BAD)
                self.job.update(action="restore",phase=result["phase"],message=result["message"],
                                progress=100 if result["phase"]=="done" else 0)
        except (OSError,ValueError,RecursionError):
            self.job.update(phase="error",action="restore",message="گزارش آخرین بازیابی قابل خواندن نیست.")

    def state(self):
        with self.lock:
            job = dict(self.job)
        backups,invalid = listing(self.folder)
        return dict(directory=str(self.folder),backups=backups,invalid=invalid,
                    pending=read_json(self.pending).get("id"),job=job,scans=self.scanner.progress())

    def request(self,body):
        action = body["action"]
        with self.lock:
            if action=="cancel":
                self.stop.set()
                return {"ok":True}
            if self.thread and self.thread.is_alive():
                raise ValueError("عملیات دیگری در حال اجرا است.")
            if action=="undo":
                local_output(self.pending).unlink(missing_ok=True)
                self.job.update(phase="idle",action="",progress=0,message="")
                return {"ok":True}
            if action not in ("backup","restore") or self.scanner.closed.is_set():
                raise ValueError("درخواست معتبر نیست.")
            name = body.get("name") or ""
            if not isinstance(name,str) or len(name)>100 or any(ord(s)<32 for s in name):
                raise ValueError("نام پشتیبان معتبر نیست.")
            if action=="restore":
                if body.get("confirm") is not True:
                    raise ValueError("بازیابی نیاز به تأیید دارد.")
                regular_file(location(self.folder,body["id"]))
                if self.pending.exists():
                    raise ValueError("درخواست بازیابی دیگری ثبت شده است.")
            self.job.update(phase="running",action=action,progress=0,message="در حال بررسی")
            self.stop.clear()
            self.thread = threading.Thread(target=self.run,args=(action,body.get("id"),name.strip()),daemon=True)
            self.thread.start()
        return {"ok":True}

    def update(self,pct):
        if self.stop.is_set():
            raise Cancelled
        with self.lock:
            self.job["progress"] = int(pct)

    def run(self,action,identifier,name):
        try:
            if action=="backup":
                snapshot(self.database,self.folder,name or "پشتیبان کاتالوگ",self.update)
                result = "نسخهٔ پشتیبان ساخته شد."
            else:
                with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
                    digest = unpack(self.folder,identifier,Path(tmp)/"restored",self.update)
                self.update(99)
                atomic_json(self.pending,dict(id=identifier,sha256=digest,token=secrets.token_hex(16)))
                result = "پشتیبان تأیید شد. همهٔ پنجره‌ها و سرور محلی را ببندید و برنامه را دوباره اجرا کنید."
            with self.lock:
                self.job.update(phase="done",progress=100,message=result)
        except Exception as exc:
            with self.lock:
                if self.stop.is_set():
                    self.job.update(phase="cancelled",message="عملیات متوقف شد.")
                else:
                    self.job.update(phase="error",message=str(exc)[:240] or BAD)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(3)
        self.guard.close()
