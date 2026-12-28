"""Independent project snapshots and confirmed, content-checked catalog bindings.

Only catalog rows and locally generated product IDs can authorize reads. A
portable document contains neither. Heavy work runs outside write transactions.
"""
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import threading
import time

from . import batch, calculator, catalog, facets, project_file as manifest, provenance, studio
from .safety import _companions, directory, regular_file, IMAGE_EXTENSIONS

WINDOWS = os.name == "nt"
BAD = manifest.BAD
STALE = "پروژه در پنجرهٔ دیگری تغییر کرده است. آن را دوباره باز کنید."
MISSING = "تصویر فعال در دسترس نیست یا تغییر کرده است. پوشه و همگام‌سازی را بررسی کنید."
DIFFERENT = "محتوای تصویر یا فایل‌های جانبی با شناسنامهٔ پروژه یکی نیست."
REVIEW = "پیش‌نمایش را دوباره بررسی و تأیید کنید."
LABELS = {"ready":"در دسترس", "verified":"هش تأیید شد", "offline":"قطع اتصال یا غیرفعال",
          "unlinked":"نیاز به اتصال", "changed":"تغییر کرده", "missing":"در دسترس نیست"}


def token():
    return secrets.token_hex(16)


def signature(row, stamps=()):
    # Local-only guard against an ID being reused or retaining its identity
    # after a rename. Opening a project must never rebind it implicitly.
    return hashlib.sha256(json.dumps([row[k] for k in ("path", "file_key", "mtime", "size", "root_id")] + [stamps]).encode()).hexdigest()


def _file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _unchanged(before, after):
    return _file_identity(before) == _file_identity(after) and before.st_ctime_ns == after.st_ctime_ns


def read_hash(path, stop, target=None):
    info = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as src:
        opened = os.fstat(src.fileno())
        # Windows stat and fstat may report different ctimes for the same
        # unchanged file. Compare each clock to itself across the read. Only
        # accept that difference with matching device, file ID, size and mtime.
        if _file_identity(info) != _file_identity(opened):
            raise ValueError(MISSING)
        if info.st_ctime_ns != opened.st_ctime_ns and not (WINDOWS and info.st_ino):
            raise ValueError(MISSING)
        left = info.st_size
        while left:
            if stop.is_set():
                raise InterruptedError
            chunk = src.read(min(left, 1024**2))
            if not chunk:
                raise ValueError(MISSING)
            if target is not None:
                target.write(chunk)
            digest.update(chunk)
            left -= len(chunk)
        if not _unchanged(opened, os.fstat(src.fileno())) or not _unchanged(info, path.stat()):
            raise ValueError(MISSING)
    return digest.hexdigest()


def stamped(row, stop, copy_to=None):
    """Fingerprint exactly the input set recognized by the existing raster reader."""
    path, before = calculator.source_version(row)
    result = {}
    for part in _companions(path).values():
        ext = "" if part == path else part.suffix.lower()
        if copy_to is None:
            result[ext] = read_hash(part, stop)
        else:
            with Path(str(copy_to) + ext).open("xb") as target:
                result[ext] = read_hash(part, stop, target)
                target.flush()
                os.fsync(target.fileno())
    if before != calculator.source_version(row)[1]:
        raise ValueError(MISSING)
    return dict(sha256=result.pop(""), companions=result)


def matches(item, row, stop, destination=None):
    if row["size"] != item["size"] or Path(row["name"]).suffix.lower() != Path(item["name"]).suffix.lower():
        return False
    observed = stamped(row, stop, destination)
    return all(item[k] == observed[k] for k in ("sha256", "companions"))


def binding(row):
    return dict(image=row["id"], stamp=signature(row, calculator.source_version(row)[1]))


def current(db, image, offline):
    row = calculator.active(db, image)
    if row["error"] or not row["width"] or Path(row["path"]).suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(MISSING)
    if db.execute("SELECT path FROM roots WHERE id=?", (row["root_id"],)).fetchone()[0] in offline:
        raise ValueError(MISSING)
    return row


