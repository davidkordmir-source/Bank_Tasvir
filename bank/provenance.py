"""Local processing receipts. Only output-producing commands reach this module.

Receipts are data, never jobs. They keep no absolute paths, raw exceptions,
authorization flags, coordinates of control points or embedded reports. A
recipe may only populate a fresh form. It cannot submit to a worker.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re
import secrets
import sqlite3

from . import __version__, catalog, facets
from .safety import regular_file

TOOLS = {"resolution": "افزایش وضوح", "ortho": "ارتوفوتو", "batch": "ماشین‌حساب و صف",
         "map": "خروجی کارتوگرافی", "check": "گزارش کنترل محصول"}
PHASES = {"done": "انجام شد", "failed": "ناموفق", "cancelled": "لغو شد", "paused": "متوقف شد",
          "generated": "تولید شد • ذخیره در مرورگر نامعلوم"}
FOLDERS = {"resolution": "Resolution", "ortho": "Orthophotos", "check": "Orthophotos", "batch": "Exports"}
UNKNOWN = "نامعلوم"
BAD = "شناسنامه یا تنظیمات پردازش معتبر نیست."
NOTICE = "ثبت شناسنامه کامل نشد. فضای آزاد و دسترسی به کاتالوگ را بررسی کنید."
HEX = re.compile("[0-9a-f]{64}")
TOKEN = re.compile("[0-9a-f]{32}")
FOLDER = re.compile("run-[0-9a-f]{24}")
NAMES = {"effective_resolution":"توان تفکیک واقعی", "mode":"روش", "scale":"ضریب", "output":"قالب", "format":"قالب", "method":"بازنمونه‌گیری",
         "epsg":"EPSG درخواستی", "pixel":"اندازهٔ پیکسل درخواستی", "gpu":"درخواست OpenCL",
         "bands":"باندهای نمایش", "limits":"دامنهٔ نمایش", "focus":"محل پیش‌نمایش (درصد)",
         "formula":"فرمول", "width":"عرض", "crs":"دستگاه مختصات", "layers":"سبک لایه‌ها",
         "external_model":"متن مدل خارجی", "checkpoints":"نقاط کنترل", "display_bands":"باندهای استفاده‌شده",
         "display_limits":"دامنهٔ استفاده‌شده", "height":"ارتفاع تصویر", "coverage":"پوشش محصول (درصد)",
         "valid_pixels":"پیکسل معتبر", "count":"تعداد باند", "model":"مدل", "support":"پشتیبانی",
         "estimate":"گام زمینی تقریبی (متر)", "accuracy":"خطا نسبت به مرجع کاربر (متر)",
         "downsample_rmse":"خطای بازکاهش", "epsg_actual":"EPSG خروجی", "stretch":"مبنای نمایش",
         "sample_and_mask_sha256":"SHA-256 نمونه و ماسک", "quality":"نوع نتیجه"}
LABELS = {"science":"تکرار نمونه‌های اصلی", "multi":"چندتصویری", "ai":"هوش مصنوعی",
          "rpc":"تصحیح مدل سنجنده", "ortho":"ورودی تصحیح‌شده", "nearest":"نزدیک‌ترین",
          "bilinear":"دوخطی", "tif":"GeoTIFF / TIFF", "jp2":"TIFF + JP2", "ecw":"TIFF + ECW",
          "json":"آمار JSON", "html":"برگهٔ چاپی HTML"}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def leaf(value):
    """Use a basename on either platform. Strip ambiguous controls in display text."""
    name = PureWindowsPath(str(value)).name
    return "".join(c for c in name if c.isprintable() or c == "\u200c")[:255] or UNKNOWN


def digest(value):
    return value if isinstance(value, str) and HEX.fullmatch(value) else None


def identifier(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ValueError(BAD)
    return value


def file_hash(path):
    with regular_file(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def number(value, low, high, *, integer=False):
    if type(value) not in ((int,) if integer else (int, float)) or not low <= value <= high:
        raise ValueError(BAD)
    return value


def choice(value, options):
    if value not in options:
        raise ValueError(BAD)
    return value


def numbers(values, counts, low, high, integer=False):
    if not isinstance(values, list) or len(values) not in counts:
        raise ValueError(BAD)
    return [number(v, low, high, integer=integer) for v in values]


def layer_style(value):
    """Non-executable cartography controls, independent of any catalog IDs."""
    if not isinstance(value, dict) or type(value.get("hidden", False)) is not bool:
        raise ValueError(BAD)
    return dict(hidden=value.get("hidden", False), opacity=number(value.get("opacity", 1), 0, 1),
                brightness=number(value.get("brightness", 0), -100, 100, integer=True),
                contrast=number(value.get("contrast", 100), 0, 200, integer=True),
                bands=numbers(value.get("bands", []), (0, 1, 3), 1, 1024, True))


def recipe(tool, data):
    """Whitelist on collection and *again* when copying a recipe from a restored database."""
    if not isinstance(data, dict):
        raise ValueError(BAD)
    if tool == "batch":
        from .calculator import Formula
        return dict(formula=Formula(data.get("formula")).text, format=choice(data.get("format"), ("json", "tif")))
    if tool == "map":
        layers = data.get("layers", [])
        if not isinstance(layers, list) or not 1 <= len(layers) <= 8:
            raise ValueError(BAD)
        return dict(width=number(data.get("width", 1024), 64, 4096, integer=True),
                    format=choice(data.get("format"), ("tif", "png", "jpg", "html")),
                    crs=choice(data.get("crs", "EPSG:4326"), ("EPSG:4326", "EPSG:3857")),
                    layers=[layer_style(layer) for layer in layers])
    fmt = choice(data.get("output", "tif"), ("tif", "jp2", "ecw"))
    if tool == "resolution":
        return dict(mode=choice(data.get("mode"), ("science", "ai", "multi")),
                    scale=choice(number(data.get("scale"), 2, 4, integer=True), (2, 4)), output=fmt,
                    focus=numbers(data.get("focus", [50, 50]), (2,), 0, 100, True),
                    gpu=data.get("gpu") is True, bands=numbers(data.get("bands", []), (0, 1, 3), 1, 1024, True),
                    limits=numbers(data.get("limits", []), (0, 2), -1e308, 1e308))
    if tool == "ortho":
        return dict(mode=choice(data.get("mode"), ("rpc", "ortho")),
                    method=choice(data.get("method", "nearest"), ("nearest", "bilinear")),
                    output=fmt, epsg=number(data.get("epsg", 0), 0, 999999, integer=True),
                    pixel=number(data.get("pixel", 0), 0, 1e12))
    raise ValueError(BAD)


def check_recipe(tool, values):
    """Reject extra keys, wrong types and booleans disguised as numbers."""
    cleaned = recipe(tool, values)
    if json.dumps(cleaned, sort_keys=True, allow_nan=False) != json.dumps(values, sort_keys=True, allow_nan=False):
        raise ValueError(BAD)
    return cleaned


def reusable(data):
    # A print sheet is a separate command. It cannot be silently replayed
    # as a raster export, and a product check requires fresh control points.
    return bool(data["settings"]) and data["tool"] != "check" and data["settings"].get("format") != "html"


def public_metrics(tool, result):
    metrics = {}
    for key in ("width", "height", "valid_pixels", "count", "coverage", "display_bands",
                "display_limits", "downsample_rmse"):
        value = result.get(key)
        if value is not None and all(type(n) in (int, float) and math.isfinite(n)
                                     for n in (value if isinstance(value, (tuple, list)) else [value])):
            metrics[key] = value
    if isinstance(result.get("epsg"), int):
        metrics["epsg_actual"] = result["epsg"]
    if digest(result.get("sample_and_mask_sha256")):
        metrics["sample_and_mask_sha256"] = result["sample_and_mask_sha256"]
    if result.get("accuracy"):
        metrics["accuracy"] = result["accuracy"].get("rmse")
    if result.get("model"):
        metrics["model"] = leaf(result["model"].get("model", ""))
    if tool == "resolution":
        metrics["estimate"] = result.get("nominal_center_metres")
        metrics["effective_resolution"] = result.get("effective_resolution")
    return metrics


def kind(tool, options, phase):
    if phase not in ("done", "generated"):
        return "خروجی تأییدشده ندارد"
    if tool == "resolution":
        if options.get("mode") == "science":
            return "تکرار نمونهٔ ثبت‌شده، بدون اطلاعات تازه"
        return "بازسازی تخمینی • جزئیات واقعی تأیید نشده‌اند"
    if tool == "ortho":
        return "بازنمونه‌گیری محاسبه‌شده • صحت مطلق نامعلوم"
    if tool == "check":
        return "محاسبه با نقاط اعلامی کاربر • استقلال مرجع نامعلوم"
    if tool == "map":
        return "محصول نمایشی یا برش • اصالت پیکسل‌ها تضمین نمی‌شود"
    return "محاسبه روی نمونه‌های ورودی"


class Receipt:
    """Collect a single attempt. A journal failure must not undo a published product."""
    def __init__(self, database, tool, body):
        body = body if isinstance(body, dict) else {}
        self.database, self.tool, self.started = database, tool, utc()
        self.id = secrets.token_hex(16)
        self.inputs, self.outputs, self.metrics = [], [], {}
        self.folder = ""
        try:
            self.options = recipe(tool, body) if tool != "check" else {}
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError, AttributeError):
            self.options = {}
        if tool == "ortho":
            self.metrics.update(external_model=bool(body.get("rpc_json")), checkpoints=bool(body.get("checkpoints")))
        ids = body.get("ids") or []
        paths = body.get("paths") or []
        if tool == "map":
            layers = [x for x in body.get("layers", []) if isinstance(x, dict) and
                      not x.get("hidden") and x.get("opacity", 1) != 0] if isinstance(body.get("layers"), list) else []
            ids = [x.get("id") for x in layers[:1 if body.get("format") == "tif" else 8]]
        if isinstance(ids, list) and isinstance(paths, list):
            for i in ids[:8]:
                if type(i) is int and 0 < i < 2**63:
                    self.inputs.append(dict(image=i, name=UNKNOWN, sha256=None))
            if not ids:
                for p in paths[:8]:
                    if isinstance(p, str):
                        self.inputs.append(dict(image=None, name=leaf(p), sha256=None))
            if tool == "ortho" and body.get("mode") == "rpc":
                dem = body.get("dem_id")
                self.inputs.append(dict(image=dem if type(dem) is int and 0 < dem < 2**63 else None,
                                        name=leaf(body.get("dem_path") or UNKNOWN), sha256=None))
        if self.inputs and tool != "batch":
            try:
                with catalog.connection(database) as db:
                    for item in self.inputs:
                        if item["image"]:
                            row = db.execute(f"SELECT name,digest FROM images WHERE id=? AND {facets.LIVE} AND {facets.ACTIVE}",
                                             (item["image"],)).fetchone()
                            if row:
                                item.update(name=leaf(row["name"]), sha256=digest(row["digest"]))
            except (OSError, sqlite3.Error, ValueError):
                pass

    def product(self, result):
        """Use the verified writer's actual digests, including masks and secondary outputs."""
        self.metrics.update(public_metrics(self.tool, result))
        records = list(result.get("inputs", []))
        if result.get("terrain"):
            records.append(result["terrain"])
        for item, info in zip(self.inputs, records):
            name = info["name"]
            hashes = info.get("sha256") or {}
            item.update(name=leaf(name), sha256=digest(hashes.get(name)),
                        companions=[dict(name=leaf(n), sha256=digest(v)) for n, v in hashes.items() if n != name])
        folder = Path(result["path"])
        if self.tool == "check":
            self.inputs = [dict(image=None, name="ortho.tif", sha256=digest(result.get("output_sha256")))]
            self.outputs.clear()
            name = result["check_file"]
        else:
            main = "ortho.tif" if self.tool == "ortho" else "resolution.tif"
            self.output(main, result["output_sha256"])
            if extra := result.get("extra"):
                self.output(extra["file"], extra["sha256"])
            for key, name in (("support", "support.tif"), ("before", "before.png"), ("after", "after.png"),
                              ("preview", "preview.png")):
                if value := result.get(key + "_sha256"):
                    self.output(name, value)
            name = "report.json"
        self.folder = folder.name
        try:
            sha = file_hash(folder / name)
        except (OSError, ValueError):
            sha = None
        self.output(name, sha)

    def output(self, name, sha):
        self.outputs.append(dict(name=leaf(name), sha256=digest(sha)))

    def finish(self, phase, result=None):
        try:
            if result is not None:
                self.product(result)
            label = (self.inputs or self.outputs or [{"name": UNKNOWN}])[0]["name"]
            doc = dict(inputs=self.inputs, outputs=self.outputs, settings=self.options, metrics=self.metrics,
                       folder=self.folder, quality=kind(self.tool, self.options, phase))
            with catalog.connection(self.database) as db:
                seq = db.execute("""INSERT INTO processing_runs(id,tool,version,started,finished,phase,label,record)
                    VALUES(?,?,?,?,?,?,?,?)""", (self.id, self.tool, __version__, self.started, utc(), phase,
                                                  label, json.dumps(doc, ensure_ascii=False, allow_nan=False))).lastrowid
                db.executemany("INSERT INTO processing_files VALUES(?,?,?,?)",
                               ((seq, role, item.get("image"), item["sha256"])
                                for role, files in (("in", self.inputs), ("out", self.outputs)) for item in files))
            return ""
        except (OSError, sqlite3.Error, KeyError, ValueError, TypeError, OverflowError):
            return NOTICE


