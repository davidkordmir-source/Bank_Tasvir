"""Bounded RPC00B metadata import. Input is supplied text, never a filename.

Accept one complete sensor model. Never splice partial records, infer a
polynomial order, follow an XML reference or consult a sensor sidecar.
"""
import json
import math
import re
import xml.etree.ElementTree as ET

LIMIT = 65536
BAD_RPC = "مدل RPC00B معتبر نیست. فیلدهای GDAL، مقیاس‌ها و ۲۰ ضریب هر چندجمله‌ای را بررسی کنید."
_SCALARS = {a+"_"+b for a in ("LAT", "LONG", "HEIGHT", "LINE", "SAMP") for b in ("OFF", "SCALE")}
_COEFFS = {a+"_"+b+"_COEFF" for a in ("LINE", "SAMP") for b in ("DEN", "NUM")}
_REQUIRED = _SCALARS | _COEFFS
_FIELDS = _REQUIRED | {"ERR_BIAS", "ERR_RAND"}
_ALIASES = {key: key for key in _FIELDS}
for _key in _FIELDS:
    _ALIASES[_key.replace("_", "").replace("OFF", "OFFSET").replace("COEFF", "COEF")] = _key
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_INDEX = re.compile(r"((?:SAMP|LINE)_(?:NUM|DEN)_COEFF)_([0-9]{1,2})")
_PIXEL = {"pixel", "pixels", "px"}
_DEG = {"degree", "degrees", "deg"}
_METRE = {"metre", "metres", "meter", "meters", "m"}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(BAD_RPC)
    if isinstance(value, str):
        value = value.strip()
        if len(value) > 80 or not _NUMBER.fullmatch(value):
            raise ValueError(BAD_RPC)
    n = float(value)
    if not math.isfinite(n) or abs(n) > 1e10:
        raise ValueError(BAD_RPC)
    if n == 0 and isinstance(value, str) and re.search("[1-9]", value.lower().split("e")[0]):
        raise ValueError(BAD_RPC)  # reject silent underflow
    return n


def validate(data):
    """Canonical GDAL names and raw values in, numeric scalar/list values out."""
    if not isinstance(data, dict) or not _REQUIRED <= data.keys() <= _FIELDS:
        raise ValueError(BAD_RPC)
    result = {}
    for key, value in data.items():
        if key in _COEFFS:
            values = value.split() if isinstance(value, str) else value
            if not isinstance(values, list) or len(values) != 20:
                raise ValueError(BAD_RPC)
            result[key] = [_number(v) for v in values]
        else:
            result[key] = _number(value)
    return result


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError(BAD_RPC)
    return result


def _collect(pairs):
    """Normalize only the supported names and units, enforcing one value per slot."""
    data, numbered, headers = {}, {}, set()
    for key, value in pairs:
        if not key.isascii():
            raise ValueError(BAD_RPC)
        key = key.upper()
        if key in ("SATID", "BANDID", "SPECID"):
            if key in headers or not re.fullmatch(r'[A-Za-z0-9_.+ -]{1,80}', value):
                raise ValueError(BAD_RPC)
            if key == "SPECID" and value.upper() != "RPC00B":
                raise ValueError(BAD_RPC)
            headers.add(key)
            continue
        index = _INDEX.fullmatch(key)
        if index:
            name, i = index[1], int(index[2])
            slots = numbered.setdefault(name, {})
            if not 1 <= i <= 20 or i in slots:
                raise ValueError(BAD_RPC)
            slots[i] = value
            continue
        name = _ALIASES.get(key)
        if not name or name in data:
            raise ValueError(BAD_RPC)
        if name in _COEFFS:
            value = value.split(",") if "," in value else value.split()
        else:
            parts = value.split()
            allowed = (_PIXEL if name.startswith(("LINE_", "SAMP_")) else
                       _DEG if name.startswith(("LAT_", "LONG_")) else _METRE)
            if len(parts) != 1 and not (len(parts) == 2 and parts[1].lower() in allowed):
                raise ValueError(BAD_RPC)
            value = parts[0]
        data[name] = value
    for name, slots in numbered.items():
        if name in data or len(slots) != 20:
            raise ValueError(BAD_RPC)
        data[name] = [slots[i] for i in range(1,21)]
    return data


def _txt(text):
    # GDAL _RPC.TXT has fields like LINE_NUM_COEFF_1: 0.000123.
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([A-Za-z0-9_]+)\s*[:=]\s*(.+)", line.strip())
        if not match:
            raise ValueError(BAD_RPC)
        yield match[1], match[2].strip()


