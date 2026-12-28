"""Small band-expression language. Only arithmetic over native source samples.

No Python syntax, file references, attributes, strings or dynamic operators.
Preview samples are for orientation. The point probe and batch path always
read the original grid, independently of any pyramid used for the preview.
"""
import base64
from collections import OrderedDict
import io
import math
from pathlib import Path
import re
from threading import Lock

import numpy as np
from PIL import Image
from rasterio.enums import ColorInterp
from rasterio.windows import Window

from . import native_pixels as pixels
from .coverage import explicit_mask
from .duplicates import checked_path
from .facets import ACTIVE, LIVE
from .safety import _companions, open_raster

# Eight encoded previews at 384 × 384 × RGBA are below 7 MiB even with
# incompressible pixels. Never cache raw point reads or a live GDAL handle.
PREVIEWS = OrderedDict()
CACHE_LOCK = Lock()

TOKEN = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?|[a-z][a-z0-9]*|[-+*/(),]")
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫،−×÷", "01234567890123456789.,-*/")
INVALID = "فرمول معتبر نیست. نمونهٔ مجاز: (B2 - B1) / (B2 + B1)"
CHANGED = "فایل یا وضعیت پوشه تغییر کرد. پس از همگام‌سازی دوباره انتخاب کنید."
LIMIT = "حداکثر ۲۵۶ نویسه، ۹۶ جزء و ۱۶ باند در هر فرمول مجاز است."
OPS = {
    "+": (2, np.add), "-": (2, np.subtract), "*": (2, np.multiply), "/": (2, np.divide),
    "neg": (1, np.negative), "abs": (1, np.abs), "sqrt": (1, np.sqrt), "log": (1, np.log),
    "min": (2, np.minimum), "max": (2, np.maximum),
    "nd": (2, lambda a,b: np.divide(np.subtract(a,b), np.add(a,b))),
    "clip": (3, lambda a,b,c: np.where(np.less_equal(b,c),np.clip(a,b,c),np.nan)),
}


class Formula:
    """Parse once into bounded reverse Polish instructions for repeated tile reads."""
    def __init__(self, value):
        if not isinstance(value, str) or not value.strip() or len(value)>256:
            raise ValueError(LIMIT)
        self.text = value.translate(DIGITS).strip()
        if not self.text.isascii() or any(ord(c)<32 for c in self.text):
            raise ValueError(INVALID)
        raw = self.text.lower()
        self.tokens = []
        cursor = 0
        while cursor<len(raw):
            if raw[cursor]==" ":
                cursor += 1
                continue
            token = TOKEN.match(raw,cursor)
            if not token:
                raise ValueError(INVALID)
            self.tokens.append(token[0])
            cursor = token.end()
        if len(self.tokens)>96:
            raise ValueError(LIMIT)
        self.tokens.append("")
        self.index = 0
        self.code = []
        self.parse(0,0)
        if self.tokens[self.index]:
            raise ValueError(INVALID)
        self.bands = sorted({v for kind,v in self.code if kind=="band"})
        if not self.bands or len(self.bands)>16:
            raise ValueError("فرمول باید از ۱ تا ۱۶ باند استفاده کند.")

    def take(self, expected=None):
        token = self.tokens[self.index]
        if not token or (expected is not None and token!=expected):
            raise ValueError(INVALID)
        self.index += 1
        return token

    def parse(self, priority, depth):
        if depth>16:
            raise ValueError(LIMIT)
        token = self.take()
        if token=="(":
            self.parse(0,depth+1)
            self.take(")")
        elif token in ("-","+"):
            self.parse(3,depth+1)
            if token=="-":
                self.code.append(("op","neg"))
        elif re.fullmatch("b[1-9][0-9]{0,3}",token):
            self.code.append(("band",int(token[1:])))
        elif token[0].isdigit() or token.startswith("."):
            number = float(token)
            if not math.isfinite(number) or abs(number)>1e12:
                raise ValueError("عدد ثابت بیش از حد بزرگ است.")
            self.code.append(("const",np.float64(number)))
        elif token in OPS and token.isalpha() and token!="neg":
            self.take("(")
            for i in range(OPS[token][0]):
                if i:
                    self.take(",")
                self.parse(0,depth+1)
            self.take(")")
            self.code.append(("op",token))
        else:
            raise ValueError(INVALID)
        while True:
            op = self.tokens[self.index]
            order = {"+":1,"-":1,"*":2,"/":2}.get(op,0)
            if order<=priority:
                break
            self.take()
            self.parse(order,depth+1)
            self.code.append(("op",op))

    def check(self,ds):
        if self.bands[-1]>ds.count:
            raise ValueError(f"باند B{self.bands[-1]} در این تصویر {ds.count} باندی وجود ندارد.")
        numeric(ds,self.bands)

    def evaluate(self,data,valid):
        stack = []
        valid = valid.copy()
        with np.errstate(all="ignore"):
            for kind,v in self.code:
                if kind=="band":
                    stack.append(data[v])
                elif kind=="const":
                    stack.append(v)
                else:
                    n,func = OPS[v]
                    result = func(*stack[-n:])
                    del stack[-n:]
                    # An invalid intermediate stays invalid, even after clip/min.
                    valid &= np.isfinite(result)
                    stack.append(result)
            values = stack[0]
            valid &= np.isfinite(values)
            return np.where(valid,values,np.nan)

    def read(self,ds,window,shape=None):
        if shape is None:
            shape = (int(window.height),int(window.width))
        # Do not quantize native opacity to an 8-bit display mask. A weak
        # positive 16-bit alpha value is still a valid analytical sample.
        samples = {}
        valid = np.ones(shape,dtype=bool)
        for k in self.bands:
            a = ds.read(k,window=window,out_shape=shape)
            samples[k] = a.astype("float64",copy=False)
            valid &= np.isfinite(a)
            if ds.nodatavals[k-1] is not None:
                valid &= a!=ds.nodatavals[k-1]
            if explicit_mask(ds.mask_flag_enums[k-1]):
                valid &= ds.read_masks(k,window=window,out_shape=shape)>0
        if ColorInterp.alpha in ds.colorinterp:
            index = ds.colorinterp.index(ColorInterp.alpha)+1
            alpha = samples.get(index)
            if alpha is None:
                alpha = ds.read(index,window=window,out_shape=shape)
            valid &= np.isfinite(alpha) & (alpha>0)
        return self.evaluate(samples,valid)


