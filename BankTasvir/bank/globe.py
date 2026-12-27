"""Bounded orthographic Earth and orthogonal oblique DEM views for both UIs.

Display only. Source pixel inspection lives in native_pixels, never in this
projection. A DEM must be chosen explicitly and contain real elevations in m.
"""
from functools import lru_cache
import io
import math
from threading import Event

import numpy as np
from PIL import Image
from rasterio.warp import transform
from rasterio.windows import Window

from .duplicates import checked_path
from .geo import DATA
from . import native_pixels as px

MAX_SCALE = 2_000_000
RADIUS = 6_371_008.8
SIZE = 848
BAD = "برای این نما تصویر زمین‌مرجع معتبر لازم است."
BAD_DEM = "یک مدل ارتفاع تک‌باند با واحد متر و در محدودهٔ نما انتخاب کنید."


def eligible(row):
    return bool(row and row.get("sample") is None and not row.get("manual")
                and row.get("geo_state") in ("native", None) and not row.get("error")
                and row.get("lon") is not None and row.get("lat") is not None
                and row.get("crs") and all(row.get(k) is not None for k in ("west", "east", "south", "north")))


def fit(bounds):
    w, s, e, n = bounds
    d = e-w if e >= w else e+360-w
    lat = (n+s)/2
    scale = 1.57/math.radians(max(1e-9, n-s, d*math.cos(math.radians(lat))))
    return (w+d/2+180) % 360-180, lat, min(MAX_SCALE, max(1, scale))


def camera(params):
    lon, lat, scale = (float(params.get(k, v)) for k,v in (("lon",43),("lat",28),("scale",1)))
    if not (-180 <= lon <= 180 and -90 <= lat <= 90 and 1 <= scale <= MAX_SCALE):
        raise ValueError("نمای نامعتبر")
    return lon, lat, scale


@lru_cache(maxsize=1)
def texture():
    with Image.open(DATA/"bmng.jpg") as src:
        src.draft("RGB", (2500,1250))
        return np.asarray(src.convert("RGB"))


def coordinates(camera, n, bearing=0):
    """Inverse orthographic projection at pixel centres, north at the top."""
    lon, lat, scale = camera
    p = (np.arange(n)+.5-n/2)*(2/(n*scale))
    x, y = p[None,:], -p[:,None]
    if bearing:
        a = math.radians(bearing)
        x, y = x*math.cos(a)+y*math.sin(a), y*math.cos(a)-x*math.sin(a)
    z = 1-x*x-y*y
    c, s = math.cos(math.radians(lat)), math.sin(math.radians(lat))
    depth = np.sqrt(z.clip(0,1))
    X = (lon+np.degrees(np.arctan2(x, depth*c-y*s))+180)%360-180
    Y = np.degrees(np.arcsin((depth*s+y*c).clip(-1,1)))
    return X, Y, depth.astype("float32")


def blend(rgb, mask, overlay):
    a = overlay[:,3:4].astype("float32")/255
    rgb[mask] = overlay[:,:3]*a+rgb[mask]*(1-a)


def backdrop(base, rgb, lon, lat, visible, stop):
    # A narrow view centred near the dateline needs two short reads, never
    # one low-resolution 360 degree read. Work is capped independently of zoom.
    if not base:
        return
    masks = [visible]
    if np.ptp(lon[visible]) > 180:
        masks = [visible & (lon<0),visible & (lon>=0)]
    for mask in masks:
        if stop.is_set() or not mask.any():
            return
        x, y = lon[mask], lat[mask]
        w,s,e,n = map(float,(x.min(),y.min(),x.max(),y.max()))
        if w >= e or s >= n:
            continue
        width = 840 if len(masks)>1 else 1160
        tile = base.render((w,s,e,n),width,940,stop)
        if tile is not None:
            u = ((x-w)*(tile.width/(e-w))).astype(int).clip(0,tile.width-1)
            v = ((n-y)*(tile.height/(n-s))).astype(int).clip(0,tile.height-1)
            blend(rgb,mask,np.asarray(tile)[v,u])


