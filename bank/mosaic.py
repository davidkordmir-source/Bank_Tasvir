"""Read-only, viewport-driven mosaic. Keep originals, masks and scientific values separate.

Candidates come from the R-tree, never a directory walk. A read budget and a
byte-bounded cache apply even when thousands of acquisitions cover one place.
"""
import base64
from collections import OrderedDict
from datetime import date
import io
import math
from threading import Event, Lock

import numpy as np
from PIL import Image
from rasterio.enums import Resampling
from rasterio.errors import RasterioError
from rasterio.features import geometry_mask
from rasterio.transform import Affine, from_bounds
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window

from . import analysis, cartography, catalog, districts, native_pixels as pixels, studio
from .duplicates import checked_path
from .safety import _companions, open_raster

# Field of view, clearer sky, finer sampling and newer known acquisition.
WEIGHTS = {
    "balanced": (40,30,20,10), "clear": (20,65,10,5), "detail": (20,15,60,5),
    "latest": (15,15,5,65), "coverage": (75,10,10,5),
}
MAX_SCENES = 24
MAX_SHAPES = 512
MAX_BOXES = 8192
WGS = "EPSG:4326"
BAD = "تصویر زمین‌مرجع فعالی برای این نما در دسترس نیست."
ELIGIBLE = studio.ACTIVE+" AND manual IS NOT 1 AND geo_state='native' AND outline IS NOT NULL"
LARGE = "برای رسترهای بزرگ از بزرگ‌نمایی بیشتر یا هرم داخلی استفاده کنید."


class FrameCache:
    def __init__(self, budget=64*1024**2):
        self.budget = budget
        self.entries = OrderedDict()
        self.lock = Lock()
        self.size = 0

    def get(self,key):
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]

    def put(self,key,data):
        if data.nbytes>self.budget:
            return
        with self.lock:
            if key in self.entries:
                self.size -= self.entries.pop(key).nbytes
            self.entries[key] = data
            self.size += data.nbytes
            while self.size>self.budget or len(self.entries)>192:
                self.size -= self.entries.popitem(last=False)[1].nbytes


CACHE = FrameCache()


def check(stop):
    if stop.is_set():
        raise ValueError("درخواست پیشین متوقف شد.")


def key(row):
    # Include external masks/pyramids and re-check selected file identities, even on a hit.
    path = checked_path(row)
    stamps = []
    for p in _companions(path).values():
        s = p.stat()
        stamps.append((str(p),s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns))
    return (row["seen"],tuple(stamps))


def source_grid(ds,bounds,width,height):
    w,s,e,n = bounds
    shift = 0
    if ds.crs.to_epsg()==4326:
        shift = round(((ds.bounds.left+ds.bounds.right)-(w+e))/720)*360
        w,e = w+shift,e+shift
    else:
        w,s,e,n = transform_bounds(WGS,ds.crs,w,s,e,n,densify_pts=41)
    proj = ~ds.transform
    xs,ys = zip(*(proj*(x,y) for x in (w,e) for y in (s,n)))
    x0,y0 = max(0,math.floor(min(xs))-2),max(0,math.floor(min(ys))-2)
    x1,y1 = min(ds.width,math.ceil(max(xs))+2),min(ds.height,math.ceil(max(ys))+2)
    if x1<=x0 or y1<=y0:
        return
    sw,sh = x1-x0,y1-y0
    ratio = max(1,sw/max(256,1.35*width),sh/max(256,1.35*height),
                math.sqrt(sw*sh/(1536*1024)))
    dx,dy = max(1,round(sw/ratio)),max(1,round(sh/ratio))
    footprint = Affine.translation(-shift,0)*ds.transform*Affine.translation(x0,y0)*Affine.scale(sw/dx,sh/dy)
    return Window(x0,y0,sw,sh),(dy,dx),footprint


