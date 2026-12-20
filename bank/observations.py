"""Local point history, visual differences and a greedy sample cover."""
import base64
import io
import math
import time
from pathlib import Path

import numpy as np
import rasterio
import shapely as shp
from PIL import Image
from rasterio.enums import ColorInterp
from rasterio.errors import RasterioError

from . import analysis, catalog, coverage as cv
from .compare import common_view, dimensions
from .geo import OPTIONS, display_bands

PAGE = 24
LIMIT = 32
PREFILTER = 512
TOO_LARGE = "تعداد بلوک‌ها یا حجم خواندن زیاد است. کادر کوچک‌تر یا زوم نزدیک‌تر را امتحان کنید."
NO_POSITION = "بدون مرجع مکانی معتبر"


class Budget:
    """Cooperative deadline between native reads. A slow drive can delay a single read."""
    def __init__(self, cancel):
        self.cancel = cancel
        self.deadline = time.monotonic()+30
        self.remaining = 512*1024**2

    def is_set(self):
        if time.monotonic() > self.deadline:
            raise ValueError("زمان ۳۰ ثانیه‌ای تمام شد. محدوده یا تعداد نتایج را کوچک‌تر کنید.")
        return self.cancel.is_set()


class ChangePass:
    """Advance a fixed, global sample grid without holding all source windows."""
    def __init__(self, event, index, report):
        self.event = event
        self.index = index
        self.report = report
        self.progress("project")

    def is_set(self):
        return self.event.is_set()

    def progress(self, phase, done=0, total=0):
        cv.check_cancelled(self.event)
        if self.report:
            fraction = done / total if total else 0
            self.report(dict(phase=phase,image=self.index+1,completed=done,windows=total,
                             percent=int(47*(self.index+fraction))))

    def project(self, ds, lon, lat):
        # Keep the Python lists created by PROJ small, even for the detailed grid.
        rows,cols = np.empty((2,len(lon)),dtype="int64")
        inside = np.empty(len(lon),dtype=bool)
        count = 0
        for start in range(0,len(lon),16384):
            cv.check_cancelled(self.event)
            span = slice(start,start+16384)
            r,c,inside[span] = cv.pixels(ds,lon[span],lat[span])
            rows[count:count+len(r)] = r
            cols[count:count+len(c)] = c
            count += len(r)
        return rows[:count],cols[:count],inside

    def groups(self, order, edges, windows, cost):
        # Source is kept open so GDAL's bounded block cache can reuse each
        # decoded strip across adjacent subwindows. No unbounded split list.
        capacity = min(64,cv.MAX_WINDOWS,cv.READ_BUDGET//cost)
        start = done = 0
        self.progress("read",0,windows)
        while done < windows:
            deadline = time.monotonic()+.15
            stop = min(windows,done+capacity)
            while done < stop:
                cv.check_cancelled(self.event)
                end = edges[done] if done < len(edges) else len(order)
                yield order[start:end]
                start = end
                done += 1
                if time.monotonic() >= deadline:
                    break
            self.progress("read",done,windows)


def read(row, lon, lat, budget, rgb=False, require_mask=False):
    """Nearest native sample for each WGS84 point, preserving indexes across rasters."""
    streaming = isinstance(budget,ChangePass)
    cv.check_cancelled(budget)
    if row["sample"] is not None or row["manual"] or row["error"] or not row["crs"]:
        raise ValueError(NO_POSITION)
    path = Path(row["path"])

    def verify():
        stat = path.stat()
        if (stat.st_mtime_ns,stat.st_size) != (row["mtime"],row["size"]):
            raise ValueError("فایل تغییر کرده است. پوشه را دوباره بررسی کنید.")

    good = np.zeros(len(lon), dtype=bool)
    colors = np.zeros((len(lon),3), dtype="float64") if rgb else None
    try:
        verify()
        options = {**OPTIONS, "GDAL_DISABLE_READDIR_ON_OPEN":"TRUE"}
        with rasterio.Env(**options), rasterio.open(path,driver="GTiff",GEOREF_SOURCES="INTERNAL") as ds:
            if not ds.crs or ds.transform.is_identity or not ds.transform.determinant:
                raise ValueError(NO_POSITION)
            bands = display_bands(ds)
            alpha = [i for i,c in enumerate(ds.colorinterp,1) if c==ColorInterp.alpha]
            indexes = bands+alpha
            if not bands or len(alpha)>1 or len({ds.block_shapes[i-1] for i in indexes}) != 1:
                raise ValueError("ساختار باندها برای این تحلیل پشتیبانی نمی‌شود.")
            mask = bool(alpha) or any(cv.explicit_mask(ds.mask_flag_enums[i-1])
                                       or ds.nodatavals[i-1] is not None for i in bands)
            if require_mask and not mask:
                raise ValueError("بدون ماسک، آلفا یا NoData")
            bh,bw = ds.block_shapes[bands[0]-1]
            cost = bh*bw*(sum(np.dtype(d).itemsize for d in ds.dtypes)+len(indexes))+cv.mask_block_bytes(ds)
            if cost > cv.MAX_BLOCK_BYTES:
                if streaming:
                    raise ValueError(f"یک بلوک داخلی تصویر یا ماسک ({bw}×{bh}) به بیش از ۱۶ MiB نیاز دارد. "
                                     "از نسخه‌ای با کاشی‌های کوچک‌تر استفاده کنید.")
                raise ValueError(TOO_LARGE)
            rows,cols,inside = (budget.project if streaming else cv.pixels)(ds,lon,lat)
            pos = np.flatnonzero(inside)
            stride = math.ceil(ds.width/bw)*math.ceil(bw/cv.MAX_SIDE)
            ids = cv.subwindows(rows,bh)*stride + cv.subwindows(cols,bw)
            order = np.argsort(ids)
            edges = np.flatnonzero(np.diff(ids[order]))+1
            windows = len(edges)+int(bool(len(pos)))
            if streaming:
                groups = budget.groups(order,edges,windows,cost)
            else:
                if windows>cv.MAX_WINDOWS or windows*cost>min(budget.remaining,cv.READ_BUDGET):
                    raise ValueError(TOO_LARGE)
                budget.remaining -= windows*cost
                groups = np.split(order,edges) if windows else ()
            palette = None
            if rgb and ds.colorinterp[0]==ColorInterp.palette:
                entries = ds.colormap(1)
                palette = np.array([entries[i][:3] for i in range(len(entries))])
            byte = palette is not None or all(ds.dtypes[b-1]=="uint8" for b in bands)
            for group in groups:
                locations = pos[group]
                channels = [] if rgb else None
                try:
                    good[locations] = cv.valid_samples(ds,bands,alpha,rows[group],cols[group],budget,channels)
                except (RasterioError,OSError) as exc:
                    if streaming:
                        r,c = rows[group[0]]//bh,cols[group[0]]//bw
                        raise ValueError(f"خواندن بلوک ردیف {r+1} و ستون {c+1} یا ماسک آن شکست خورد. "
                                         "سلامت فایل و دسترسی درایو را بررسی کنید.") from exc
                    raise
                if rgb:
                    if palette is not None:
                        colors[locations] = palette[channels[0]]
                    else:
                        raw = np.stack(channels,axis=1)
                        colors[locations] = np.abs(raw) if np.iscomplexobj(raw) else raw
        verify()
    except (RasterioError,OSError,OverflowError,TypeError,IndexError,KeyError) as exc:
        if streaming:
            if isinstance(exc,(FileNotFoundError,PermissionError)):
                raise ValueError("فایل اصلی در دسترس نیست. مسیر و مجوز خواندن را بررسی کنید.") from exc
            raise ValueError("باز کردن تصویر، ماسک یا اطلاعات مکانی ممکن نیست. سلامت فایل را بررسی کنید.") from exc
        raise ValueError(cv.UNAVAILABLE) from exc
    cv.check_cancelled(budget)
    return good, mask, colors, byte


def point(body):
    x,y = float(body["lon"]),float(body["lat"])
    if not (-180<=x<=180 and -90<=y<=90):
        raise ValueError("نقطه خارج از نقشه است.")
    return x,y


def history(db,body,budget):
    x,y = point(body)
    page = max(1,int(body.get("page",1)))
    where,args = catalog.criteria(dict(bbox=f"{x},{y},{x},{y}"))
    # Sort narrow keys, never the potentially large paths and polygon payloads.
    rows = db.execute(f"""SELECT * FROM images WHERE id IN
        (SELECT id FROM images WHERE {where} AND coalesce(manual,0)=0
         ORDER BY nullif(acquired,'') IS NULL, acquired, id LIMIT ? OFFSET ?)
        ORDER BY nullif(acquired,'') IS NULL, acquired, id""",
                      [*args,PAGE+1,(page-1)*PAGE]).fetchall()
    missing = db.execute("""SELECT count(*) FROM images INDEXED BY no_position
        WHERE root_id>0 AND (west IS NULL OR manual=1 OR crs IS NULL OR crs='')""").fetchone()[0]
    items = []
    for row in rows[:PAGE]:
        cv.check_cancelled(budget)
        entry = dict(id=row["id"],name=row["name"],date=row["acquired"] or "",legacy=row["acquired"] is None)
        try:
            valid,mask,_,_ = read(row,np.array([x]),np.array([y]),budget)
            entry["status"] = ("valid" if mask else "unmasked") if valid[0] else "empty"
        except ValueError as error:
            cv.check_cancelled(budget)
            entry.update(status="error",error=str(error))
        items.append(entry)
    return dict(items=items,more=len(rows)>PAGE,missing=missing)


def grid(bounds,w,h):
    west,south,east,north = bounds
    xs = west+(np.arange(w)+.5)*(east-west)/w
    ys = north-(np.arange(h)+.5)*(north-south)/h
    return np.tile(xs,h),np.repeat(ys,w)


def png(pixels):
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream,"PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def stretch(images, common):
    # One transfer function per band for the entire pair. Independent contrast
    # stretches can turn unchanged areas into false differences.
    if not all(image[3] for image in images):
        pooled = np.concatenate([image[2][common] for image in images])
        low,high = np.percentile(pooled,[2,98],axis=0)
        flat = high<=low
        low[flat],high[flat] = pooled.min(axis=0)[flat],pooled.max(axis=0)[flat]
        for _,_,colors,_ in images:
            colors -= low
            colors *= 255/np.where(high>low,high-low,1)
    for valid,_,colors,_ in images:
        colors[~valid] = 0
        np.clip(colors,0,255,out=colors)


def render(image,w,h):
    valid,_,colors,_ = image
    return png(np.column_stack((colors,valid*255)).astype("uint8").reshape(h,w,4))


def scene(row,body,budget):
    x,y = point(body)
    radius = float(body["radius"])
    if not .00001<=radius<=2:
        raise ValueError("گسترهٔ پیش‌نمایش نامعتبر است.")
    w,h = 321,201
    dy = radius*h/w
    bounds = [x-radius,y-dy,x+radius,y+dy]
    lon,lat = grid(bounds,w,h)
    lon[len(lon)//2],lat[len(lat)//2] = x,y
    inside = np.abs(lat)<=90
    result = read(row,lon,np.clip(lat,-90,90),budget,True)
    result[0][:] &= inside
    if not result[0][len(lon)//2]:
        raise ValueError("در نقطهٔ انتخابی پیکسل معتبر نیست.")
    stretch([result],result[0])
    return dict(png=render(result,w,h),bounds=bounds,mask=result[1])


# Values 0..255 alone are measured differences. Keep the classic wire format
# unchanged when no native selection is supplied.
OUTSIDE = 65534
MISSING = 65535


def selected_samples(region, lon, lat, cancel):
    inside = np.empty(len(lon),dtype=bool)
    for start in range(0,len(lon),16384):
        cv.check_cancelled(cancel)
        part = slice(start,start+16384)
        x = lon[part]
        # Narrow dateline frames may use longitudes greater than 180.
        inside[part] = shp.intersects_xy(region,np.where(x>180,x-360,x),lat[part])
    return inside


def changes(rows,body,budget,report=None,*,region=None):
    view = [float(body.get(k,v)) for k,v in (("zoom",1),("x",.5),("y",.5))]
    bounds = common_view(rows,*view,region=region)
    side = body.get("side",448)
    if type(side) is not int or side not in (224,448,768):
        raise ValueError("اندازهٔ شبکهٔ مقایسه نامعتبر است.")
    w,h = dimensions(bounds[2]-bounds[0],bounds[3]-bounds[1],side)
    lon,lat = grid(bounds,w,h)
    selected = slice(None)
    if region is not None:
        selected = selected_samples(region,lon,lat,budget.cancel)
        # Compact both coordinate arrays with the identical mask. Neither
        # excluded windows nor holes contribute to the contrast transfer.
        lon,lat = lon[selected],lat[selected]
    images = []
    for i,row in enumerate(rows):
        stage = ChangePass(budget.cancel,i,report)
        try:
            images.append(read(row,lon,lat,stage,True))
        except ValueError as error:
            cv.check_cancelled(budget.cancel)
            raise ValueError(f"تصویر {i+1} ({row['name']}) • {error}") from error
    if report:
        report(dict(phase="render",percent=94))
    cv.check_cancelled(budget.cancel)
    common = images[0][0] & images[1][0]
    if common.any():
        stretch(images,common)
    elif region is None:
        raise ValueError("در این کادر نمونهٔ معتبر مشترک یافت نشد.")
    delta = np.abs(images[0][2]-images[1][2]).mean(axis=1)
    score = np.full(w*h,OUTSIDE,dtype="<u2")
    score[selected] = np.where(common,np.rint(delta),MISSING)
    previews = []
    for im in images:
        cv.check_cancelled(budget.cancel)
        if region is None:
            previews.append(render(im,w,h))
        else:
            rgba = np.zeros((w*h,4),dtype="uint8")
            rgba[selected,:3] = np.where(common[:,None],im[2],0)
            rgba[selected,3] = common*255
            previews.append(png(rgba.reshape(h,w,4)))
    cv.check_cancelled(budget.cancel)
    return dict(bounds=bounds,width=w,height=h,common=int(common.sum()),
                masks=[im[1] for im in images],byte=all(im[3] for im in images),
                images=previews,
                scores=base64.b64encode(score.tobytes()).decode("ascii"))


def plan_cover(db,params,region,body,budget):
    target,limit = float(body["target"]),int(body["limit"])
    if not 0 < target <= 100 or not 1 <= limit <= LIMIT:
        raise ValueError("هدف باید بین صفر و ۱۰۰ و سقف تصاویر بین ۱ و ۳۲ باشد.")
    if region is None or analysis.area(region)<=0:
        raise ValueError("محدوده‌ای با مساحت مثبت انتخاب کنید.")
    parts = list(shp.get_parts(region))
    if len(parts)>128:
        raise ValueError(cv.TOO_SPARSE)
    areas = [analysis.area(part) for part in parts]
    if min(areas)<=0:
        raise ValueError(cv.TOO_SPARSE)
    lon,lat,weights = cv.sample_grid(parts,areas,1024,False,budget)
    if len(weights)<32:
        raise ValueError(cv.TOO_SPARSE)
    weights *= 100/weights.sum()

    # Restrict reads to real georeferenced matches from the active filters.
    where,args = catalog.criteria({**params,"demo":"0","_selected":False,
                                   "bbox":params.get("bbox") or ",".join(map(str,region.bounds))})
    rows = db.execute(f"""SELECT * FROM images WHERE {where} AND coalesce(manual,0)=0
        AND crs<>'' AND error IS NULL ORDER BY id LIMIT ?""",[*args,PREFILTER+1]).fetchall()
    truncated = len(rows)>PREFILTER
    candidates = []
    for row,geom in analysis.intersections(rows[:PREFILTER],region):
        cv.check_cancelled(budget)
        candidates.append((analysis.area(geom),row))
    candidates.sort(key=lambda item:-item[0])
    unknown = np.full(len(lon),truncated,dtype=bool)
    problems, options = [],[]
    for i,(_,row) in enumerate(candidates):
        cv.check_cancelled(budget)
        if i>=LIMIT:
            unknown |= shp.intersects_xy(analysis.footprint(row),lon,lat)
            continue
        item = dict(id=row["id"],name=row["name"])
        try:
            valid,mask,_,_ = read(row,lon,lat,budget,require_mask=body.get("allowUnmasked") is not True)
            options.append((dict(item,mask=mask),valid))
        except ValueError as error:
            cv.check_cancelled(budget)
            unknown |= shp.intersects_xy(analysis.footprint(row),lon,lat)
            problems.append(dict(item,error=str(error)))

    selected = []
    covered = np.zeros(len(lon),dtype=bool)
    total = 0.
    while options and len(selected)<limit and total+1e-9<target:
        cv.check_cancelled(budget)
        gains = [float(weights[m & ~covered].sum()) for _,m in options]
        best = int(np.argmax(gains))
        if gains[best]<=0:
            break
        item,valid = options.pop(best)
        covered |= valid
        total = min(100.,float(weights[covered].sum()))
        selected.append(dict(item,gain=gains[best],total=total))
    available = np.zeros_like(covered)
    for _,valid in options:
        available |= valid
    # Mutually exclusive legend. "unknown" means no observed valid sample
    # and at least one untested candidate which could contain one.
    status = np.select([covered,available,unknown],[0,1,2],default=3)
    cv.check_cancelled(budget)
    return dict(selected=selected,total=total,remaining=100-total,problems=problems,
                tested=min(LIMIT,len(candidates)),skipped=max(0,len(candidates)-LIMIT),
                truncated=truncated,samples=len(weights),geometry=shp.geometry.mapping(region),
                points=[[float(y),float(x),int(k)] for x,y,k in zip(lon,lat,status)],
                shares=[float(weights[status==k].sum()) for k in range(4)])