def raster(row, lon, lat, visible, stop, elevation=False):
    """Sample the *actual* affine source grid, including rotated/projected data."""
    if not eligible(row):
        raise ValueError(BAD)
    w,s,e,n = (row[k] for k in ("west","south","east","north"))
    horizontal = (lon>=w)&(lon<=e) if w<=e else (lon>=w)|(lon<=e)
    mask = visible & horizontal & (lat>=s) & (lat<=n)
    if not mask.any():
        return None
    with px.source(checked_path(row),row["mtime"]) as ds:
        if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
            raise ValueError(BAD)
        if elevation and (ds.count != 1 or np.dtype(ds.dtypes[0]).kind not in "uif"
                          or (ds.units[0] or "").strip().lower() not in ("","m","meter","meters","metre","metres")):
            raise ValueError(BAD_DEM)
        x,y = lon[mask],lat[mask]
        if ds.crs.to_epsg() != 4326:
            # Transform in chunks: rasterio otherwise returns huge Python lists.
            for i in range(0,len(x),32768):
                if stop.is_set():
                    return None
                j = i+32768
                x[i:j], y[i:j] = transform("EPSG:4326",ds.crs,x[i:j],y[i:j])
        elif ds.bounds.right>180 or ds.bounds.left < -180:
            x += 360*np.rint(((ds.bounds.left+ds.bounds.right)/2-x)/360)
        u,v = ~ds.transform * (x,y)
        inside = (u>=0)&(u<ds.width)&(v>=0)&(v<ds.height)
        mask[mask] = inside
        if not inside.any():
            return None
        u,v = u[inside],v[inside]
        left,top = int(u.min()), int(v.min())
        width,height = int(u.max())+1-left,int(v.max())+1-top
        win = Window(left,top,width,height)
        ratio = max(1,width/1100,height/1100)
        nx,ny = max(1,round(width/ratio)),max(1,round(height/ratio))
        level = max(k for k in [1,*ds.overviews(1)] if k<=min(width/nx,height/ny)*1.1)
        budget = width*height*(1+sum(np.dtype(d).itemsize for d in ds.dtypes))
        if budget/level**2 > 80*1024**2:
            raise ValueError("برای این رستر بزرگ، بیشتر نزدیک شوید یا از نسخهٔ هرم‌دار استفاده کنید.")
        bands = [1] if elevation else px.display_bands(ds)
        values, alpha = px.read(ds,bands,win,(ny,nx))
        if stop.is_set():
            return None
        i,j = ((v-top)*ny/height).astype(int),((u-left)*nx/width).astype(int)
        if elevation:
            # Interpolate the sampled elevation surface at pixel centres to
            # avoid cliffs from upsampling. Never interpolate across no-data.
            heights = values[0].astype(float)*ds.scales[0]+ds.offsets[0]
            good = (alpha>0)&(heights>=-12000)&(heights<=10000)
            x = ((u-left)*nx/width-.5).clip(0,nx-1)
            y = ((v-top)*ny/height-.5).clip(0,ny-1)
            j0,i0 = x.astype(int),y.astype(int)
            j1,i1 = (j0+1).clip(0,nx-1),(i0+1).clip(0,ny-1)
            fx,fy = x-j0,y-i0
            ok = good[i0,j0]&good[i1,j1]&good[i0,j1]&good[i1,j0]
            safe = np.where(good,heights,0.)
            h = ((1-fy)*((1-fx)*safe[i0,j0]+fx*safe[i0,j1])
                 + fy*((1-fx)*safe[i1,j0]+fx*safe[i1,j1]))
            grid = np.full(mask.shape,np.nan)
            grid[mask] = np.where(ok,h,np.nan)
            return grid
        levels = px.levels(ds,bands,"auto",stop)
        if not stop.is_set():
            return mask, px.rgba(values,alpha,levels)[i,j]


