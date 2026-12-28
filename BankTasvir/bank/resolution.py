"""An offline, single-worker resolution workshop, independent of the catalog index."""
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import secrets
import threading

import numpy as np
from rasterio.errors import RasterioError

from . import __version__, batch, catalog, facets, geo, ortho_export, sr_common as sr, sr_fusion, sr_model
from .duplicates import checked_path
from .ortho_grid import data_url
from .orthophoto import checksum, describe
from .quality import declared
from .safety import IMAGE_EXTENSIONS, _companions, open_raster, regular_file
from .sr_writer import Writer, scientific_tags
from .wavelet import formats

BAD = "روش، بزرگ‌نمایی یا تنظیمات افزایش وضوح معتبر نیست."
FILES = "برای روش چندتصویری دو تا هشت فایل متفاوت و برای روش‌های دیگر تنها یک تصویر انتخاب کنید."
CHANGED = "تصویر، فایل جانبی یا تنظیمات تغییر کرده است. پیش‌نمایش را دوباره بررسی کنید."
BUSY = "یک پردازش افزایش وضوح در جریان است. تا پایان یا لغو آن صبر کنید."
EMPTY = "این بخش پیکسل معتبر کافی ندارد. ناحیهٔ پیش‌نمایش یا ماسک ورودی را بررسی کنید."
NO_RANGE = "دامنهٔ روشنایی مشخص نیست. حد پایین و بالای نمایش را دستی وارد کنید."
SCIENCE = "مقادیر اصلی هر باند عیناً تکرار می‌شوند. نمونه و اطلاعات طیفی تازه‌ای تولید نمی‌شود."
ALLOWED = frozenset(("action", "ids", "paths", "mode", "scale", "focus", "bands", "limits", "output",
                     "gpu", "ecw_confirmed", "ecw_write_confirmed", "scene_confirmed", "preview_job"))


def stamps(scanner, body, folder):
    """Only active catalog IDs, or the desktop user's explicit file selections."""
    ids, paths = body.get("ids", []), body.get("paths", [])
    if (not isinstance(ids, list) or not isinstance(paths, list) or bool(ids) == bool(paths)
            or len(paths or ids) not in (range(2, 9) if body["mode"] == "multi" else (1,))):
        raise ValueError(FILES)
    if any(type(n) is not int or not 1 <= n < 2**63 for n in ids):
        raise ValueError(FILES)
    offline = scanner.snapshot()["offline"]
    rows = []
    with catalog.connection(scanner.database) as db:
        batch.destinations(db, folder)
        for n in ids:
            row = db.execute(f"""SELECT path,mtime,size,file_key,
                (SELECT path FROM roots WHERE roots.id=images.root_id) AS root
                FROM images WHERE id=? AND {facets.LIVE} AND {facets.ACTIVE}""", (n,)).fetchone()
            if not row or row["root"] in offline:
                raise ValueError("تصویر فعال و در دسترس نیست. اتصال پوشه را بررسی کنید.")
            rows.append(dict(row))
    named = [checked_path(row) for row in rows] or [
        regular_file(path, allow_share=True, suffixes=IMAGE_EXTENSIONS) for path in paths]
    if any(p.suffix.lower() == ".ecw" for p in named):
        caps = formats()
        if not caps["ecw"]:
            raise ValueError(caps["ecw_help"])
        if body.get("ecw_confirmed") is not True:
            raise ValueError("مجوز محلی خواندن ECW را تأیید کنید.")
    result = []
    for path in named:
        files = []
        for f in _companions(path).values():
            st = f.stat()
            files.append((f, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns))
        result.append(tuple(files))
    keys = [entry[0][1:3] for entry in result if entry[0][2]]
    if len(set(keys)) != len(keys) or len(set(named)) != len(named):
        raise ValueError("فایل تکراری انتخاب شده است.")
    return tuple(result)


