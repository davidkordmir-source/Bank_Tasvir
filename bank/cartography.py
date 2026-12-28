"""Bounded, local raster compositions. Preview styling never changes numeric exports."""
import base64
from html import escape
import io
import json
import math

import numpy as np
from PIL import Image
from rasterio import Env
from rasterio.enums import ColorInterp, Resampling
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
import shapely

from . import analysis, geo, studio
from .duplicates import checked_path
from .safety import open_raster

WGS = "EPSG:4326"
WEB = "EPSG:3857"
BAD = "محدودهٔ معتبر و بدون عبور از نصف‌النهار ۱۸۰ درجه لازم است."
LIMIT = 4 * 1024**2


def number(value,low,high):
    v = float(value)
    if not low<=v<=high:
        raise ValueError("عدد خارج از محدودهٔ مجاز است.")
    return v


def extent(bounds):
    if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:
        raise ValueError(BAD)
    w,s,e,n = map(float,bounds)
    if not (-180<=w<e<=180 and -90<=s<n<=90 and min(e-w,n-s)>=1e-9):
        raise ValueError(BAD)
    return [w,s,e,n]


def measure(points):
    if not isinstance(points,list) or not 2<=len(points)<=512:
        raise ValueError("از دو تا ۵۱۲ نقطه وارد کنید.")
    coords = [(number(x,-180,180),number(y,-90,90)) for x,y in points]
    length = math.fsum(geo.pixel_distance(*a,*b) for a,b in zip(coords,coords[1:]))
    area = 0
    if len(coords)>2:
        if max(x for x,_ in coords)-min(x for x,_ in coords)>180:
            raise ValueError(BAD)
        poly = shapely.Polygon(coords)
        # A simple open line may still cross its own closing edge.
        # Retain the distance and zero area for a straight transect.
        if not poly.is_valid and (not shapely.LineString(coords).is_simple or poly.convex_hull.area>0):
            raise ValueError("مرز محدوده نباید خود را قطع کند.")
        area = analysis.area(poly)*6371000**2
    return dict(length_m=length,area_m2=area)


def bookmarks(db):
    return [dict(id=i,name=name,bounds=json.loads(raw))
            for i,name,raw in db.execute("SELECT id,name,bounds FROM bookmarks ORDER BY name")]


def bookmark(db,body):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if body.get("delete") is True:
        db.execute("DELETE FROM bookmarks WHERE id=?",(int(body["id"]),))
    else:
        name = studio.text(body["name"])
        if db.execute("SELECT count(*) FROM bookmarks WHERE name!=?",(name,)).fetchone()[0]>=256:
            raise ValueError("حداکثر ۲۵۶ نشانک مجاز است.")
        db.execute("""INSERT INTO bookmarks(name,bounds) VALUES(?,?)
                      ON CONFLICT(name) DO UPDATE SET bounds=excluded.bounds""",
                   (name,json.dumps(extent(body["bounds"]))))
    return {"ok":True}


def stack(db,body):
    layers = body["layers"]
    if not isinstance(layers,list) or not 1<=len(layers)<=8:
        raise ValueError("یک تا هشت لایه انتخاب کنید.")
    visible = []
    for layer in layers:
        if layer.get("hidden") is True or number(layer.get("opacity",1),0,1)==0:
            continue
        item = db.execute(f"SELECT * FROM images WHERE id=? AND {studio.ACTIVE}",(int(layer["id"]),)).fetchone()
        if not item or item["manual"] or item["geo_state"]!="native":
            raise ValueError("لایه باید تصویر فعال با مختصات معتبر در خود فایل باشد.")
        bounds = extent([item[k] for k in ("west","south","east","north")])
        visible.append((dict(item),layer,bounds))
    if not visible:
        raise ValueError("یک لایهٔ قابل مشاهده لازم است.")
    return visible


def grid(body,layers,output):
    bounds = body.get("bounds")
    if bounds is None:
        boxes = list(zip(*(b for _,_,b in layers)))
        bounds = [min(boxes[0]),min(boxes[1]),max(boxes[2]),max(boxes[3])]
    w,s,e,n = extent(bounds)
    crs = body.get("crs",WGS) if output else WGS
    if crs not in (WGS,WEB) or crs==WEB and (s< -85.05112877 or n>85.05112877):
        raise ValueError("پروجکشن یا عرض جغرافیایی برای خروجی معتبر نیست.")
    dst = (w,s,e,n) if crs==WGS else transform_bounds(WGS,crs,w,s,e,n)
    ratio = (dst[3]-dst[1])/(dst[2]-dst[0])
    width = int(number(body.get("width",1024),64,4096)) if output else min(1152,round(896/ratio))
    height = round(width*ratio)
    if min(width,height)<1 or max(width,height)>4096 or width*height>LIMIT:
        raise ValueError("اندازه یا نسبت تصویر مناسب نیست. عرض یا محدوده را تغییر دهید (حداکثر ۴ مگاپیکسل).")
    return [w,s,e,n], dict(crs=crs,width=width,height=height,transform=from_bounds(*dst,width,height))


