"""Offline, physical-pixel rendering on a shared, north-up EPSG:4326 grid."""

import math
from collections import OrderedDict
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import transform
from rasterio.windows import Window

from . import native_pixels as px
from .coverage import check_cancelled
from .native_ui import image
from .observations import selected_samples

TILE = 192
MAX_PIXELS = 16_777_216


@dataclass(frozen=True)
class Frame:
    bounds: tuple
    width: int
    height: int
    dpr: float

    @classmethod
    def fit(cls, bounds, widget):
        l, b, r, t = bounds
        dpr = widget.devicePixelRatioF()
        scale = dpr * min(widget.width() / (r - l), widget.height() / (t - b))
        return cls(
            tuple(bounds), max(1, round((r - l) * scale)), max(1, round((t - b) * scale)), dpr
        )


class Source:
    """A small, per-render LRU. All tiles use the same source-grid origin."""

    def __init__(self, ds, stop):
        if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
            raise ValueError("تبدیل مکانی یا CRS معتبر در تصویر یافت نشد.")
        self.ds = ds
        self.stop = stop
        self.native = ds.crs == rasterio.crs.CRS.from_epsg(4326)
        self.inverse = ~ds.transform
        self.bands = px.display_bands(ds)
        if not self.bands:
            raise ValueError("تصویر باند قابل نمایش ندارد.")
        self.levels = px.levels(ds, self.bands, "auto", stop)
        check_cancelled(stop)
        self.blocks = OrderedDict()

    def block(self, x, y, step):
        key = x, y, step
        if key in self.blocks:
            self.blocks.move_to_end(key)
            return self.blocks[key]
        check_cancelled(self.stop)
        w = min(TILE * step, self.ds.width - x)
        h = min(TILE * step, self.ds.height - y)
        shape = math.ceil(h / step), math.ceil(w / step)
        # Source-aligned nearest sampling lets GDAL use matching overviews.
        # Never let the last, partial pixel shift the grid of a whole tile.
        out = np.empty((*shape, 4), dtype=np.uint8)
        stride = max(8, min(TILE, 2048 // step))

        def spans(length):
            whole = length // step
            for start in range(0, whole, stride):
                yield start, min(stride, whole - start)
            if length % step:
                yield whole, 1

        for j, ny in spans(h):
            for i, nx in spans(w):
                check_cancelled(self.stop)
                win = Window(
                    x + i * step,
                    y + j * step,
                    min(w - i * step, nx * step),
                    min(h - j * step, ny * step),
                )
                data, alpha = px.read(self.ds, self.bands, win, (ny, nx))
                out[j : j + ny, i : i + nx] = px.rgba(data, alpha, self.levels)
        self.blocks[key] = out
        if len(self.blocks) > 96:
            self.blocks.popitem(last=False)
        return out

    def sample(self, lon, lat, step):
        ds = self.ds
        lon = np.where(lon > 180, lon - 360, lon)
        if self.native:
            x, y = lon, lat
            if ds.bounds.right > 180:
                x = np.where(x < ds.bounds.left, x + 360, x)
        else:
            x, y = map(np.asarray, transform("EPSG:4326", ds.crs, lon, lat))
        u, v = self.inverse * (x, y)
        valid = (u >= 0) & (u < ds.width) & (v >= 0) & (v < ds.height)
        target = np.zeros((lon.size, 4), dtype=np.uint8)
        if not valid.any():
            return target
        idx = np.flatnonzero(valid)
        cols = u[idx].astype(np.int64) // step
        rows = v[idx].astype(np.int64) // step
        keys = (rows // TILE) * (ds.width // TILE + 1) + cols // TILE
        order = np.argsort(keys, kind="stable")
        for group in np.split(order, np.flatnonzero(np.diff(keys[order])) + 1):
            check_cancelled(self.stop)
            x, y = cols[group[0]] // TILE, rows[group[0]] // TILE
            part = self.block(int(x) * TILE * step, int(y) * TILE * step, step)
            target[idx[group]] = part[rows[group] % TILE, cols[group] % TILE]
        return target

    def level(self, frame):
        # Conservative minimum local pixel spacing. Never decimate near 1:1.
        l, b, r, t = frame.bounds
        sx, sy = (r - l) / frame.width, (t - b) / frame.height
        a, c, d, f = self.inverse.a, self.inverse.b, self.inverse.d, self.inverse.e
        if self.native:
            matrix = np.array([[a * sx, c * sy], [d * sx, f * sy]])
            rate = np.linalg.svd(matrix, compute_uv=False)[-1]
        else:
            # Estimate only the level, never the registration. The inverse
            # projection itself is evaluated at every destination center.
            rate = math.inf
            left, bottom, right, top = self.ds.bounds
            for x, y in ((left, bottom), (right, top), ((left + right) / 2, (bottom + top) / 2)):
                xx, yy = transform(
                    self.ds.crs,
                    "EPSG:4326",
                    [x, x + self.ds.transform.a, x + self.ds.transform.b],
                    [y, y + self.ds.transform.d, y + self.ds.transform.e],
                )
                span = np.array(
                    [
                        [(xx[1] - xx[0]) / sx, (xx[2] - xx[0]) / sx],
                        [(yy[1] - yy[0]) / sy, (yy[2] - yy[0]) / sy],
                    ]
                )
                rate = min(rate, 1 / max(1e-12, np.linalg.svd(span, compute_uv=False)[0]))
        return 2 ** max(0, int(math.log2(max(1, min(max(self.ds.shape), rate / 2)))))


def render(rows, frame, stop, region=None, progress=None):
    """Render one map layer or the two sides of a comparison. Never read the catalog."""
    if frame.width * frame.height > MAX_PIXELS:
        raise ValueError("نمایش بیش از ۱۶ میلیون پیکسل هم‌زمان ممکن نیست. اندازهٔ پنجره را کم کنید.")
    with ExitStack() as stack:
        sources = []
        for row in rows:
            check_cancelled(stop)
            try:
                ds = stack.enter_context(px.source(row["path"], row.get("mtime")))
                sources.append(Source(ds, stop))
            except (OSError, ValueError, rasterio.errors.RasterioError) as e:
                raise ValueError(f"خواندن {Path(row['path']).name} ممکن نشد • {e}") from e
        steps = [src.level(frame) for src in sources]
        l, b, r, t = frame.bounds
        w, h = frame.width, frame.height
        valid = np.empty((h, w), dtype=bool) if len(rows) == 2 else None
        arrays = [np.zeros((h, w, 4), dtype=np.uint8) for _ in sources]
        for y in range(0, h, TILE):
            for x in range(0, w, TILE):
                check_cancelled(stop)
                part = np.s_[y : min(h, y + TILE), x : min(w, x + TILE)]
                j, i = np.mgrid[part]
                lon = l + (i.ravel() + 0.5) * ((r - l) / w)
                lat = t - (j.ravel() + 0.5) * ((t - b) / h)
                inside = (lat >= -90) & (lat <= 90)
                if region is not None:
                    inside &= selected_samples(region, lon, lat, stop)
                if len(rows) == 1:
                    inside &= (lon >= -180) & (lon <= 180)
                colors = []
                for source, step, out in zip(sources, steps, arrays):
                    tile = np.zeros((i.size, 4), dtype=np.uint8)
                    if inside.any():
                        tile[inside] = source.sample(lon[inside], lat[inside], step)
                    colors.append(tile)
                if len(colors) == 2:
                    missing = (colors[0][:, 3] == 0) | (colors[1][:, 3] == 0)
                    valid[part] = (inside & ~missing).reshape(i.shape)
                    for tile in colors:
                        tile[missing] = (158, 168, 182, 255)
                        tile[~inside] = (23, 36, 53, 255)
                for tile, out in zip(colors, arrays):
                    out[part] = tile.reshape(*i.shape, 4)
            if progress:
                progress(min(99, (y + TILE) * 100 // h))
        check_cancelled(stop)
        return [image(a) for a in arrays], steps, valid
