"""Metric output grids, bounded full-resolution sampling and orthomosaic coverage.

Image coordinates here use integer *centres*. GDAL affine coordinates instead
refer to the upper left corner, so only the affine adapters add/subtract 0.5.
"""
import base64
import io
import math
from dataclasses import dataclass

import numpy as np
from PIL import Image
from rasterio.enums import ColorInterp
from rasterio.transform import Affine
from rasterio.warp import transform
from rasterio.windows import Window

WGS = 4326
TILE = 256
PREVIEW = 640
MAX_PIXELS = 2**32
BAD_GRID = "شبکهٔ خروجی معتبر نیست. محدوده، کد EPSG و اندازهٔ پیکسل را بازبینی کنید."
LARGE = "ابعاد یا حجم خروجی بیش از حد است. اندازهٔ پیکسل را بزرگ‌تر یا ورودی‌ها را محدود کنید."


def utm(code):
    return code is not None and (32601 <= code <= 32660 or 32701 <= code <= 32760)


def convert(src, dst, x, y):
    if src == dst:
        return x, y
    a, b = transform(src, dst, x.ravel(), y.ravel())
    a, b = np.asarray(a).reshape(x.shape), np.asarray(b).reshape(y.shape)
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError(BAD_GRID)
    return a, b


def check_images(images):
    reference = None
    for ds in images:
        if (ds.count > 16 or len(set(ds.dtypes)) != 1 or
                np.dtype(ds.dtypes[0]).kind not in 'iuf' or ds.dtypes[0] in ('int64', 'uint64') or
                ColorInterp.palette in ds.colorinterp or not np.isfinite(ds.scales + ds.offsets).all()):
            raise ValueError("یک تا ۱۶ باند حقیقی هم‌نوع، بدون پالت و بدون اعداد صحیح ۶۴ بیتی لازم است.")
        profile = ds.dtypes, ds.colorinterp, ds.scales, ds.offsets, ds.units, ds.descriptions
        if reference and reference != profile:
            raise ValueError("نوع، ترتیب، توضیحات، واحد و کالیبراسیون باندهای موزاییک باید یکسان باشد.")
        reference = profile


def perimeter(ds):
    if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
        raise ValueError("ارتوفوتوی آماده باید دستگاه مختصات و تبدیل مکانی معتبر داخل فایل داشته باشد.")
    if ds.tags(ns="RPC"):
        raise ValueError("این تصویر مدل RPC دارد. برای جلوگیری از اشتباه، مسیر تصحیح با ارتفاع را انتخاب کنید.")
    code = ds.crs.to_epsg()
    if code not in (WGS, 3857) and not utm(code):
        raise ValueError("دستگاه ارتوفوتو باید WGS84 جغرافیایی، UTM روی WGS84 یا EPSG:3857 باشد.")
    edge = np.arange(16)/16
    zeros, ones = np.zeros_like(edge), np.ones_like(edge)
    x, y = ds.transform * (np.concatenate([edge, ones, 1-edge, zeros])*ds.width,
                           np.concatenate([zeros, edge, ones, 1-edge])*ds.height)
    return list(zip(*convert(code, WGS, x, y)))


@dataclass(frozen=True)
class Grid:
    epsg: int
    pixel: float
    width: int
    height: int
    affine: Affine

    def info(self):
        return dict(width=self.width, height=self.height, epsg=self.epsg, pixel=self.pixel,
                    affine=list(self.affine)[:6])

    def indices(self):
        # Regular samples from the actual output grid, including for odd sizes.
        def axis(n):
            length = max(1, round(n*min(1, PREVIEW/max(self.width, self.height))))
            return np.floor((np.arange(length)+.5)*(n/length)).astype('int64')
        return axis(self.width), axis(self.height)