def sample(item,layer,options):
    with open_raster(checked_path(item),sidecars=True) as ds:
        if (not ds.crs or ds.transform.is_identity or not ds.transform.determinant or ds.count>32
                or np.dtype(ds.dtypes[0]).kind not in "iuf" or ds.dtypes[0] in ("int64","uint64")):
            raise ValueError("نوع داده یا تعداد باند برای بازنمونه‌گیری پشتیبانی نمی‌شود.")
        bands = layer.get("bands",[])
        if not isinstance(bands,list) or len(bands) not in (0,1,3) or any(
                type(b) is not int or not 1<=b<=ds.count for b in bands):
            raise ValueError("شمارهٔ باندها باید با تصویر سازگار باشد.")
        bands = bands or geo.display_bands(ds)
        add_alpha = ColorInterp.alpha not in ds.colorinterp
        if not add_alpha and ds.count!=ds.colorinterp.index(ColorInterp.alpha)+1:
            raise ValueError("جایگاه باند شفافیت پشتیبانی نمی‌شود.")
        # No source-size allocation. Warp into the requested output grid with
        # nearest-neighbour samples, including source validity and alpha.
        # GDAL otherwise lets nodata or a source alpha band shadow an explicit
        # dataset mask. Warp opacity as an ordinary band, zero outside the
        # source or its mask. Check declared nodata on the requested bands.
        with WarpedVRT(ds,**options,add_alpha=add_alpha,src_alpha=-1,
                       src_nodata=None,nodata=None,resampling=Resampling.nearest,
                       warp_mem_limit=48,tolerance=0.00001) as vrt:
            data = vrt.read(bands)
            alpha = vrt.read(vrt.count)
            valid = np.isfinite(alpha) & (alpha>0)
        for a,band in zip(data,bands):
            valid &= np.isfinite(a)
            if ds.nodatavals[band-1] is not None:
                valid &= a!=ds.nodatavals[band-1]
        palette = ds.colormap(1) if bands==[1] and ds.colorinterp[0]==ColorInterp.palette else None
        meta = dict(nodata=ds.nodata,palette=palette,bands=bands,
                    scales=tuple(ds.scales[b-1] for b in bands),
                    offsets=tuple(ds.offsets[b-1] for b in bands),
                    descriptions=tuple(ds.descriptions[b-1] for b in bands),
                    units=tuple(ds.units[b-1] for b in bands))
    checked_path(item)
    return data,valid,meta


