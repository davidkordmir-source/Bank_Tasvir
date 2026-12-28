"""Atlas Dream display and command boundaries, without a display server."""
import json
from pathlib import Path
import tempfile
import unittest

from bank import atlas_dream as dream, catalog, recovery
from test_mosaic import Atlas


def luminance(color):
    channels = [v / 255 for v in bytes.fromhex(color[1:])]
    return sum(weight*(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4)
               for weight,v in zip((.2126,.7152,.0722), channels))


def contrast(a, b):
    low, high = sorted((luminance(a),luminance(b)))
    return (high+.05)/(low+.05)


class DesignTest(unittest.TestCase):
    def test_command_set_assets(self):
        entries = dream.DESIGN["commands"]
        self.assertEqual(len(entries),len({entry["id"] for entry in entries}))
        for item in entries:
            self.assertRegex(item["id"], "^[a-zA-Z]+$")
            self.assertTrue(item["title"] and item["words"])
            self.assertIn(item["icon"], dream.DESIGN["icons"])
        for path in dream.DESIGN["icons"].values():
            self.assertRegex(path, r"^[Mm][-+,. A-Za-z0-9]+$")
            self.assertNotIn("url", path.lower())

    def test_platform_defaults(self):
        for platform in ("native","web"):
            default = dream.defaults(platform)
            self.assertEqual(dream.checked_keys(platform,default),{})
            self.assertEqual(default["palette"],"Ctrl+K")
            self.assertEqual(default["focus"],"Ctrl+Shift+F")
        self.assertEqual(dream.defaults("web")["goto"],"Alt+J")
        self.assertEqual(dream.defaults("native")["projects"],"Ctrl+Shift+P")

    def test_distinct_geometry_and_contrast(self):
        self.assertEqual(set(dream.THEMES),{"graphite","ocean","ice"})
        for prop in ("radius","inset","shelf","ratio","title","weight"):
            self.assertEqual(len({t[prop] for t in dream.THEMES.values()}),3)
        for key,t in dream.THEMES.items():
            for ink in ("ink","muted","accent","blue"):
                for bg in ("surface","panel","card","selected","hover","gradient"):
                    with self.subTest(key=key,fg=ink,bg=bg):
                        self.assertGreaterEqual(contrast(t[ink],t[bg]),4.5)
            self.assertGreaterEqual(contrast(t["on_accent"],t["accent"]),4.5)

    def test_validation_preserves_existing_theme_names(self):
        for name in dream.THEMES:
            self.assertEqual(dream.theme_key(name),name)
        for name in ("",None,False,{},["ice"],"external.invalid"):
            self.assertEqual(dream.theme_key(name),"graphite")

    def test_desktop_ocean_survives_old_launch_and_respects_new_legacy_choice(self):
        for old, other in (("ice", "graphite"), ("graphite", "ice")):
            self.assertEqual(dream.desktop_theme(old, None), old)
            self.assertEqual(dream.desktop_theme(old, old), "ocean")
            self.assertEqual(dream.desktop_theme(other, old), other)
            self.assertEqual(dream.desktop_theme(old, [old]), old)
        self.assertEqual(dream.desktop_theme("ocean", None), "ocean")
        self.assertEqual(dream.desktop_theme("broken", "broken"), "graphite")

    def test_assign_disable_swap_and_restore(self):
        for kind in ("web","native"):
            d=dream.defaults(kind)
            self.assertEqual(dream.checked_keys(kind,{"map":"","archive":d["map"]}),
                             {"map":"","archive":d["map"]})
            swap = dict(map=d["archive"], archive=d["map"])
            self.assertEqual(dream.checked_keys(kind,swap),swap)
            self.assertEqual(dream.checked_keys(kind,{"map":d["map"]}),{})

    def test_conflict_with_defaults_and_other_assignments(self):
        for kind in ("web","native"):
            for options in ({"map":"Ctrl+K"},dict(map="Alt+Y",archive="Alt+Y")):
                with self.assertRaisesRegex(ValueError,"تداخل"):
                    dream.checked_keys(kind,options)

    def test_reserved_and_non_command_values(self):
        for kind in ("web","native"):
            for value in ("/","Ctrl+C","Ctrl+V","Alt+F4","Alt+Tab","Ctrl+=","Ctrl+Shift+I",
                          "Shift+A","Escape","Ctrl+K, Alt+D","A","Ctrl+ﺱ","Ctrl+Y\n","F13","a"*4096,[],1,None):
                with self.subTest(kind=kind,value=value), self.assertRaises(ValueError):
                    dream.checked_keys(kind,{"map":value})
            for bad in ({"__proto__":"Ctrl+K"},{"arbitrary":"Alt+X"},True,None,[]):
                with self.assertRaises(ValueError):
                    dream.checked_keys(kind,bad)
        with self.assertRaises(ValueError):
            dream.checked_keys("native",{"search":"/"})
        with self.assertRaises(ValueError):
            dream.checked_keys("web",{"map":"Ctrl+T"})
        with self.assertRaises(ValueError):
            dream.checked_keys("native",{"back":"Alt+Y"})

    def test_reject_malformed_preferences(self):
        data = dict(version=1,theme="ice",keys={},economy=False,reduced=True)
        self.assertEqual(dream.validate(data),data)
        for key,value in (("version",True),("version",2),("theme","file:///"),("reduced",1),
                          ("keys",[]),("economy","true"),("path","/external")):
            with self.assertRaises(ValueError):
                dream.validate({**data,key:value})
        for item in (None, {}, [], {**data,"keys":{"palette":"Ctrl+L"}}):
            with self.assertRaises(ValueError):
                dream.validate(item)


