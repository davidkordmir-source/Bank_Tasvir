"""Build the shipped offline EPSG:4326 pyramid from pinned public-domain data.

Usage: python tools/build_atlas.py <source-cache-directory>
Only this build tool needs internet access on an empty cache.
"""
import gzip
import hashlib
import io
import json
import sys
import urllib.request
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import numpy as np
import rasterio
import shapefile
import shapely as shp
from PIL import Image
from rasterio.enums import Resampling

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "raster/NE2_HR_LC_SR_W_DR": "e4a6e27c121cab119835ac38f17695768011d12a2a7d9e57d5cddf65566fcec0",
    "physical/ne_10m_coastline": "bfa04cdbcbef07ef90dfca1dabb48062eca29900a113df0f389303e255484017",
    "cultural/ne_10m_admin_0_boundary_lines_land": "16ead035f539c8b6c23650c5845d86ad3556553e7456bdf9b4730210f26aacbe",
    "physical/ne_10m_lakes": "0803a06f9c3cb4671d89b68c48b142aad9366ba40f665245e12a913fbc61722a",
    "physical/ne_10m_rivers_lake_centerlines": "ded71b01870855ccfe19b51f2ec14c9bb48fae23c0e9f3c11974d426433b5c38",
    "cultural/ne_10m_populated_places": "cd149186f03d2603e0410da399b980a4357d0ac32d3a2305a49ed3dffcc41d7b",
}


def sources(cache):
    cache.mkdir(parents=True, exist_ok=True)
    for name, checksum in SOURCES.items():
        path = cache / (name.split("/")[1] + ".zip")
        if not path.exists():
            urllib.request.urlretrieve(f"https://naturalearth.s3.amazonaws.com/10m_{name}.zip", path)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                raise ValueError(f"Unexpected checksum: {path}")
        yield path


def raster(out, path):
    with rasterio.open(f"zip://{path.resolve().as_posix()}!{path.stem}.tif") as ds:
        assert (ds.width, ds.height) == (21600, 10800)
        rgb = ds.read([1, 2, 3], out_shape=(3, 8192, 16384), resampling=Resampling.lanczos)
        image = Image.fromarray(np.moveaxis(rgb, 0, 2))
        del rgb
    for z in range(5, -1, -1):
        for y in range(2**z):
            for x in range(2**(z+1)):
                tile = image.crop((256*x, 256*y, 256*x+256, 256*y+256))
                buffer = io.BytesIO()
                tile.save(buffer, "WEBP", quality=78, method=4)
                out.writestr(ZipInfo(f"r/{z}/{x}/{y}.webp"), buffer.getvalue())
        print("Raster", z, out.fp.tell(), flush=True)
        if z:
            image = image.resize((image.width//2, image.height//2), Image.Resampling.LANCZOS)


def lines(path):
    result = []
    with shapefile.Reader(str(path)) as reader:
        for feature in reader.iterShapes():
            starts = [*feature.parts, len(feature.points)]
            for a,b in zip(starts, starts[1:]):
                if b-a > 1:
                    result.append(shp.LineString(feature.points[a:b]))
    return np.array(result)


def encoded(geometry):
    # Longitude and latitude deltas in 1/100000 degree units.
    parts = shp.get_parts(geometry)
    result = []
    for line in parts[shp.get_type_id(parts) == 1]:
        points = np.rint(shp.get_coordinates(line)*100000).astype("int32")
        if len(points) >= 2:
            points[1:] = np.diff(points, axis=0)
            result.append(points.ravel().tolist())
    return result


def compressed(data):
    return gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), mtime=0)


def vectors(out, paths):
    groups = [lines(path) for path in paths]
    for z, tolerance in [(0, .18), (2, .045), (4, .009), (5, 0)]:
        size = 180 / 2**z
        trees = []
        for group in groups:
            subset = group[shp.length(group) > 6*tolerance]
            trees.append(shp.STRtree(shp.simplify(subset, tolerance, preserve_topology=False)))
        for y in range(2**z):
            for x in range(2**(z+1)):
                west, north = x*size-180, 90-y*size
                tile = shp.box(west, north-size, west+size, north)
                data = [encoded(shp.intersection(t.geometries[t.query(tile)], tile)) for t in trees]
                out.writestr(ZipInfo(f"v/{z}/{x}/{y}.json"), compressed(data))
        print("Vectors", z, out.fp.tell(), flush=True)


def labels(out, path):
    with shapefile.Reader(str(path)) as reader:
        places = []
        for item in reader.iterShapeRecords(fields=["NAME_FA","NAME","MIN_ZOOM","POP_MAX"]):
            x, y = item.shape.points[0]
            r = item.record
            places.append([round(x,5), round(y,5), r.NAME_FA or r.NAME, r.MIN_ZOOM, r.POP_MAX])
    places.sort(key=lambda r: (r[3], -r[4]))
    out.writestr(ZipInfo("cities.json"), compressed([p[:4] for p in places]))


if __name__ == "__main__":
    relief, *layers, towns = sources(Path(sys.argv[1]))
    destination = ROOT / "bank/data/atlas.zip"
    with ZipFile(destination.with_suffix(".tmp"), "w") as output:
        raster(output, relief)
        vectors(output, layers)
        labels(output, towns)
    destination.with_suffix(".tmp").replace(destination)