def numeric(ds,bands):
    # The float64 expression domain cannot represent all 64-bit integers.
    for index in bands:
        dtype = np.dtype(ds.dtypes[index-1])
        if dtype.kind not in "iuf" or (dtype.kind in "iu" and dtype.itemsize>4):
            raise ValueError("باند مختلط یا صحیح ۶۴ بیتی برای محاسبه پشتیبانی نمی‌شود.")


def active(db,identifier):
    if type(identifier) is not int or not 1<=identifier<2**63:
        raise ValueError("شناسهٔ تصویر نامعتبر است.")
    row = db.execute(f"SELECT * FROM images WHERE id=? AND {LIVE} AND {ACTIVE}",
                     (identifier,)).fetchone()
    if not row:
        raise ValueError(CHANGED)
    root = db.execute("SELECT path FROM roots WHERE id=?",(row["root_id"],)).fetchone()
    if not root or not Path(row["path"]).is_relative_to(Path(root[0])):
        raise ValueError(CHANGED)
    return dict(row)


def same(before,current):
    return all(before[k]==current[k] for k in ("path","mtime","size","file_key","root_id"))


def source_version(row):
    path = checked_path(row)
    stamps = []
    for p in _companions(path).values():
        s = p.stat()
        stamps.append((str(p),s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns))
    return path,tuple(stamps)


def probe(ds,x,y):
    if ds.count>256:
        raise ValueError("نمودار تا ۲۵۶ باند را پشتیبانی می‌کند.")
    numeric(ds,ds.indexes)
    win = Window(x,y,1,1)
    raw = ds.read(window=win)[:,0,0]
    visible = True
    if ColorInterp.alpha in ds.colorinterp:
        opacity = raw[ds.colorinterp.index(ColorInterp.alpha)]
        visible = np.isfinite(opacity) and opacity>0
    values = []
    for i,number in enumerate(raw):
        valid = visible and np.isfinite(number) and number!=ds.nodatavals[i]
        if valid and explicit_mask(ds.mask_flag_enums[i]):
            valid = ds.read_masks(i+1,window=win)[0,0]>0
        fallback = "" if ds.colorinterp[i]==ColorInterp.undefined else ds.colorinterp[i].name
        name = (ds.descriptions[i] or fallback)[:128]
        unit = (ds.units[i] or "")[:40] if ds.scales[i]==1 and ds.offsets[i]==0 else ""
        values.append(dict(index=i+1,name=name,value=number.item() if valid else None,unit=unit))
    return values