def layer(row,bounds,width,height,stop,cache):
    version = key(row)
    token = version,tuple(bounds),width,height
    cached = cache.get(token)
    if cached is not None:
        return cached
    check(stop)
    with open_raster(row["path"],sidecars=True) as ds:
        if not ds.crs or ds.transform.is_identity or not ds.transform.determinant or ds.count>32:
            raise ValueError(BAD)
        grid = source_grid(ds,bounds,width,height)
        if not grid:
            raise ValueError(BAD)
        win,shape,transform = grid
        bands = pixels.display_bands(ds)
        if not bands:
            raise ValueError(BAD)
        # Native nearest-neighbour read chooses an available overview. Avoid an
        # expensive full-resolution read of a huge unpyramided scene at low zoom.
        ratio = min(win.height/shape[0],win.width/shape[1])
        factor = max([1]+[level for level in ds.overviews(bands[0]) if level<=ratio*1.1])
        cost = win.width*win.height*sum(np.dtype(t).itemsize+1 for t in ds.dtypes)
        if cost/(factor*factor)>128*1024**2:
            raise ValueError(LARGE)
        levels = pixels.levels(ds,bands,"auto",stop)
        check(stop)
        data,alpha = pixels.read(ds,bands,win,shape)
        check(stop)
        src = pixels.rgba(data,alpha,levels)
        # A nonzero source alpha denotes valid data. Select complete pixels from
        # one scene, never blend different dates into a synthetic measurement.
        dest = np.zeros((4,height,width),"uint8")
        reproject(np.ascontiguousarray(src.transpose(2,0,1)),dest,src_transform=transform,
                  src_crs=ds.crs,dst_transform=from_bounds(*bounds,width,height),dst_crs=WGS,
                  resampling=Resampling.nearest,num_threads=1,warp_mem_limit=32)
    check(stop)
    if version!=key(row):
        raise ValueError(BAD)
    rgba = dest.transpose(1,2,0)
    cache.put(token,rgba)
    return rgba


def bounds_for(row):
    w,s,e,n = (row[k] for k in ("west","south","east","north"))
    if w>e:
        if 180-w>=e+180:
            e=180
        else:
            w=-180
    return [w,s,e,n]


def home(db,body,offline):
    if body.get("id"):
        return db.execute(f"SELECT * FROM images WHERE id=? AND {ELIGIBLE}",(int(body["id"]),)).fetchone()
    # Ignore disconnected, unavailable and entirely ungeoreferenced archives
    # before seeking the first usable row. This is only needed on initial fit.
    roots = db.execute("""SELECT id,path FROM roots WHERE id>0
                    AND id NOT IN (SELECT root_id FROM paused_roots)
                    AND EXISTS(SELECT 1 FROM image_counts WHERE root_id=roots.id
                               AND missing=0 AND failed=0 AND n>0) ORDER BY id""")
    for root in roots:
        if root["path"] in offline:
            continue
        if body.get("root_id") not in (None,"") and root["id"]!=int(body["root_id"]):
            continue
        row = db.execute(f"""SELECT * FROM images INDEXED BY source WHERE root_id=? AND {ELIGIBLE}
                           ORDER BY id LIMIT 1""",(root["id"],)).fetchone()
        if row:
            return row


def viewport(db,body,warnings,offline=()):
    project = body.get("project")
    area = None
    if project:
        if not isinstance(project,str) or not project.startswith("district:"):
            raise ValueError(districts.EXPIRED)
        area = districts.resolve(db,project)
    if body.get("bounds") is not None:
        bounds = cartography.extent(body["bounds"])
    elif area is not None:
        bounds = cartography.extent(area.bounds)
    else:
        row = home(db,body,offline)
        if not row:
            raise ValueError(BAD)
        if row["west"]>row["east"]:
            warnings.append("این تصویر از نصف‌النهار ۱۸۰ درجه می‌گذرد. یک سمت آن در نما قرار گرفته است.")
        bounds = cartography.extent(bounds_for(row))
    box = analysis.rectangle(*bounds)
    return bounds,analysis.polygonal(box.intersection(area)) if area is not None else box


