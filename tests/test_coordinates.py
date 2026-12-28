"""Known geographic and projected examples, axis safety and offline error cases."""
import math
import unittest
from unittest.mock import patch

from rasterio.env import getenv

from bank import coordinates as c


def parse(text,**fields):
    return c.convert(dict(text=text,**fields))


class CoordinateTests(unittest.TestCase):
    def point(self,result,lat,lon,tol=1e-7):
        self.assertAlmostEqual(result["lat"],lat,delta=tol)
        self.assertAlmostEqual(result["lon"],lon,delta=tol)
        for k in ("decimal","dm","dms","crs","format"):
            self.assertTrue(result[k])

    def test_explicit_and_unambiguous_axes(self):
        for text in ("35.5, 51.4","35.5 51.4","35.5° 51.4°","0,0","EPSG:4326 35 51"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError,"ترتیب"):
                parse(text)
        self.point(parse("35.5,51.4",order="latlon"),35.5,51.4)
        self.point(parse("51.4 35.5",order="lonlat",format="geo"),35.5,51.4)
        self.point(parse("-33.8,151.2"),-33.8,151.2)
        self.point(parse("151.2 -33.8"),-33.8,151.2)
        self.point(parse("lat: 48.8566 lon: 2.3522"),48.8566,2.3522)
        self.point(parse("LONGITUDE: -0.1278, LATITUDE: 51.5074"),51.5074,-.1278)
        self.point(parse("S33.8E151.2"),-33.8,151.2)
        self.point(parse("0.1278W 51.5074N"),51.5074,-.1278)

    def test_persian_and_arabic_numbers_and_directions(self):
        self.point(parse("۳۵٫۵ شمالی، ۵۱٫۴ شرقی"),35.5,51.4)
        self.point(parse("عرض جغرافیایی ۳۵٫۵ ؛ طول جغرافیایی ۵۱٫۴"),35.5,51.4)
        self.point(parse("−٣٣٫٨، ١٥١٫٢"),-33.8,151.2)
        self.point(parse("۳۵/۵، ۵۱/۴",order="latlon"),35.5,51.4)
        self.point(parse("۳۹N ۵۰۰٬۰۰۰ ۳٬۹۰۰٬۰۰۰"),35.243077712,51)
        self.point(parse("۳۳° ۴۸′ جنوبی، ۱۵۱° ۱۲′ شرقی"),-33.8,151.2)

    def test_minutes_seconds_and_output_round_trip(self):
        for text in ("35°41′30″N 51°24′00″E","51°24'00\" E,35°41'30\" N","35:41:30 N 51:24:00 E",
                     "35°41.5′N 51°24.0′E","N 35 41 30 E 51 24 00","E 51 24.0, N 35 41.5"):
            with self.subTest(text=text):
                self.point(parse(text),35+41.5/60,51.4)
        for text in ("33°51′31″S 151°12′51″E","51.5074 N, 0.1278 W","12.9999999999 N, 5 E"):
            point = parse(text)
            for key in ("decimal","dm","dms","utm"):
                self.point(parse(point[key]),point["lat"],point["lon"],1e-6)
            self.assertNotIn("60.0000",point["dms"])
        self.assertIsNone(parse("89N 50W")["utm"])
        self.assertTrue(parse("60N 4E")["utm"].startswith("32N"))
        self.assertTrue(parse("78N 18E")["utm"].startswith("33N"))

    def test_utm_zone_edges_and_hemispheres(self):
        for lat in (-80,0,60,84):
            for lon in (-180,3,33,180):
                with self.subTest(lat=lat,lon=lon):
                    source = parse(f"{lat}, {lon}",order="latlon")
                    point = parse(source["utm"])
                    self.point(point,lat,lon,1e-6)
                    self.assertIsNotNone(point["utm"])

    def test_utm_and_epsg_offline(self):
        original = c.transform

        def local(*args):
            self.assertEqual(getenv()["PROJ_NETWORK"],"OFF")
            return original(*args)

        with patch.object(c,"transform",side_effect=local), patch("socket.socket.connect",side_effect=AssertionError):
            for text in ("UTM 39N 500000 3900000","39 N 500000, 3900000","39N 500000 3900000"):
                point = parse(text)
                self.assertEqual((point["format"],point["crs"]),("utm","EPSG:32639"))
                self.point(point,35.243077712,51)
            self.point(parse("39S 500000 6200000",format="utm"),-34.34130272,51)
            self.point(parse("EPSG:32639 500000 3900000"),35.243077712,51)
            self.point(parse("500000 3900000",crs="EPSG:32639",format="epsg"),35.243077712,51)
            # Known spherical Web Mercator x,y for 10 degrees east, 45 north.
            x = 6378137*math.radians(10)
            y = 6378137*math.log(math.tan(math.radians(67.5)))
            self.point(parse(f"EPSG:3857 {x} {y}"),45,10)

    def test_invalid_ranges_ambiguous_mixed_axes_and_crs(self):
        for text in (""," ",None,"1"*257,"35 N 40 S","-35 N 51 E","+10 W, 40 N","91 N 40 E",
                     "90°00′01″N 51E","181E 40N","90 200","35°60′N 50°E","35°2′60″N 50°E",
                     "35.5°20′N 50E","NAN 5","infinity 12","1e3 40","1e3","1,2,3","5.3n,2.4e,9",
                     "0N 500000 3900000","61N 500000 3900000","39X 500000 3900000",
                     "39N 900001 0","31N 500000 10000000","39S 500000 0","39N 500000 10000001",
                     "EPSG:3857 99999999 0","EPSG:32639 0 0","EPSG:7405 0 0","EPSG:4978 0 0",
                     "EPSG:99999 40 51","EPSG:4326 +init=example","file://test","https://example.com"):
            with self.subTest(text=text),self.assertRaisesRegex(ValueError,"[آ-ی]"):
                parse(text,order="latlon")
        for options in (dict(crs="https://example.com"),dict(crs="+proj=longlat"),dict(crs="EPSG:3857",format="geo"),
                        dict(order="unknown"),dict(format="unknown"),dict(format="utm"),dict(format="epsg")):
            with self.subTest(options=options),self.assertRaises(ValueError):
                parse("35,51",**options)
        with self.assertRaises(ValueError):
            parse("EPSG:32739 500000 6000000",crs="EPSG:32639")
