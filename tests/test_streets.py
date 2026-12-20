import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen
from zipfile import ZipFile

from bank.geo import DATA
from bank.server import LocalServer
from bank.streets import Streets


class StreetTests(unittest.TestCase):
    def test_baghdad_levels_names_and_license(self):
        with ZipFile(DATA/"baghdad.btmap") as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.read("ODbL-1.0.txt"),(DATA/"ODbL-1.0.txt").read_bytes())
            meta = json.loads(z.read("map.json"))
            self.assertEqual(meta["license"],"ODbL-1.0")
            self.assertIn("OpenStreetMap",meta["attribution"])
            self.assertGreater(meta["counts"]["7"],50000)
            self.assertGreater(meta["counts"]["0"],1000)
            all_types = {}
            names = set()
            for level in meta["levels"]:
                kinds = set()
                for path in z.namelist():
                    if path.startswith(f"{level}/"):
                        for kind,label,lines in json.loads(z.read(path)):
                            kinds.add(kind)
                            if label:
                                names.add(label)
                            self.assertTrue(lines and len(lines[0])%2==0)
                all_types[level] = kinds
            self.assertIn("بغداد",names)
            self.assertGreater(len(names),500)
            self.assertNotIn(7,all_types[8])
            self.assertTrue({0,2,3,6,7,8,9,10,12,14}.issubset(all_types[12]))

    def test_additional_maps_and_invalid_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"maps").mkdir()
            (root/"maps/broken.btmap").write_bytes(b"not a package")
            with ZipFile(DATA/"baghdad.btmap") as source:
                meta = json.loads(source.read("map.json"))
            meta.update(title="منطقهٔ دوم",extent={"type":"Polygon","coordinates":[
                [[50,34],[51,34],[51,35],[50,35],[50,34]]]})
            with ZipFile(root/"another.btmap","w") as z:
                z.writestr("map.json",json.dumps(meta))
                z.writestr("ODbL-1.0.txt",(DATA/"ODbL-1.0.txt").read_bytes())
                z.writestr("10/1309/312.json","[]")
            streets = Streets(root,root)
            try:
                self.assertEqual(streets.errors,1)
                self.assertEqual(len(streets.maps),2)
                key = streets.maps[0]["id"]
                self.assertEqual(streets.tile(key,"10/1309/312.json"),b"[]")
                with self.assertRaises(ValueError):
                    streets.tile(key,"map.json")
                with self.assertRaises(ValueError):
                    streets.tile(key,"20/0/0.json")
            finally:
                streets.close()

    def test_http_tile_without_catalog_or_tiff(self):
        with tempfile.TemporaryDirectory() as tmp, LocalServer(Path(tmp),0) as server:
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}/streets"
                with patch("bank.catalog.connection",side_effect=AssertionError), patch("rasterio.open",side_effect=AssertionError):
                    with urlopen(base) as response:
                        key = json.load(response)["maps"][0]["id"]
                    for z in (8,10,12):
                        x,y = int(224.40*2**z/180),int(56.68*2**z/180)
                        with urlopen(f"{base}/{key}/{z}/{x}/{y}.json") as response:
                            self.assertIn("max-age",response.headers["Cache-Control"])
                            self.assertGreater(len(json.load(response)),10)
            finally:
                server.shutdown()
                thread.join()