class PreferencesTest(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path=root/"catalog.sqlite"
        catalog.initialize(self.path,Atlas())
        self.db=self.enterContext(catalog.connection(self.path))

    def test_first_read_is_side_effect_free(self):
        before=self.db.total_changes
        self.assertEqual(dream.web_settings(self.db,{"action":"get"}),
                         dict(version=1,theme="graphite",reduced=False,economy=False,keys={}))
        self.assertEqual(self.db.total_changes,before)

    def test_prune_defaults_restore_and_keep_layouts(self):
        recovery.layouts(self.db, "web",dict(layouts=[dict(name="میز",config="{}")]))
        before=list(self.db.execute("SELECT k,v FROM profile_state ORDER BY k"))
        data=dict(version=1,theme="ice",reduced=False,economy=True,keys={"projects":"Alt+Y","goto":"Alt+J"})
        got=dream.web_settings(self.db,dict(action="save",value=data))
        self.assertEqual(got["keys"],{"projects":"Alt+Y"})
        self.db.commit()
        catalog.initialize(self.path, Atlas())
        with catalog.connection(self.path) as db:
            self.assertEqual(dream.web_settings(db,dict(action="get")),got)
            self.assertEqual(recovery.layouts(db,"web")["layouts"][0]["name"],"میز")
            self.assertEqual(list(db.execute("SELECT k,v FROM profile_state WHERE k<>? ORDER BY k",(dream.WEB_KEY,))),before)
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0],"ok")

    def test_corrupt_or_future_settings_are_not_rewritten_on_open(self):
        for broken in ("[","{"*800," "*4100,json.dumps({"version":999}),"null"):
            self.db.execute("INSERT OR REPLACE INTO profile_state VALUES(?,?)",(dream.WEB_KEY,broken))
            self.assertEqual(dream.web_settings(self.db,dict(action="get"))["theme"],"graphite")
            self.assertEqual(self.db.execute("SELECT v FROM profile_state WHERE k=?",(dream.WEB_KEY,)).fetchone()[0],broken)

    def test_save_is_atomic(self):
        previous=dream.web_settings(self.db,dict(action="get"))
        for payload in ({"value":previous},{"action":"get","save":True},{"action":"save"},
                        {"action":"save","value":{**previous,"keys":{"help":"Ctrl+K"}}}):
            with self.assertRaises(ValueError):
                dream.web_settings(self.db,payload)
        self.assertEqual(dream.web_settings(self.db,dict(action="get")),previous)
