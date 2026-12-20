"""Read decimated source windows and warp to one shared WGS84 pixel grid."""
import base64
import io
import math
from pathlib import Path

import numpy as np
import rasterio
import shapely as shp
from PIL import Image
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window
from shapely.affinity import translate

from .analysis import footprint
from .geo import OPTIONS, read_pixels

SOURCE_LIMIT = 1536
DISPLAY_LIMIT = 1024


def dimensions(width, height, maximum):
    scale = maximum / max(width, height)
    return max(1, round(scale * width)), max(1, round(scale * height))


def common_view(rows, zoom, x, y, *, region=None):
    if rows[0]["id"] == rows[1]["id"] or any(
            r["sample"] is not None or r["manual"] or r["error"] or not r["crs"] for r in rows):
        raise ValueError("دو فایل متفاوت با مرجع مکانی معتبر انتخاب کنید.")
    if not (1 <= zoom <= 128 and 0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("نمای مقایسه نامعتبر است.")
    overlap = footprint(rows[0]).intersection(footprint(rows[1]))
    if not overlap.area:
        raise ValueError("این دو تصویر محدودهٔ مشترک ندارند.")
    # An explicit selection owns its entire frame. Do not crop to overlap:
    # uncovered margins must remain visible and pan/zoom are relative to it.
    frame = overlap if region is None else region
    if not frame.area or not frame.is_valid:
        raise ValueError("محدودهٔ مقایسه باید چندضلعی معتبر با مساحت مثبت باشد.")
    west, south, east, north = frame.bounds
    if east - west > 180:
        shifted = shp.union_all([translate(g, xoff=360) if g.bounds[2] <= 0 else g
                                 for g in shp.get_parts(frame) if g.area])
        if shifted.bounds[2] - shifted.bounds[0] < east - west:
            west, south, east, north = shifted.bounds
    dx, dy = (east-west)/zoom, (north-south)/zoom
    left, top = west + x*(east-west-dx), north - y*(north-south-dy)
    return left, top-dy, left+dx, top


def source_window(ds, bounds):
    west, south, east, north = bounds
    if ds.crs == "EPSG:4326":
        # Different geographic files may put the same scene on opposite
        # sides of the date line, e.g. [179,181] and [-181,-179].
        shift = round((ds.bounds.left + ds.bounds.right - west - east)/720)*360
        left, bottom, right, top = west+shift, south, east+shift, north
    else:
        left, bottom, right, top = transform_bounds("EPSG:4326", ds.crs, *bounds, densify_pts=41)
    inverse = ~ds.transform
    points = [inverse * (x, y) for x in (left, right) for y in (bottom, top)]
    cols, lines = zip(*points)
    col = max(0, math.floor(min(cols))-2)
    row = max(0, math.floor(min(lines))-2)
    width = min(ds.width, math.ceil(max(cols))+2) - col
    height = min(ds.height, math.ceil(max(lines))+2) - row
    if width <= 0 or height <= 0:
        raise ValueError("محدودهٔ مشترک قابل نمایش نیست.")
    return Window(col, row, width, height)


def preview(row, bounds, width, height):
    path = Path(row["path"])
    stat = path.stat()
    if stat.st_mtime_ns != row["mtime"] or stat.st_size != row["size"]:
        raise ValueError("فایل تغییر کرده است. پوشه را دوباره بررسی کنید.")
    with rasterio.Env(**OPTIONS), rasterio.open(path, driver="GTiff") as ds:
        if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
            raise ValueError("مرجع مکانی معتبر در فایل موجود نیست.")
        window = source_window(ds, bounds)
        w, h = dimensions(window.width, window.height, min(SOURCE_LIMIT, max(window.width, window.height)))
        values, valid = read_pixels(ds, w, h, window)
        rgba = np.asarray(Image.fromarray(values).convert("RGBA")).copy()
        rgba[:, :, 3] = valid * 255
        src = ds.window_transform(window) * rasterio.Affine.scale(window.width/w, window.height/h)
        if ds.crs == "EPSG:4326":
            delta = round((bounds[0] + bounds[2] - 2*(src * (w/2, h/2))[0])/720)*360
            src = rasterio.Affine.translation(delta, 0) * src
        output = np.zeros((4, height, width), dtype="uint8")
        reproject(np.moveaxis(rgba, 2, 0), output, src_transform=src, src_crs=ds.crs,
                  dst_transform=from_bounds(*bounds, width, height), dst_crs="EPSG:4326",
                  resampling=Resampling.nearest, warp_mem_limit=32, num_threads=1)
    data = io.BytesIO()
    Image.fromarray(np.moveaxis(output, 0, 2)).save(data, "PNG")
    return dict(png=base64.b64encode(data.getvalue()).decode("ascii"), valid=bool(output[3].any()))


def compare(rows, body):
    bounds = common_view(rows, *(float(body.get(k, v)) for k, v in (("zoom", 1), ("x", .5), ("y", .5))))
    w, h = dimensions(bounds[2]-bounds[0], bounds[3]-bounds[1], DISPLAY_LIMIT)
    return dict(bounds=bounds, images=[preview(row, bounds, w, h) for row in rows])
