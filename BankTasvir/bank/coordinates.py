"""Parse a single local map position. Only numeric EPSG IDs enter GDAL."""
import math
import re

import rasterio
from rasterio.crs import CRS
from rasterio.errors import CRSError, RasterioError
from rasterio.warp import transform

from .safety import OPTIONS

INVALID = "مختصات معتبر نیست. جهت‌ها، جداکننده‌ها و بازهٔ اعداد را بررسی کنید."
ORDER = "ترتیب مختصات مبهم است. عرض، طول یا طول، عرض را انتخاب کنید یا جهت‌های N/S و E/W را بنویسید."
BAD_CRS = "کد دستگاه مختصات معتبر نیست. از EPSG:4326 یا کد دوبعدی تصویرشده مانند EPSG:32639 استفاده کنید."
BAD_POINT = "نقطه خارج از محدودهٔ دستگاه مختصات است یا تبدیل آفلاین آن ممکن نیست."
BAD_UTM = "زون UTM بین ۱ تا ۶۰، نیمکرهٔ N یا S، سپس شرقی و شمالی را به متر وارد کنید."
MAX_LENGTH = 256
NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
SEP = r"(?: *, *| +)"
PAIR = re.compile(rf"([+-]?{NUMBER}){SEP}([+-]?{NUMBER})")
UTM = re.compile(rf"(?:UTM *:? *)?([0-9]{{1,2}}) *([NS]){SEP}({NUMBER}){SEP}({NUMBER})")
CRS_NAME = r"EPSG *: *([1-9][0-9]{2,5})"
ANGLE = re.compile(rf"""([+-]?{NUMBER})(?:(?:°|:| )({NUMBER})(?:(?:'|:| )({NUMBER})"?|')?|°)?""")
NORMAL = str.maketrans({
    **{ch:str(i) for chars in ("۰۱۲۳۴۵۶۷۸۹","٠١٢٣٤٥٦٧٨٩") for i,ch in enumerate(chars)},
    "،":",","؛":",",";":",","٫":".","−":"-","﹣":"-","：":":","º":"°","˚":"°",
    "′":"'","’":"'","‘":"'","″":'"',"“":'"',"”":'"',"ي":"ی",
    "\u200e":None,"\u200f":None,"\u061c":None,
})


def normalize(value):
    if not isinstance(value,str) or len(value)>MAX_LENGTH:
        raise ValueError(INVALID)
    value = " ".join(value.translate(NORMAL).upper().split()).replace("''",'"')
    for name,letter in (("شمالی","N"),("جنوبی","S"),("شرقی","E"),("غربی","W"),
                        ("شمال","N"),("جنوب","S"),("شرق","E"),("غرب","W"),
                        ("عرض جغرافیایی","LAT"),("طول جغرافیایی","LON"),
                        ("عرض","LAT"),("طول","LON")):
        value = value.replace(name,letter)
    # Two explicitly separated Persian decimal values may use a slash.
    slash = r"[+-]?[0-9]+/[0-9]+"
    if re.fullmatch(slash+SEP+slash,value):
        value = value.replace("/",".")
    # Arabic thousands separator only in properly grouped numbers.
    return re.sub(r"(?<![0-9٬])[0-9]{1,3}(?:٬[0-9]{3})+(?![0-9٬])",
                  lambda m:m[0].replace("٬",""),value)


