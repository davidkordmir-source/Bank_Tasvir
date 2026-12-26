"""Geometry in WGS84, cut at the date line. No source raster reads."""
import math
from datetime import date

import shapely as shp
from shapely.affinity import translate
from shapely.geometry import mapping, shape


def rectangle(w, s, e, n):
    if w <= e:
        return shp.box(w, s, e, n)
    return shp.union_all([shp.box(a, s, b, n) for a, b in ((w, 180), (-180, e)) if a < b])


def polygonal(geom):
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    return shp.union_all([p for p in shp.get_parts(shp.get_parts(geom)) if p.geom_type == "Polygon"])


def outline(longitudes, latitudes):
    """Cut an unwrapped sampled boundary into standard longitude strips."""
    geom = shp.Polygon(zip(longitudes, latitudes))
    if not geom.is_valid or geom.is_empty:
        return None
    west, _, east, _ = geom.bounds
    pieces = []
    for i in range(math.floor((west+180)/360), math.floor((east+180)/360)+1):
        clipped = translate(geom, xoff=-360*i).intersection(shp.box(-180, -90, 180, 90))
        if clipped.area:
            pieces.append(polygonal(clipped))
    return shp.to_geojson(shp.union_all(pieces).simplify(0)) if pieces else None


def project(data):
    error = "محدوده باید چندضلعی معتبر GeoJSON با مختصات طول و عرض جغرافیایی WGS84 باشد."
    try:
        features = data["features"] if data.get("type") == "FeatureCollection" else [data]
        if not features or len(features) > 2000:
            raise ValueError(error)
        parts = []
        polygons = points = 0
        for obj in features:
            if obj.get("type") == "Feature":
                if "crs" in obj:
                    raise ValueError(error)
                obj = obj["geometry"]
            if obj["type"] not in ("Polygon", "MultiPolygon") or "crs" in obj or "crs" in data:
                raise ValueError(error)
            polys = [obj["coordinates"]] if obj["type"] == "Polygon" else obj["coordinates"]
            polygons += len(polys)
            if not polys or polygons > 5000:
                raise ValueError(error)
            for poly in polys:
                if not poly or len(poly) > 512:
                    raise ValueError(error)
                for ring in poly:
                    points += len(ring)
                    if points > 60000 or len(ring) < 4 or ring[0] != ring[-1]:
                        raise ValueError(error)
                    for point in ring:
                        if (len(point) not in (2, 3) or not all(type(v) in (float, int) and math.isfinite(v) for v in point)
                                or not -180 <= point[0] <= 180 or not -90 <= point[1] <= 90):
                            raise ValueError(error)
            geom = shp.force_2d(shape(obj))
            if not geom.is_valid or not geom.area:
                raise ValueError(error)
            parts.append(geom)
        return shp.union_all(parts)
    except (KeyError, AttributeError, TypeError, IndexError, ValueError, OverflowError, RecursionError, shp.errors.GEOSException):
        raise ValueError(error) from None


def area(geom):
    """Steradians. Integrate sin(latitude) d(longitude) along linear lon/lat edges."""
    def ring_area(ring):
        points = [(math.radians(x), math.radians(y)) for x, y in ring.coords]
        base = math.sin(points[0][1])
        terms = []
        for (x, y), (u, v) in zip(points, points[1:]):
            half = (v-y)/2
            mean = math.sin((v+y)/2) * (math.sin(half)/half if half else 1)
            terms.append((u-x)*(mean-base))
        return abs(math.fsum(terms))

    if geom.is_empty:
        return 0
    if geom.geom_type == "Polygon":
        return ring_area(geom.exterior) - sum(map(ring_area, geom.interiors))
    return sum(area(g) for g in getattr(geom, "geoms", ()))


def footprint(row):
    if row["manual"] or row["west"] is None:
        return shp.Polygon()
    if row["outline"]:
        return shp.from_geojson(row["outline"])
    return rectangle(row["west"], row["south"], row["east"], row["north"])


def intersections(rows, region):
    for row in rows:
        if row["manual"]:
            if region.covers(shp.Point(row["lon"], row["lat"])):
                yield row, None
            continue
        geom = footprint(row)
        if region.intersects(geom):
            overlap = region.intersection(geom)
            if overlap.area > 0:
                yield row, polygonal(overlap)


def percent(geom, total):
    return min(100., max(0., area(geom) * 100 / total))


def gaps(matches, region, since, max_metres):
    try:
        since = date.fromisoformat(since).isoformat()
        limit = float(max_metres)
    except (ValueError, TypeError):
        raise ValueError("تاریخ میلادی یا اندازهٔ پیکسل معتبر نیست.") from None
    if not 0 < limit < math.inf:
        raise ValueError("حد اندازهٔ پیکسل باید عدد مثبت باشد.")

    # Union each evidence layer independently, including unknowns. A recent
    # coarse scene and an older sharp scene do not imply a recent sharp one.
    layers = {k: [] for k in ("any", "recent", "sharp", "undated", "unknown", "good")}
    boxes = 0
    for row, geom in matches:
        if geom is None:
            continue
        boxes += not row["outline"]
        stamp = row["date"] if row["date_source"] == "tiff" or row["sample"] is not None else None
        metres = row["resolution"]
        recent = stamp and stamp >= since
        sharp = metres and 0 < metres <= limit
        keys = ["any"]
        if recent:
            keys.append("recent")
        elif not stamp:
            keys.append("undated")
        if sharp:
            keys.append("sharp")
        elif not metres or metres < 0:
            keys.append("unknown")
        if sharp and recent:
            keys.append("good")
        for key in keys:
            bucket = layers[key]
            bucket.append(geom)
            if len(bucket) >= 256:
                bucket[:] = [shp.union_all(bucket)]
    union = {k: shp.union_all(v) for k, v in layers.items()}
    covered = union["any"]
    old = covered - (union["recent"] | union["undated"])
    coarse = covered - (union["sharp"] | union["unknown"])
    mixed = union["recent"] & union["sharp"]
    sections = {
        "empty": region - covered, "both": old & coarse, "old": old - coarse,
        "coarse": coarse - old, "good": union["good"], "mixed": mixed - union["good"],
        "unknown": covered - (old | coarse | mixed),
    }
    total = area(region)
    return dict(boxes=boxes, sections=[
        dict(kind=key, percent=percent(g, total), geometry=mapping(polygonal(g)) if g.area else None)
        for key, g in sections.items()
    ])
