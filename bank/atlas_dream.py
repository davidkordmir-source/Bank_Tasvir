"""Atlas Dream UI preferences. Fixed command IDs, never paths or executable text."""
import json
from pathlib import Path
import re

DESIGN = json.loads((Path(__file__).parent / "data" / "atlas-dream.json").read_text(encoding="utf-8"))
THEMES = DESIGN["themes"]
WEB_KEY = "atlas.web.v1"
BAD = "تنظیمات ظاهر یا میان‌بر معتبر نیست."
RESERVED = "این ترکیب برای سیستم یا ویرایش متن رزرو شده است."
SINGLE = re.compile(r"(?:(?:Ctrl\+(?:Alt\+)?|Alt\+)(?:Shift\+)?(?:[A-Z0-9]|Space|Return|[+-])|F(?:[1-9]|1[0-2]))")


def commands(platform):
    return {entry["id"]:entry for entry in DESIGN["commands"] if entry[platform] is not None}


def defaults(platform):
    return {k:v[platform] for k,v in commands(platform).items()}


def checked_keys(platform, overrides):
    """Validate the entire assignment including the bindings the user did not edit."""
    entries = commands(platform)
    default = defaults(platform)
    if not isinstance(overrides, dict) or overrides.keys() - entries.keys():
        raise ValueError(BAD)
    reserved = set(DESIGN["reserved"])
    if platform == "web":
        reserved.update(DESIGN["webReserved"])
    assigned = {}
    result = {}
    for key, command in entries.items():
        value = overrides.get(key, default[key])
        if not isinstance(value, str) or len(value) > 24:
            raise ValueError(BAD)
        if value:
            if value in reserved or (value == "/" and (key != "search" or platform != "web")):
                raise ValueError(RESERVED)
            if value != "/" and not SINGLE.fullmatch(value):
                raise ValueError(BAD)
            if value in assigned:
                names = [entries[assigned[value]]["title"], command["title"]]
                raise ValueError("تداخل میان‌بر میان «" + "» و «".join(names) + "»")
            assigned[value] = key
        if value != default[key]:
            result[key] = value
    return result


def theme_key(value):
    # Keep the 0.20 and 1.2.4 identifiers, so old workspace.ini files stay usable.
    return value if isinstance(value, str) and value in THEMES else "graphite"


def desktop_theme(previous, ocean_base):
    # Versions through 1.2.4 rewrite unrecognised keys on startup. A legacy
    # theme changed deliberately in the older app must still take precedence.
    if previous in ("graphite", "ice") and previous == ocean_base:
        return "ocean"
    return theme_key(previous)


def validate(value):
    if (not isinstance(value, dict) or set(value) != {"version", "theme", "reduced", "economy", "keys"}
            or type(value["version"]) is not int or value["version"] != DESIGN["version"]
            or value["theme"] != theme_key(value["theme"]) or type(value["reduced"]) is not bool
            or type(value["economy"]) is not bool):
        raise ValueError(BAD)
    return dict(value, keys=checked_keys("web", value["keys"]))


def web_settings(db, body):
    """Use the existing profile, even when the loopback server chooses a new port."""
    if body == {"action":"get"}:
        row = db.execute("SELECT v FROM profile_state WHERE k=?", (WEB_KEY,)).fetchone()
        if row and isinstance(row[0], str) and len(row[0]) <= 4096:
            try:
                return validate(json.loads(row[0]))
            except (TypeError, ValueError, RecursionError):
                pass
        return dict(version=DESIGN["version"], theme="graphite", reduced=False, economy=False, keys={})
    if body.get("action") != "save" or set(body) != {"action", "value"}:
        raise ValueError(BAD)
    value = validate(body["value"])
    db.execute("INSERT OR REPLACE INTO profile_state VALUES(?,?)", (WEB_KEY, json.dumps(value)))
    return value
