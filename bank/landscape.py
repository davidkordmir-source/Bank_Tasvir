"""Aggregate ecological screening on known surface reflectance products only.

No RGB inference, per-pixel labels, position output, object identification or
persistent monitoring. Results describe sample fractions, never surveyed areas.
"""
from contextlib import ExitStack

import numpy as np
from rasterio.windows import Window

from . import studio
from .duplicates import checked_path
from .safety import open_tiff

LABELS = ["آب","پوشش گیاهی","خاک برهنهٔ احتمالی","نامطمئن"]
BAD = ("این تحلیل به GeoTIFF بازتاب سطحی Landsat 8/9 Collection 2 با باندهای نام‌دار "
       "SR_B2 تا SR_B6 و QA_PIXEL، یا Sentinel-2 L2A با B02، B03، B04، B08، B11 و SCL "
       "هم‌شبکه و مقیاس ثبت‌شده نیاز دارد. RGB کافی نیست.")


def product(ds):
    tags = {k.upper():v.strip().upper() for k,v in ds.tags().items()}
    craft = tags.get("SPACECRAFT_ID","")
    names = [(s or "").strip().upper() for s in ds.descriptions]
    if (craft in ("LANDSAT_8","LANDSAT_9") and tags.get("COLLECTION_NUMBER")=="02"
            and tags.get("PROCESSING_LEVEL") in ("L2SP","L2SR")):
        labels = ["SR_B2","SR_B3","SR_B4","SR_B5","SR_B6","QA_PIXEL"]
    elif craft in ("SENTINEL-2A","SENTINEL-2B","SENTINEL-2C") and tags.get("PROCESSING_LEVEL") in ("L2A","LEVEL-2A"):
        labels = ["B02","B03","B04","B08","B11","SCL"]
    else:
        raise ValueError(BAD)
    if any(names.count(k)!=1 for k in labels):
        raise ValueError(BAD)
    ids = [names.index(k)+1 for k in labels]
    scales = np.array([ds.scales[b-1] for b in ids[:-1]],float)
    offsets = np.array([ds.offsets[b-1] for b in ids[:-1]],float)
    landsat = labels[-1]=="QA_PIXEL"
    if landsat:
        if any(ds.dtypes[i-1]!="uint16" for i in ids):
            raise ValueError(BAD)
        if not ((np.all(scales==1) and np.all(offsets==0)) or
                (np.allclose(scales,.0000275) and np.allclose(offsets,-.2))):
            raise ValueError(BAD)
        scales[:],offsets[:] = .0000275,-.2
    elif not (np.all((scales>0)&(scales<=.001)) and np.all(np.abs(offsets)<=.2)
              and all(ds.dtypes[i-1] in ("uint16","uint8") for i in ids)):
        raise ValueError(BAD)
    return craft,ids,scales,offsets,landsat


def samples(ds, spec, windows,stop):
    _,ids,scales,offsets,landsat = spec
    # Bound block decompression including pixel-interleaved storage. Quality
    # bits and reflectance always come from the native grid, not a pyramid.
    budget = 0
    for win in windows:
        for (h,w),dtype in zip(ds.block_shapes,ds.dtypes):
            nx = (win.col_off+win.width-1)//w-win.col_off//w+1
            ny = (win.row_off+win.height-1)//h-win.row_off//h+1
            budget += nx*ny*h*w*(np.dtype(dtype).itemsize+1)
    if budget>512*1024**2:
        raise ValueError("بلوک‌های این داده بزرگ‌اند. نسخهٔ کاشی‌بندی‌شده با بلوک کوچک‌تر لازم است.")
    blocks = []
    for win in windows:
        if stop is not None and stop.is_set():
            raise ValueError("تحلیل متوقف شد.")
        blocks.append(ds.read(ids,window=win,masked=True).reshape(6,-1))
    data = np.ma.concatenate(blocks,axis=1)
    qa = data.data[-1]
    valid = ~np.ma.getmaskarray(data).any(axis=0)
    # Landsat: bits 0..5 fill/dilated cloud/cirrus/cloud/shadow/snow.
    # Sentinel SCL: retain vegetation, bare ground and water only.
    valid &= (qa & 63)==0 if landsat else np.isin(qa,(4,5,6))
    values = data.data[:-1]*scales[:,None]+offsets[:,None]
    valid &= ((values>=0)&(values<=1)).all(axis=0)
    return classify(*values),valid