def encode(rgba):
    stream = io.BytesIO()
    Image.fromarray(rgba).save(stream,"PNG",compress_level=2)
    return base64.b64encode(stream.getvalue()).decode("ascii")


def around(ds,x,y,size):
    w,h = min(size,ds.width),min(size,ds.height)
    return Window(min(max(0,x-w//2),ds.width-w),min(max(0,y-h//2),ds.height-h),w,h)


def thumbnail(ds,win):
    shape = (int(win.height),int(win.width))
    indexes = pixels.display_bands(ds)
    if not indexes:
        raise ValueError("این فایل باند تصویری ندارد.")
    samples,alpha = pixels.read(ds,indexes,win,shape)
    levels = []
    for a in samples:
        data = a[alpha>0]
        if a.dtype==np.uint8 or not data.size:
            lo,hi = 0,255
        else:
            lo,hi = np.percentile(data,(2,98))
            if hi<=lo:
                lo,hi = min(0,float(lo)),max(1,float(hi))
        levels.append((lo,hi))
    return encode(pixels.rgba(samples,alpha,levels))


def preview(ds,expr,x,y,stamp):
    # A huge raster without an adequate pyramid is sampled locally. The
    # returned native bounds keep every point click tied to the exact grid.
    ratio = max(1,max(ds.shape)/384)
    level = min(max([1]+[k for k in ds.overviews(i) if k<=ratio]) for i in expr.bands)
    budget = (1+sum(np.dtype(t).itemsize for t in ds.dtypes))*ds.width*ds.height/level**2
    if budget>96*1024**2:
        win = around(ds,x,y,384)
    else:
        win = Window(0,0,ds.width,ds.height)
    key = (stamp,expr.text,win)
    with CACHE_LOCK:
        if key in PREVIEWS:
            PREVIEWS.move_to_end(key)
            return PREVIEWS[key]
    ratio = max(1,max(win.width,win.height)/384)
    shape = (max(1,round(win.height/ratio)),max(1,round(win.width/ratio)))
    data = expr.read(ds,win,shape)
    valid = np.isfinite(data)
    n = int(valid.sum())
    low = high = None
    rgba = np.zeros((*shape,4),dtype=np.uint8)
    if n:
        low,high = float(data[valid].min()),float(data[valid].max())
        if high>low:
            scale = max(abs(low),abs(high))
            values = (data[valid]/scale-low/scale)/(high/scale-low/scale)
        else:
            values = np.full(n,.5)
        for k,ramp in enumerate(((24,37,248),(55,171,221),(89,160,119))):
            rgba[:,:,k][valid] = np.interp(values,[0,.5,1.],ramp).astype(np.uint8)
        rgba[:,:,3][valid] = 255
    result = dict(png=encode(rgba),min=low,max=high,valid=n,preview_width=win.width,
                  preview_height=win.height,preview_x=win.col_off,preview_y=win.row_off)
    with CACHE_LOCK:
        PREVIEWS[key] = result
        if len(PREVIEWS)>8:
            PREVIEWS.popitem(last=False)
    return result


def inspect(db,body,stop=None):
    row = active(db,body.get("id"))
    expr = Formula(body.get("formula","B1"))
    path,stamp = source_version(row)
    with open_raster(path,sidecars=True) as ds:
        expr.check(ds)
        x,y = body.get("x",ds.width//2),body.get("y",ds.height//2)
        if type(x) is not int or type(y) is not int or not 0<=x<ds.width or not 0<=y<ds.height:
            raise ValueError("مختصات پیکسل خارج از تصویر است.")
        bands = probe(ds,x,y)
        value = float(expr.read(ds,Window(x,y,1,1))[0,0])
        if stop and stop.is_set():
            return
        win = around(ds,x,y,256)
        result = dict(x=x,y=y,width=ds.width,height=ds.height,bands=bands,
                      value=value if math.isfinite(value) else None,
                      source=thumbnail(ds,win),source_width=win.width,source_height=win.height,
                      source_x=win.col_off,source_y=win.row_off)
        if stop and stop.is_set():
            return
        result.update(preview(ds,expr,x,y,stamp))
    if source_version(row)[1]!=stamp or not same(row,active(db,row["id"])):
        raise ValueError(CHANGED)
    return result