def angle(part):
    """Return value, axis and field count. A sign must agree with the hemisphere."""
    part = part.strip()
    axis = direction = None
    label = re.match(r"(LATITUDE|LONGITUDE|LAT|LON|LNG) *[:=]? *",part)
    if label:
        axis = "lat" if label[1].startswith("LAT") else "lon"
        part = part[label.end():]
    if part and part[0] in "NSEW":
        direction,part = part[0],part[1:].strip()
    elif part and part[-1] in "NSEW":
        direction,part = part[-1],part[:-1].strip()
    if direction:
        kind = "lat" if direction in "NS" else "lon"
        if axis and axis!=kind:
            return
        axis = kind
    match = ANGLE.fullmatch(re.sub(r""" *([°'":]) *""",r"\1",part))
    if not match:
        return
    degrees,minutes,seconds = match.groups()
    if (minutes and "." in degrees) or (seconds and "." in minutes):
        return
    m,s = float(minutes or 0),float(seconds or 0)
    if m>=60 or s>=60:
        return
    neg = degrees.startswith("-")
    if direction:
        if degrees[0] in "+-" and neg!=(direction in "SW"):
            return
        neg = direction in "SW"
    value = abs(float(degrees))+m/60+s/3600
    return (-value if neg else value),axis,1+bool(minutes)+bool(seconds)


def geographic(text,order):
    if "," in text:
        if text.count(",")!=1:
            raise ValueError(INVALID)
        splits = [text.split(",")]
    elif " " in text:
        splits = [(text[:i],text[i:]) for i in range(1,len(text)) if text[i]==" "]
    elif len(re.findall("[NSEW]",text))==2:
        splits = [(text[:i],text[i:]) for i in range(1,len(text))
                  if text[i] in "NSEW" or text[i-1] in "NSEW"]
    else:
        raise ValueError(INVALID)
    points = set()
    for a,b in splits:
        left,right = angle(a),angle(b)
        if not left or not right:
            continue
        x,ax,n = left
        y,ay,k = right
        if not ax and not ay and "," not in text and "°" not in text and n!=k:
            continue
        for seq in ("latlon","lonlat"):
            if (ax and seq[:3]!=ax) or (ay and seq[3:]!=ay):
                continue
            if order!="auto" and order!=seq:
                continue
            lat,lon = (x,y) if seq=="latlon" else (y,x)
            if abs(lat)<=90 and abs(lon)<=180:
                points.add((seq,lon,lat))
    if not points:
        raise ValueError(INVALID)
    if len(points)>1:
        raise ValueError(ORDER)
    _,lon,lat = points.pop()
    return lon,lat


