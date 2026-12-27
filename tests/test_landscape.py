"""Analytic spectral fixtures only. These checks do not measure field accuracy."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
import rasterio
from rasterio.transform import from_bounds

from bank import catalog, facets, geo, landscape


class Atlas:
    def locate(self,*point):
        return None,None,None


def fixture(path,year,*,sentinel=False,shift=0,cloud=False,plain=False):
    water = [.07,.13,.06,.045,.02]
    vegetation = [.03,.08,.045,.50,.2]
    soil = [.1,.2,.28,.32,.45]
    uncertain = [.20,.20,.20,.20,.20]
    spectra = [water,vegetation,soil,uncertain]
    if year>2019:
        spectra[0] = vegetation
    values = np.repeat(np.repeat(np.array(spectra).T,32,axis=1)[:,None,:],64,axis=1)
    with rasterio.open(path,"w",driver="GTiff",width=128,height=64,count=6,dtype="uint16",
                       transform=from_bounds(-112+shift,58,-110+shift,59,128,64),crs="EPSG:4326") as ds:
        ds.update_tags(DATE_ACQUIRED=f"{year}-07-15")
        if plain:
            return
        if sentinel:
            ds.update_tags(SPACECRAFT_ID="SENTINEL-2A",PROCESSING_LEVEL="Level-2A")
            ds.descriptions = ("B02","B03","B04","B08","B11","SCL")
            ds.scales = (.0001,)*5+(1,)
            ds.write(np.rint(values*10000).astype("uint16"),indexes=[1,2,3,4,5])
            mask = np.full((64,128),9 if cloud else 4,dtype="uint16")
            mask[:4] = 8
        else:
            ds.update_tags(SPACECRAFT_ID="LANDSAT_8",COLLECTION_NUMBER="02",PROCESSING_LEVEL="L2SP")
            ds.descriptions = ("SR_B2","SR_B3","SR_B4","SR_B5","SR_B6","QA_PIXEL")
            ds.write(np.rint((values+.2)/.0000275).astype("uint16"),indexes=[1,2,3,4,5])
            mask = np.full((64,128),8 if cloud else 0,dtype="uint16")
            mask[:4] = 8
        ds.write(mask,6)


class Ecology(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.enterContext(catalog.connection(self.root/"catalog.sqlite"))
        self.db.executescript(catalog.SCHEMA)
        facets.initialize(self.db)
        self.db.execute("INSERT INTO roots VALUES(1,?,NULL)",(str(self.root),))

    def add(self,year=2019,**params):
        path = self.root/(str(self.db.execute("SELECT count(*) FROM images").fetchone()[0])+".tif")
        fixture(path,year,**params)
        catalog.save_images(self.db,[dict(geo.image_metadata(path,Atlas()),name=path.name,
            path=str(path),mtime=path.stat().st_mtime_ns,size=path.stat().st_size,root_id=1)])
        return self.db.execute("SELECT id FROM images WHERE path=?",(str(path),)).fetchone()[0]

    def analyse(self,*ids):
        return landscape.analyse(self.db,dict(ids=list(ids)))

    def test_known_spectra_shared_qa_and_two_dates(self):
        for sentinel in (True,False):
            first,second = self.add(sentinel=sentinel),self.add(2022,sentinel=sentinel)
            single = self.analyse(first)
            self.assertEqual(single["shares"],[[25,25,25,25]])
            self.assertIsNone(single["changed"])
            result = self.analyse(second,first)
            self.assertEqual(result["valid"],60*128)
            self.assertEqual(result["samples"],64*128)
            self.assertEqual(result["shares"],[[25,25,25,25],[0,50,25,25]])
            self.assertEqual(result["changed"],25)
            self.assertEqual(len(result["transitions"]),1)
            self.assertLessEqual(sum(w.width*w.height for w in landscape.windows(200000,200000)),65536)

    def test_reject_incompatible_data_and_insufficient_qa(self):
        first = self.add()
        for params in (dict(shift=.2),dict(sentinel=True),dict(cloud=True),dict(plain=True)):
            with self.assertRaises(ValueError):
                self.analyse(first,self.add(2022,**params))
        with self.assertRaises(ValueError):
            self.analyse(first,first)
        self.db.execute("INSERT INTO paused_roots VALUES(1)")
        with self.assertRaises(ValueError):
            self.analyse(first)
