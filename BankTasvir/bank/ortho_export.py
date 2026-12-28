"""Optional delivery copies. A verified GeoTIFF remains the authoritative product."""
from contextlib import contextmanager
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
from rasterio.enums import ColorInterp as Color
from rasterio.errors import RasterioError
from rasterio.shutil import copy as create_copy

from .safety import open_raster, open_tiff
from .wavelet import ECW, JP2, OFFLINE, formats

RGB = (Color.red,Color.green,Color.blue)
MISMATCH = "بازخوانی نسخهٔ فشرده با شبکه، نمونه یا ماسک مورد انتظار مطابقت ندارد. GeoTIFF را انتخاب کنید."
JP2_LAYOUT = "خروجی JP2 فقط برای خاکستری یا RGB هشت یا شانزده بیتی بدون علامت با آلفای اختیاری است. از GeoTIFF استفاده کنید."
ECW_LAYOUT = "خروجی ECW فقط برای RGB هشت‌بیتی بدون آلفا و بدون شکاف پوشش است. از GeoTIFF استفاده کنید."


def selection(body):
    output = body.get('output','tif')
    if output not in ('tif','jp2','ecw'):
        raise ValueError("قالب خروجی معتبر نیست.")
    if output!='tif':
        caps = formats()
        if not caps[output+'_write']:
            raise ValueError(caps[output+'_write_help'])
    if output=='ecw' and body.get('ecw_write_confirmed') is not True:
        raise ValueError("نوشتن ECW نیاز به تأیید مجوز و پذیرش فشرده‌سازی با اتلاف دارد.")
    return output


def validate(output,ds,grid,notes):
    if output=='tif':
        return
    if (any(s!=1 for s in ds.scales) or any(o!=0 for o in ds.offsets) or any(ds.units)):
        raise ValueError("مقیاس، آفست یا واحد علمی را فقط در خروجی GeoTIFF نگه دارید.")
    if output=='ecw':
        if ds.dtypes[0]!='uint8' or ds.colorinterp!=RGB:
            raise ValueError(ECW_LAYOUT)
        notes.append("نسخهٔ ECW با اتلاف فشرده می‌شود. فایل GeoTIFF را برای اندازه‌گیری نگه دارید.")
    else:
        colors = ds.colorinterp
        base = colors[:-1] if colors[-1]==Color.alpha else colors
        if ds.dtypes[0] not in ('uint8','uint16') or base not in (RGB,(Color.gray,),(Color.undefined,)):
            raise ValueError(JP2_LAYOUT)
        if ((grid.width+1023)//1024)*((grid.height+1023)//1024)>65535:
            raise ValueError("تعداد کاشی‌های JP2 بیش از حد است. خروجی GeoTIFF را انتخاب کنید.")
        notes.append("JP2 کپی بدون اتلاف نمونه‌های محصول است. برای دادهٔ فاقد پوشش در صورت لزوم آلفا افزوده می‌شود.")
    notes.append("جزئیات باندها و گزارش منشأ را همراه GeoTIFF نگه دارید.")


@contextmanager
def with_alpha(master,needs_mask,folder,stop):
    # JP2 has no portable GDAL validity mask. Add an explicit full-range
    # opacity component, without ever sacrificing a real zero-valued pixel.
    # CreateCopy would export the master's internal GDAL mask to an
    # external .msk even for full coverage. Supply only pixels and alpha.
    add = needs_mask and master.colorinterp[-1]!=Color.alpha
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp)/'masked.tif'
        with rasterio.open(path,'w',driver='GTiff',count=master.count+int(add),width=master.width,height=master.height,
                           crs=master.crs,transform=master.transform,dtype=master.dtypes[0],tiled=True,
                           blockxsize=256,blockysize=256,BIGTIFF='IF_SAFER') as enlarged:
            colors = (Color.gray,) if master.count==1 else master.colorinterp
            enlarged.colorinterp = colors+((Color.alpha,) if add else ())
            full = np.iinfo(master.dtypes[0]).max
            for _,window in master.block_windows(1):
                stop()
                enlarged.write(master.read(window=window),indexes=master.indexes,window=window)
                if add:
                    valid = master.dataset_mask(window=window)>0
                    enlarged.write((valid*full).astype(master.dtypes[0]),master.count+1,window=window)
        with open_tiff(path) as source:
            yield source


def verify(master,path,driver,added,stop):
    with open_raster(path) as ds:
        if (ds.driver!=driver or ds.shape!=master.shape or ds.crs!=master.crs or
                not ds.transform.almost_equals(master.transform,precision=1e-8) or
                ds.count!=master.count+int(added) or ds.dtypes[:master.count]!=master.dtypes or
                (added and ds.colorinterp[-1]!=Color.alpha)):
            raise ValueError(MISMATCH)
        if master.count>=3 and ds.colorinterp[:3]!=RGB:
            raise ValueError(MISMATCH)
        if master.colorinterp[-1]==Color.alpha and ds.colorinterp[-1]!=Color.alpha:
            raise ValueError(MISMATCH)
        for _,window in master.block_windows(1):
            stop()
            expected = master.dataset_mask(window=window)>0
            if not np.array_equal(ds.dataset_mask(window=window)>0,expected):
                raise ValueError(MISMATCH)
            data = ds.read(indexes=master.indexes,window=window)
            if driver==JP2 and not np.array_equal(data,master.read(window=window)):
                raise ValueError(MISMATCH)
        return ds.count


def deliver(master,folder,output,holes,stop,progress):
    if output=='ecw' and holes:
        raise ValueError(ECW_LAYOUT)
    driver = JP2 if output=='jp2' else ECW
    path = folder/('ortho.'+output)
    options = {}
    added = holes and master.colorinterp[-1]!=Color.alpha
    if driver==JP2:
        alpha = holes or master.colorinterp[-1]==Color.alpha
        options = dict(CODEC='JP2',REVERSIBLE='YES',QUALITY='100',YCBCR420='NO',GeoJP2='YES',
                       GMLJP2='NO',ALPHA='YES' if alpha else 'NO',BLOCKXSIZE=1024,BLOCKYSIZE=1024,
                       **{'1BIT_ALPHA':'NO'})
    # Include room for the tiled temporary alpha carrier and overhead.
    size = np.dtype(master.dtypes[0]).itemsize
    required = (master.width+255)*(master.height+255)*(master.count+int(added))*size
    if shutil.disk_usage(folder).free < required*3+64*1024**2:
        raise ValueError("فضای آزاد کافی برای کپی فشرده و فایل‌های موقت وجود ندارد.")
    stop()
    try:
        with rasterio.Env(**OFFLINE),with_alpha(master,holes,folder,stop) as source:
            progress(95,"رمزگذاری نسخهٔ دوم • لغو پس از بازگشت رمزگذار انجام می‌شود")
            stop()
            create_copy(source,path,driver=driver,strict=True,**options)
        stop()
        progress(97,"بازخوانی نسخهٔ دوم و بررسی شبکه، باندها و ماسک")
        count = verify(master,path,driver,added,stop)
    except RasterioError as exc:
        raise ValueError("ساخت کپی فشرده ممکن نشد. نوع داده، درایور و مجوز را بررسی یا GeoTIFF انتخاب کنید.") from exc
    return dict(file=path.name,driver=driver,lossless=driver==JP2,bands=count,alpha_added=added,
                pixel_check="exact" if driver==JP2 else "lossy, read back only",grid_and_mask_verified=True)