def list_runs(db, image=None, before=None):
    """Keyset pagination. Never traverse the archive or product directories to open history."""
    clauses, values = [], []
    if image is not None:
        image = number(image, 1, 2**63-1, integer=True)
        clauses.append("seq IN (SELECT run FROM processing_files WHERE image=?)")
        values.append(image)
    if before is not None:
        clauses.append("seq<?")
        values.append(number(before, 1, 2**63-1, integer=True))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute("SELECT seq,id,tool,version,started,finished,phase,label FROM processing_runs" +
                      where + " ORDER BY seq DESC LIMIT 51", values).fetchall()
    return dict(runs=[dict(r, title=TOOLS[r["tool"]], status=PHASES[r["phase"]]) for r in rows[:50]],
                before=rows[49]["seq"] if len(rows) > 50 else None)


def get_run(db, key):
    row = db.execute("SELECT * FROM processing_runs WHERE id=?", (identifier(key),)).fetchone()
    if not row:
        raise ValueError(BAD)
    return validated_run(row)


def product_path(database, data, name):
    """A receipt can only refer to an application-owned output in a known run folder."""
    folder = data.get("folder")
    if (data["tool"] not in FOLDERS or not isinstance(folder, str) or not FOLDER.fullmatch(folder)
            or name != leaf(name) or name in (".", "..") or ":" in name or name.endswith((" ", "."))
            or Path(name).suffix.lower() not in (".tif", ".jp2", ".ecw", ".png", ".json")):
        raise ValueError(BAD)
    return Path(database).absolute().parent / FOLDERS[data["tool"]] / folder / name


