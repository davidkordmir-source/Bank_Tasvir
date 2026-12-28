"""Offline Natural Earth boundaries for the native EPSG:4326 map worker."""

import gzip
import json
import math
from functools import lru_cache
from zipfile import ZipFile

import numpy as np
import shapely as shp
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

from .geo import DATA


@lru_cache(maxsize=1)
def archive():
    # Read-only, bundled, process-lifetime assets. ZipFile serializes seek/read.
    return ZipFile(DATA / "borders.zip")


@lru_cache(maxsize=64)
def cell(z, x, y):
    data = json.loads(gzip.decompress(archive().read(f"b/{z}/{x}/{y}.json")))
    return tuple(shp.MultiLineString([
        np.cumsum(np.asarray(line).reshape((-1, 2)), axis=0) / 100000 for line in lines if len(line) >= 4
    ]) for lines in data)


@lru_cache(maxsize=2)
def names(province):
    if province:
        return json.loads(gzip.decompress(archive().read("b/labels.json")))
    features = json.loads((DATA / "map.json").read_bytes())["features"]
    short = {"US": "آمریکا", "CN": "چین", "CD": "کنگو"}
    return sorted(((p["x"], p["y"], short.get(p["iso"], p["name"]), p["rank"])
                   for p in (feature["properties"] for feature in features)), key=lambda r: r[3])


def border_paths(province, bounds, xy, zoom, scale, stop):
    west, south, east, north = bounds
    z = 0 if zoom < 2.5 else 2 if zoom < 4.5 else 4 if zoom < 6.5 else 5
    count = 2**z
    step = 180 / count
    for x in range(max(0, int((west+180)/step)), min(2*count, math.ceil((east+180)/step))):
        for y in range(max(0, int((90-north)/step)), min(count, math.ceil((90-south)/step))):
            if stop.is_set():
                return
            # At deep raster zoom, a single cell projects far outside Qt's
            # supported device coordinates. Clip before converting to pixels.
            clipped = shp.clip_by_rect(cell(z, x, y)[int(province)], *bounds)
            # Keep each stroke small and discard sub-pixel bends at overview scale.
            path = QPainterPath()
            for part in shp.get_parts(shp.simplify(clipped, .38/scale, preserve_topology=False)):
                if part.is_empty:
                    continue
                points = iter(part.coords)
                path.moveTo(xy(*next(points)))
                for point in points:
                    path.lineTo(xy(*point))
            if not path.isEmpty():
                yield path


def draw(p, bounds, xy, scale, countries, provinces, stop, blocked=()):
    zoom = math.log2(scale * 180/256)
    provinces = provinces and zoom >= 4.5
    west, south, east, north = bounds
    view = QRectF(xy(west, north), xy(east, south))
    p.save()
    try:
        p.setRenderHint(QPainter.Antialiasing)
        layers = [kind for kind, enabled in ((True, provinces), (False, countries)) if enabled]
        for province in layers:
            if stop.is_set():
                return
            pen = QPen(QColor("#c50b2031"), 2.6 if province else 3.1 if zoom >= 2.5 else 2.)
            pen.setJoinStyle(Qt.RoundJoin)
            if province:
                pen.setDashPattern([1.7, 1.3])
            outline = QPen(pen)
            pen.setColor(QColor("#c0f1ff" if province else "#ffe1a3"))
            pen.setWidthF(1.2 if province else 1.55 if zoom >= 2.5 else 1.)
            if province:
                pen.setDashPattern([1.7*2.6/1.2, 1.3*2.6/1.2])
            for path in border_paths(province, bounds, xy, zoom, scale, stop):
                p.strokePath(path, outline)
                p.strokePath(path, pen)
        used = list(blocked)
        rank = 2 if zoom < 1.7 else 3 if zoom < 2.5 else 4 if zoom < 4 else 7
        for province in reversed(layers):
            if not province and zoom > 6.5:
                continue
            font = p.font()
            font.setBold(True)
            font.setPixelSize(13 if province else 14)
            p.setFont(font)
            metrics = p.fontMetrics()
            for x, y, name, threshold in names(province):
                if threshold > (zoom if province else rank) or len(used) >= 96 or stop.is_set():
                    break
                if not (west < x < east and south < y < north):
                    continue
                point = xy(x, y)
                title = metrics.elidedText(name, Qt.ElideRight, 146)
                width = metrics.horizontalAdvance(title) + 14
                rect = QRectF(point.x() - width/2, point.y() - 12, width, 24)
                if not view.contains(rect) or any(candidate.intersects(rect) for candidate in used):
                    continue
                used.append(rect.adjusted(-9, -5, 9, 5))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#aa081a2b"))
                p.drawRoundedRect(rect, 7, 7)
                p.setPen(QColor("#c0f1ff" if province else "#ffe8bc"))
                p.drawText(rect, Qt.AlignCenter, title)
    finally:
        p.restore()