def classify(blue,green,red,nir,swir):
    def ratio(a,b):
        return np.divide(a-b,a+b,out=np.full(a.shape,np.nan),where=(a+b)>.02)
    ndvi = ratio(nir,red)
    mndwi = ratio(green,swir)
    bsi = ratio(swir+red,nir+blue)
    finite = np.isfinite(ndvi)&np.isfinite(mndwi)&np.isfinite(bsi)
    labels = np.full(blue.shape,3,np.uint8)
    labels[finite & (mndwi>.23) & (ndvi<.15) & (nir<.16)] = 0
    labels[finite & (ndvi>.45) & (mndwi<.05) & (nir>.15)] = 1
    labels[finite & (ndvi<.2) & (mndwi<-.15) & (bsi>.13) & (swir>.15)] = 2
    return labels


def windows(w,h):
    if w*h<=256*256:
        return [Window(0,0,w,h)]
    # One equal patch at the centre of each stratum, plus the same pixels
    # on the second date. This is a descriptive sample, not an area estimate.
    def spans(d):
        n = min(8,max(1,d//32))
        size = min(32,d)
        return [(int((i+.5)*d/n-size/2),size) for i in range(n)]
    return [Window(x,y,n,m) for x,n in spans(w) for y,m in spans(h)]


def analyse(db,body,stop=None):
    ids = body.get("ids")
    if not isinstance(ids,list) or not 1<=len(ids)<=2 or any(type(i) is not int for i in ids):
        raise ValueError(BAD)
    items = []
    for i in ids:
        row = db.execute(f"SELECT * FROM images WHERE {studio.ACTIVE} AND id=?",(i,)).fetchone()
        if not row or row["manual"] or row["geo_state"]!="native":
            raise ValueError("موقعیت و شبکهٔ معتبر لازم است.")
        items.append(dict(row))
    if len(items)==2:
        if not all(r["acquired"] for r in items) or items[0]["acquired"]==items[1]["acquired"]:
            raise ValueError("دو تاریخ برداشت ثبت‌شده و متفاوت لازم است.")
        items.sort(key=lambda r:r["acquired"])
    with ExitStack() as sources:
        scenes = [sources.enter_context(open_tiff(checked_path(r),sidecars=True)) for r in items]
        specs = [product(ds) for ds in scenes]
        ref = scenes[0]
        if not ref.crs or not ref.transform.determinant or ref.transform.is_identity:
            raise ValueError(BAD)
        for ds,spec in zip(scenes,specs):
            if (ds.crs!=ref.crs or ds.shape!=ref.shape or ds.transform!=ref.transform or spec[0]!=specs[0][0]):
                raise ValueError("سنجنده و شبکهٔ مکانی دو برداشت باید یکسان باشند. بازنمونه‌گیری خودکار انجام نمی‌شود.")
        wins = windows(ref.width,ref.height)
        arrays = [samples(ds,spec,wins,stop) for ds,spec in zip(scenes,specs)]
    for r in items:
        checked_path(r)
    valid = np.logical_and.reduce([mask for _,mask in arrays])
    total,count = int(valid.size), int(valid.sum())
    if count<64 or count<total*.1:
        raise ValueError("نمونهٔ معتبر کافی نیست. ابر، سایه، برف، ماسک و مقیاس باندها را بررسی کنید.")
    labels = [arr[valid] for arr,_ in arrays]
    def pct(n):
        return round(100*int(n)/count,2)
    shares = [[pct(n) for n in np.bincount(arr,minlength=4)] for arr in labels]
    warnings = ["درصدها سهم نمونه‌های معتبرند. طبقه‌بندی آستانه‌ای NDVI، MNDWI و BSI دقت تضمین‌شده ندارد. خاک و سطوح روشن ممکن است اشتباه شوند."]
    if len(wins)>1:
        warnings.append("از قطعات نمونه در سطح پهنه استفاده شد. الگوهای کوچک ممکن است در نمونه نباشند.")
    if count<total:
        warnings.append("نمونه‌های نامعتبر در ماسک کیفیت، ابر، سایه، برف یا خارج از دامنه از همهٔ تاریخ‌ها کنار گذاشته شدند.")
    if count<total*.6 or any(s[3]>30 for s in shares):
        warnings.append("اطمینان کم است. بخش زیادی از داده نامعتبر یا نامطمئن است.")
    transitions = []
    changed = None
    if len(labels)==2:
        warnings.append("تفاوت دو تاریخ می‌تواند ناشی از فصل، نور، ابر باقیمانده یا خطای هم‌ترازی باشد. تغییر پایدار را اثبات نمی‌کند.")
        a,b = labels
        changed = pct(((a!=b)&(a<3)&(b<3)).sum())
        for i in range(3):
            for j in range(3):
                n = ((a==i)&(b==j)).sum()
                if i!=j and n:
                    transitions.append({"from":LABELS[i],"to":LABELS[j],"percent":pct(n)})
    return dict(labels=LABELS,dates=[r["acquired"] or "نامشخص" for r in items],samples=total,
                valid=count,shares=shares,warnings=warnings,changed=changed,transitions=transitions)