def style(data,valid,meta,layer):
    if meta["palette"]:
        palette = meta["palette"]
        lut = np.zeros((max(palette)+1,4),dtype=np.uint8)
        for i,color in palette.items():
            lut[i] = color
        rgba = lut[data[0]]
        valid &= rgba[:,:,3]>0
        rgb = rgba[:,:,:3]
    else:
        channels = []
        for band in data:
            if data.dtype==np.uint8:
                channels.append(band)
            else:
                samples = band[valid]
                lo,hi = np.percentile(samples[::max(1,samples.size//100000)],(2,98)) if samples.size else (0,255)
                a = np.where(valid,band,0).astype(float)
                if hi>lo:
                    a = (a-lo)*(255/(hi-lo))
                channels.append(a.clip(0,255).astype(np.uint8))
        rgb = np.stack(channels*3 if len(channels)==1 else channels,axis=2)
    contrast = number(layer.get("contrast",100),0,200)/100
    brightness = number(layer.get("brightness",0),-100,100)*2.55
    if brightness or contrast!=1:
        rgb = ((rgb.astype("float32")-127.5)*contrast+127.5+brightness).clip(0,255).astype(np.uint8)
    frame = Image.fromarray(rgb)
    opacity = round(255*number(layer.get("opacity",1),0,1))
    frame.putalpha(Image.fromarray(valid.astype(np.uint8)*opacity))
    return frame


def composite(layers,options,legend=None):
    result = Image.new("RGBA",(options["width"],options["height"]))
    for item,layer,_ in reversed(layers):
        layer_image = style(*sample(item,layer,options),layer)
        result.alpha_composite(layer_image)
        if legend is not None:
            layer_image.thumbnail((112,72))
            legend.insert(0,base64.b64encode(encoded(layer_image)).decode())
    if not result.getbbox():
        raise ValueError("تصویر معتبری در محدودهٔ انتخابی نیست.")
    return result


def encoded(image,fmt="PNG"):
    data = io.BytesIO()
    image.save(data,fmt,quality=93)
    return data.getvalue()


def render(db,body):
    return draw(body,stack(db,body))


def draw(body,layers,legend=None):
    bounds,options = grid(body,layers,False)
    frame = composite(layers,options,legend)
    hist = frame.convert("L").histogram(mask=frame.getchannel("A"))
    w,s,e,n = bounds
    width = frame.width
    metres = (e-w)*math.pi/180*6371000*math.cos(math.radians((n+s)/2))
    if metres<=0:
        raise ValueError(BAD)
    unit = 10**math.floor(math.log10(metres/4))
    scale = max(x*unit for x in (1,2,5) if x*unit<=metres/4)
    return dict(png=base64.b64encode(encoded(frame)).decode(),bounds=bounds,histogram=hist,
                scale_m=scale,scale_px=width*scale/metres,width=width,height=frame.height)


def layout(db,body):
    rows = stack(db,body)
    legend = []
    view = draw(body,rows,legend)
    title = escape(studio.text(body.get("title") or "نقشهٔ تصاویر"))
    scale = view["scale_m"]
    unit = f"{scale/1000:g} km" if scale>=1000 else f"{scale:g} m"
    height = 136*view["width"]/view["height"]
    parts = [studio.HTML,"""<style>@page{size:A4;margin:14mm}
           figure{box-sizing:border-box} .key{display:inline-block;width:15mm;vertical-align:middle}
           li{break-inside:avoid;font-size:10pt}ol{margin:0} h1,h2{margin:.2em 0}
           @media print{figure{margin:auto;display:block}p{margin:0}li{line-height:1.2}}
           </style>""",f"<h1>{title}</h1>",
           f"""<figure style="width:min(100%,{height:.3f}mm)">
           <img style="width:100%;max-height:none" src="data:image/png;base64,{view['png']}" alt="">
           <div style="position:absolute;top:2%;right:2%;color:#153642;background:white;padding:3px 8px">N ↑</div>
           <div style="border:1px solid #153642;height:6px;background:repeating-linear-gradient(to right,#153642 0 25%,white 25% 50%);print-color-adjust:exact;box-sizing:border-box;width:{100*view['scale_px']/view['width']:.5f}%"></div>
           <span dir="ltr">{unit}</span></figure><br><small>شمال ↑ • WGS 84 • مقیاس تقریبی در عرض میانی نقشه</small>
           <p dir="ltr">{'  ·  '.join(f'{x:.6f}°' for x in view['bounds'])}</p><h2>راهنمای لایه‌ها</h2><ol>"""]
    for (item,layer,_),preview in zip(rows,legend):
        name = escape(studio.text(layer.get("label") or item["name"],512))
        group = escape(studio.text(layer.get("group",""),120,True))
        bands = ", ".join(map(str,layer.get("bands",[]))) or "خودکار"
        parts.append(f"""<li><img alt="" class="key" src="data:image/png;base64,{preview}"> {group} • {name} • باند {escape(bands)} • کدری {100*float(layer.get("opacity",1)):.0f}٪</li>""")
    return ("".join(parts)+"</ol></body></html>").encode()


def export(db,body):
    fmt = body["format"]
    if fmt not in ("png","jpg","tif") or fmt!="tif" and body.get("crs",WGS)!=WGS:
        raise ValueError("بازفرافکنی تنها برای GeoTIFF در دسترس است.")
    layers = stack(db,body)
    _,options = grid(body,layers,True)
    if fmt=="tif":
        item,layer,_ = layers[0]
        data,valid,meta = sample(item,layer,options)
        if not valid.any():
            raise ValueError("لایهٔ بالایی در محدودهٔ برش دادهٔ معتبری ندارد.")
        data[:,~valid] = meta["nodata"] if meta["nodata"] is not None else 0
        with Env(GDAL_TIFF_INTERNAL_MASK=True), MemoryFile() as output:
            with output.open(driver="GTiff",count=len(data),dtype=data.dtype,nodata=meta["nodata"],
                             compress="deflate",tiled=True,**options) as dst:
                dst.write(data)
                dst.write_mask(valid)
                dst.scales, dst.offsets = meta["scales"],meta["offsets"]
                dst.descriptions = meta["descriptions"]
                for index,unit in enumerate(meta["units"],1):
                    if unit:
                        dst.set_band_unit(index,unit)
                if meta["palette"]:
                    dst.write_colormap(1,meta["palette"])
                if item["acquired"]:
                    dst.update_tags(DATE_ACQUIRED=item["acquired"])
                if item["sensor"]:
                    dst.update_tags(SENSOR_ID=item["sensor"])
            return output.read()
    frame = composite(layers,options)
    if fmt=="png":
        return encoded(frame)
    white = Image.new("RGB",frame.size,"white")
    white.paste(frame,mask=frame.getchannel("A"))
    return encoded(white,"JPEG")
