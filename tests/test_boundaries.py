"""Integrity and geographic sanity checks for the packaged public-domain map."""
import gzip
import json
import unittest
from zipfile import ZipFile

from bank.geo import DATA


class OfflineBoundaries(unittest.TestCase):
    def test_inventory_and_geographic_limits(self):
        with ZipFile(DATA / "borders.zip") as archive:
            expected = {f"b/{z}/{x}/{y}.json" for z in (0, 2, 4, 5)
                        for x in range(2**(z+1)) for y in range(2**z)}
            self.assertEqual(set(archive.namelist()), expected | {"b/labels.json"})
            labels = json.loads(gzip.decompress(archive.read("b/labels.json")))
            self.assertEqual(len(labels), 4589)
            self.assertTrue(all(-180 <= x <= 180 and -90 <= y <= 90 and name and zoom >= 4.5
                                for x, y, name, zoom in labels))
            self.assertEqual(labels, sorted(labels, key=lambda row: row[3]))
            self.assertTrue(any(name == "فارس" for _, _, name, _ in labels))
            for name in sorted(expected):
                _, z, x, y = name.removesuffix(".json").split("/")
                step = 18_000_000 // 2**int(z)
                west = int(x)*step - 18_000_000
                north = 9_000_000 - int(y)*step
                countries, provinces = json.loads(gzip.decompress(archive.read(name)))
                if int(z) < 4:
                    self.assertFalse(provinces)
                for line in countries + provinces:
                    if len(line) < 4 or len(line) % 2:
                        self.fail(f"Invalid coordinate pair in {name}")
                    a = b = 0
                    for dx, dy in zip(line[::2], line[1::2]):
                        a, b = a + dx, b + dy
                        if not (west <= a <= west+step and north-step <= b <= north):
                            self.fail(f"Point outside {name}: {(a, b)}")

    def test_continents_and_independent_layers(self):
        with ZipFile(DATA / "borders.zip") as archive:
            for x, y in ((20,22), (33,7), (11,8), (37,16), (41,10), (56,20)):
                countries, provinces = json.loads(gzip.decompress(archive.read(f"b/5/{x}/{y}.json")))
                self.assertTrue(provinces)
                # The Alpine viewport contains both layers. The Australian
                # interior has state boundaries but no country land border.
                if (x, y) == (33, 7):
                    self.assertTrue(countries)
                if (x, y) == (56, 20):
                    self.assertFalse(countries)
