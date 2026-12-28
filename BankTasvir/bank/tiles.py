"""Bounded local raster tile rendering for both WGS84 viewports and the globe."""
from dataclasses import dataclass
import io
import math

import numpy as np
from PIL import Image
from rasterio.transform import from_bounds

from .basemap import display, extent, intersection

MAX_LAT = 85.0511287798066
HALF = 20037508.342789244
WORLD = (-180., -MAX_LAT, 180., MAX_LAT)
MAX_BLOB = 4*1024**2
BAD_TILE = "کاشی باید PNG، JPEG یا WebP ثابت و مربع با ضلع ۲۵۶ یا ۵۱۲ پیکسل باشد."
BAD_MERCATOR = "این مجموعه باید با شبکهٔ وب مرکاتور EPSG:3857 سازگار باشد."
BAD_SCHEME = "جهت ردیف‌ها مشخص نیست. در شبکهٔ EPSG:3857 برای مبدأ شمال XYZ و برای مبدأ جنوب TMS را انتخاب کنید."


def decode(blob, expected=None):
    if not isinstance(blob, bytes) or len(blob) > MAX_BLOB:
        raise ValueError(BAD_TILE)
    try:
        with Image.open(io.BytesIO(blob), formats=["PNG", "JPEG", "WEBP"]) as tile:
            if (tile.size not in {(256, 256), (512, 512)} or getattr(tile, "is_animated", False)
                    or expected and tile.format != expected):
                raise ValueError(BAD_TILE)
            return tile.convert("RGBA")
    except (OSError, ValueError, SyntaxError, EOFError, OverflowError, Image.DecompressionBombError) as exc:
        raise ValueError(BAD_TILE) from exc


def mercator(metadata):
    for key in ("crs", "srs", "projection"):
        if key in metadata and str(metadata[key]).strip().lower() not in {
                "epsg:3857", "3857", "epsg:900913", "900913", "webmercator", "webmercatorquad"}:
            raise ValueError(BAD_MERCATOR)


def web_bounds(raw):
    try:
        if isinstance(raw, str):
            raw = [float(n) for n in raw.split(",")]
        return extent(intersection(extent(raw), WORLD))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("محدودهٔ کاشی در فراداده معتبر نیست.") from exc


def to_degrees(z, left, top, right, bottom):
    n = 2**z

    def lat(y):
        return math.degrees(math.atan(math.sinh(math.pi*(1-2*y/n))))

    return (left*360/n-180, lat(bottom), right*360/n-180, lat(top))


@dataclass(frozen=True)
class Matrix:
    """A top-left tile matrix. Storage row inversion happens only at lookup."""
    z: int
    cols: int
    rows: int
    size: int
    west: float
    north: float
    dx: float
    dy: float

    @classmethod
    def web(cls, z, size):
        n = 2**z
        return cls(z, n, n, size, -HALF, HALF, 2*HALF/n, 2*HALF/n)

    def cells(self, area):
        w, s, e, n = area
        return (max(0, math.floor((w-self.west)/self.dx)), max(0, math.floor((self.north-n)/self.dy)),
                min(self.cols, math.ceil((e-self.west)/self.dx)), min(self.rows, math.ceil((self.north-s)/self.dy)))


class Pyramid:
    epsg = 3857
    scheme = "xyz"
    scheme_source = "standard"
    coverage = "metadata"
    layer = None
    folder = False

    def levels(self, matrices):
        self.grids = sorted(matrices, key=lambda g: g.dx/g.size, reverse=True)
        if not self.grids:
            raise ValueError("هیچ سطح کاشی تصویری در دسترس نیست.")
        self.low, self.high = self.grids[0].z, self.grids[-1].z
        self.size = self.grids[0].size
        self.invert = self.scheme == "tms"

    def info(self):
        return dict(crs=f"EPSG:{self.epsg}", scheme=self.scheme, scheme_source=self.scheme_source,
                    low=self.low, high=self.high, levels=[g.z for g in self.grids], tile_size=self.size,
                    layer=self.layer, coverage=self.coverage, folder=self.folder)

    def render(self, view, width, height, stop):
        # A coarse-level estimate is for initial framing only. Sparse
        # pyramids can have finer tiles beyond the low-zoom footprint.
        coverage = WORLD if self.coverage == "coarsest" else self.bounds
        area = intersection(view, coverage)
        if not area or stop.is_set():
            return None
        pitch = (view[2]-view[0])/width
        if self.epsg == 3857:
            pitch *= HALF/180
            w, s, e, n = area
            def y(lat):
                return HALF*math.asinh(math.tan(math.radians(lat)))/math.pi
            area = w*HALF/180, y(s), e*HALF/180, y(n)
        target = next((i for i, g in enumerate(self.grids) if g.dx/g.size <= pitch), len(self.grids)-1)
        with self.reader() as lookup:
            # Fall back to the next coarser populated level in sparse regions.
            for grid in reversed(self.grids[:target+1]):
                x0, y0, x1, y1 = grid.cells(area)
                count = (x1-x0)*(y1-y0)
                if x0>=x1 or y0>=y1 or count>128 or count*grid.size**2 > 12*1024**2:
                    continue
                mosaic = None
                for x in range(x0, x1):
                    for y in range(y0, y1):
                        if stop.is_set():
                            return None
                        tile = lookup(grid.z, x, grid.rows-1-y if self.invert else y)
                        if tile is None:
                            continue
                        if tile.size != (grid.size, grid.size):
                            raise ValueError(BAD_TILE)
                        if mosaic is None:
                            mosaic = Image.new("RGBA", ((x1-x0)*grid.size, (y1-y0)*grid.size))
                        mosaic.paste(tile, ((x-x0)*grid.size, (y-y0)*grid.size))
                if mosaic is not None:
                    transform = from_bounds(grid.west+x0*grid.dx, grid.north-y1*grid.dy,
                                            grid.west+x1*grid.dx, grid.north-y0*grid.dy,
                                            mosaic.width, mosaic.height)
                    image = display(np.moveaxis(np.asarray(mosaic), 2, 0), transform,
                                    f"EPSG:{self.epsg}", view, width, height)
                    # Tile edges often extend beyond the declared coverage.
                    w, s, e, n = view
                    left, bottom, right, top = coverage
                    px = lambda lon: max(0, min(width, round((lon-w)*width/(e-w))))
                    py = lambda lat: max(0, min(height, round((n-lat)*height/(n-s))))
                    for box in ((0, 0, px(left), height), (px(right), 0, width, height),
                                (0, 0, width, py(top)), (0, py(bottom), width, height)):
                        if box[0]<box[2] and box[1]<box[3]:
                            image.paste((0, 0, 0, 0), box)
                    return image
        return None