def human(key, value):
    if value is None:
        return UNKNOWN
    if isinstance(value, bool):
        return "بله" if value else "خیر"
    if value == [] or (key in ("epsg", "pixel") and value == 0):
        return "خودکار"
    if isinstance(value, list):
        return "، ".join(human(key, x) for x in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float):
        return f"{value:.8g}"
    return LABELS.get(str(value), str(value))


def settings_text(values):
    return "\n".join(f"{NAMES.get(k, k)}  ·  {human(k, v)}" for k,v in values.items()) or UNKNOWN


def describe(data):
    lines = [f'{TOOLS[data["tool"]]}  •  بانک تصویر {data["version"]}  •  {PHASES[data["phase"]]}',
             f'شروع (UTC)  {data["started"]}', f'پایان (UTC)  {data["finished"]}', data["quality"]]
    for title, key in (("تنظیمات درخواست", "settings"), ("اطلاعات ثبت‌شدهٔ محصول", "metrics")):
        lines.extend(("", title))
        lines.append(settings_text(data[key]))
    for title, key in (("ورودی‌ها", "inputs"), ("خروجی‌ها و گزارش‌ها", "outputs")):
        lines.extend(("", title))
        for file in data[key]:
            image = f'  •  شناسهٔ محلی {file["image"]}' if file.get("image") else ""
            for piece in (file, *file.get("companions", [])):
                lines.append(piece["name"] + (image if piece is file else "") +
                             (("  •  " + piece["state"]) if "state" in piece else ""))
                lines.append("SHA-256  " + (piece["sha256"] or UNKNOWN))
        if not data[key]:
            lines.append("ثبت نشده است")
    if data["tool"] == "resolution":
        lines.extend(("", "خطای بازکاهش، سنجش دقت در برابر مرجع مستقل نیست."))
    return "\n".join(lines)


