"""Cancellable local orthophoto jobs. Only completed, verified products are published."""
from contextlib import ExitStack, contextmanager
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import secrets
import shutil
import tempfile
import threading

import numpy as np
import rasterio
from rasterio.windows import Window

from . import __version__, batch, catalog, facets, ortho_grid as grids
from . import ortho_export
from .duplicates import checked_path
from .ortho_model import Model
from .wavelet import formats
from .safety import IMAGE_EXTENSIONS, TIFF_EXTENSIONS, open_raster, _companions, directory, open_tiff, regular_file

CHANGED = "ورودی یا تنظیمات تغییر کرده است. پیش‌نمایش تازه بگیرید."
BAD = "برای تصحیح یک تصویر و یک مدل ارتفاع، یا برای موزاییک یک تا هشت ارتوفوتوی آماده انتخاب کنید."
BAD_CHECK = "CSV باید سرستون id,lon,lat,column,row و یک تا ۲۵۶ نقطهٔ یکتا در تصویر خروجی داشته باشد."
NO_REFERENCE = "بدون مرجع مستقل، درصد پوشش نشان‌دهندهٔ دقت مکانی نیست."
BUSY = "یک کار ارتوفوتو در حال اجرا است. تا پایان یا لغو آن صبر کنید."


def files(scanner, body, folder):
    """Resolve only live archive IDs or explicit native file selections."""
    rpc = body.get('mode') == 'rpc'
    if not rpc and body.get('mode') != 'ortho':
        raise ValueError(BAD)
    if rpc and body.get('heights_confirmed') is not True:
        raise ValueError("مبنای ارتفاع بیضوی WGS84 و واحد متر را بررسی و تأیید کنید.")
    if not rpc and body.get('ortho_confirmed') is not True:
        raise ValueError("تأیید کنید تصاویر قبلاً ارتوتصحیح شده‌اند. بازفرافکنی جای تصحیح سنجنده را نمی‌گیرد.")
    if not rpc and (body.get('rpc_json') or body.get('dem_path') or body.get('dem_id')):
        raise ValueError(BAD)
    ids, paths = body.get('ids') or [], body.get('paths') or []
    if (not isinstance(ids,list) or not isinstance(paths,list) or bool(ids) == bool(paths) or
            not 1 <= len(ids or paths) <= (1 if rpc else 8)):
        raise ValueError(BAD)
    selections = [(i,None) for i in ids] or [(None,p) for p in paths]
    if rpc:
        if bool(body.get('dem_id')) == bool(body.get('dem_path')):
            raise ValueError("یک فایل مستقل مدل ارتفاع محلی لازم است.")
        selections.append((body.get('dem_id'),body.get('dem_path')))
    offline = scanner.snapshot()['offline']
    named = []
    with catalog.connection(scanner.database) as db:
        batch.destinations(db,folder)
        for identifier,path in selections:
            if path:
                if not isinstance(path,str):
                    raise ValueError(BAD)
                named.append(path)
                continue
            if type(identifier) is not int or not 1 <= identifier < 2**63:
                raise ValueError(BAD)
            row = db.execute(f"""SELECT path,mtime,size,file_key,
                (SELECT path FROM roots WHERE roots.id=images.root_id) AS root
                FROM images WHERE id=? AND {facets.LIVE} AND {facets.ACTIVE}""",(identifier,)).fetchone()
            if not row or row["root"] in offline:
                raise ValueError("تصویر آرشیو در دسترس نیست. اتصال پوشه را بررسی کنید.")
            named.append(dict(row))
    paths = [checked_path(item) if isinstance(item,dict) else
             regular_file(item,allow_share=True,suffixes=IMAGE_EXTENSIONS) for item in named]
    if rpc and paths[-1].suffix.lower() not in TIFF_EXTENSIONS:
        raise ValueError("فایل ارتفاع باید GeoTIFF تک‌باند باشد.")
    if any(p.suffix.lower()=='.ecw' for p in paths):
        caps = formats()
        if not caps['ecw']:
            raise ValueError(caps['ecw_help'])
        if body.get('ecw_confirmed') is not True:
            raise ValueError("تأیید مجوز محلی ECW برای خواندن تصویر لازم است.")
    stamps = []
    for path in paths:
        records = []
        for file in _companions(path).values():
            info = file.stat()
            records.append((file, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
        stamps.append(tuple(records))
    identities = [s[0][1:3] for s in stamps if s[0][2]]
    if len(set(paths)) != len(paths) or len(set(identities)) != len(identities):
        raise ValueError("فایل تکراری است. برای تصویر و ارتفاع از فایل‌های جدا استفاده کنید.")
    return tuple(stamps)


def checksum(path, stop):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024**2):
            stop()
            digest.update(block)
    return digest.hexdigest()


def describe(stamp, ds, production, stop):
    path, _, _, size, mtime = stamp[0]
    info = dict(name=path.name, driver=ds.driver, width=ds.width, height=ds.height, bands=ds.count, dtype=ds.dtypes[0],
                epsg=ds.crs.to_epsg() if ds.crs else None, affine=list(ds.transform)[:6] if ds.crs else None,
                bytes=size, mtime_ns=mtime, colors=[c.name for c in ds.colorinterp],
                scales=ds.scales, offsets=ds.offsets, units=ds.units, descriptions=ds.descriptions,
                nodata=[str(value) if value is not None else None for value in ds.nodatavals])
    if production:
        info['sha256'] = {file.name:checksum(file,stop) for file,*_ in stamp}
    return info


def checkpoints(text, grid, ds=None):
    """Independent operator observations, never used to fit or adjust geometry.

    Residuals are in projected grid metres, not a claim of absolute ground accuracy.
    """
    if not isinstance(text,str) or len(text) > 32768:
        raise ValueError(BAD_CHECK)
    if not text.strip():
        return None
    observations = []
    labels, positions, refs = set(), set(), set()
    try:
        reader = csv.reader(io.StringIO(text.strip().lstrip('\ufeff')), strict=True)
        if [v.strip() for v in next(reader)] != ['id','lon','lat','column','row']:
            raise ValueError
        for record in reader:
            name, *fields = [v.strip() for v in record]
            lon, lat, col, row = map(float,fields)
            if (not name or len(name)>80 or not name.isprintable() or name in labels or
                    (col,row) in positions or (lon,lat) in refs or len(labels) >= 256 or
                    not (-180 <= lon <= 180 and -90 <= lat <= 90 and
                         0 <= col <= grid.width-1 and 0 <= row <= grid.height-1)):
                raise ValueError
            labels.add(name)
            positions.add((col,row))
            refs.add((lon,lat))
            observations.append((name,lon,lat,col,row))
        if not observations:
            raise ValueError
    except (csv.Error, StopIteration, ValueError) as exc:
        raise ValueError(BAD_CHECK) from exc
    lon, lat, u, v = np.asarray([p[1:] for p in observations]).T
    x, y = grids.convert(4326,grid.epsg,lon,lat)
    cx, cy = (~grid.affine)*(x,y)
    if not np.all((cx >= 0) & (cx < grid.width) & (cy >= 0) & (cy < grid.height)):
        raise ValueError(BAD_CHECK)
    measured_x, measured_y = grid.affine*(u+.5,v+.5)
    dx, dy = measured_x-x, measured_y-y
    residuals = []
    for i,(name,lon,lat,col,row) in enumerate(observations):
        if ds is not None:
            win = Window(math.floor(col+.5),math.floor(row+.5),1,1)
            if not ds.dataset_mask(window=win)[0,0]:
                raise ValueError("نقطهٔ بررسی در بخش بدون دادهٔ محصول قرار دارد.")
        residuals.append(dict(id=name,lon=lon,lat=lat,column=col,row=row,
                              east=float(dx[i]),north=float(dy[i])))
    return dict(count=len(labels),rmse=math.sqrt(float(np.mean(dx**2+dy**2))),
                east_bias=float(dx.mean()),north_bias=float(dy.mean()),
                max_error=float(np.hypot(dx,dy).max()),points=residuals,
                definition="Operator reference WGS84 vs observed output zero-based pixel centres. "
                           "Observed minus reference, projected grid metres. Independence not verified.")


def write_report(path, data):
    with path.open('x',encoding='utf-8') as f:
        json.dump(data,f,allow_nan=False,indent=2,ensure_ascii=False)


@contextmanager
def product(folder, grid, ds, mode, method):
    directory(folder.parent)
    folder.mkdir(exist_ok=True,mode=0o700)
    directory(folder)
    tiled_pixels = math.ceil(grid.width/grids.TILE)*math.ceil(grid.height/grids.TILE)*grids.TILE**2
    required = tiled_pixels*(ds.count*np.dtype(ds.dtypes[0]).itemsize+1)
    if required*1.15+96*1024**2 > shutil.disk_usage(folder).free:
        raise ValueError("فضای آزاد پروفایل برای این خروجی کافی نیست.")
    with tempfile.TemporaryDirectory(prefix='.processing-',dir=folder) as name:
        staging = directory(Path(name))
        path = staging/'ortho.tif'
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(
                path,'w',driver='GTiff',width=grid.width,height=grid.height,
                transform=grid.affine,crs=grid.epsg,count=ds.count,dtype=ds.dtypes[0],
                tiled=True,blockxsize=grids.TILE,blockysize=grids.TILE,compress='deflate',
                BIGTIFF='IF_SAFER') as dst:
            dst.scales, dst.offsets, dst.colorinterp = ds.scales, ds.offsets, ds.colorinterp
            for band, (desc, unit) in enumerate(zip(ds.descriptions,ds.units),1):
                if desc:
                    dst.set_band_description(band,desc)
                if unit:
                    dst.set_band_unit(band,unit)
            dst.update_tags(BANK_TASVIR=__version__,PROCESS=mode,RESAMPLING=method,
                            VALIDITY="Internal dataset mask")
            yield staging,dst


def prepare(scanner, folder, body, previous, progress, stop):
    """Return all public fields plus a private preview signature or verified product."""
    output = ortho_export.selection(body)
    stamps = files(scanner,body,folder)
    method = body.get('method','nearest')
    rpc_json = body.get('rpc_json','')
    if method not in ('nearest','bilinear') or not isinstance(rpc_json,str) or len(rpc_json)>65536:
        raise ValueError("روش بازنمونه‌گیری یا طول متن مدل سنجنده معتبر نیست.")
    rpc = body['mode'] == 'rpc'
    production = body['action'] == 'start'
    params = (stamps,rpc,rpc_json,method,output,body.get('epsg',0),body.get('pixel',0))
    if production and body.get('preview_job') and previous != (body['preview_job'], params):
        raise ValueError(CHANGED)
    notes = []
    if not rpc:
        notes.append("بازفرافکنیِ ورودی آماده بر اساس تأیید کاربر انجام می‌شود. تصحیح سنجنده اجرا نشده است.")
    with ExitStack() as stack:
        datasets = [stack.enter_context(open_raster(s[0][0],sidecars=True)) for s in stamps]
        images = datasets[:-1] if rpc else datasets
        grids.check_images(images)
        model = Model(*datasets,rpc_json,stop=stop) if rpc else None
        if model and model.metadata['edge_terrain_samples'] < model.metadata['edge_samples']:
            notes.append("ارتفاع بخشی از مرز موجود نیست. گسترهٔ شبکه تقریبی است و بخش بی‌ارتفاع ماسک می‌شود.")
        grid = grids.grid_for(images,model,*params[-2:],notes)
        ortho_export.validate(output,images[0],grid,notes)
        stop()
        text = body.get('checkpoints','')
        accuracy = checkpoints(text,grid)
        procedure = 'RPC00B + DEM' if rpc else 'User-confirmed ortho reprojection / first valid mosaic'
        report = dict(version=__version__,procedure=procedure,method=method,output=output,extra=None,**grid.info(),
                      coverage_basis="all output pixels" if production else "sampled output pixel centres",
                      validity="all data bands finite and unmasked, nonzero alpha, valid terrain where required",
                      sensor=model.metadata if model else None)
        progress(5,"بررسی ورودی‌ها و ثبت مشخصات")
        info = [describe(s,ds,production,stop) for s,ds in zip(stamps,datasets)]
        if rpc:
            report['terrain'] = info.pop()
            report['sensor']['rpc_gdal'] = model.rpc.to_gdal()
        report['inputs'] = info
        if len(images)>1:
            notes.append("در هم‌پوشانی، نخستین پیکسل معتبر برگزیده می‌شود. همسانی طیفی و زمانی ورودی‌ها را بررسی کنید.")
        staging = None
        path = ''
        with ExitStack() as work:
            dst = None
            if production:
                staging,dst = work.enter_context(product(folder,grid,images[0],procedure,method))
            def advance(fraction):
                progress(10+int(82*fraction),"محاسبهٔ شبکه و پوشش" if not production else "ساخت کاشی‌های محصول")
            counts, overlap, total, png = grids.render(images,model,grid,method,dst,advance,stop)
            if dst is not None:
                dst.close()
            progress(94,"کنترل پوشش و اعتبارسنجی")
            for entry,count in zip(info,counts):
                entry.update(contribution=100*count/total,valid_pixels_used=count)
            if sum(counts)<total:
                notes.append("بخش شفاف فاقد دادهٔ معتبر است. مرز چرخیدهٔ تصویر، ماسک یا نبود ارتفاع ممکن است علت باشد.")
            if output=='ecw' and sum(counts)<total:
                raise ValueError(ortho_export.ECW_LAYOUT)
            if staging:
                tif = staging/'ortho.tif'
                with open_tiff(tif) as verify:
                    if (verify.shape != (grid.height,grid.width) or verify.crs.to_epsg() != grid.epsg or
                            verify.transform != grid.affine or verify.dtypes != images[0].dtypes):
                        raise ValueError("ساختار خروجی با شبکهٔ درخواست‌شده مطابق نیست.")
                    accuracy = checkpoints(text,grid,verify)
                    if output!='tif':
                        extra = ortho_export.deliver(verify,staging,output,sum(counts)<total,stop,progress)
                        extra['sha256'] = checksum(staging/extra['file'],stop)
                        report['extra'] = extra
                report['output_sha256'] = checksum(tif,stop)
            report.update(coverage=100*sum(counts)/total,overlap=100*overlap/total,
                          valid_pixels=sum(counts),sample_count=total,accuracy=accuracy,
                          warnings=notes if accuracy else [*notes,NO_REFERENCE])
            stop()
            if files(scanner,body,folder) != stamps:
                raise ValueError(CHANGED)
            private = None
            if staging:
                report['preview_sha256'] = hashlib.sha256(png).hexdigest()
                (staging/'preview.png').write_bytes(png)
                write_report(staging/'report.json',report)
                dest = directory(folder)/('run-'+secrets.token_hex(12))
                stop()
                directory(staging).rename(dest)
                path = str(dest)
                private = (dest,grid,report['output_sha256'],notes)
    return dict(report,path=path,preview=grids.data_url(png)), params, private


def verify_product(scanner, folder, private, text, stop):
    dest, grid, sha, notes = private
    with catalog.connection(scanner.database) as db:
        batch.destinations(db,folder)
    tif = regular_file(directory(dest)/'ortho.tif')
    if _companions(tif) != {"image.tif":tif} or checksum(tif,stop) != sha:
        raise ValueError("محصول از زمان تولید تغییر کرده است. بررسی لغو شد.")
    with open_tiff(tif) as ds:
        accuracy = checkpoints(text,grid,ds)
    if not accuracy:
        raise ValueError(BAD_CHECK)
    stop()
    name = 'check-'+secrets.token_hex(10)+'.json'
    write_report(directory(dest)/name,dict(output_sha256=sha,accuracy=accuracy,**grid.info()))
    return dict(accuracy=accuracy,warnings=notes,check_file=name)


class Service:
    """One worker per scanner. The UI thread never opens a raster or archive share."""
    def __init__(self, scanner):
        self.scanner = scanner
        self.folder = Path(scanner.database).parent/'Orthophotos'
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker = self.previous = self.product = None
        self.state = dict(job='',task='',phase='idle',progress=0,message='',result=None,
                          directory=str(self.folder))

    def close(self):
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker:
            worker.join(1)

    def request(self,body):
        action = body.get('action')
        if action == 'formats':
            return formats()
        with self.lock:
            if action == 'cancel':
                if body.get('job') and body['job'] != self.state['job']:
                    raise ValueError(CHANGED)
                self.stop.set()
            elif action != 'status':
                if self.scanner.closed.is_set() or self.state['phase']=='running':
                    raise ValueError(BUSY)
                if action == 'check':
                    if not self.product or self.state['job'] != body.get('job'):
                        raise ValueError("آخرین محصول همین نشست را برای بررسی انتخاب کنید.")
                elif action in ('preview','start'):
                    self.state.update(job=secrets.token_hex(12), result=None)
                    self.product = None
                else:
                    raise ValueError(BAD)
                self.state.update(phase='running',task=action,progress=1,message="آماده‌سازی ورودی‌ها")
                self.stop.clear()
                self.worker = threading.Thread(target=self.run,args=(dict(body),),daemon=True)
                self.worker.start()
            return dict(self.state)

    def progress(self,percent,message):
        with self.lock:
            self.state.update(progress=percent,message=message)

    def check(self):
        if self.stop.is_set() or self.scanner.closed.is_set():
            raise InterruptedError

    def run(self,body):
        from .provenance import Receipt
        receipt = Receipt(self.scanner.database, "check" if body["action"] == "check" else "ortho", body) if body["action"] != "preview" else None
        try:
            self.check()
            if body['action']=='check':
                self.progress(15,"بررسی فایل و محاسبهٔ خطا")
                extra = verify_product(self.scanner,self.folder,self.product,body.get('checkpoints',''),self.check)
                result = dict(self.state['result'],**extra)
            else:
                result, signature, self.product = prepare(self.scanner,self.folder,body,self.previous,
                                                           self.progress,self.check)
                self.previous = (self.state['job'],signature) if body['action']=='preview' else None
            warning = receipt.finish("done", result) if receipt else ""
            if warning:
                result["warnings"] = [*result.get("warnings", []), warning]
            with self.lock:
                self.state.update(phase='done',progress=100,result=result,message=warning or "انجام شد")
            return
        except InterruptedError:
            if receipt:
                receipt.finish('cancelled')
            with self.lock:
                self.state.update(phase='cancelled',message="کار لغو شد.")
            return
        except ValueError as exc:
            message = str(exc)
            if not any('\u0600' <= c <= '\u06ff' for c in message):
                message = BAD
        except Exception:
            message = "پردازش انجام نشد. سلامت فایل تصویر، مبنای مختصات، دسترسی به پوشه و فضای دیسک را بررسی کنید."
        if receipt and receipt.finish("failed"):
            message += " • ثبت شناسنامه انجام نشد."
        with self.lock:
            self.state.update(phase='failed',message=message)
