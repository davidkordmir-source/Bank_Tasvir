"""Build offline, EPSG:4326 street tiles from an OSM PBF (build-only dependency osmium 4.4.0).

Each tile is a JSON array of [kind, local name, delta-encoded paths in microdegrees].
0..3 land/water polygons with holes, 4..5 waterways, 6..12 roads, 13..16 places.
No remote tile endpoints, personal metadata, addresses, or POI database.
"""
import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import osmium
import shapely as shp

ROAD = {"motorway":12,"trunk":11,"primary":10,"secondary":9,"tertiary":8,"unclassified":7,
        "residential":7,"living_street":7,"service":6,"pedestrian":6,"footway":6,"cycleway":6}
PLACE = {"city":16,"town":15,"suburb":15,"village":14,"quarter":14,"neighbourhood":14,
         "hamlet":13,"locality":13,"city_block":13}
AREAS = {("landuse","residential"):0, ("landuse","commercial"):1, ("landuse","retail"):1,
         ("leisure","park"):2, ("leisure","garden"):2, ("landuse","forest"):2,
         ("natural","wood"):2, ("natural","water"):3, ("waterway","riverbank"):3,
         ("landuse","reservoir"):3}
LEVELS = (8,10,12)
LICENSE = Path(__file__).resolve().parents[1]/"bank/data/ODbL-1.0.txt"


def features(source):
    factory = osmium.geom.WKBFactory()
    reader = (osmium.FileProcessor(source).with_areas(osmium.filter.TagFilter(*AREAS))
              .with_filter(osmium.filter.KeyFilter("highway","waterway","landuse","leisure","natural","place")))
    for obj in reader:
        tags = obj.tags
        try:
            if obj.is_node():
                kind = PLACE.get(tags.get("place"))
                if kind is None:
                    continue
                geom = shp.Point(obj.location.lon,obj.location.lat)
            elif obj.is_way():
                kind = ROAD.get(tags.get("highway","").removesuffix("_link"))
                if kind is None:
                    kind = {"river":4,"canal":5,"stream":5}.get(tags.get("waterway"))
                if kind is None or tags.get("area") == "yes":
                    continue
                geom = shp.from_wkb(factory.create_linestring(obj))
            elif obj.is_area():
                kind = next((k for pair,k in AREAS.items() if tags.get(pair[0])==pair[1]),None)
                if kind is None:
                    continue
                geom = shp.from_wkb(factory.create_multipolygon(obj))
            else:
                continue
        except (RuntimeError, osmium.InvalidLocationError, shp.errors.GEOSException):
            continue
        name = (tags.get("name:fa") or tags.get("name:ar") or tags.get("name") or tags.get("name:en") or "")[:96]
        if kind >= 13 and not name:
            continue
        yield kind, name, geom


def encode(coords):
    x = y = 0
    values = []
    for lon,lat in coords:
        u,v = round(lon*1e6),round(lat*1e6)
        values.extend((u-x,v-y))
        x,y = u,v
    return values


def paths(geom, kind):
    if geom.geom_type.startswith("Multi") or geom.geom_type == "GeometryCollection":
        for part in geom.geoms:
            yield from paths(part, kind)
    elif geom.geom_type == "Polygon" and kind < 4:
        yield [encode(ring.coords) for ring in (geom.exterior,*geom.interiors)]
    elif geom.geom_type == "LineString" and 4 <= kind < 13:
        yield [encode(geom.coords)]
    elif geom.geom_type == "Point" and kind >= 13:
        yield [encode(geom.coords)]


def tilexy(x,y,size):
    return math.floor((x+180)/size), math.floor((90-y)/size)


def dumps(item):
    return json.dumps(item,ensure_ascii=False,separators=(",",":")).encode()


