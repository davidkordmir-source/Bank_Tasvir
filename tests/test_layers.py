import base64
import gzip
import io
import json
import threading
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

import rasterio
import shapefile
import shapely
from PIL import Image
from rasterio.warp import transform

from bank.geo import DATA
from bank.server import LocalServer
from bank.shapes import read_layer


def fixture(kind="polygon", epsg=32639):
    streams = {ext: io.BytesIO() for ext in ("shp", "shx", "dbf")}
    def project(points):
        xs, ys = zip(*points)
        return list(zip(*transform("EPSG:4326", f"EPSG:{epsg}", xs, ys)))
    with shapefile.Writer(**streams) as writer:
        writer.field("label", "C", size=32)
        writer.record("آزمایش")
        if kind == "point":
            writer.point(*project([(50.5, 35.5)])[0])
        elif kind == "multi":
            writer.multipoint(project([(50,35),(51,36)]))
        elif kind == "line":
            writer.line([project([(50,35),(51,36)])])
        else:
            writer.poly([project([(50,35),(50,36),(51,36),(51,35),(50,35)]),
                         project([(50.2,35.2),(50.4,35.2),(50.4,35.4),(50.2,35.4),(50.2,35.2)])])
    files = {"نقشه."+ext: stream.getvalue() for ext,stream in streams.items()}
    files["نقشه.prj"] = rasterio.CRS.from_epsg(epsg).to_wkt(version="WKT1_ESRI").encode()
    files["نقشه.cpg"] = b"UTF-8"
    return files


def archive(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w",compression=zipfile.ZIP_DEFLATED) as zipped:
        for name,raw in files.items():
            zipped.writestr(name,raw)
    return buf.getvalue()


def payload(files):
    return [{"name":name,"data":base64.b64encode(data).decode()} for name,data in files.items()]


class ShapeTests(unittest.TestCase):
    def test_all_types_and_reprojection(self):
        for kind,expected in (("point","Point"),("multi","MultiPoint"),("line","LineString"),("polygon","Polygon")):
            for epsg in (4326, 3857, 32639):
                with self.subTest(kind=kind, epsg=epsg):
                    data, area = read_layer(payload(fixture(kind,epsg)))
                    self.assertEqual(data["count"],1)
                    if expected == "Polygon":
                        self.assertAlmostEqual(area.area,.96,places=6)
                        self.assertFalse(area.covers(shapely.Point(50.3,35.3)))
                    else:
                        self.assertIsNone(area)
                        g = shapely.geometry.shape(data["geometry"]).geoms[0]
                        self.assertEqual(g.geom_type,expected)
                        self.assertAlmostEqual(g.centroid.x,50.5)
                        self.assertAlmostEqual(g.centroid.y,35.5)

    def test_zip_folder_and_optional_encoding(self):
        files = {"map/"+name.upper():raw for name,raw in fixture().items() if not name.endswith("cpg")}
        files["map/نقشه.shp.xml"] = b"metadata"
        data, area = read_layer(payload({"a.ZIP":archive(files)}))
        self.assertEqual(data["crs"], "EPSG:32639")
        self.assertAlmostEqual(area.area,.96)

    def test_invalid_incomplete_or_ambiguous(self):
        files = fixture()
        for suffix in ("shp","shx","dbf","prj"):
            with self.assertRaises(ValueError):
                read_layer(payload({k:v for k,v in files.items() if not k.endswith(suffix)}))
        for bad in ({"نقشه.shx":b"truncated"},{"نقشه.prj":b"unknown"}, {"other.shp":b""},
                    {"../unrelated.txt":b""}, {"nested.zip":b""}):
            with self.assertRaises(ValueError):
                read_layer(payload({"z.zip":archive({**files,**bad})}))
        with self.assertRaises(ValueError):
            read_layer(payload({"broken.zip":b"not a valid archive"}))

    def test_import_limits(self):
        files = fixture()
        for key in ("MAX_UPLOAD", "MAX_EXPANDED", "MAX_POINTS", "MAX_FEATURES"):
            with patch("bank.shapes."+key, 0), self.assertRaises(ValueError):
                read_layer(payload({"project.zip":archive(files)}))


class AtlasTests(unittest.TestCase):
    def test_complete_world_at_all_levels_and_real_detail(self):
        with zipfile.ZipFile(DATA/"atlas.zip") as atlas:
            self.assertIsNone(atlas.testzip())
            self.assertGreater(len(json.loads(gzip.decompress(atlas.read("cities.json")))),7000)
            for z in range(6):
                for x in range(2**(z+1)):
                    for y in range(2**z):
                        raw = atlas.read(f"r/{z}/{x}/{y}.webp")
                        self.assertEqual(raw[:4],b"RIFF")
                        if z in (0,2,4,5):
                            self.assertIn(f"v/{z}/{x}/{y}.json",atlas.NameToInfo)
            # Compare the same footprint near the Strait of Hormuz at two levels.
            x,y = 41,11
            image = Image.open(io.BytesIO(atlas.read(f"r/5/{x}/{y}.webp"))).convert("RGB")
            parent = Image.open(io.BytesIO(atlas.read(f"r/4/{x//2}/{y//2}.webp")))
            scaled = parent.crop((128,128,256,256)).resize((256,256))
            self.assertEqual(image.size,(256,256))
            self.assertNotEqual(image.tobytes(),scaled.tobytes())
            detail = json.loads(gzip.decompress(atlas.read(f"v/5/{x}/{y}.json")))
            self.assertGreater(sum(len(line) for line in detail[0]),100)

    def test_tiles_do_not_access_database_or_raster(self):
        with tempfile.TemporaryDirectory() as work, LocalServer(Path(work),0) as server:
            worker = threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                with patch("bank.catalog.connection",side_effect=AssertionError), patch("rasterio.open",side_effect=AssertionError):
                    for tile in ("r/0/0/0.webp","r/5/63/31.webp","v/5/0/0.json","cities.json"):
                        url=f"http://127.0.0.1:{server.server_port}/atlas/{tile}"
                        with urllib.request.urlopen(url,timeout=5) as response:
                            self.assertEqual(response.status,200)
                            self.assertIn("max-age",response.headers["Cache-Control"])
                            if tile.endswith("json"):
                                self.assertEqual(response.headers["Content-Encoding"],"gzip")
                                json.loads(gzip.decompress(response.read()))
            finally:
                server.shutdown()
                worker.join()