def choice(row):
    return dict(image=row["id"], stamp=signature(row), name=row["name"], mappable=facets.reliable(row),
                note=row.get("note", ""), marks=row.get("marks", []), layer=None, size=row["size"])


def choices(db, body):
    """One existing archive page and a read-only snapshot of the current work board."""
    term = manifest.text(body.get("q", ""), 120)
    page = provenance.number(body.get("page", 1), 1, 10**8, integer=True)
    params = dict(q=term, page=page)
    if key := body.get("collection"):
        provenance.number(key, 1, 2**63-1, integer=True)
        record = db.execute("SELECT filters FROM smart_sets WHERE id=?", (key,)).fetchone()
        if not record:
            raise ValueError("مجموعهٔ هوشمند یافت نشد.")
        filters = json.loads(record[0])
        if area := filters.get("project"):
            i = int(area.split(":")[1])
            district = db.execute("SELECT signature FROM districts WHERE id=?", (i,)).fetchone()
            if not district:
                raise ValueError("منطقهٔ این مجموعه در دسترس نیست.")
            filters["project"] = f"district:{i}:{district[0]}"
        params = dict(studio.filters(db, filters), page=page)
    result = catalog.results(db, params)
    return dict(items=[choice(i) for i in result["items"] if not i["error"] and i["width"]],
                page=result["page"], pages=result["pages"],
                board=[choice(i) for i in studio.board(db) if i["available"] and not i["error"]],
                collections=list(map(dict, db.execute("SELECT id,name FROM smart_sets ORDER BY name"))))


ANY_REVISION = object()


def load(db, key, revision=ANY_REVISION):
    data = db.execute("SELECT * FROM work_projects WHERE id=?", (provenance.identifier(key),)).fetchone()
    if not data or (revision is not ANY_REVISION and (type(revision) is not int or data["revision"] != revision)):
        raise ValueError(STALE)
    return data["revision"], manifest.decode(data["document"]), json.loads(data["bindings"])


def store(db, doc, links, key=None, revision=None):
    raw = manifest.encode(doc)
    encoded = json.dumps(links, separators=(",", ":"), allow_nan=False)
    now = provenance.utc()
    values = (doc["title"], now, len(doc["items"]), len(doc["outputs"]), raw, encoded)
    if key is None:
        key = token()
        db.execute("""INSERT INTO work_projects(id,created,revision,title,modified,images,outputs,document,bindings)
                      VALUES(?,?,1,?,?,?,?,?,?)""", (key, now, *values))
    else:
        cursor = db.execute("""UPDATE work_projects SET revision=revision+1,title=?,modified=?,images=?,
                            outputs=?,document=?,bindings=? WHERE id=? AND revision=?""", (*values, key, revision))
        if not cursor.rowcount:
            raise ValueError(STALE)
    db.commit()
    return key


def attach_output(db, run):
    data = provenance.get_run(db, run)
    if data["phase"] not in ("done", "generated") or not data["outputs"]:
        raise ValueError("برای افزودن به پروژه یک خروجی تکمیل‌شده انتخاب کنید.")
    key = token()
    files = [dict(name=file["name"], sha256=file["sha256"], relative=f'Products/{key}/{file["name"]}')
             for file in data["outputs"]]
    return dict(key=key, tool=data["tool"], version=data["version"], finished=data["finished"],
                files=files, inputs=[item["sha256"] for item in data["inputs"]], settings=data["settings"])