def validate(body):
    mode, scale = body.get("mode"), body.get("scale")
    focus = body.get("focus", [50, 50])
    if (set(body) - ALLOWED or mode not in ("ai", "multi", "science") or
            type(scale) is not int or scale not in (2, 4) or type(body.get("gpu", False)) is not bool
            or not isinstance(focus, list) or len(focus) != 2 or
            any(type(n) is not int or not 0 <= n <= 100 for n in focus)):
        raise ValueError(BAD)
    if mode == "multi" and body.get("scene_confirmed") is not True:
        raise ValueError(sr_fusion.SCENE)
    return mode, scale, focus, ortho_export.selection(body)


@dataclass
class Tile:
    values: np.ndarray
    reference: np.ndarray
    good: np.ndarray
    masks: np.ndarray | None = None
    detail: np.ndarray | None = None


class Metrics:
    """Consistency on the source lattice is not accuracy against ground truth."""
    def __init__(self, mode, count, scale):
        self.mode = mode
        self.scale = scale
        self.total = self.valid = self.modelled = self.multiple = self.unsupported = 0
        self.squared = np.zeros(count, "float64")
        self.count = 0
        self.available = True

    def add(self, tile):
        s = self.scale
        good = tile.good
        self.total += good.size
        self.valid += int(good.sum())
        if self.mode == "multi":
            self.multiple += int((tile.detail > 1).sum())
            self.unsupported += int(((tile.detail == 0) & sr.repeat(good, s)).sum())
        if self.mode == "ai":
            self.modelled += int(tile.detail.sum())
        if self.mode == "science" or not good.any():
            return
        self.count += int(good.sum())
        n, h, w = tile.reference.shape
        average = tile.values.reshape(n, h, s, w, s).mean(axis=(2, 4), dtype="float64")
        residual = average[:, good] - tile.reference[:, good].astype("float64")
        if np.max(np.abs(residual)) > 1e100:
            self.available = False
        else:
            self.squared += np.sum(residual**2, axis=1)

    def report(self, notes):
        if not self.valid:
            raise ValueError(EMPTY)
        values = dict(valid_pixels=self.valid*self.scale**2, sample_count=self.total*self.scale**2,
                      coverage=100*self.valid/self.total,
                      downsample_rmse=(np.sqrt(self.squared/max(1, self.count)).tolist() if self.available else None),
                      rmse_units="8-bit display" if self.mode == "ai" else "raw samples")
        if self.mode == "ai":
            if not self.modelled:
                raise ValueError(EMPTY)
            values.update(modelled_pct=100*self.modelled/self.valid)
            if self.modelled < self.valid:
                notes.append("نزدیک حفره‌های ماسک از تکرار نمونهٔ معتبر استفاده شد تا NoData وارد مدل نشود.")
        elif self.mode == "multi":
            values.update(multiple_pct=100*self.multiple/values["valid_pixels"],
                          unsupported_pct=100*self.unsupported/values["valid_pixels"])
            if self.unsupported:
                notes.append("خانه‌های بدون مشارکت از مشاهدهٔ مرجع پر شدند.")
        if self.valid < self.total:
            notes.append("بخش شطرنجی نامعتبر است. حفره‌های تصویر مرجع با حدس یا تصاویر دیگر پر نمی‌شوند.")
        return values