def _rpb(text):
    # GDAL and Maxar files omit semicolons on BEGIN_GROUP and END_GROUP.
    text = re.sub(r"(?im)^([ \t]*(?:BEGIN|START|END)_GROUP[ \t]*=[ \t]*IMAGE)[ \t]*$",
                  r"\1;", text.replace("\r\n", "\n").replace("\r", "\n"))
    state = "header"
    for block in text.split(";"):
        block = block.strip()
        if not block:
            continue
        if block.upper() == "END" and state == "closed":
            state = "done"
            continue
        key, sep, value = block.partition("=")
        key, value = key.strip().upper(), value.strip()
        if not sep or not value:
            raise ValueError(BAD_RPC)
        if key in ("BEGIN_GROUP", "START_GROUP") and value.upper() == "IMAGE" and state == "header":
            state = "image"
        elif key == "END_GROUP" and value.upper() == "IMAGE" and state == "image":
            state = "closed"
        elif key in ("SATID", "BANDID", "SPECID") and state in ("header", "image"):
            if value.startswith('"') and value.endswith('"'):
                value = value[1:-1]
            yield key, value
        elif state == "image":
            if _ALIASES.get(key) in _COEFFS:
                if not (value.startswith("(") and value.endswith(")")):
                    raise ValueError(BAD_RPC)
                value = value[1:-1].strip()
            yield key, value
        else:
            raise ValueError(BAD_RPC)
    if state not in ("closed", "done"):
        raise ValueError(BAD_RPC)


def _xml(text):
    # Only a standalone RPC record, never a general XML project. Refuse DTDs,
    # entities, processing instructions, namespace expansions and deep trees
    # before parsing. Nothing recursively resolves links, files or schemas.
    declaration = re.match(r"<\?xml\s[^?]*\?>", text)
    body = text[declaration.end():] if declaration else text
    if ("<!" in text or "<?" in body or "&" in text or "xmlns" in text.lower() or
            text.count("<") > 500):
        raise ValueError(BAD_RPC)
    root = ET.fromstring(text)
    for node in root.iter():
        if (not node.tag.isascii() or (len(node) and (node.text or "").strip())
                or (node.tail or "").strip()):
            raise ValueError(BAD_RPC)
    if root.tag == "PAMDataset":
        if root.attrib or len(root) != 1 or root[0].tag != "Metadata":
            raise ValueError(BAD_RPC)
        root = root[0]
    if root.tag in ("Metadata", "GDALMetadata"):
        pam = root.tag == "Metadata"
        if root.attrib != ({"domain":"RPC"} if pam else {}):
            raise ValueError(BAD_RPC)
        for node in root:
            name = node.get("key" if pam else "name", "")
            expected = {"key":name} if pam else {"domain":"RPC", "name":name}
            if len(node) or node.tag != ("MDI" if pam else "Item") or node.attrib != expected:
                raise ValueError(BAD_RPC)
            yield name, (node.text or "").strip()
        return
    if root.attrib or root.tag.upper() not in ("RPC", "RPC00B", "RPB"):
        raise ValueError(BAD_RPC)
    if root.tag.upper() == "RPB":
        images = [node for node in root if node.tag.upper() == "IMAGE"]
        if len(images) != 1 or images[0].attrib:
            raise ValueError(BAD_RPC)
        for node in root:
            if node is not images[0]:
                if node.tag.upper() not in ("SATID", "BANDID", "SPECID") or node.attrib or len(node):
                    raise ValueError(BAD_RPC)
                yield node.tag, (node.text or "").strip()
        root = images[0]
    for node in root:
        if len(node) == 1 and not node.attrib and node.tag.upper() == node[0].tag.upper()+"LIST":
            if _ALIASES.get(node[0].tag.upper()) not in _COEFFS:
                raise ValueError(BAD_RPC)
            node = node[0]
        if node.attrib or len(node):
            raise ValueError(BAD_RPC)
        yield node.tag, (node.text or "").strip()


def parse(text):
    if not isinstance(text, str) or len(text) > LIMIT:
        raise ValueError(BAD_RPC)
    text = text.removeprefix("\ufeff").strip()
    if not text or "\0" in text or re.search(r"[\ud800-\udfff]", text):
        raise ValueError(BAD_RPC)
    try:
        if text.startswith("{"):
            # Preserve number spellings until finite/range checks, including
            # values too small to survive conversion to a binary float.
            data = json.loads(text, object_pairs_hook=_unique, parse_float=str, parse_int=str)
            origin = "json"
        elif text.startswith("<"):
            data, origin = _collect(_xml(text)), "xml"
        elif re.search(r"(?i)\b(?:BEGIN|START)_GROUP\b", text):
            data, origin = _collect(_rpb(text)), "rpb"
        else:
            data, origin = _collect(_txt(text)), "rpc_txt"
        return validate(data), origin
    except (ValueError, TypeError, OverflowError, RecursionError, ET.ParseError, LookupError) as exc:
        raise ValueError(BAD_RPC) from exc