def terrain(rgb, grid, scale, stop):
    """Project each measured north/south profile towards the viewer.

    Oblique orthographic camera, 35 degree elevation; vertical factor 2.
    The frontmost intersected segment wins. No filling across DEM holes.
    """
    if grid is None or np.isfinite(grid).sum()<16:
        raise ValueError(BAD_DEM)
    n = grid.shape[0]
    metres = 2*RADIUS/(n*scale)
    angle = math.radians(35)
    rows = np.arange(n)
    dy,dx = np.gradient(grid,metres)
    shade = np.nan_to_num((.9+.45*(dx+dy))/np.sqrt(1+dx*dx+dy*dy),nan=.9)
    colors = (rgb*shade.clip(.45,1.2)[:,:,None]).clip(0,255).astype("uint8")
    result = np.zeros((n,n,4),dtype="uint8")
    projected = n/2+(rows[:,None]-n/2)*math.sin(angle)
    projected = projected - (grid-np.nanmedian(grid))*2*math.cos(angle)/metres
    # Solve visibility on contiguous runs of valid DEM cells. Raster holes
    # neither contribute heights nor occlude real samples behind them.
    for start in range(0,n,64):
        if stop.is_set():
            break
        y = projected[:,start:start+64]
        columns = y.shape[1]
        finite = np.isfinite(y)
        valid = finite[:-1] & finite[1:]
        lo,hi = np.minimum(y[:-1],y[1:]),np.maximum(y[:-1],y[1:])
        idx,x = np.nonzero(valid & (hi>=0) & (lo<n))
        if not idx.size:
            continue
        # One segment tree per column. Projected strips are processed in
        # bounded batches, even if every DEM cell spans the full viewport.
        a = np.ceil(lo[idx,x]).clip(0,n).astype(int)
        b = (np.floor(hi[idx,x])+1).clip(0,n).astype(int)
        use = a<b
        idx,x,a,b = idx[use],x[use],a[use]+n,b[use]+n
        if not len(idx):
            continue
        depth = np.full((2*n,columns),-1,dtype=int)
        while len(a):
            left,right = (a&1)!=0,(b&1)!=0
            np.maximum.at(depth,(a[left],x[left]),idx[left])
            np.maximum.at(depth,(b[right]-1,x[right]),idx[right])
            a,b = (a+1)//2,b//2
            use = a<b
            a,b,idx,x = a[use],b[use],idx[use],x[use]
        ids = n+rows
        front = depth[ids]
        while ids[-1]>1:
            ids = ids//2
            np.maximum(front,depth[ids],out=front)
        i,x = np.nonzero(front>=0)
        result[i,start+x,:3] = colors[front[i,x],start+x]
        result[i,start+x,3] = 255
    return result


def render(base, params, row=None, dem=None, *, stop=None, preview=False):
    stop = stop or Event()
    if row is not None and not eligible(row):
        raise ValueError(BAD)
    if dem is not None and (not eligible(dem) or dem.get("bands")!=1):
        raise ValueError(BAD_DEM)
    cam = camera(params)
    az = float(params.get("bearing",0)) if dem else 0
    if not (-360<=az<=360) or (dem and cam[2]<8):
        raise ValueError(BAD_DEM)
    lon,lat,z = coordinates(cam, 264 if preview else SIZE, az)
    earth = texture()
    h,w = earth.shape[:2]
    rgb = earth[((90-lat)*(h/180)).astype(int).clip(0,h-1), ((180+lon)*(w/360)).astype(int).clip(0,w-1)]
    visible = z>0
    if not preview:
        backdrop(base,rgb,lon,lat,visible,stop)
        if row and not stop.is_set():
            layer = raster(row,lon,lat,visible,stop)
            if layer is not None:
                blend(rgb,*layer)
        if dem and not stop.is_set():
            return terrain(rgb,raster(dem,lon,lat,visible,stop,True),cam[2],stop)
    limb = (1-z)[:,:,None]
    out = np.empty((*z.shape,4),dtype="uint8")
    out[:,:,:3] = (rgb*(1-.47*limb)+limb**4*np.array([60,152,210],dtype="float32")).clip(0,255)
    out[:,:,3] = visible*255
    return out


def frame(base, params, row=None, dem=None):
    buf = io.BytesIO()
    Image.fromarray(render(base,params,row,dem)).save(buf,"PNG",compress_level=2)
    return buf.getvalue()