class Tiles:
    def __init__(self, polygon):
        self.bounds = polygon.bounds
        self.polygon = polygon
        self.tiles = defaultdict(list)
        self.counts = Counter()

    def add(self, geom, kind, name, bounds):
        w,s,e,n = bounds
        a,b,c,d = self.bounds
        if w>c or s>d or e<a or n<b:
            return
        if w<a or e>c or s<b or n>d:
            geom = shp.clip_by_rect(geom,a,b,c,d)
            if geom.is_empty:
                return
            w,s,e,n = geom.bounds
        self.counts[kind] += 1
        for z in LEVELS:
            if z == 8 and (kind in (1,2,5,6,7,8,13,14) or (kind < 4 and (n-s)*(e-w) < .00005)):
                continue
            if z == 10 and (kind in (6,13) or (kind < 4 and (n-s)*(e-w) < .000001)):
                continue
            shape = geom
            if z < 12 and kind < 13:
                shape = geom.simplify(.00032 if z==8 else .000065, preserve_topology=False)
                if shape.is_empty:
                    continue
            size = 180/2**z
            x0,y0 = tilexy(w,n,size)
            x1,y1 = tilexy(e,s,size)
            for x in range(x0,x1+1):
                for y in range(y0,y1+1):
                    part = shape
                    if (x0,y0)!=(x1,y1):
                        left,top = x*size-180,90-y*size
                        pad = size/512
                        part = shp.clip_by_rect(shape,left-pad,top-size-pad,left+size+pad,top+pad)
                        if part.is_empty:
                            continue
                    for rings in paths(part,kind):
                        self.tiles[z,x,y].append(dumps([kind,name,rings]))

    def write(self, target, title, source, digest):
        def put(name,data):
            archive.writestr(ZipInfo(name),data,compress_type=ZIP_DEFLATED,compresslevel=8)
        manifest = dict(format=1,title=title,extent=shp.geometry.mapping(self.polygon),levels=LEVELS,
                        attribution="© OpenStreetMap contributors",license="ODbL-1.0",
                        url="https://www.openstreetmap.org/copyright",source=source,sha256=digest,
                        counts=dict(self.counts))
        largest = 0
        with ZipFile(target,"w") as archive:
            put("map.json",dumps(manifest))
            put("ODbL-1.0.txt",LICENSE.read_bytes())
            for (z,x,y),rows in sorted(self.tiles.items()):
                data = b"["+b",".join(rows)+b"]"
                largest = max(largest,len(data))
                put(f"{z}/{x}/{y}.json",data)
        print(target,self.bounds,self.counts,len(self.tiles),"tiles, max",largest,"bytes",target.stat().st_size)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pbf",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--title",required=True)
    p.add_argument("--source",required=True)
    p.add_argument("--inset",type=Path,help="also build a rectangular central Baghdad package")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--bbox",nargs=4,type=float,metavar=("W","S","E","N"))
    group.add_argument("--poly",type=Path,help="Geofabrik single-ring .poly boundary")
    args = p.parse_args()
    if args.poly:
        lines = args.poly.read_text().strip().splitlines()[2:-2]
        polygon = shp.Polygon([tuple(map(float,line.split())) for line in lines])
    else:
        polygon = shp.box(*args.bbox)
    if not polygon.is_valid or polygon.is_empty:
        p.error("invalid extent")
    with args.pbf.open("rb") as f:
        digest = hashlib.file_digest(f,"sha256").hexdigest()
    packages = [(Tiles(polygon),args.output,args.title)]
    if args.inset:
        packages.append((Tiles(shp.box(44.14,33.12,44.68,33.54)),args.inset,"بغداد"))
    for i,(kind,name,geom) in enumerate(features(args.pbf)):
        if i%100000 == 0:
            print(i,flush=True)
        bounds = geom.bounds
        for tiles,_,_ in packages:
            tiles.add(geom,kind,name,bounds)
    for tiles,path,title in packages:
        tiles.write(path,title,args.source,digest)


if __name__ == "__main__":
    main()
