"""Offline ground-to-sensor map for RPC00B scenes over ellipsoidal terrain.

The caller opens verified TIFFs and obtains explicit vertical datum confirmation.
No GDAL filename, geoid conversion or sidecar lookup comes from RPC metadata.
"""
import hashlib
import json
import math
import re

import numpy as np
from rasterio.errors import RasterioError
from rasterio.rpc import RPC
from rasterio.transform import RPCTransformer
from rasterio.warp import transform
from rasterio.windows import Window

BAD_RPC = "مدل RPC00B معتبر نیست. فیلدهای GDAL، مقیاس‌ها و ۲۰ ضریب هر چندجمله‌ای را بررسی کنید."
BAD_GEOMETRY = "هندسهٔ RPC وارون‌پذیر نیست یا با ابعاد صحنه و محدودهٔ مدل سازگار نیست."
BAD_DEM = "مدل ارتفاع باید GeoTIFF تک‌باند زمین‌مرجع با مختصات WGS84 جغرافیایی، UTM یا EPSG:3857 باشد."
BAD_HEIGHT = "ارتفاع بیضوی WGS84 بر حسب متر لازم است. ارتفاع ژئوئیدی یا واحد ناشناخته را ابتدا تبدیل کنید."
NO_TERRAIN = "در نمونه‌های صحنه ارتفاع معتبری پیدا نشد. پوشش، NoData و دامنهٔ ارتفاع RPC را بررسی کنید."
_LIMIT = 1024 * 1024
_SCALARS = {a+"_"+b for a in ("LAT", "LONG", "HEIGHT", "LINE", "SAMP") for b in ("OFF", "SCALE")}
_COEFFS = {a+"_"+b+"_COEFF" for a in ("LINE", "SAMP") for b in ("DEN", "NUM")}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        raise ValueError(BAD_RPC)
    if isinstance(value, str) and not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", value.strip()):
        raise ValueError(BAD_RPC)
    result = float(value)
    if not math.isfinite(result) or abs(result) > 1e10:
        raise ValueError(BAD_RPC)
    return result


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError(BAD_RPC)
    return data


def _parse(source, text):
    if not isinstance(text, str) or len(text) > 16384:
        raise ValueError(BAD_RPC)
    embedded = source.tags(ns="RPC")
    if embedded and text.strip():
        raise ValueError("تصویر RPC داخلی دارد. متن RPC دستی را پاک کنید.")
    if not embedded and not text.strip():
        raise ValueError("مدل سنجنده پیدا نشد. تصویر با RPC داخلی یا متن JSON مدل RPC00B لازم است.")
    try:
        data = embedded or json.loads(text, object_pairs_hook=_unique)
        fields = _SCALARS | _COEFFS
        if not isinstance(data, dict) or not fields <= data.keys() <= fields | {"ERR_BIAS", "ERR_RAND"}:
            raise ValueError(BAD_RPC)
        args = {}
        for name, value in data.items():
            if name in _COEFFS:
                values = value.split() if isinstance(value, str) else value
                if not isinstance(values, list) or len(values) != 20:
                    raise ValueError(BAD_RPC)
                args[name.lower()] = [_number(v) for v in values]
            else:
                args[name.lower()] = _number(value)
        rpc = RPC(**args)
    except (TypeError, OverflowError, RecursionError, ValueError) as exc:
        raise ValueError(BAD_RPC) from exc
    if (not 1e-10 < rpc.lat_scale <= 90 or not 1e-10 < rpc.long_scale <= 180
            or abs(rpc.lat_off) > 90 or abs(rpc.long_off) > 180
            or not 1e-8 < rpc.height_scale <= 100000 or abs(rpc.height_off) > 12000
            or min(rpc.line_scale, rpc.samp_scale) <= 0):
        raise ValueError(BAD_RPC)
    return rpc, "embedded" if embedded else "json"


