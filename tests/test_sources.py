"""Worldwide local geolocation and independent source subscriptions."""
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from bank import catalog, districts, facets
from bank.geo import Atlas, image_metadata
from bank.server import LocalServer, get_image
from test_regions import WEST, INNER, image, tag


def wait(condition):
    deadline = time.monotonic()+12
    while not condition():
        if time.monotonic()>deadline:
            raise AssertionError("timeout waiting for background reconciliation")
        time.sleep(.03)


class SourceTests(unittest.TestCase):
    def test_identify_centers(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket,"connect",side_effect=AssertionError("network")):
            atlas = Atlas()
            for i,(lon,lat,iso) in enumerate(((51.39,35.69,"ir"),(139.7,35.69,"jp"),(2.35,48.85,"fr"),
                    (-74,40.71,"us"),(-43.2,-22.91,"br"),(0,0,""))):
                bounds = transform_bounds("EPSG:4326","EPSG:3857",lon-.001,lat-.001,lon+.001,lat+.001)
                path = Path(tmp)/f"{i}.tif"
                with rasterio.open(path,"w",driver="GTiff",dtype="uint8",width=32,height=32,count=1,
                        crs="EPSG:3857",transform=from_bounds(*bounds,32,32)) as ds:
                    ds.write(np.ones((32,32),dtype="uint8"),1)
                record = image_metadata(path,atlas)
                self.assertAlmostEqual(record["lon"],lon,places=6)
                self.assertAlmostEqual(record["lat"],lat,places=6)
                self.assertEqual(record["iso"],iso)
                self.assertTrue(record["outline"])
                if iso:
                    self.assertTrue(record["region"])
                    self.assertTrue(record["nearby"])
                    self.assertTrue(0 < record["distance_m"] <= 10000)
                else:
                    self.assertIsNone(record.get("nearby"))
            path = Path(tmp)/"no-position.tif"
            image(path,None)
            result = image_metadata(path,atlas)
            self.assertEqual(result["geo_state"],"missing")
            self.assertFalse(any(result.get(k) for k in ("lon","lat","country","nearby")))

    def test_independent_pause_cache_and_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp,patch("bank.scan.INTERVAL",.12):
            base = Path(tmp)
            a,b = base/"one",base/"two"
            a.mkdir()
            b.mkdir()
            nested = a/"nested"
            nested.mkdir()
            for root in (a,b):
                image(root/"same.tif",INNER)
            tag(a/"same.tif",CLOUD_COVER="70")
            original = (a/"same.tif").read_bytes()
            with LocalServer(base,0) as s:
                data = s.database
                def count():
                    with catalog.connection(data) as db:
                        return facets.counts(db)["total"]
                with self.assertRaises(ValueError):
                    s.scanner.connect_many([str(a),str(nested)])
                with catalog.connection(data) as db:
                    self.assertFalse(catalog.sources(db))
                self.assertEqual(s.scanner.connect_many([str(p) for p in (a,b,a)])["connected"],2)
                wait(lambda:count()==2)
                with catalog.connection(data) as db:
                    ident = db.execute("SELECT id FROM images WHERE root_id=1").fetchone()[0]
                    db.execute("UPDATE images SET favorite=1 WHERE id=?",(ident,))
                    area = districts.edit(db,dict(action="create",name="روستا"),WEST)
                    self.assertEqual(area["counts"]["total"],2)
                s.scanner.enable(1,False)
                with catalog.connection(data) as db:
                    self.assertEqual(catalog.results(db,{})["count"],1)
                    self.assertEqual(catalog.results(db,dict(view="cloudy"))["count"],0)
                    self.assertEqual(catalog.results(db,dict(project=area["key"]))["count"],1)
                    self.assertEqual(districts.listing(db)[0]["count"],1)
                    self.assertEqual(catalog.summary(db,False)["regions"][0]["count"],1)
                    self.assertEqual(sum(g["count"] for g in catalog.markers(db,dict(
                        viewport="-180,-90,180,90",step="10"))),1)
                    self.assertFalse(catalog.sources(db)[0]["enabled"])
                    with self.assertRaises(ValueError):
                        get_image(db,ident)
                for invalid in (0,False,99,-1):
                    with self.assertRaises(ValueError):
                        s.scanner.enable(invalid,True)
                image(a/"new.tif",INNER)
                image(b/"new.tif",INNER)
                wait(lambda:count()==2)
                b.rename(base/"outage")
                wait(lambda:str(b) in s.scanner.snapshot()["offline"])
                self.assertEqual(count(),2)
                (base/"outage").rename(b)
                wait(lambda:not s.scanner.snapshot()["offline"])
            with LocalServer(base,0) as s:
                self.assertNotIn(1,s.scanner.watchers)
                self.assertEqual(count(),2)
                s.scanner.enable(1,True)
                wait(lambda:count()==4)
                with catalog.connection(data) as db:
                    self.assertEqual(get_image(db,ident)["favorite"],1)
                    self.assertEqual(districts.listing(db)[0]["count"],4)
                    self.assertEqual(facets.counts(db)["cloudy"],1)
                self.assertEqual((a/"same.tif").read_bytes(),original)