def candidates(db,body,target,offline,stop):
    """Bound even the SQL work for a world view or a highly repetitive catalogue."""
    w,s,e,n = target.bounds
    params = {k:str(body[k]) for k in ("root_id","acquired_from","acquired_to","max_cloud")
              if body.get(k) not in ("",None)}
    if params.get("acquired_from","")>params.get("acquired_to","~"):
        raise ValueError("بازهٔ تاریخ نامعتبر است.")
    where,args = catalog.criteria(params)
    if body.get("project"):
        where += " AND EXISTS (SELECT 1 FROM district_images WHERE image_id=images.id AND district_id=?)"
        args.append(int(body["project"].split(":")[1]))
    unavailable = set(offline)
    blocked = {r["id"] for r in db.execute("SELECT id,path FROM roots") if r["path"] in unavailable}
    # The R-tree auxiliary column is immutable and points to the original row.
    # Avoid a sort of all intersecting scenes, or planning from the date index.
    boxes = db.execute("""SELECT image_id FROM footprints WHERE east>=? AND west<=?
                       AND north>=? AND south<=? LIMIT ?""",(w,e,s,n,MAX_BOXES+1)).fetchall()
    limited = len(boxes)>MAX_BOXES
    ids = list(dict.fromkeys(r[0] for r in boxes[:MAX_BOXES]))
    matches = []
    for i in range(0,len(ids),256):
        check(stop)
        part = ids[i:i+256]
        query = f"""SELECT * FROM images NOT INDEXED WHERE id IN ({','.join('?'*len(part))})
                AND {where} AND manual IS NOT 1 AND geo_state='native' AND outline IS NOT NULL"""
        for r in db.execute(query,[*part,*args]):
            if r["root_id"] not in blocked:
                if len(matches)==MAX_SHAPES:
                    return matches,True
                matches.append(dict(r))
    return matches,limited


def ranking(rows,target,policy,stop):
    if policy not in WEIGHTS:
        raise ValueError("معیار رتبه‌بندی معتبر نیست.")
    total = analysis.area(target)
    result = []
    for r in rows:
        check(stop)
        geom = analysis.footprint(r).intersection(target)
        if geom.area<=0:
            continue
        r["coverage"] = analysis.percent(geom,total)
        # A raster crossing the date line can contribute to both edges of
        # a wide display. Read two small windows instead of spanning the world.
        r["windows"] = [geom.bounds]
        if r["west"]>r["east"] and geom.bounds[2]-geom.bounds[0]>180:
            pieces = [geom.intersection(analysis.rectangle(w,-90,e,90))
                      for w,e in ((r["west"],180),(-180,r["east"]))]
            r["windows"] = [part.bounds for part in pieces if part.area]
        r["day"] = date.fromisoformat(r["acquired"]).toordinal() if r["acquired"] else None
        result.append(r)
    if not result:
        return []
    newest = max((r["day"] or 0) for r in result)
    finest = min((r["resolution"] for r in result if (r["resolution"] or 0)>0),default=1)
    for r in result:
        # Metadata is scene-wide. Unknown is never assigned zero cloud or today's
        # date. RGB estimates have a lower ceiling than sensor-provided values.
        sky = .25 if r["cloud_pct"] is None else 1-r["cloud_pct"]/100
        if r["cloud_source"]=="RGB":
            sky *= .75
        pitch = r["resolution"] or 0
        detail = math.sqrt(finest/pitch) if pitch>0 else 0
        recency = 365/(365+newest-r["day"]) if r["day"] else 0
        evidence = (r["coverage"]/100,sky,detail,recency)
        r["score"] = sum(x*y for x,y in zip(evidence,WEIGHTS[policy]))
    return sorted(result,key=lambda r:(-r["score"],-r["coverage"],-(r["day"] or 0),r["id"]))


def clip(intersection,bounds,width,height):
    a,b,c,d = intersection
    w,s,e,n = bounds
    dx,dy = (e-w)/width,(n-s)/height
    x0 = max(0,math.floor((a-w)/dx))
    y0 = max(0,math.floor((n-d)/dy))
    x1 = min(width,math.ceil((c-w)/dx))
    y1 = min(height,math.ceil((n-b)/dy))
    return (slice(y0,y1),slice(x0,x1)), (w+x0*dx,n-y1*dy,w+x1*dx,n-y0*dy)