def _terms(x, y, z):
    # NGA RPC00B order: longitude L, latitude P, ellipsoidal height H.
    xx, yy, zz = x*x, y*y, z*z
    return (1, x, y, z, x*y, x*z, y*z, xx, yy, zz, x*y*z, xx*x, x*yy, x*zz,
            xx*y, yy*y, y*zz, xx*z, yy*z, zz*z)


def _project(rpc, x, y, z):
    terms = _terms(x, y, z)

    def poly(coeff):
        return sum(a*t for a, t in zip(coeff, terms) if a)

    sd, ld = poly(rpc.samp_den_coeff), poly(rpc.line_den_coeff)
    good = (np.abs(sd) > 1e-8) & (np.abs(ld) > 1e-8)
    with np.errstate(divide="ignore", invalid="ignore"):
        col = rpc.samp_off + rpc.samp_scale*np.divide(poly(rpc.samp_num_coeff), sd)
        row = rpc.line_off + rpc.line_scale*np.divide(poly(rpc.line_num_coeff), ld)
    return col, row, good, np.sign(sd), np.sign(ld)


def _check_geometry(rpc):
    # Probe the normalized volume for poles, folds and near-singular Jacobians.
    # This is a stability check, not an estimate of positional accuracy.
    axis = np.linspace(-1, 1, 7)
    x, y, z = np.meshgrid(axis, axis, axis)
    u, v, good, sd, ld = _project(rpc, x, y, z)
    if not np.all(good) or np.ptp(sd) or np.ptp(ld):
        raise ValueError(BAD_GEOMETRY)
    ux, vx, *_ = _project(rpc, x+1e-5, y, z)
    uy, vy, *_ = _project(rpc, x, y+1e-5, z)
    det = (ux-u)*(vy-v)-(uy-u)*(vx-v)
    if np.ptp(np.sign(det)) or np.min(np.abs(det)) < 1e-15 or not np.isfinite(det).all():
        raise ValueError(BAD_GEOMETRY)
    if all(np.max(np.ptp(np.broadcast_to(a, z.shape), axis=2)) < 1e-8 for a in (u, v)):
        raise ValueError("مدل RPC به ارتفاع حساس نیست. تصحیح اثر ناهمواری‌ها با این مدل ممکن نیست.")


def _terrain(ds):
    if (ds is None or ds.count != 1 or np.dtype(ds.dtypes[0]).kind not in "ifu"
            or not ds.crs or ds.tags(ns="RPC") or ds.transform.is_identity
            or not ds.transform.determinant or not math.isfinite(ds.transform.determinant)):
        raise ValueError(BAD_DEM)
    epsg = ds.crs.to_epsg()
    if not epsg or not (epsg in (4326, 4979, 3857) or 32601 <= epsg <= 32660 or 32701 <= epsg <= 32760):
        raise ValueError(BAD_DEM)
    unit = (ds.units[0] or "").strip().lower()
    scale, offset = ds.scales[0], ds.offsets[0]
    if (unit not in ("", "m", "meter", "metre", "meters", "metres")
            or not math.isfinite(scale) or not math.isfinite(offset) or not scale):
        raise ValueError(BAD_HEIGHT)
    wkt = ds.crs.to_wkt().upper()
    if "VERT_CS[" in wkt or "VERTCRS[" in wkt or "COMPOUNDCRS[" in wkt:
        raise ValueError(BAD_HEIGHT)
    for tags in (ds.tags(), ds.tags(1)):
        for key, value in tags.items():
            if key.upper() in ("VERTICAL_DATUM", "HEIGHT_DATUM", "VERT_DATUM", "VERTICAL_REFERENCE"):
                if "ellipsoid" not in value.lower() or any(x in value.lower() for x in ("egm", "geoid", "msl")):
                    raise ValueError(BAD_HEIGHT)
    return epsg, scale, offset


