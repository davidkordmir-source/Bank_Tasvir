import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
import shapefile
import shapely as shp
from rasterio.transform import from_bounds

from bank import catalog, districts, shapes
from bank.server import LocalServer
from test_layers import payload, archive

WEST = "حي النور"
EAST = "الكرادة"
FORM = dict(country="COUNTRY",city="CITY",field="LABEL")


def districts_zip(encoding="utf-8"):
    streams = {ext: io.BytesIO() for ext in ("shp","shx","dbf")}
    with shapefile.Writer(**streams,encoding=encoding) as writer:
        for field in ("COUNTRY","CITY","LABEL"):
            writer.field(field,"C",size=40)
        writer.null()
        writer.record("ignore","ignore","ignore")
        for x,name in ((44,WEST),(45,EAST)):
            rings = [[(x,33),(x,34),(x+1,34),(x+1,33),(x,33)]]
            if x == 44:
                rings.append([(44.1,33.1),(44.4,33.1),(44.4,33.4),(44.1,33.4),(44.1,33.1)])
            writer.poly(rings)
            writer.record("عراق","بغداد",name)
    files = {"iraq."+key:f.getvalue() for key,f in streams.items()}
    files["iraq.prj"] = rasterio.CRS.from_epsg(4326).to_wkt(version="WKT1_ESRI").encode()
    files["iraq.cpg"] = encoding.encode()
    return archive(files)


def layer(encoding="utf-8"):
    result = []
    ui,_ = shapes.read_layer(payload({"iraq.zip":districts_zip(encoding)}),result)
    assert ui["fields"][2]["sample"] == WEST
    return result[0]


def image(path, bounds):
    attrs = dict(crs="EPSG:4326",transform=from_bounds(*bounds,32,32)) if bounds else {}
    with rasterio.open(path, "w", driver="GTiff",width=32,height=32,count=1,
                       dtype="uint8",nodata=0,**attrs) as ds:
        data = np.ones((32,32),dtype="uint8")
        data[8:24,8:24] = 0
        ds.write(data,1)


def fixtures(folder):
    for name,bounds in {
        "inside":(44.5,33.5,44.8,33.8), "shared":(44.8,33.3,45.2,33.6),
        "touch":(43,33,44,34), "hole":(44.2,33.2,44.3,33.3),
        "outside":(46.5,33,47,34), "missing":None}.items():
        image(folder/(name+".tif"),bounds)


def scan(server,folder):
    server.scanner.start(str(folder))
    server.scanner.worker.join(timeout=10)
    state = server.scanner.snapshot()
    assert state["phase"] == "done",state


class DistrictTests(unittest.TestCase):
    def test_scan_restart_update_and_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"source"
            folder.mkdir()
            fixtures(folder)
            before = {p:p.read_bytes() for p in folder.iterdir()}
            with LocalServer(Path(tmp),0) as server:
                scan(server,folder)
                with catalog.connection(server.database) as db:
                    db.execute("UPDATE images SET favorite=1 WHERE name='inside.tif'")
                    with patch("rasterio.open",side_effect=AssertionError("unexpected TIFF access")):
                        result = districts.create(db, layer(), FORM)
                        self.assertEqual(result["count"],2)
                        self.assertEqual(result["first"]["path"],"عراق / بغداد / "+WEST)
                        self.assertEqual(districts.create(db,layer("cp1256"),FORM),result)
                    self.assertEqual(len(districts.listing(db)),2)
                    params = dict(project=result["first"]["key"],sort="best")
                    items = catalog.results(db,params)["items"]
                    self.assertEqual({item["name"] for item in items},{"inside.tif","shared.tif"})
                    self.assertEqual(sum(i["favorite"] for i in items),1)
                    self.assertEqual(db.execute("SELECT count(*) FROM district_images").fetchone()[0],3)
                    record = next(i for i in items if i["name"]=="shared.tif")
                    geom = districts.resolve(db,params["project"])
                    districts.remember(db,record,geom,{"valid":12.5})
                    self.assertEqual({p:p.read_bytes() for p in folder.iterdir()},before)
            with LocalServer(Path(tmp),0) as server:
                with catalog.connection(server.database) as db:
                    items = catalog.results(db,params)["items"]
                    self.assertEqual([i["measurement"]["valid"] for i in items if "measurement" in i],[12.5])
                    other = next(i for i in districts.listing(db) if i["path"].endswith(EAST))
                    other_key = districts.project(db,other["id"])["key"]
                    east = catalog.results(db,dict(project=other_key))["items"]
                    self.assertEqual([i["name"] for i in east],["shared.tif"])
                    self.assertNotIn("measurement",east[0])
                image(folder/"new.tif",(45.1,33.2,45.3,33.6))
                image(folder/"shared.tif",(44.6,33.1,44.7,33.2))
                (folder/"inside.tif").unlink()
                scan(server,folder)
                scan(server,folder)
                with catalog.connection(server.database) as db:
                    items = catalog.results(db,params)["items"]
                    self.assertEqual([i["name"] for i in items],["shared.tif"])
                    self.assertNotIn("measurement",items[0])
                    east = catalog.results(db,dict(project=other_key))["items"]
                    self.assertEqual([i["name"] for i in east],["new.tif"])
                    self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_manual_group_replace_and_index(self):
        with catalog.connection(":memory:") as db:
            db.executescript(catalog.SCHEMA)
            db.execute("INSERT INTO roots(id,path) VALUES(1,'archive')")
            db.executescript("""WITH RECURSIVE seq(i) AS
                (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<100000)
                INSERT INTO images(root_id,path,name,west,east,south,north,outline,crs)
                SELECT 1, i||'.tif', i, 1, 2, 1, 2,'invalid if read','EPSG:4326' FROM seq""")
            form = dict(parent="عراق / بغداد",name="محلهٔ فارسی")
            data = layer()
            box = shp.box(45.2,33.3,45.3,33.4)
            catalog.save_images(db,[dict(path="test",name="t",root_id=1,west=45.2,east=45.3,
                south=33.3,north=33.4,lon=45.25,lat=33.35,geo_state="native",outline=shp.to_geojson(box),crs="EPSG:4326")])
            with patch("bank.districts.overlap",wraps=districts.overlap) as check:
                result = districts.create(db,data,form)
                self.assertEqual(check.call_count,1)
            self.assertEqual(result["count"],1)
            self.assertEqual(districts.listing(db)[0]["count"],1)
            changed = ([shp.box(44,33,45,34)],None)
            with self.assertRaisesRegex(ValueError,"جایگزینی"):
                districts.create(db,changed,form)
            districts.create(db,changed,dict(form,replace=True))
            with self.assertRaisesRegex(ValueError,"تغییر"):
                districts.resolve(db,result["first"]["key"])
            self.assertEqual(districts.listing(db)[0]["count"],0)
            with self.assertRaises(ValueError):
                districts.create(db,data,dict(field="missing"))