def render(db,body,offline=(),stop=None,cache=CACHE):
    """Return one bounded visualization; no writes to the catalog or source data."""
    stop = stop or Event()
    check(stop)
    warnings = []
    bounds,target = viewport(db,body,warnings,offline)
    w,s,e,n = bounds
    requested = int(cartography.number(body.get("width",1024),64,1536))
    ratio = (n-s)/(e-w)
    width = max(1,min(requested,round(1152/ratio)))
    height = max(1,min(1152,round(width*ratio)))
    if not target.area or analysis.area(target)<=0:
        raise ValueError("این نما با منطقهٔ انتخابی هم‌پوشانی ندارد.")
    rows,limited = candidates(db,body,target,offline,stop)
    if body.get("project"):
        opened = geometry_mask([target],out_shape=(height,width),transform=from_bounds(*bounds,width,height),invert=True)
    else:
        opened = np.ones((height,width),bool)
    total = int(opened.sum())
    if not total:
        raise ValueError("روی منطقه بزرگ‌نمایی کنید.")
    ranked = ranking(rows,target,body.get("policy","balanced"),stop)
    items = []
    work = failures = oversized = 0
    frame = np.zeros((height,width,4),np.uint8)
    center_id = None
    for row in ranked:
        check(stop)
        take = 0
        error = None
        for window in row["windows"]:
            region,local = clip(window,bounds,width,height)
            holes = opened[region]
            if not holes.any():
                continue
            if work>=MAX_SCENES:
                limited = True
                break
            work += 1
            try:
                rgba = layer(row,local,holes.shape[1],holes.shape[0],stop,cache)
            except (RasterioError,ValueError,OSError,OverflowError,IndexError,TypeError) as exc:
                check(stop)
                error = LARGE if str(exc)==LARGE else "داده قابل نمایش نیست."
                oversized += int(error==LARGE)
                failures += 1
            else:
                use = holes & (rgba[:,:,3]>0)
                view = frame[region]
                take += int(use.sum())
                view[use,:3] = rgba[use,:3]
                view[use,3] = 255
                holes[use] = False
                if center_id is None and frame[height//2,width//2,3]:
                    center_id = row["id"]
        if len(items)<MAX_SCENES or take or error:
            item = {k:row[k] for k in ("id","name","acquired","cloud_pct","cloud_source","resolution")}
            item.update(coverage=round(row["coverage"],3),score=round(row["score"],2),
                        used=round(100*take/total,5),error=error)
            items.append(item)
        if work>=MAX_SCENES:
            if opened.any() and row is not ranked[-1]:
                limited = True
            break
        if len(items)>=MAX_SCENES and not opened.any():
            break
    if limited:
        warnings.append("نما محدود است. برای رتبه‌بندی دقیق‌تر نزدیک‌تر شوید یا محدوده را کوچک کنید.")
    if failures:
        warnings.append(f"{failures} بخش به علت خطای خواندن یا محدودیت پردازش رد شد.")
    if oversized:
        warnings.append(LARGE)
    if not items:
        warnings.append("در این کادر با فیلترهای کنونی تصویری یافت نشد.")
    if offline:
        warnings.append("پوشهٔ خارج از دسترس در ترکیب لحاظ نشد.")
    valid = round(100*(total-int(opened.sum()))/total,4)
    check(stop)
    stream = io.BytesIO()
    Image.fromarray(frame).save(stream,"PNG",compress_level=2)
    pitch = math.radians(e-w)*6371000*math.cos(math.radians((s+n)/2))/width
    return dict(png=base64.b64encode(stream.getvalue()).decode("ascii"),
                bounds=bounds,width=width,height=height,items=items,examined=len(rows),
                valid=valid,limited=limited,warnings=warnings,pitch=pitch,center_id=center_id)
