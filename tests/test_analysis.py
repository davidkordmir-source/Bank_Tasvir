import base64
import io
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
import shapely as shp
from PIL import Image
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from bank import analysis, catalog, compare
from bank.geo import Atlas, image_metadata


def record(i, west, east, metres=10, stamp="2024-01-01", source="tiff"):
    return dict(id=i, root_id=1, name=f"{i}.tif", path=str(i), west=west, south=0, east=east, north=1,
                lon=(west+east)/2, lat=.5, manual=None, resolution=metres, date=stamp,
                date_source=source, sample=None, outline=None)


class AreaTests(unittest.TestCase):
    def test_project_holes_overlaps_and_validation(self):
        outer = [[0,0],[4,0],[4,4],[0,4],[0,0]]
        hole = [[1,1],[2,1],[2,2],[1,2],[1,1]]
        feature = dict(type="Feature", geometry=dict(type="Polygon", coordinates=[outer, hole]))
        region = analysis.project(dict(type="FeatureCollection", features=[feature, feature]))
        self.assertEqual(region.area, 15)
        self.assertFalse(region.contains(shp.Point(1.5, 1.5)))
        self.assertEqual(analysis.project(dict(type="MultiPolygon", coordinates=[[outer]])).area, 16)
        for bad in (None, {}, dict(type="Point", coordinates=[0,0]),
                    dict(type="Polygon", coordinates=[outer[:-1]]),
                    dict(type="Polygon", coordinates=[[[0,0],[1,1],[1,0],[0,1],[0,0]]]),
                    dict(type="Polygon", coordinates=[[[0,0],[181,0],[1,1],[0,0]]]),
                    dict(type="Polygon", coordinates=[[[0,0],[math.nan,0],[1,1],[0,0]]]),
                    dict(type="Polygon", crs="EPSG:3857", coordinates=[outer])):
            with self.assertRaises(ValueError):
                analysis.project(bad)

    def test_spherical_area_and_date_line(self):
        region = analysis.rectangle(170, 0, -170, 60)
        self.assertAlmostEqual(analysis.area(region), math.radians(20)*math.sin(math.pi/3))
        for west, east in ((175,-175), (170,180), (-180,-170)):
            row = dict(record(1, west, east), north=60)
            _, geom = next(analysis.intersections([row], region))
            self.assertAlmostEqual(analysis.percent(geom, analysis.area(region)), 50)
        self.assertAlmostEqual(analysis.area(shp.box(-180,-90,180,90)), 4*math.pi)

    def test_disjoint_gap_classes_include_unknown_and_split_evidence(self):
        region = shp.box(0, 0, 7, 1)
        entries = [record(1,1,2,10,"2023-12-31"), record(2,2,3,11),
                   record(3,3,4,11,"2020-01-01"), record(4,4,5),
                   record(5,5,6,10,"2010-01-01"), record(6,5,6,11),
                   record(7,6,7,None,"2026-01-01","mtime"), dict(record(8,0,1), manual=1)]
        parts = analysis.gaps(analysis.intersections(entries*2, region), region, "2024-01-01", 10)
        self.assertEqual(len(parts["sections"]), 7)
        for part in parts["sections"]:
            self.assertAlmostEqual(part["percent"], 100/7)
        collapsed = analysis.gaps(analysis.intersections(entries, region), region, "2000-01-01", 20)
        shares = {item["kind"]:item["percent"] for item in collapsed["sections"]}
        self.assertAlmostEqual(shares["good"], 500/7)
        self.assertAlmostEqual(sum(shares.values()), 100)
        self.assertEqual(analysis.gaps([], region, "2024-01-01", 1)["sections"][0]["percent"], 100)
        for value in (0,-1,math.inf,math.nan):
            with self.assertRaises(ValueError):
                analysis.gaps([], region, "2024-01-01", value)

    def test_catalog_upgrade_keeps_old_points_and_favorites(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.sqlite"
            with catalog.connection(path) as db:
                db.executescript(catalog.BASE_SCHEMA.replace(", date_source TEXT, outline TEXT", ""))
                db.execute("INSERT INTO roots(id,path) VALUES(1,'archive')")
                db.execute("""INSERT INTO images(root_id,name,path,lon,lat,manual,favorite)
                              VALUES(1,'photo','original',45,30,1,1)""")
                db.execute("INSERT INTO images(root_id,name,path) VALUES(0,'demo','sample:0')")
            catalog.initialize(path, None)
            catalog.initialize(path, None)
            with catalog.connection(path) as db:
                result = catalog.results(db, {"view":"favorites"})["items"][0]
                self.assertEqual((result["lon"], result["manual"], result["path"]), (45, 1, "original"))
                self.assertIsNone(result["date_source"])

    def test_ranking_before_pagination_and_no_point_coverage(self):
        with catalog.connection(":memory:") as db:
            db.executescript(catalog.SCHEMA)
            db.execute("INSERT INTO roots(id,path) VALUES(1,'test')")
            records = [record(i, 0, .5, 1) for i in range(30)]
            records += [record(31,0,1,12), record(32,0,1,8,"2023-01-01"), record(33,0,1,8),
                        record(34,0,1,8,"2030-01-01","mtime"), record(35,0,1,None),
                        dict(record(36,0,1), manual=1), record(37,1,2)]
            for r in records:
                r.update(geo_state="native", crs="EPSG:4326",
                         outline=shp.to_geojson(shp.box(r["west"],r["south"],r["east"],r["north"])))
            catalog.save_images(db, records)
            params = {"sort":"best"}
            catalog.select_area(db, params, shp.box(0,0,1,1))
            result = catalog.results(db, params)
            self.assertEqual(result["count"], 35)
            self.assertEqual([r["name"] for r in result["items"][:5]],
                             ["33.tif","32.tif","34.tif","31.tif","35.tif"])
            self.assertEqual(result["items"][5]["coverage"], 50)
            last = catalog.results(db, dict(params, page=2))["items"][-1]
            self.assertEqual(last["coverage"],50)
            self.assertFalse(any(i["manual"] for i in catalog.results(db,dict(params,page=2))["items"]))


def decode(image):
    return np.array(Image.open(io.BytesIO(base64.b64decode(image["png"]))))


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = Atlas()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def raster(self, i, bounds=(50,35,51,36), crs="EPSG:4326", size=256, rotate=False, blank=False):
        path = self.folder / f"{i}.tif"
        if crs:
            bounds = transform_bounds("EPSG:4326", crs, *bounds)
        transform = from_bounds(*bounds, size, size)
        if rotate:
            transform *= rasterio.Affine.rotation(45, (size/2,size/2))
        with rasterio.open(path, "w", driver="GTiff", width=size, height=size, dtype="uint8", count=1,
                           crs=crs, transform=transform, nodata=0, BIGTIFF="YES" if i == 2 else "NO",
                           tiled=True, SPARSE_OK="YES", blockxsize=256, blockysize=256) as ds:
            if not blank:
                data = np.zeros((size,size), dtype="uint8")
                data[size//4:3*size//4, size//4:3*size//4] = 200
                ds.write(data, 1)
        row = dict(id=i, sample=None, manual=None, error=None, path=str(path),
                   mtime=path.stat().st_mtime_ns, size=path.stat().st_size)
        row.update(image_metadata(path, self.atlas))
        return row

    def test_crs_alignment_masks_and_zoom(self):
        rows = [self.raster(1), self.raster(2, crs="EPSG:3857")]
        frame = compare.compare(rows, {})
        a, b = map(decode, frame["images"])
        self.assertEqual(a.shape, b.shape)
        self.assertLess(np.mean(a != b), .01)
        self.assertEqual(a[0,0,3], 0)
        self.assertEqual(a[512,512,3], 255)
        zoomed = compare.compare(rows, dict(zoom=4, x=.5, y=.5))
        self.assertAlmostEqual(zoomed["bounds"][0], 50.375)
        self.assertTrue(all(decode(im)[:,:,3].all() for im in zoomed["images"]))

    def test_georeferencing_required_and_files_checked(self):
        one = self.raster(1)
        for invalid in (one, self.raster(2, crs=None), self.raster(3, (51,35,52,36)),
                        dict(one,id=2,manual=1), dict(one,id=2,sample=0), dict(one,id=2,mtime=0)):
            with self.assertRaises(ValueError):
                compare.compare([one, invalid], {})

    def test_rotated_edges_and_dateline(self):
        rotated = self.raster(1,rotate=True)
        self.assertIsNotNone(rotated["outline"])
        self.assertFalse(list(analysis.intersections([rotated], shp.box(49.8,34.8,49.9,34.9))))
        rows = [self.raster(2,(179,35,181,36)),self.raster(3,(-181,35,-179,36))]
        frame = compare.compare(rows, {})
        self.assertAlmostEqual(frame["bounds"][2]-frame["bounds"][0],2)
        self.assertTrue(frame["images"][0]["valid"])
        np.testing.assert_array_equal(*map(decode,frame["images"]))

    def test_sparse_bigtiff_over_four_gigapixels(self):
        large = self.raster(2, size=80000, blank=True)
        with open(large["path"], "rb") as source:
            self.assertEqual(source.read(4), b"II+\x00")
        with patch("bank.compare.read_pixels", wraps=compare.read_pixels) as read:
            frame = compare.compare([self.raster(1), large], {"zoom":2})
            _, w, h, window = read.call_args.args
            self.assertLessEqual(max(w,h), compare.SOURCE_LIMIT)
            self.assertLess(window.width, 41000)
        self.assertFalse(frame["images"][1]["valid"])
        self.assertEqual(max(decode(frame["images"][1]).shape), compare.DISPLAY_LIMIT)