def run(scanner, folder, body, previous, progress, stop):
    mode, scale, focus, output = validate(body)
    production = body["action"] == "start"
    inputs = stamps(scanner, body, folder)
    signature = (inputs, {k: v for k, v in body.items() if k not in ("preview_job", "action")})
    if production and previous != (body.get("preview_job"), signature):
        raise ValueError(CHANGED)
    notes = [sr.NO_TRUTH]
    with ExitStack() as stack:
        images = [stack.enter_context(open_raster(files[0][0], sidecars=True)) for files in inputs]
        ref = images[0]
        sr.layout(images, mode, notes)
        grid = sr.grid_info(ref, scale)
        bands = sr.display_bands(ref, body.get("bands", []), notes)
        spec = sr.Product.make(ref, mode, scale, bands)
        win = spec.preview(scale, focus)
        if not ref.crs and output != "tif":
            raise ValueError(sr.UNKNOWN)
        ortho_export.validate(output, spec, spec, notes)
        records = scientific_tags(ref) if mode == "science" else {}
        progress(3, "کنترل شبکه، کالیبراسیون و دامنهٔ نمایش")
        limits, stretch = sr.display_range(ref, bands, body.get("limits", []), stop, win)
        if limits is None:
            raise ValueError(NO_RANGE)
        if stretch.startswith("preview"):
            notes.append("نمونه‌های پراکنده معتبر نبودند. دامنهٔ نمایش از محدودهٔ پیش‌نمایش گرفته شد.")
        engine = fusion = shifts = None
        if mode == "ai":
            notes.append(sr_model.DISPLAY_ONLY)
            engine = sr_model.Engine(scale, body.get("gpu", False), notes)
        elif mode == "multi":
            progress(5, "کنترل هم‌پوشانی، فاز و سازگاری تابشی")
            shifts, fusion = sr_fusion.prepare(images, scale, notes, stop)
        else:
            notes.append(SCIENCE)
        report = dict(version=__version__, mode=mode, scale=scale, output=output, extra=None,
                      created_utc=datetime.now(timezone.utc).isoformat(), width=spec.width, height=spec.height,
                      count=spec.count, dtype=spec.dtype, **grid, inputs=[], fusion=fusion, model=None,
                      display_bands=bands, display_limits=limits, stretch=stretch,
                      preview_source_window=list(win.flatten()), tile=spec.tile,
                      required_bytes=spec.bytes_needed(mode, output), scope="full" if production else "preview",
                      quality_basis="RMSE of block means vs input, not a reference accuracy measurement",
                      metadata_domains=sorted({ns or "default" for _, ns in records}), warnings=notes)
        progress(7, "ثبت هویت ورودی‌ها" if production else "آماده‌سازی مقایسه")
        for ds, files in zip(images, inputs):
            stop()
            item = describe(files, ds, False, stop)
            item.update(date=geo.acquisition_date(ds), declared_cloud_pct=(declared(ds.tags()) or [None])[0])
            report["inputs"].append(item)
        if mode == "multi":
            dates = {item["date"] for item in report["inputs"] if item["date"]}
            if len(dates) > 1:
                notes.append("تاریخ برداشت‌ها یکسان نیست. تغییرات زمانی می‌توانند بافت کاذب بسازند.")
        writer = None
        if production:
            writer = Writer(stack, folder, ref, spec, mode, scale, output, records)
            for info, files in zip(report["inputs"], inputs):
                info["sha256"] = {path.name: checksum(path, stop) for path, *_ in files}

        def render(part):
            if mode == "ai":
                out, before, valid, safe = engine.render(ref, bands, limits, part)
                return Tile(out, before, valid, detail=safe)
            if mode == "multi":
                out, before, valid, support = sr_fusion.render(images, shifts, part, scale, stop)
                return Tile(out, before, valid, detail=support)
            raw, masks, valid = sr.read(ref, part, ref.indexes)
            return Tile(sr.repeat(raw, scale), raw, valid, sr.repeat(masks, scale))

        stop()
        sample = render(win)
        selected = [k-1 for k in bands] if mode != "ai" else list(range(len(bands)))
        display = limits if mode != "ai" else (0., 255.)
        before = sr.png(sample.reference[selected], sample.good, display)
        after = sr.png(sample.values[selected], sr.repeat(sample.good, scale), display)
        metrics = Metrics(mode, spec.count, scale)
        if writer:
            del sample
            total = math.ceil(spec.width/spec.tile)*math.ceil(spec.height/spec.tile)
            for i, part in enumerate(spec.windows(scale)):
                stop()
                progress(10+int(78*i/total), f"پردازش کاشی {i+1:,} از {total:,}")
                tile = render(part)
                stop()
                writer.write(part, tile.values, sr.repeat(tile.good, scale), tile.masks, tile.detail)
                metrics.add(tile)
                del tile
        else:
            metrics.add(sample)
        report.update(metrics.report(notes))
        if mode == "multi" and production and not metrics.multiple:
            raise ValueError("هیچ پیکسل مشترک معتبر با بیش از یک مشارکت وجود ندارد.")
        if output == "ecw" and report["coverage"] < 100:
            raise ValueError(ortho_export.ECW_LAYOUT)
        if engine:
            report["model"] = engine.describe()
        if writer:
            progress(90, "بازخوانی کامل فایل و کنترل نمونه‌ها، ماسک و مختصات")
            writer.verify(report, stop, progress)
        stop()
        if stamps(scanner, body, folder) != inputs:
            raise ValueError(CHANGED)
        path = writer.commit(report, before, after, stop) if writer else ""
    return dict(report, path=path, before=data_url(before), after=data_url(after)), signature


