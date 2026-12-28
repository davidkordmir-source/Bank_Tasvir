"""Rebuild country and first-level administrative boundaries without network access.

Inputs: bundled Natural Earth Admin 0 land boundaries in atlas.zip and
Admin 1 polygons in regions.gz, both sourced at 1:10 million.
Only edges shared by two divisions of the same country are retained. The
country fallback polygons (1:50m) are not used to invent local divisions.
Run with the project's desktop dependencies, e.g. python tools/build_borders.py.
"""
import gzip
import hashlib
import json
import math
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import numpy as np
import shapely as shp

DATA = Path(__file__).resolve().parents[1] / "bank/data"
# This packed file has no feature-class field. The pinned release has 4,596
# divisions (seven unlabeled) followed by 242 lower-detail country polygons.
REGIONS = "4becb04c8fc349d32798d5b68eb390253f79117306941661f6bb40cd6a058f65"
DIVISIONS = 4596


def divisions():
    path = DATA / "regions.gz"
    if hashlib.sha256(path.read_bytes()).hexdigest() != REGIONS:
        raise ValueError("Check the Admin 1 / Admin 0 split before rebuilding a new source.")
    with gzip.open(path, "rb") as stream:
        names = json.loads(stream.readline())[:DIVISIONS]
        polygons = shp.from_wkb([stream.read(int.from_bytes(stream.read(4))) for _ in names])
    countries = np.array([(country, iso) for country, _, iso in names])
    # Avoid intersection artefacts from invalid polygons, isolated coasts,
    # neighboring countries or tiny unsnapped gaps in the original dataset.
    edges = shp.boundary(polygons)
    a, b = shp.STRtree(edges).query(edges)
    keep = (a < b) & (countries[a] == countries[b]).all(axis=1)
    lines = shp.line_merge(shp.intersection(edges[a[keep]], edges[b[keep]]))
    labels = []
    for polygon, (_, name, _) in zip(polygons, names):
        if not name:
            continue
        part = max(shp.get_parts(polygon), key=lambda p: p.area)
        anchor = part.representative_point()
        zoom = max(4.5, math.log2(52 / max(.00001, math.sqrt(part.area))))
        labels.append([round(anchor.x, 5), round(anchor.y, 5), name, round(zoom, 2)])
    labels.sort(key=lambda r: r[3])
    return lines[~shp.is_empty(lines)], labels


def tile_lines(segments):
    pieces = shp.get_parts(segments)
    for line in pieces[shp.get_type_id(pieces) == 1]:
        points = np.rint(shp.get_coordinates(line)*100000).astype("int32")
        if len(points) < 2:
            continue
        points[1:] = np.diff(points, axis=0)
        yield points.ravel().tolist()


def write(output, name, data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    output.writestr(ZipInfo(name), gzip.compress(raw, compresslevel=7, mtime=0))


def countries():
    # The old low-zoom atlas filtered short lines, leaving gaps even in long
    # international boundaries. Merge the finest level before simplification.
    parts = []
    with ZipFile(DATA / "atlas.zip") as source:
        for name in source.namelist():
            if name.startswith("v/5/"):
                for line in json.loads(gzip.decompress(source.read(name)))[1]:
                    if len(line) >= 4:
                        parts.append(np.cumsum(np.asarray(line).reshape((-1, 2)), axis=0)/100000)
    return shp.get_parts(shp.line_merge(shp.MultiLineString(parts)))


def build(output):
    lines, labels = divisions()
    borders = countries()
    write(output, "b/labels.json", labels)
    for z, tolerance in ((0, .12), (2, .035), (4, .009), (5, 0)):
        step = 180 / 2**z
        trees = [shp.STRtree(shp.simplify(group, tolerance, preserve_topology=False)
                            if tolerance else group) for group in (borders, lines if z >= 4 else [])]
        for y in range(2**z):
            for x in range(2**(z+1)):
                west, north = x*step-180, 90-y*step
                cell = shp.box(west, north-step, west+step, north)
                data = [list(tile_lines(shp.intersection(t.geometries[np.sort(t.query(cell))], cell)))
                        for t in trees]
                write(output, f"b/{z}/{x}/{y}.json", data)
    print(len(labels), "division labels,", len(lines), "pairs with shared borders")


if __name__ == "__main__":
    destination = DATA / "borders.zip"
    temp = destination.with_suffix(".tmp")
    with ZipFile(temp, "w") as archive:
        build(archive)
    temp.replace(destination)