def save(db, body, offline, stop):
    key, revision = body.get("id"), body.get("revision")
    previous, attached, old = {}, {}, {}
    if key is not None:
        if type(revision) is not int:
            raise ValueError(STALE)
        _, original, old = load(db, key, revision)
        previous = {i["key"]:i for i in original["items"]}
        attached = {i["key"]:i for i in original["outputs"]}
    title = manifest.text(body["title"], 120, True).strip()
    doc = dict(format=manifest.FORMAT, version=manifest.VERSION, title=title,
               note=manifest.text(body.get("note", ""), 6000, multiline=True), items=[], outputs=[],
               settings=manifest.settings(body.get("settings", manifest.DEFAULTS)))
    links, added = {}, {}
    for fields in manifest.array(body["items"], manifest.MAX_IMAGES):
        if not isinstance(fields, dict) or fields.keys() - {"key","image","note","marks","layer","stamp"}:
            raise ValueError(BAD)
        if ref := fields.get("key"):
            item = previous[provenance.identifier(ref)]
            if ref in old:
                links[ref] = old[ref]
        else:
            row = current(db, fields["image"], offline)
            if "stamp" in fields and fields["stamp"] != signature(row):
                raise ValueError(MISSING)
            ref = token()
            name = manifest.filename(row["name"], IMAGE_EXTENSIONS)
            item = dict(key=ref, name=name, size=row["size"], relative=f"Images/{ref}/{name}",
                        note="", marks=[], layer=None, **stamped(row, stop))
            links[ref] = added[ref] = binding(row)
        for k in ("note", "marks", "layer"):
            if k in fields:
                item[k] = fields[k]
        doc["items"].append(item)
    for entry in manifest.array(body.get("outputs", []), manifest.MAX_OUTPUTS):
        if not isinstance(entry, dict):
            raise ValueError(BAD)
        if ref := entry.get("key"):
            item = attached[provenance.identifier(ref)]
            if ref in old:
                links[ref] = old[ref]
        else:
            item = attach_output(db, entry["run"])
            links[item["key"]] = dict(run=entry["run"])
        doc["outputs"].append(item)
    for field in ("image", "run"):
        keys = [b[field] for b in links.values() if field in b]
        if len(set(keys)) != len(keys):
            raise ValueError("تصویر یا خروجی تکراری در پروژه است.")
    if stop.is_set():
        raise InterruptedError
    db.execute("BEGIN IMMEDIATE")
    for link in added.values():
        if binding(current(db, link["image"], offline)) != link:
            raise ValueError(MISSING)
    return store(db, doc, links, key, revision)


def status(db, item, link, offline, stop, verify):
    if not link:
        return "unlinked", None
    try:
        row = current(db, link["image"], offline)
    except ValueError:
        return "offline", None
    try:
        if binding(row) != link:
            return "changed", None
        if verify:
            if not matches(item, row, stop):
                return "changed", None
        return ("verified" if verify else "ready"), row
    except (ValueError, OSError):
        return "missing", None


def view(db, key, offline, stop, verify=False):
    revision, doc, links = load(db, key)
    for item in doc["items"]:
        state, row = status(db, item, links.get(item["key"]), offline, stop, verify)
        item.update(state=state, status=LABELS[state], image=row["id"] if row else None,
                    mappable=facets.reliable(row), stamp=signature(row) if row else None,
                    current_name=row["name"] if row else None)
    for item in doc["outputs"]:
        item.update(run=links.get(item["key"], {}).get("run"), title=provenance.TOOLS[item["tool"]],
                    description=provenance.settings_text(item["settings"]))
    return dict(id=key, revision=revision, **doc)


def candidates(db, item):
    """Resolve relative path hints against the catalog index, never the filesystem."""
    for root, in db.execute("SELECT path FROM roots WHERE id>0 AND id NOT IN (SELECT root_id FROM paused_roots)"):
        path = Path(root)
        for hint in (path/item["relative"], path/item["key"]/item["name"], path/item["name"]):
            if row := db.execute(f"SELECT id FROM images WHERE {studio.ACTIVE} AND path=? AND size=?",
                                 (str(hint), item["size"])).fetchone():
                yield row[0]
    # Avoid an unbounded same-size scan on million-image catalogs.
    rows = db.execute(f"SELECT id,name FROM images INDEXED BY same_size WHERE {studio.ACTIVE} AND size=? LIMIT 128",
                      (item["size"],))
    for image, name in rows:
        if name == item["name"]:
            yield image
    for image, in db.execute(f"SELECT id FROM images INDEXED BY by_digest WHERE {studio.ACTIVE} AND digest=? LIMIT 8",
                             (item["sha256"],)):
        yield image