class Service:
    def __init__(self, scanner):
        self.scanner = scanner
        self.folder = Path(scanner.database).parent/"Resolution"
        self.worker = self.previous = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.state = dict(job="", task="", phase="idle", progress=0, message="", result=None,
                          directory=str(self.folder))

    def close(self):
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker:
            worker.join(1)

    def request(self, body):
        action = body.get("action")
        if action == "formats":
            return dict(formats(), **sr_model.available())
        with self.lock:
            if action == "cancel":
                if self.state["job"] != body.get("job"):
                    raise ValueError(CHANGED)
                self.stop.set()
            elif action != "status":
                if action not in ("preview", "start") or set(body) - ALLOWED:
                    raise ValueError(BAD)
                if self.scanner.closed.is_set() or self.state["phase"] == "running":
                    raise ValueError(BUSY)
                if action == "start" and (not self.previous or body.get("preview_job") != self.previous[0]):
                    raise ValueError(CHANGED)
                self.state.update(job=secrets.token_hex(12), task=action, result=None, phase="running",
                                  progress=1, message="بررسی ورودی‌های محلی")
                self.stop.clear()
                self.worker = threading.Thread(target=self.process, args=(dict(body),), daemon=True)
                self.worker.start()
            return dict(self.state)

    def progress(self, percent, message):
        with self.lock:
            self.state.update(progress=percent, message=message)

    def check(self):
        if self.stop.is_set() or self.scanner.closed.is_set():
            raise InterruptedError

    def process(self, body):
        from .provenance import Receipt
        receipt = Receipt(self.scanner.database, "resolution", body) if body["action"] != "preview" else None
        try:
            self.check()
            result, signature = run(self.scanner, self.folder, body, self.previous, self.progress, self.check)
            warning = receipt.finish("done", result) if receipt else ""
            if warning:
                result["warnings"] = [*result.get("warnings", []), warning]
            with self.lock:
                self.previous = (self.state["job"], signature) if body["action"] == "preview" else None
                self.state.update(phase="done", progress=100, result=result, message=warning or "انجام شد")
            return
        except InterruptedError:
            if receipt:
                receipt.finish('cancelled')
            with self.lock:
                self.previous = None
                self.state.update(phase="cancelled", message="پردازش لغو شد. ورودی‌ها حفظ شدند.")
            return
        except ValueError as exc:
            message = str(exc)
            if not any("\u0600" <= c <= "\u06ff" for c in message):
                message = BAD
        except RasterioError:
            message = "بازخوانی تصویر ممکن نشد. ساختار فایل، ماسک و درایور محلی را بررسی کنید."
        except (OSError, MemoryError):
            message = "فایل یا فضای کافی در دسترس نیست. اتصال، مجوز، حافظه و فضای دیسک را بررسی کنید."
        except Exception:
            message = "پردازش انجام نشد. سازگاری باندها، ماسک و مختصات ورودی را بررسی کنید."
        if receipt and receipt.finish("failed"):
            message += " • ثبت شناسنامه انجام نشد."
        with self.lock:
            self.previous = None
            self.state.update(phase="failed", message=message)