def zone(lon,lat):
    # Conventional Norway and Svalbard exceptions to the six-degree strips.
    if 56<=lat<64 and 3<=lon<12:
        return 32
    if 72<=lat<=84 and 0<=lon<42:
        return 31 if lon<9 else 33 if lon<21 else 35 if lon<33 else 37
    return min(60,int((lon+180)//6)+1)


def xy(src,dst,x,y):
    xs,ys = transform(src,dst,[x],[y])
    if not (math.isfinite(xs[0]) and math.isfinite(ys[0])):
        raise ValueError(BAD_POINT)
    return xs[0],ys[0]


def projected(code,x,y):
    src = CRS.from_epsg(code)
    if not src.is_projected or not src.to_wkt().startswith("PROJCS["):
        raise ValueError(BAD_CRS)
    utm = 32601<=code<=32660 or 32701<=code<=32760
    if utm and not (100000<=x<=900000 and 0<=y<=10000000):
        raise ValueError(BAD_UTM)
    if max(abs(x),abs(y))>1e11:
        raise ValueError(BAD_POINT)
    lon,lat = xy(src,"EPSG:4326",x,y)
    # Allow for centimetre rounding of text formatted at a boundary.
    eps = 1e-6
    if abs(lat)>90+eps or abs(lon)>180+eps:
        raise ValueError(BAD_POINT)
    if utm:
        south = code>=32700
        if not (-80-eps<=lat<=84+eps and (lat<=eps if south else lat>=-eps)):
            raise ValueError(BAD_UTM)
        central = 6*(code%100)-183
        if abs((lon-central+180)%360-180)>6+eps:
            raise ValueError(BAD_UTM)
        # Centimetre-rounded UTM strings on a boundary can invert a few
        # millimetres beyond that boundary. Keep a date-line edge on its side.
        lat = max(-80,min(84,lat))
        if code%100==1 and lon>=180-eps:
            lon = -180
        elif code%100==60 and lon<=-180+eps:
            lon = 180
    else:
        box = src.to_dict(projjson=True).get("bbox")
        if box:
            w,e = box["west_longitude"],box["east_longitude"]
            inside = w-eps<=lon<=e+eps if w<=e else lon>=w-eps or lon<=e+eps
            if not inside or not box["south_latitude"]-eps<=lat<=box["north_latitude"]+eps:
                raise ValueError(BAD_POINT)
    # Reject longitude wrapping and invalid projection branches.
    xx,yy = xy("EPSG:4326",src,lon,lat)
    if max(abs(xx-x),abs(yy-y))*src.linear_units_factor[1]>2:
        raise ValueError(BAD_POINT)
    return max(-180,min(lon,180)),max(-90,min(lat,90))


def degrees(value,letters):
    hemisphere = letters[int(value<0)]
    value = abs(value)
    # First round the total, then carry any 60s or 60m into the larger unit.
    d,minutes = divmod(round(value*60_000_000),60_000_000)
    deg,left = divmod(round(value*36_000_000),36_000_000)
    m,s = divmod(left,600_000)
    return (f"{value:.8f}°{hemisphere}",f"{d}°{minutes/1e6:09.6f}′{hemisphere}",
            f"{deg}°{m:02d}′{s/1e4:07.4f}″{hemisphere}")


def convert(body):
    """One validated pair to WGS 84 and human-readable, reusable representations."""
    if not isinstance(body,dict):
        raise ValueError(INVALID)
    text = normalize(body.get("text"))
    order,mode = body.get("order","auto"),body.get("format","auto")
    if not text or order not in ("auto","latlon","lonlat") or mode not in ("auto","geo","epsg","utm"):
        raise ValueError(INVALID)
    name = normalize(body.get("crs",""))
    specified = re.fullmatch(CRS_NAME,name)
    if name and not specified:
        raise ValueError(BAD_CRS)
    code = int(specified[1]) if specified else None
    prefix = re.match(CRS_NAME+SEP,text)
    if prefix:
        if code and code!=int(prefix[1]):
            raise ValueError(BAD_CRS)
        code = int(prefix[1])
        text = text[prefix.end():]
    grid = UTM.fullmatch(text)
    if mode=="auto":
        mode = "epsg" if code else "utm" if grid or text.startswith("UTM") else "geo"
    with rasterio.Env(**OPTIONS):
        try:
            if mode=="utm":
                if not grid or code or not 1<=int(grid[1])<=60:
                    raise ValueError(BAD_UTM)
                code = (32600 if grid[2]=="N" else 32700)+int(grid[1])
                lon,lat = projected(code,float(grid[3]),float(grid[4]))
            elif mode=="epsg" and code!=4326:
                if not code:
                    raise ValueError(BAD_CRS)
                pair = PAIR.fullmatch(text)
                if not pair:
                    raise ValueError(INVALID)
                lon,lat = projected(code,float(pair[1]),float(pair[2]))
            else:
                if code and code!=4326:
                    raise ValueError(BAD_CRS)
                code = 4326
                lon,lat = geographic(text,order)
            utm = None
            if -80<=lat<=84:
                z = zone(lon,lat)
                target = z+(32600 if lat>=0 else 32700)
                e,n = xy("EPSG:4326",f"EPSG:{target}",lon,lat)
                utm = f"{z}{'N' if lat>=0 else 'S'} {e:.2f} {n:.2f}"
        except CRSError as exc:
            raise ValueError(BAD_CRS) from exc
        except (RasterioError,RuntimeError,OverflowError,KeyError,IndexError) as exc:
            raise ValueError(BAD_POINT) from exc
    decimal,dm,dms = (f"{a}, {b}" for a,b in zip(degrees(lat,"NS"),degrees(lon,"EW")))
    return dict(lon=lon,lat=lat,format=mode,crs=f"EPSG:{code}",decimal=decimal,dm=dm,dms=dms,utm=utm)
