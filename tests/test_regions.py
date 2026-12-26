"""Named regions and conservative, locally cached screening of actual TIFFs."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import numpy as np
import rasterio
import shapely as shp
from rasterio.transform import from_bounds

from bank import catalog, districts, facets, quality
from bank.server import LocalServer
from bank.scan import Inventory
from test_districts import scan, fixtures, image

WEST = shp.box(44,33,45,34)
INNER = (44.51,33.51,44.6,33.6)


def tag(path, **tags):
    with rasterio.open(path,"r+") as ds:
        ds.update_tags(**tags)


def rgb(path, kind="mixed"):
    data = np.zeros((3,96,96),dtype="uint8")
    data[:] = np.array([50,130,73])[:,None,None]
    data[:,:48,:] = 226
    if kind == "white":
        data[:] = 226
    if kind == "sand":
        data[:] = np.array([233,219,183])[:,None,None]
    with rasterio.open(path,"w",driver="GTiff",dtype="uint8",width=96,height=96,count=3,
                       photometric="RGB",nodata=226 if kind=="nodata" else None,
                       crs="EPSG:4326",transform=from_bounds(*INNER,96,96)) as ds:
        ds.write(data)
        if kind == "masked":
            ds.write_mask(np.where(data[0]==226,0,255).astype("uint8"))


def qa(path):
    pixels = np.zeros((64,64),dtype="uint16")
    pixels[:16] = 8
    pixels[16:32] = 8|32  # snow also flagged, exclude
    pixels[32:48] = 1|8   # fill, exclude from denominator
    with rasterio.open(path,"w",driver="GTiff",dtype="uint16",width=64,height=64,count=1,
                       crs="EPSG:4326",transform=from_bounds(*INNER,64,64)) as ds:
        ds.set_band_description(1,"QA_PIXEL")
        ds.update_tags(SPACECRAFT_ID="LANDSAT_9",COLLECTION_NUMBER="02")
        ds.write(pixels,1)


def populate(folder):
    folder.mkdir()
    for i in range(7):
        path = folder / f"Scene-202{i}.tif"
        image(path, INNER)
        tag(path, CLOUD_COVER=str(i*10), DATE_ACQUIRED=f"202{i}-02-04")
    rgb(folder / "RGB.tif")
    image(folder / "outside.tif", (45,34,45.5,34.5))
    image(folder / "missing.tif", None)
    (folder / "broken.tif").write_bytes(b"broken")


def edit(db, item, action, geom=None, **kw):
    return districts.edit(db,dict(action=action,oldPath=item["path"],target=item["key"],**kw),geom)


def names(db,view="all",**params):
    result = catalog.results(db,dict(view=view,**params))
    return {p["name"] for p in result["items"]}


class RegionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)/"ورودی"
        self.folder.mkdir()
        self.server = LocalServer(Path(temp.name),0)
        self.addCleanup(self.server.server_close)
        self.data = self.server.database

    def scan(self):
        with patch.object(Inventory,"LIMIT",2):
            scan(self.server,self.folder)

    def test_edit_overlap_and_restart(self):
        fixtures(self.folder)
        self.scan()
        before = {p:p.read_bytes() for p in self.folder.iterdir()}
        with catalog.connection(self.data) as db:
            a = districts.edit(db,dict(action="create",name="روستای یک",parent="ایران / گیلان"),
                               WEST.difference(shp.box(44.1,33.1,44.4,33.4)))
            b = districts.edit(db,dict(action="create",name="دو"),shp.box(45,33,46,34))
            self.assertEqual(names(db,project=a["key"]),{"inside.tif","shared.tif"})
            self.assertEqual(names(db,project=b["key"]),{"shared.tif"})
            self.assertEqual(a["counts"]["total"],2)
            for name in ("دو", "", "../test", "x\u202e"):
                with self.assertRaises(ValueError):
                    edit(db,a,"rename",name=name)
            c = edit(db,a,"rename",name="کوه‌پایه",parent="استان / شهرستان")
            self.assertEqual(c["key"],a["key"])
            with self.assertRaises(ValueError):
                edit(db,a,"delete")
        with catalog.connection(self.data) as db:
            self.assertIn("استان / شهرستان / کوه‌پایه",[i["path"] for i in districts.listing(db)])
            changed = edit(db,c,"reshape",shp.box(44.15,33.15,44.35,33.35))
            self.assertEqual(names(db,project=changed["key"]),{"hole.tif"})
            self.assertNotEqual(changed["key"],c["key"])
            with self.assertRaises(ValueError):
                edit(db,c,"delete")
            edit(db,changed,"delete")
            self.assertEqual(len(districts.listing(db)),1)
            self.assertEqual(names(db,project=b["key"]),{"shared.tif"})
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
        self.assertEqual({p:p.read_bytes() for p in self.folder.iterdir()},before)

    def test_cancellation_is_atomic(self):
        fixtures(self.folder)
        self.scan()
        stop = Mock()
        stop.is_set.side_effect = [False,False,False,True]
        with self.assertRaises(ValueError), catalog.connection(self.data) as db:
            districts.edit(db,dict(action="create",name="موقت"),WEST,stop)
        with catalog.connection(self.data) as db:
            self.assertEqual(districts.listing(db),[])
            self.assertEqual(db.execute("SELECT count(*) FROM district_images").fetchone()[0],0)

    def test_quality_nodata_and_pin(self):
        fixtures(self.folder)
        tag(self.folder/"inside.tif",CLOUD_COVER="20.0%")
        tag(self.folder/"missing.tif",CLOUDY_PIXEL_PERCENTAGE="82.2")
        tag(self.folder/"touch.tif",CLOUD_COVER="100.1")
        tag(self.folder/"hole.tif",CLOUD_COVER="15",CLOUDY_PIXEL_PERCENTAGE="80")
        tag(self.folder/"outside.tif",CLOUD_COVER="0")
        for kind in ("mixed","white","sand","nodata","masked"):
            rgb(self.folder/(kind+".tif"),kind)
        qa(self.folder/"qa.tif")
        (self.folder/"bad.tif").write_bytes(b"not an image")
        self.scan()
        with catalog.connection(self.data) as db:
            self.assertEqual(names(db,"cloudy"),{"inside.tif","missing.tif","qa.tif"})
            self.assertEqual(names(db,"estimated"),{"mixed.tif"})
            self.assertEqual(names(db,"failed"),{"bad.tif"})
            self.assertEqual(names(db,"missing"),{"missing.tif"})
            self.assertEqual(names(db,"unknown"),{v+".tif" for v in
                 ("bad","shared","touch","hole","white","sand","nodata","masked")})
            rows = {i["name"]:i for i in catalog.results(db,{})["items"]}
            self.assertAlmostEqual(rows["qa.tif"]["cloud_pct"],100/3)
            self.assertEqual(rows["qa.tif"]["cloud_source"],"QA_PIXEL")
            self.assertAlmostEqual(rows["mixed.tif"]["cloud_pct"],50,delta=.1)
            self.assertEqual(rows["outside.tif"]["cloud_pct"],0)
            catalog.set_location(db,self.server.scanner.atlas,rows["missing.tif"]["id"],44.5,33.5)
            self.assertEqual(names(db,"missing"),{"missing.tif"})
            a = districts.edit(db,dict(action="create",name="روستا"),WEST)
            self.assertEqual(names(db,"cloudy",project=a["key"]),{"inside.tif","qa.tif"})
            self.assertEqual(a["counts"]["estimated"],1)
            for invalid in (0,-20,True,1.5,101,"5"):
                with self.assertRaises(ValueError):
                    quality.configure(db,invalid)
            quality.configure(db,34)
        with catalog.connection(self.data) as db:
            self.assertEqual(quality.threshold(db),34)
            self.assertEqual(names(db,"cloudy"),{"missing.tif"})
            totals = catalog.summary(db,False)
            for key in quality.LABELS:
                self.assertEqual(len(names(db,key)),totals["total" if key=="all" else key])

    def test_automatic_moves_removals_backfill_and_invalidation(self):
        fixtures(self.folder)
        self.scan()
        with catalog.connection(self.data) as db:
            a = districts.edit(db,dict(action="create",name="روستا"),WEST)
            db.execute("UPDATE images SET favorite=1,cloud_source=NULL WHERE name='inside.tif'")
        live = self.server.scanner
        def cycle(pending=None):
            with patch.object(Inventory,"LIMIT",2):
                result = live.run(self.folder,1,pending or set())
            self.assertFalse(live.offline)
            return result
        cycle()
        with patch("bank.scan.image_metadata",side_effect=AssertionError("unchanged")):
            cycle()
        new = self.folder/"cloud.tif"
        image(new,INNER)
        tag(new,CLOUD_COVER="78")
        cycle()
        with catalog.connection(self.data) as db:
            self.assertEqual(names(db,"favorites"),{"inside.tif"})
            self.assertEqual(names(db,"cloudy",project=a["key"]),{"cloud.tif"})
            self.assertEqual(districts.listing(db)[0]["count"],4)
            ident = db.execute("SELECT id FROM images WHERE name='cloud.tif'").fetchone()[0]
        moved = new.rename(self.folder/"renamed.tif")
        cycle()
        with catalog.connection(self.data) as db:
            self.assertEqual(names(db,"cloudy",project=a["key"]),{"renamed.tif"})
            self.assertEqual(db.execute("SELECT id FROM images WHERE name='renamed.tif'").fetchone()[0],ident)
        tag(moved,CLOUD_COVER="1")
        cycle()
        with catalog.connection(self.data) as db:
            self.assertEqual(facets.counts(db)["cloudy"],0)
        moved.rename(self.folder.parent/"safe.tif")
        pending = cycle()
        self.assertEqual(pending,{ident})
        cycle(pending)
        with catalog.connection(self.data) as db:
            self.assertEqual(districts.listing(db)[0]["count"],3)
            self.assertEqual(facets.counts(db)["total"],6)
            self.assertEqual(db.execute("SELECT sum(n) FROM geo_cells").fetchone()[0],5)
        (self.folder.parent/"safe.tif").rename(moved)
        cycle()
        with catalog.connection(self.data) as db:
            self.assertEqual(districts.listing(db)[0]["count"],4)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