def grid_for(images, model, epsg, pixel, warnings):
    footprints = [model.footprint] if model else [perimeter(ds) for ds in images]
    lon, lat = np.vstack(footprints).T
    if (not np.isfinite(lon+lat).all() or abs(lon).max() > 180 or abs(lat).max() > 85 or
            np.ptp(lon) > 18 or np.ptp(lat) > 18):
        raise ValueError("این کارگاه برای محدودهٔ محلی و بدون عبور از نصف‌النهار ۱۸۰ درجه است.")
    if type(epsg) is not int or type(pixel) not in (int, float) or (pixel != 0 and not .01 <= pixel <= 10000):
        raise ValueError(BAD_GRID)
    mid = (float(lon.min()) + float(lon.max()))/2
    if not epsg:
        epsg = (32600 if lat.mean() >= 0 else 32700) + min(60, int((mid+180)//6)+1)
    if utm(epsg):
        if (abs(lon-(6*(epsg % 100)-183)).max() > 6 or lat.min() < -80 or lat.max() > 84 or
                (epsg < 32700 and lat.min() < -1e-8) or (epsg >= 32700 and lat.max() > 1e-8)):
            raise ValueError("زون یا نیمکرهٔ UTM با محدوده سازگار نیست. محدوده و EPSG را بررسی کنید.")
        if abs(lon-(6*(epsg % 100)-183)).max() > 3:
            warnings.append("بخشی از تصویر از مرز مرسوم زون UTM بیرون است.")
    elif epsg == 3857:
        warnings.append("در وب مرکاتور، فاصلهٔ شبکه با فاصلهٔ واقعی روی زمین متفاوت است.")
    else:
        raise ValueError("برای خروجی، UTM روی WGS84 یا EPSG:3857 را انتخاب کنید.")
    x, y = convert(WGS, epsg, lon, lat)
    if not model and all(ds.crs.to_epsg() == epsg for ds in images):
        # Avoid round-trip truncation for already aligned projected inputs.
        corners = [ds.transform*(i, j) for ds in images for i in (0,ds.width) for j in (0,ds.height)]
        x, y = np.asarray(corners).T
    scales = []
    for ds, points in zip(images, footprints):
        if not model and ds.crs.to_epsg() == epsg:
            scales.append(math.sqrt(abs(ds.transform.determinant)))
        else:
            xx, yy = convert(WGS, epsg, *np.asarray(points).T)
            # Enclosed area per sample gives a nominal square-pixel spacing.
            xx, yy = xx-xx.mean(), yy-yy.mean()
            area = abs(float(xx @ np.roll(yy,1) - yy @ np.roll(xx,1)))/2
            scales.append(math.sqrt(area/(ds.width*ds.height)))
    finest = min(scales)
    if finest <= 0 or not math.isfinite(finest):
        raise ValueError(BAD_GRID)
    if not pixel:
        pixel = float(f"{finest:.10g}")
    if not .01 <= pixel <= 10000:
        raise ValueError(BAD_GRID)
    if pixel < .9*max(scales):
        warnings.append("بازنمونه‌گیری ریزتر، جزئیات تازه‌ای به دادهٔ اصلی اضافه نمی‌کند.")
    if pixel > 1.5*finest:
        warnings.append("در کوچک‌سازی، نمونه‌گیری نقطه‌ای می‌تواند جزئیات ریز را از دست بدهد.")
    width, height = (math.ceil(float(np.ptp(axis))/pixel-1e-8) for axis in (x,y))
    if min(width,height) <= 0 or max(width,height) > 500000 or width*height > MAX_PIXELS:
        raise ValueError(LARGE)
    return Grid(epsg, float(pixel), width, height, Affine(pixel,0,float(x.min()),0,-pixel,float(y.max())))


def samples(ds, cols, rows, valid, method, stop):
    """Read only bounded native windows. Split sparse/distorted requests recursively."""
    valid = valid & (cols >= -.5) & (rows >= -.5) & (cols < ds.width-.5) & (rows < ds.height-.5)
    data = np.zeros((ds.count, rows.size), dtype=ds.dtypes[0])
    keep = np.zeros(rows.size, dtype=bool)
    alpha = next((i for i,c in enumerate(ds.colorinterp) if c == ColorInterp.alpha), None)
    bilinear = method == 'bilinear'
    x, y = cols.ravel(), rows.ravel()

    def read(indices):
        if not indices.size:
            return
        stop()
        u, v = x[indices], y[indices]
        left = max(0, math.floor(float(u.min())))
        top = max(0, math.floor(float(v.min())))
        width = min(ds.width, math.floor(float(u.max()))+2)-left
        height = min(ds.height, math.floor(float(v.max()))+2)-top
        if width*height*ds.count*(data.itemsize+2) > 24*1024**2:
            axis = u if width > height else v
            lo = axis < (axis.min()+axis.max())/2
            read(indices[lo])
            read(indices[~lo])
            return
        win = Window(left, top, width, height)
        raster = ds.read(window=win, masked=True)
        ok = np.all(np.isfinite(raster.data), axis=0)
        if raster.mask is not np.ma.nomask:
            ok &= ~np.ma.getmaskarray(raster).any(axis=0)
        # A GDAL dataset mask can override per-band nodata metadata. Both
        # constraints matter, including when the nodata sentinel is finite.
        for k, value in enumerate(ds.nodatavals):
            if value is not None:
                ok &= raster.data[k] != value
        if alpha is not None:
            ok &= raster.data[alpha] > 0
        u = np.clip(u-left, 0, width-1)
        v = np.clip(v-top, 0, height-1)
        if not bilinear:
            i, j = np.floor(u+.5).astype(int), np.floor(v+.5).astype(int)
            good = ok[j,i]
            values = raster.data[:,j,i]
        else:
            i, j = u.astype(int), v.astype(int)
            dx, dy = u-i, v-j
            values = np.zeros((ds.count, len(i)), dtype='float64')
            good = np.ones(len(i), dtype=bool)
            for a, wx in ((i, 1-dx), (np.minimum(i+1,width-1), dx)):
                for b, wy in ((j, 1-dy), (np.minimum(j+1,height-1), dy)):
                    weight = wx*wy
                    good &= ok[b,a] | (weight <= 1e-12)
                    values += np.where(ok[b,a], raster.data[:,b,a], 0)*weight
            good &= np.isfinite(values).all(axis=0)
            if data.dtype.kind in 'iu':
                values = np.rint(values)
        data[:,indices[good]] = values[:,good]
        keep[indices[good]] = True

    read(np.flatnonzero(valid))
    return data.reshape(ds.count,*rows.shape), keep.reshape(rows.shape)


def image_png(image, valid, colors):
    # Only this display copy is stretched. No stretch enters the GeoTIFF.
    bands = [i for i,c in enumerate(colors) if c != ColorInterp.alpha]
    rgb = (ColorInterp.red,ColorInterp.green,ColorInterp.blue)
    if all(c in colors for c in rgb):
        bands = [colors.index(c) for c in rgb]
    elif len(bands) < 3:
        bands = [0]*3
    pixels = np.zeros((*valid.shape,4), dtype='uint8')
    for k,i in enumerate(bands[:3]):
        vals = image[i,valid].astype(float)
        low, high = np.percentile(vals,[2,98])
        pixels[:,:,k][valid] = np.clip((vals-low)*255/(high-low),0,255) if high>low else 150
    pixels[:,:,3] = valid*255
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format='PNG')
    return out.getvalue()


def render(images, model, grid, method, dst, progress, stop):
    preview = dst is None
    xs, ys = grid.indices()
    source = images[0]
    display = np.zeros((source.count,len(ys),len(xs)), source.dtypes[0])
    mask = np.zeros(display.shape[1:], bool)
    nx, ny = (len(xs), len(ys)) if preview else (grid.width, grid.height)
    counts = [0]*len(images)
    overlaps = 0
    for j in range(0,ny,TILE):
        for i in range(0,nx,TILE):
            stop()
            ni, nj = min(TILE,nx-i), min(TILE,ny-j)
            cx = xs[i:i+ni] if preview else np.arange(i,i+ni)
            cy = ys[j:j+nj] if preview else np.arange(j,j+nj)
            x, y = grid.affine * np.meshgrid(cx+.5, cy+.5)
            tile = np.zeros((source.count,nj,ni), dtype=source.dtypes[0])
            used = np.zeros((nj,ni), bool)
            overlap = np.zeros_like(used)
            for k,ds in enumerate(images):
                stop()
                if model:
                    col, row, valid = model.source_pixels(*convert(grid.epsg, WGS, x, y))
                else:
                    u, v = convert(grid.epsg, ds.crs.to_epsg(), x, y)
                    col, row = (~ds.transform)*(u,v)
                    col, row = col-.5, row-.5
                    valid = np.isfinite(col+row)
                data, good = samples(ds,col,row,valid,method,stop)
                overlap |= used & good
                take = good & ~used
                tile[:,take] = data[:,take]
                counts[k] += int(take.sum())
                used |= good
            overlaps += int(overlap.sum())
            if preview:
                display[:,j:j+nj,i:i+ni] = tile
                mask[j:j+nj,i:i+ni] = used
            else:
                window = Window(i,j,ni,nj)
                dst.write(tile,window=window)
                dst.write_mask(used,window=window)
                a,b = xs.searchsorted([i,i+ni])
                c,d = ys.searchsorted([j,j+nj])
                sub = np.ix_(ys[c:d]-j, xs[a:b]-i)
                display[:,c:d,a:b] = tile[(slice(None),*sub)]
                mask[c:d,a:b] = used[sub]
            progress((j*nx+(i+ni)*nj)/(nx*ny))
    if not sum(counts):
        raise ValueError("نمونهٔ معتبر پیدا نشد. پوشش، ماسک، مدل، ارتفاع و اندازهٔ پیکسل را بررسی کنید.")
    png = image_png(display,mask,source.colorinterp) if mask.any() else None
    if png is None:
        buf = io.BytesIO()
        Image.new("RGBA", (len(xs),len(ys))).save(buf,format="PNG")
        png = buf.getvalue()
    return counts, overlaps, nx*ny, png


def data_url(png):
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
