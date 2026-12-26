"""Build-only converter for NASA BMNG August 2004. No downloads in the application.

Requires GDAL 3 command-line tools. Supply a cache directory containing the
eight public JPEGs, or explicitly pass --download to populate it from NASA.
See bank/data/BlueMarble.md for credits, coverage and the source listing.
"""
import argparse
import hashlib
import subprocess
import tempfile
import urllib.request
from pathlib import Path

URL = ("https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/"
       "bmng-topography-bathymetry/august/world.topo.bathy.200408.3x")
SHA256 = {
    "A1": "c4a7e680f116928fe7d18fd00ebe99e5e3a5546e01e6b5590cb002f8bcfe5280",
    "A2": "5cb88e3a7ae06c6bf4e02ba7a2b0f1830b866f8c71c77731bf3b7fa6ec3465ec",
    "B1": "e97d841e2868dc2272c62aae396da17fc6b5cfbbd1de851dede201992cc8400c",
    "B2": "a26bbe66210cdf590f94c19ea9932998de375436b9a2a0a0578199863b1ff6f3",
    "C1": "125548df79d482b91fc6e24a381775b293c6fa27180c5f220736a6b1e3599243",
    "C2": "b5b602a0258afe81154c63542aac8e242cddbc4f3175df62cb05e1144925afec",
    "D1": "89bb1fb179220e226aacab885a763b81fee72cca6ab89ecdef87ef32961fe2b0",
    "D2": "2f9d601698e66c37558792950c37ac2141105b52cc4485a258909817935a364e",
}
TARGET = Path(__file__).resolve().parents[1] / "bank/data/satellite.tif"


def build(cache, download):
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as work:
        work = Path(work)
        parts = []
        for tile, digest in SHA256.items():
            name = f"21600x21600.{tile}.jpg"
            source = cache / name
            if not source.exists() and download:
                urllib.request.urlretrieve(URL + name, source)
            with source.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(f"Unexpected source checksum: {name}")
            w = -180 + "ABCD".index(tile[0]) * 90
            n = 90 if tile[1] == "1" else 0
            parts.append(work / (tile + ".vrt"))
            subprocess.run(["gdal_translate", "-q", "-of", "VRT", "-a_srs", "EPSG:4326",
                            "-a_ullr", *map(str, (w, n, w+90, n-90)), source, parts[-1]], check=True)
        mosaic = work / "world.vrt"
        out = work / TARGET.name
        subprocess.run(["gdalbuildvrt", "-q", mosaic, *parts], check=True)
        subprocess.run(["gdal_translate", "--config", "GDAL_CACHEMAX", "384", "-of", "GTiff",
                        "-co", "TILED=YES", "-co", "COMPRESS=JPEG", "-co", "JPEG_QUALITY=85",
                        "-co", "PHOTOMETRIC=YCBCR", "-co", "NUM_THREADS=2",
                        "-mo", "TIFFTAG_IMAGEDESCRIPTION=NASA Earth Observatory, Blue Marble "
                        "Next Generation, August 2004 with topography and bathymetry", mosaic, out], check=True)
        subprocess.run(["gdaladdo", "--config", "GDAL_CACHEMAX", "384", "--config",
                        "GDAL_NUM_THREADS", "2", "-r", "average", out, "2", "4", "8", "16", "32",
                        "64", "128", "256"], check=True)
        out.replace(TARGET)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    build(args.cache.resolve(), args.download)