def request(database, body):
    with catalog.connection(database) as db:
        if body["action"] == "list":
            return list_runs(db, body.get("image"), body.get("before"))
        data = get_run(db, body["id"])
        if body["action"] == "recipe" and body.get("confirmed") is True:
            if not reusable(data):
                raise ValueError(BAD)
            return dict(tool=data["tool"], settings=recipe(data["tool"], data["settings"]))
        if body["action"] != "detail":
            raise ValueError(BAD)
        parents = {}
        for file in data["inputs"]:
            if digest(file.get("sha256")):
                rows = db.execute("""SELECT id,label FROM processing_files f JOIN processing_runs r ON r.seq=f.run
                                 WHERE f.sha256=? AND f.role='out' AND f.run<? ORDER BY f.run DESC LIMIT 10""",
                                  (file["sha256"], data["seq"]))
                parents.update((r["id"], r["label"]) for r in rows)
    for file in data["outputs"]:
        file["state"] = "وضعیت ذخیره نامعلوم"
        if data.get("folder"):
            try:
                path = regular_file(product_path(database, data, file["name"]))
                file["state"] = "موجود • هش بازبینی نشده"
                if body.get("verify") is True and file["sha256"]:
                    file["state"] = "هش تأیید شد" if file_hash(path) == file["sha256"] else "محتوا تغییر کرده"
            except (OSError, ValueError):
                file["state"] = "در دسترس نیست"
    data.pop("folder", None)
    return dict(data, text=describe(data), description=settings_text(data["settings"]), title=TOOLS[data["tool"]], status=PHASES[data["phase"]],
                parents=[dict(id=k, label=v) for k, v in parents.items()], reusable=reusable(data))