def propose(db, body, offline, stop):
    revision, doc, links = load(db, body["id"], body["revision"])
    selected = body.get("key")
    if selected is not None:
        provenance.identifier(selected)
        provenance.number(body["image"], 1, 2**63-1, integer=True)
    proposed, preview = {}, []
    used = {b["image"] for k,b in links.items() if "image" in b and k != selected}
    for item in doc["items"]:
        ref = item["key"]
        if selected and selected != ref:
            continue
        if not selected and ref in links:
            if status(db, item, links[ref], offline, stop, False)[1]:
                continue
            used.discard(links[ref]["image"])
        ids = [body["image"]] if selected else list(dict.fromkeys(candidates(db, item)))[:8]
        found = []
        for image in ids:
            if image in used:
                continue
            try:
                row = current(db, image, offline)
                if matches(item, row, stop):
                    found.append(row)
                    if len(found) > 1:
                        break
            except (OSError, ValueError):
                if selected:
                    raise ValueError(MISSING) from None
        if len(found) == 1:
            row = found[0]
            proposed[ref] = binding(row)
            used.add(row["id"])
            preview.append(dict(key=ref, previous=item["name"], name=row["name"], image=row["id"],
                                sha256=item["sha256"]))
    if not proposed:
        raise ValueError(DIFFERENT if selected else
                         "تطبیق یکتایی پیدا نشد. پوشهٔ تصاویر را به آرشیو اضافه کنید یا یک فایل را دستی انتخاب کنید.")
    return preview, (body["id"], revision, proposed)


def confirm_links(db, proposal, offline, stop):
    key, revision, proposed = proposal
    _, doc, links = load(db, key, revision)
    for item in doc["items"]:
        if ref := proposed.get(item["key"]):
            row = current(db, ref["image"], offline)
            if binding(row) != ref or not matches(item, row, stop):
                raise ValueError(DIFFERENT)
    links.update(proposed)
    ids = [b["image"] for b in links.values() if "image" in b]
    manifest.require(len(ids) == len(set(ids)))
    if stop.is_set():
        raise InterruptedError
    db.execute("BEGIN IMMEDIATE")
    for link in proposed.values():
        if binding(current(db, link["image"], offline)) != link:
            raise ValueError(MISSING)
    return store(db, doc, links, key, revision)


def transfer(db, database, body, offline, stop):
    """Opt-in selective copy into a new private directory. Manifest published last."""
    if body.get("confirmed") is not True:
        raise ValueError(REVIEW)
    revision, doc, links = load(db, body["id"], body["revision"])
    base = directory(Path(database).absolute().parent)/"Projects"
    output = base / ("project-" + token())
    batch.destinations(db, output)
    base.mkdir(exist_ok=True, mode=0o700)
    directory(base)
    output.mkdir(mode=0o700)
    copied, references = 0, 0
    try:
        if body.get("include") is True:
            for item in doc["items"]:
                link = links.get(item["key"])
                if not link:
                    raise ValueError(MISSING)
                row = current(db, link["image"], offline)
                path = output/item["relative"]
                path.parent.mkdir(parents=True, mode=0o700)
                directory(path.parent)
                if binding(row) != link or not matches(item, row, stop, path):
                    raise ValueError(DIFFERENT)
                copied += 1
            for item in doc["outputs"]:
                run = links.get(item["key"], {}).get("run")
                data = provenance.get_run(db, run) if run else {}
                for file in item["files"]:
                    # HTML and unfiltered processing reports may include private
                    # metadata. Share their identity only, never raw report text.
                    if (not data.get("folder") or not file["sha256"] or
                            file["name"].lower().endswith((".json", ".html"))):
                        references += 1
                        continue
                    src = regular_file(provenance.product_path(database, data, file["name"]))
                    path = output/file["relative"]
                    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    directory(path.parent)
                    with path.open("xb") as dst:
                        if read_hash(src, stop, dst) != file["sha256"]:
                            raise ValueError(DIFFERENT)
                    copied += 1
        if stop.is_set():
            raise InterruptedError
        db.execute("BEGIN IMMEDIATE")
        load(db, body["id"], revision)
        batch.destinations(db, output)
        if body.get("include") is True:
            for link in links.values():
                if "image" in link and binding(current(db, link["image"], offline)) != link:
                    raise ValueError(MISSING)
        with (directory(output)/"project.btproject").open("xb") as dest:
            dest.write(manifest.encode(doc).encode("utf-8"))
            dest.flush()
            os.fsync(dest.fileno())
        return dict(folder="Projects/" + output.name, copied=copied, references=references)
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise


