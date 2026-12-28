"""Version 1 of the portable .btproject format. No IDs from the local catalog.

The manifest is inert JSON. Relative names describe the optional transfer
folder only. No path supplied by an import is opened, extracted or executed.
"""
from datetime import datetime
import json
from pathlib import PureWindowsPath
import re

from . import cartography, provenance as history
from .safety import IMAGE_EXTENSIONS

FORMAT = "BankTasvir.Project"
VERSION = 1
LIMIT = 2 * 1024**2
MAX_IMAGES, MAX_OUTPUTS = 256, 64
BAD = "ساختار یا محتوای پروندهٔ پروژه معتبر نیست."
SIZE = "پروندهٔ پروژه باید حداکثر دو مگابایت باشد."
TEXT = "متن پروژه نباید نشانی خارجی، مسیر خصوصی یا نویسهٔ کنترلی داشته باشد."
DEFAULTS = dict(width=1600, format="tif", crs="EPSG:4326", bounds=None)
UNSAFE = re.compile(r"(?:[a-z][a-z0-9+.-]*://|[a-z]:[\\/]|(?:^|[\s=(\[\'\":;,،])/[^\s]|\\|(?:^|[\s/\\])\.\.[/\\]|"
                    r"\b(?:file|data|javascript|ftp|https?|smb|mailto):|/vsi[a-z]+/)", re.I)
PRODUCTS = {".tif", ".jp2", ".ecw", ".png", ".jpg", ".jpeg", ".json", ".html"}


def require(condition):
    if not condition:
        raise ValueError(BAD)


def exact(obj, names):
    require(isinstance(obj, dict) and obj.keys() == set(names.split()))


def array(value, limit):
    require(isinstance(value, list) and len(value) <= limit)
    return value


def text(value, limit, required=False, multiline=False):
    require(isinstance(value, str) and len(value) <= limit and (not required or value.strip()))
    if (UNSAFE.search(value) or any(not c.isprintable() and c != "\u200c"
                                   and not (multiline and c == "\n") for c in value)):
        raise ValueError(TEXT)
    return value


def filename(name, suffixes):
    text(name, 255, True)
    path = PureWindowsPath(name)
    require(path.name == name and path.suffix.lower() in suffixes and
            not any(c in '<>:"/\\|?*' for c in name) and not path.is_reserved() and
            not name.endswith((" ", ".")) and len(name.encode("utf-8")) <= 255)
    return name


def settings(value):
    exact(value, "width format crs bounds")
    history.number(value["width"], 64, 4096, integer=True)
    history.choice(value["format"], ("tif", "png", "jpg"))
    history.choice(value["crs"], ("EPSG:4326", "EPSG:3857"))
    if value["bounds"] is not None:
        cartography.extent(history.numbers(value["bounds"], (4,), -180, 180))
    return value


def annotation(item):
    text(item["note"], 2000, multiline=True)
    for mark in array(item["marks"], 32):
        exact(mark, "x y text")
        text(mark["text"], 120)
        for k in ("x", "y"):
            history.number(mark[k], 0, 1)
    if (layer := item["layer"]) is not None:
        exact(layer, "hidden opacity brightness contrast bands group label")
        history.layer_style(layer)
        text(layer["label"], 100)
        text(layer["group"], 60)


def check_image(item):
    exact(item, "key name size sha256 relative companions note marks layer")
    key = history.identifier(item["key"])
    name = filename(item["name"], IMAGE_EXTENSIONS)
    require(item["relative"] == f"Images/{key}/{name}")
    history.number(item["size"], 1, 2**53-1, integer=True)
    require(history.digest(item["sha256"]))
    companions = item["companions"]
    require(isinstance(companions, dict) and not companions.keys() - {".msk", ".ovr"})
    for sha in companions.values():
        require(history.digest(sha))
    annotation(item)


def check_output(item):
    exact(item, "key tool version finished files inputs settings")
    key = history.identifier(item["key"])
    require(isinstance(item["tool"], str) and item["tool"] in history.TOOLS and isinstance(item["version"], str) and
            re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", item["version"]))
    date = datetime.fromisoformat(text(item["finished"], 40, True))
    require(date.tzinfo is not None)
    if item["settings"] != {}:
        history.check_recipe(item["tool"], item["settings"])
    for value in array(item["inputs"], 9):
        require(value is None or history.digest(value))
    names = set()
    require(item["files"])
    for file in array(item["files"], 10):
        exact(file, "name sha256 relative")
        name = filename(file["name"], PRODUCTS)
        require(name.casefold() not in names and (file["sha256"] is None or history.digest(file["sha256"])))
        names.add(name.casefold())
        require(file["relative"] == f"Products/{key}/{name}")


def validate(doc):
    exact(doc, "format version title note settings items outputs")
    require(doc["format"] == FORMAT)
    if type(doc["version"]) is not int or doc["version"] != VERSION:
        raise ValueError("نسخهٔ این پروندهٔ پروژه پشتیبانی نمی‌شود.")
    text(doc["title"], 120, True)
    text(doc["note"], 6000, multiline=True)
    settings(doc["settings"])
    keys = set()
    for items, validator in ((array(doc["items"], MAX_IMAGES), check_image),
                             (array(doc["outputs"], MAX_OUTPUTS), check_output)):
        for item in items:
            validator(item)
            require(item["key"] not in keys)
            keys.add(item["key"])
    require(sum(s["layer"] is not None for s in doc["items"]) <= 8)
    return doc


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def decode(raw):
    if not isinstance(raw, (str, bytes)) or len(raw) > LIMIT:
        raise ValueError(SIZE)
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8-sig")
        if len(raw.encode("utf-8")) > LIMIT:
            raise ValueError(SIZE)
        doc = json.loads(raw, object_pairs_hook=unique)
        return validate(doc)
    except (UnicodeError, RecursionError, TypeError, KeyError, OverflowError, AttributeError,
            json.JSONDecodeError) as exc:
        raise ValueError(BAD) from exc


def encode(doc):
    raw = json.dumps(validate(doc), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > LIMIT:
        raise ValueError(SIZE)
    return raw


def check_catalog(db):
    """Check portable documents and local references without opening any source or output."""
    for row in db.execute("SELECT * FROM work_projects"):
        history.identifier(row["id"])
        history.number(row["revision"], 1, 2**63-1, integer=True)
        for k in ("created", "modified"):
            require(datetime.fromisoformat(text(row[k], 40, True)).tzinfo is not None)
        doc = decode(row["document"])
        require(doc["title"] == row["title"] and len(doc["items"]) == row["images"] and
                len(doc["outputs"]) == row["outputs"])
        images = {item["key"] for item in doc["items"]}
        outputs = {item["key"] for item in doc["outputs"]}
        require(isinstance(row["bindings"], str) and len(row["bindings"]) <= 128*1024)
        links = json.loads(row["bindings"], object_pairs_hook=unique)
        require(isinstance(links, dict))
        for ref, binding in links.items():
            if ref in images:
                exact(binding, "image stamp")
                history.number(binding["image"], 1, 2**63-1, integer=True)
                require(history.digest(binding["stamp"]))
            else:
                require(ref in outputs)
                exact(binding, "run")
                history.identifier(binding["run"])
    for row in db.execute("SELECT * FROM processing_runs"):
        history.validated_run(row)
    for entry in db.execute("SELECT * FROM processing_files"):
        history.choice(entry["role"], ("in", "out"))
        if entry["image"] is not None:
            history.number(entry["image"], 1, 2**63-1, integer=True)
        require(entry["sha256"] is None or history.digest(entry["sha256"]))