def validated_run(row):
    """Treat a restored receipt as untrusted data, even in a schema-compatible DB."""
    from .project_file import array, exact, require, unique

    try:
        data = dict(row)
        number(data["seq"], 1, 2**63-1, integer=True)
        identifier(data["id"])
        tool = choice(data["tool"], TOOLS)
        choice(data["phase"], PHASES)
        require(re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", data["version"]))
        for k in ("started", "finished"):
            require(len(data[k]) <= 40 and datetime.fromisoformat(data[k]).tzinfo is not None)
        raw = data.pop("record")
        require(isinstance(raw, str) and len(raw) <= 128*1024)
        record = json.loads(raw, object_pairs_hook=unique)
        exact(record, "folder inputs outputs settings metrics quality")
        folder, settings = record["folder"], record["settings"]
        require(folder == "" or (tool in FOLDERS and FOLDER.fullmatch(folder)))
        if settings != {}:
            check_recipe(tool, settings)
        require(record["quality"] == kind(tool, settings, data["phase"]))
        for key in ("inputs", "outputs"):
            for item in array(record[key], 10):
                if key == "inputs":
                    exact(item, "name image sha256 companions" if "companions" in item else "name image sha256")
                    if item["image"] is not None:
                        number(item["image"], 1, 2**63-1, integer=True)
                    for companion in array(item.get("companions", []), 2):
                        exact(companion, "name sha256")
                else:
                    exact(item, "name sha256")
                for file in (item, *item.get("companions", [])):
                    require(leaf(file["name"]) == file["name"])
                    require(file["sha256"] is None or digest(file["sha256"]))
        first = (record["inputs"] or record["outputs"] or [{"name": UNKNOWN}])[0]
        require(data["label"] == first["name"])
        for k, value in record["metrics"].items():
            require(k in NAMES)
            if k == "model":
                require(leaf(value) == value)
            elif k == "sample_and_mask_sha256":
                require(digest(value))
            elif k in ("external_model", "checkpoints"):
                require(type(value) is bool)
            elif value is not None:
                for n in array(value, 256) if isinstance(value, list) else (value,):
                    number(n, -1.7976931348623157e308, 1.7976931348623157e308)
        return dict(data, **record)
    except (ValueError, KeyError, TypeError, RecursionError, AttributeError, OverflowError):
        raise ValueError(BAD) from None