def _chunks(cols, rows):
    # A preview can span an entire large DEM. Read sparse groups in small
    # windows rather than allocating a bounding rectangle for the whole file.
    if (np.ptp(cols)+2)*(np.ptp(rows)+2) <= _LIMIT:
        yield slice(None)
        return
    keys = (cols//512)*2**32 + rows//512
    order = np.argsort(keys)
    splits = np.flatnonzero(np.diff(keys[order]))+1
    if len(splits) >= 1024:
        raise ValueError("گسترهٔ خواندن ارتفاع بسیار بزرگ است. DEM را به محدودهٔ صحنه برش دهید.")
    yield from np.split(order, splits)


class Model:
    """One validated raw scene. All pixel coordinates use zero-based centres."""

    def __init__(self, source_ds, dem_ds, rpc_json="", *, stop=None):
        self.stop = stop
        self.rpc, origin = _parse(source_ds, rpc_json)
        _check_geometry(self.rpc)
        self.dem = dem_ds
        self.epsg, self.scale, self.offset = _terrain(dem_ds)
        fields = {k: v for k, v in self.rpc.to_dict().items() if not k.startswith("err_")}
        encoded = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
        self.metadata = {
            "model": "RPC00B", "origin": origin, "rpc_sha256": hashlib.sha256(encoded).hexdigest(),
            "dem_epsg": self.epsg, "dem_scale": self.scale, "dem_offset": self.offset,
            "height_reference": "WGS84 ellipsoid (metres), confirmed by operator",
            "terrain_sampling": "bilinear, valid neighbours only; no gap filling",
            "normalized_domain": [-1, 1],
        }
        self.footprint = self._perimeter(source_ds.width, source_ds.height)

    def _read(self, col, row):
        """Bilinear measurement, respecting scale, mask, nodata and edge cells."""
        ds = self.dem
        left, top = int(col.min()), int(row.min())
        right, bottom = min(ds.width, int(col.max())+2), min(ds.height, int(row.max())+2)
        block = ds.read(1, window=Window(left, top, right-left, bottom-top), masked=True)
        z = block.astype("float64").filled(np.nan)
        if ds.nodata is not None:
            z[block.data == ds.nodata] = np.nan
        x, y = col.astype("int64"), row.astype("int64")
        dx, dy = col-x, row-y
        values = np.zeros_like(col)
        for u, wx in ((x-left, 1-dx), (np.minimum(x+1, right-1)-left, dx)):
            for v, wy in ((y-top, 1-dy), (np.minimum(y+1, bottom-1)-top, dy)):
                weight = wx*wy
                with np.errstate(over="ignore", invalid="ignore"):
                    heights = z[v, u]*self.scale + self.offset
                bad = (heights < -12000) | (heights > 10000)
                heights[bad] = np.nan
                values += weight * np.where(weight > 1e-12, heights, 0.)
        return values

    def _heights(self, lon, lat):
        result = np.full(lon.shape, np.nan)
        indices, = np.where((np.abs(lon.ravel()) <= 180) & (np.abs(lat.ravel()) <= 90))
        if not indices.size:
            return result
        x = lon.ravel()[indices]
        y = lat.ravel()[indices]
        if self.epsg not in (4326, 4979):
            if self.epsg != 3857:
                # A mathematically extended transverse Mercator can place a
                # remote scene inside a DEM in the wrong zone or hemisphere.
                usable = (np.abs(x-(6*(self.epsg % 100)-183)) <= 6)
                usable &= ((0 <= y) & (y <= 84) if self.epsg < 32700 else (-80 <= y) & (y <= 0))
                indices, x, y = indices[usable], x[usable], y[usable]
                if not indices.size:
                    return result
            try:
                x, y = transform("EPSG:4326", self.dem.crs, x, y)
            except RasterioError as exc:
                raise ValueError(BAD_DEM) from exc
            x, y = np.asarray(x), np.asarray(y)
        cols, rows = ~self.dem.transform * (x, y)
        inside = (cols >= 0) & (rows >= 0) & (cols < self.dem.width) & (rows < self.dem.height)
        indices = indices[inside]
        if indices.size:
            cols = np.clip(cols[inside]-.5, 0, self.dem.width-1)
            rows = np.clip(rows[inside]-.5, 0, self.dem.height-1)
            for part in _chunks(cols.astype("int64"), rows.astype("int64")):
                if self.stop:
                    self.stop()
                result.ravel()[indices[part]] = self._read(cols[part], rows[part])
        return result

    def _normalized(self, lon, lat, heights):
        r = self.rpc
        return ((lon-r.long_off)/r.long_scale, (lat-r.lat_off)/r.lat_scale,
                (heights-r.height_off)/r.height_scale)

    def source_pixels(self, lons, lats):
        """Evaluate source columns, rows, validity. Caller clips source bounds."""
        lon, lat = np.asarray(lons, dtype=float), np.asarray(lats, dtype=float)
        if lon.shape != lat.shape or lon.size > _LIMIT:
            raise ValueError("اندازهٔ کاشی محاسبهٔ ارتفاع مجاز نیست.")
        x, y, z = self._normalized(lon, lat, self._heights(lon, lat))
        valid = (np.abs(x) <= 1.00000001) & (np.abs(y) <= 1.00000001) & (np.abs(z) <= 1.00000001)
        col, row, good, *_ = _project(self.rpc, *(np.where(valid, v, 0.) for v in (x, y, z)))
        return np.where(valid & good, col, np.nan), np.where(valid & good, row, np.nan), valid & good

    def _perimeter(self, width, height):
        # Trace image edges at terrain height, using additional interior probes
        # for partial DEMs. Reference height is used ONLY to estimate the grid
        # where edge heights are absent. Such output pixels stay masked.
        t = np.arange(16)/16
        zero, one = np.zeros_like(t), np.ones_like(t)
        i, j = np.meshgrid(np.linspace(.1, .9, 9), np.linspace(.1, .9, 9))
        col = np.concatenate((t, one, 1-t, zero, i.ravel()))*width-.5
        row = np.concatenate((zero, t, one, 1-t, j.ravel()))*height-.5
        h = np.full_like(col, self.rpc.height_off)
        active = np.ones(col.shape, dtype=bool)
        try:
            with RPCTransformer(self.rpc, RPC_MAX_ITERATIONS=40, RPC_PIXEL_ERROR_THRESHOLD=1e-5) as inverse:
                for iteration in range(12):
                    lon, lat = inverse.xy(row, col, h)
                    if not np.all((np.abs(lon) <= 180) & (np.abs(lat) <= 90)) or np.ptp(lon) >= 180:
                        raise ValueError(BAD_GEOMETRY)
                    if not iteration:
                        base_lon, base_lat = lon.copy(), lat.copy()
                    measured = self._heights(lon, lat)
                    x, y, z = self._normalized(lon, lat, measured)
                    # A point that leaves the DEM must not re-enter the
                    # iteration using a fictitious zero or reference height.
                    active &= np.isfinite(z) & (np.abs(z) <= 1.00000001)
                    if not np.any(active & (np.abs(x) <= 1) & (np.abs(y) <= 1)):
                        raise ValueError(NO_TERRAIN)
                    u, v, good, *_ = _project(self.rpc, x, y, np.where(active, z, 0.))
                    close = good & (np.hypot(u-col, v-row) <= .02)
                    if np.all(close[:64] | ~active[:64]):
                        break
                    h = np.where(active, measured, self.rpc.height_off)
                else:
                    raise ValueError("حل ارتفاع در مرز صحنه همگرا نشد. مدل سنجنده و ارتفاع را بررسی کنید.")
        except (RasterioError, OverflowError) as exc:
            raise ValueError(BAD_GEOMETRY) from exc
        if np.max(np.abs(x)) > 1.5 or np.max(np.abs(y)) > 1.5:
            raise ValueError(BAD_GEOMETRY)
        self.metadata["edge_terrain_samples"] = int(active[:64].sum())
        self.metadata["edge_samples"] = 64
        lon = np.where(active, lon, base_lon)
        lat = np.where(active, lat, base_lat)
        return list(zip(lon[:64].tolist(), lat[:64].tolist()))