class Manager:
    """Short-lived previews, isolated per running application and consumed once."""
    def __init__(self, scanner):
        self.scanner = scanner
        self.pending = OrderedDict()
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)

    def stage(self, action, payload):
        ticket = token()
        with self.lock:
            while len(self.pending) >= 4:
                self.pending.popitem(last=False)
            self.pending[ticket] = (action, time.monotonic() + 300, payload)
        return ticket

    def consume(self, body):
        if body.get("confirmed") is not True:
            raise ValueError(REVIEW)
        with self.lock:
            data = self.pending.pop(provenance.identifier(body["ticket"]), None)
        if not data or data[0] != body["action"] or data[1] < time.monotonic():
            raise ValueError(REVIEW)
        return data[2]

    def request(self, body, stop=None):
        if not self.slots.acquire(blocking=False):
            raise ValueError("عملیات پروژه در حال انجام است. کمی صبر کنید.")
        try:
            if not isinstance(body, dict) or self.scanner.closed.is_set():
                raise ValueError(BAD)
            with catalog.connection(self.scanner.database) as db:
                return self.dispatch(db, body, stop or self.scanner.closed)
        except (OSError, sqlite3.Error):
            raise ValueError("فایل یا فضای کافی در دسترس نیست. اتصال، دسترسی و فضای آزاد را بررسی کنید.") from None
        except (KeyError, AttributeError, IndexError, TypeError, RecursionError, OverflowError, UnicodeError):
            raise ValueError(BAD) from None
        except ValueError as exc:
            if not str(exc) or not "\u0600" <= str(exc)[0] <= "\u06ff" or any(c in str(exc) for c in "/\\"):
                raise ValueError(BAD) from None
            raise
        finally:
            self.slots.release()

    def dispatch(self, db, body, stop):
        action = body["action"]
        offline = set(self.scanner.snapshot()["offline"])
        if action == "list":
            return dict(projects=list(map(dict, db.execute("""SELECT id,title,revision,created,modified,images,outputs
                             FROM work_projects ORDER BY modified DESC,id"""))))
        if action == "choices":
            return choices(db, body)
        if action == "inspect":
            # Never reuse a stale archive choice after a rescan or a project edit.
            if body.get("id"):
                _, doc, links = load(db, body["id"], body["revision"])
                known = {item["key"]: item for item in doc["items"]}
            else:
                known, links = {}, {}
            for entry in manifest.array(body["items"], 8):
                if ref := entry.get("key"):
                    _, row = status(db, known[ref], links.get(ref), offline, stop, False)
                else:
                    row = current(db, entry["image"], offline)
                    calculator.source_version(row)
                if not row or row["id"] != entry["image"] or signature(row) != entry["stamp"]:
                    raise ValueError(MISSING)
            return dict(ready=True)
        if action == "preview":
            raw = manifest.encode(manifest.decode(body["content"]))
            return dict(ticket=self.stage("import", raw), preview=json.loads(raw))
        if action == "import":
            doc = manifest.decode(self.consume(body))
            key = store(db, doc, {})
        elif action == "save":
            key = save(db, body, offline, stop)
        elif action == "open":
            key = body["id"]
        elif action == "manifest":
            _, doc, _ = load(db, body["id"], body["revision"])
            return dict(content=manifest.encode(doc))
        elif action == "transfer":
            return transfer(db, self.scanner.database, body, offline, stop)
        elif action == "suggest":
            preview, proposal = propose(db, body, offline, stop)
            return dict(ticket=self.stage("relink", proposal), matches=preview)
        elif action == "relink":
            key = confirm_links(db, self.consume(body), offline, stop)
        else:
            raise ValueError(BAD)
        return view(db, key, offline, stop, body.get("verify") is True)
