import csv
import io
import json
import mimetypes
import os
import re
import sqlite3
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZipFile
from urllib.parse import parse_qsl, urlsplit

import shapely
from rasterio.errors import RasterioError

from . import originals, analysis, archive_index, catalog, coverage, studio, districts, facets, observations, planet, quality, shapes
from .basemap import Basemap, FORMATS
from .safety import regular_file
from .change_jobs import ChangeJobs
from .compare import compare
from .geo import DATA, Atlas, Previews
from .scan import Scanner
from .streets import Streets

WEB = Path(__file__).parent / "web"
ASSETS = {"map.json", "bmng.jpg", "examples.png"}
EXPORT_FIELDS = ["name", "path", "country", "region", "lon", "lat", "west", "south", "east",
              "north", "crs", "resolution", "width", "height", "bands", "size", "date",
              "favorite", "manual", "sensor", "acquired", "reviewed", "error", "geo_state", "nearby", "distance_m", "cloud_pct", "cloud_source"]


def geometry(row):
    if row["sample"] is None and not facets.reliable(row):
        return None
    w, s, e, n = row["west"], row["south"], row["east"], row["north"]

    def polygon(left, right):
        return [[[left, s], [right, s], [right, n], [left, n], [left, s]]]

    if w > e:
        return {"type": "MultiPolygon", "coordinates": [polygon(w, 180), polygon(-180, e)]}
    return {"type": "Polygon", "coordinates": polygon(w, e)}


def choose_directory():
    if os.name != "nt":
        raise ValueError("در این سیستم مسیر کامل پوشه را وارد کنید.")
    # Use the Windows shell rather than sending files through a browser upload.
    import ctypes as ct
    from ctypes import wintypes as wt

    class BrowseInfo(ct.Structure):
        _fields_ = [
            ("owner", wt.HWND), ("root", ct.c_void_p), ("display", wt.LPWSTR),
            ("title", wt.LPCWSTR), ("flags", wt.UINT), ("callback", ct.c_void_p),
            ("param", wt.LPARAM), ("image", ct.c_int),
        ]

    shell = ct.windll.shell32
    shell.SHBrowseForFolderW.restype = ct.c_void_p
    shell.SHGetPathFromIDListW.argtypes = [ct.c_void_p, wt.LPWSTR]
    ole = ct.windll.ole32
    ole.CoTaskMemFree.argtypes = [ct.c_void_p]
    ole.OleInitialize(None)
    try:
        display = ct.create_unicode_buffer(260)
        info = BrowseInfo(None, None, ct.cast(display, wt.LPWSTR), "پوشه تصاویر را انتخاب کنید", 0x51)
        item = shell.SHBrowseForFolderW(ct.byref(info))
        if not item:
            return ""
        try:
            path = ct.create_unicode_buffer(260)
            if not shell.SHGetPathFromIDListW(item, path):
                raise ValueError("مسیر کامل را به‌صورت دستی وارد کنید.")
            return path.value
        finally:
            ole.CoTaskMemFree(item)
    finally:
        ole.OleUninitialize()


def get_image(db, image_id):
    row = db.execute("SELECT * FROM images WHERE id=? AND absent=0 AND hidden=0 AND root_id NOT IN (SELECT root_id FROM paused_roots)", (image_id,)).fetchone()
    if not row:
        raise ValueError("تصویر در فهرست یافت نشد.")
    return dict(row)


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 64

    def __init__(self, directory, port):
        self.slots = threading.BoundedSemaphore(32)
        self.map_config = threading.BoundedSemaphore(1)
        self.database = directory / "catalog.sqlite"
        self.atlas = Atlas()
        catalog.initialize(self.database, self.atlas)
        self.previews = Previews(directory)
        self.projects = {}
        self.layers = {}
        self.project_lock = threading.Lock()
        self.coverage_lock = threading.Lock()
        self.coverage_jobs = {}
        self.region_jobs = {}
        self.changes = ChangeJobs()
        self.shape_worker = threading.BoundedSemaphore(1)
        self.planet = planet.Planet(directory)
        self.basemap = Basemap(directory)
        self.streets = Streets(directory)
        self.borders = ZipFile(DATA / "borders.zip")
        self.tiles = ZipFile(DATA / "atlas.zip")
        self.scanner = Scanner(self.database, self.atlas)
        super().__init__(("127.0.0.1", port), Handler)
        self.scanner.watch()

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(15)
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_close(self):
        with self.project_lock:
            for event in self.region_jobs.values():
                event.set()
        self.scanner.close()
        self.changes.close()
        self.streets.close()
        self.borders.close()
        self.tiles.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = "BankTasvir"
    sys_version = ""

    def log_message(self, *args):
        pass

    def send(self, body, mime, status=200, cache=False, compressed=False, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "private, max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        # Apply the same browser boundary to exports, tiles and errors as to the UI.
        self.send_header("X-DNS-Prefetch-Control", "off")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "geolocation=(), camera=(), microphone=()")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                         "object-src 'none'; form-action 'none'")
        super().end_headers()

    def json(self, data, status=200):
        self.send(json.dumps(data, ensure_ascii=False, allow_nan=False).encode(), "application/json", status)

    def do_GET(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError, shapely.errors.GEOSException) as exc:
            self.json({"error": str(exc)}, 400)
        except (OSError, sqlite3.Error, RasterioError):
            self.json({"error": "خواندن داده‌ها ممکن نشد. دسترسی به فایل را بررسی کنید."}, 500)

    do_POST = do_GET

    def dispatch(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        if (len(self.headers.get_all("Host", [])) != 1 or host not in {f"127.0.0.1:{port}", f"localhost:{port}"}
                or any(origin != "http://" + host for origin in self.headers.get_all("Origin", []))
                or self.headers.get("Sec-Fetch-Site", "none") not in {"same-origin", "none"}
                or self.headers.get("Transfer-Encoding") is not None):
            return self.send_error(403)
        if not self.path.startswith("/") or len(self.path) > 16384 or "\\" in self.path:
            return self.send_error(400)
        parsed = urlsplit(self.path)
        path, params = parsed.path, dict(parse_qsl(parsed.query, max_num_fields=64))
        if self.command == "POST":
            if (len(self.headers.get_all("Content-Length", [])) != 1
                    or ("Origin" in self.headers and self.headers.get_content_type() != "application/json")):
                return self.send_error(400)
            length = int(self.headers["Content-Length"])
            limit = 2**20 if path in ("/api/project","/api/layouts","/api/ortho") else 65536
            if path == "/api/appearance":
                limit = 4096
            if path == "/api/projects":
                limit = 5 * 1024**2  # bounded JSON with an escaped UTF-8 manifest
            if self.headers.get("X-Bank-Tasvir") != "1":
                return self.send_error(403)
            if path == "/api/shape":
                if not 1 <= length <= 12 * 1024**2:
                    return self.json({"error": "حجم ورودی بیش از حد مجاز است."}, 413)
                if not self.server.shape_worker.acquire(blocking=False):
                    return self.json({"error": "خواندن لایهٔ دیگری در حال انجام است."}, 429)
                try:
                    collected = []
                    layer, polygon = shapes.read_layer(json.loads(self.rfile.read(length)), collected)
                    if polygon is not None:
                        layer["key"] = self.save_project(polygon)
                        with self.server.project_lock:
                            layers = self.server.layers
                            if len(layers) >= 6:
                                layers.pop(next(iter(layers)))
                            layers[layer["key"]] = collected[0]
                    return self.json(layer)
                finally:
                    self.server.shape_worker.release()
            if not 1 <= length <= limit:
                return self.send_error(403)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("درخواست نامعتبر است.")
            if path == "/api/appearance":
                from .atlas_dream import web_settings
                with catalog.connection(self.server.database) as db:
                    value = web_settings(db, body)
                return self.json(value)
            if path == "/api/projects":
                return self.json(self.server.scanner.project_manager.request(body))
            if path == "/api/processing":
                from . import provenance
                with self.server.previews.workers:
                    return self.json(provenance.request(self.server.database, body))
            if path == "/api/coordinates":
                from . import coordinates
                with self.server.previews.workers:
                    result = coordinates.convert(body)
                return self.json(result)
            if path == "/api/resolution":
                if "paths" in body:
                    raise ValueError("در مرورگر فقط شناسهٔ تصاویر فعال آرشیو مجاز است.")
                return self.json(self.server.scanner.resolution.request(body))
            if path == "/api/ortho":
                if "paths" in body or "dem_path" in body:
                    raise ValueError("در مرورگر فقط تصاویر فعال آرشیو مجازند.")
                if body.get("action") == "start" and not body.get("preview_job"):
                    raise ValueError("ابتدا پیش‌نمایش محصول را بررسی کنید.")
                return self.json(self.server.scanner.ortho.request(body))
            if path == "/api/batch":
                return self.json(self.server.scanner.batch.request(body))
            if path == "/api/maintenance":
                return self.json(self.server.scanner.maintenance.request(body))
            if path == "/api/layouts":
                from . import recovery
                with catalog.connection(self.server.database) as db:
                    result = recovery.layouts(db,"web",body)
                return self.json(result)
            if path in ("/api/calculator","/api/mosaic"):
                from . import calculator,mosaic
                with self.server.previews.workers, catalog.connection(self.server.database) as db:
                    if path == "/api/calculator":
                        data = calculator.inspect(db,body)
                    else:
                        data = mosaic.render(db,body,offline=self.server.scanner.snapshot()["offline"])
                return self.json(data)
            if path == "/api/landscape":
                from . import landscape
                with catalog.connection(self.server.database) as db, self.server.previews.workers:
                    return self.json(landscape.analyse(db,body))
            if path == "/api/cartography":
                from . import cartography as cart
                action = body["action"]
                with catalog.connection(self.server.database) as db:
                    if action == "measure":
                        return self.json(cart.measure(body["points"]))
                    if action == "bookmarks":
                        return self.json(cart.bookmarks(db))
                    if action == "bookmark":
                        with db:
                            result = cart.bookmark(db,body)
                        return self.json(result)
                    with self.server.previews.workers:
                        if action == "render":
                            return self.json(cart.render(db,body))
                        if action in ("layout", "export"):
                            from .provenance import Receipt
                            from hashlib import sha256
                            fmt = "html" if action == "layout" else body["format"]
                            receipt = Receipt(self.server.database, "map", dict(body, format=fmt))
                            try:
                                data = cart.layout(db,body) if action == "layout" else cart.export(db,body)
                                mime = {"tif":"image/tiff","jpg":"image/jpeg","png":"image/png",
                                        "html":"text/html; charset=utf-8"}[fmt]
                            except Exception:
                                receipt.finish("failed")
                                raise
                            name = f"BankTasvir-map.{fmt}"
                            receipt.output(name, sha256(data).hexdigest())
                            # Browser download acceptance and disk location are unknowable here.
                            receipt.finish("generated")
                            return self.send(data, mime, attachment=name)
                raise ValueError("عملیات نقشه نامعتبر است.")
            return self.json(self.modify(path, body))

        if path == "/api/basemap":
            return self.json(self.server.basemap.info())
        if path.startswith("/basemap/"):
            tile = re.fullmatch(r"/basemap/([0-9a-f]{24})/(\d{1,2})/(\d{1,8})/(\d{1,8})\.png", path)
            if not tile:
                return self.send_error(404)
            key, z, x, y = tile.groups()
            return self.send(self.server.basemap.tile(key, int(z), int(x), int(y)), "image/png", cache=True)
        if path.startswith("/planet/"):
            _,_,key,z,x,y = path.split("/")
            tile = self.server.planet.tile(key,int(z),int(x),int(y))
            if tile is None:
                return self.send(b"","application/octet-stream",204)
            return self.send(tile,"application/vnd.mapbox-vector-tile",cache=True)
        if path == "/streets":
            return self.json(dict(maps=self.server.streets.maps,errors=self.server.streets.errors,planet=self.server.planet.info()))
        if path.startswith("/streets/"):
            _,_,key,name = path.split("/",3)
            return self.send(self.server.streets.tile(key,name), "application/json", cache=True)
        if path.startswith("/atlas/"):
            # Index lookups only. No catalog connection or source TIFF access.
            name = path.removeprefix("/atlas/")
            tiles = self.server.borders if name.startswith("b/") else self.server.tiles
            if name not in tiles.NameToInfo:
                return self.send_error(404)
            is_json = name.endswith(".json")
            return self.send(tiles.read(name), "application/json" if is_json else "image/webp",
                             cache=True, compressed=is_json)
        if path == "/api/maintenance":
            return self.json(self.server.scanner.maintenance.state())
        if path == "/api/layouts":
            from . import recovery
            with catalog.connection(self.server.database) as db:
                return self.json(recovery.layouts(db,"web"))
        if path == "/api/status":
            return self.json({**self.server.scanner.snapshot(), "windows": os.name == "nt"})
        if path.startswith("/api/"):
            with catalog.connection(self.server.database) as db:
                if path == "/api/board":
                    return self.json([item for item in studio.board(db) if item["available"]])
                if path == "/api/studio":
                    db.execute("BEGIN")
                    if params.get("brief")=="1":
                        rows = db.execute("SELECT id,name FROM smart_sets ORDER BY name")
                        return self.json(dict(board=studio.board(db), collections=list(map(dict,rows))))
                    return self.json(studio.state(db,self.server.scanner))
                if path == "/api/report":
                    with self.server.previews.workers:
                        return self.send(studio.report(db),"text/html; charset=utf-8",
                                         attachment="BankTasvir-report.html")
                if path == "/api/globe":
                    from . import globe
                    row = get_image(db,int(params["id"])) if params.get("id") else None
                    dem = get_image(db,int(params["dem"])) if params.get("dem") else None
                    with self.server.previews.workers:
                        return self.send(globe.frame(self.server.basemap,params,row,dem),"image/png")
                if path == "/api/district":
                    return self.json(districts.project(db, int(params["id"])))
                if path == "/api/quality":
                    db.execute("BEGIN")
                    key = params.get("project")
                    if key:
                        districts.resolve(db, key)
                    return self.json(facets.counts(db, int(key.split(":")[1]) if key else None))
                if path == "/api/summary":
                    return self.json(catalog.summary(db, params.get("demo") == "1"))
                params.pop("_selected", None)
                if path in {"/api/images", "/api/map", "/api/export", "/api/gaps"}:
                    if params.get("project","").startswith("district:"):
                        db.execute("BEGIN")
                        region = districts.resolve(db, params["project"])
                    else:
                        region = self.region(params)
                    if path == "/api/gaps":
                        if region is None or analysis.area(region) <= 0:
                            raise ValueError("ابتدا محدوده‌ای با مساحت مثبت انتخاب کنید.")
                        matches = catalog.candidates(db, params, region)
                        return self.json(analysis.gaps(matches, region, params["since"], params["metres"]))
                    if region is not None:
                        viewport = params.get("viewport") if path == "/api/map" else None
                        catalog.select_area(db, params, region, viewport=viewport)
                if path == "/api/images":
                    return self.json(catalog.results(db, params))
                if path == "/api/map":
                    return self.json(catalog.markers(db, params))
                if path == "/api/export":
                    return self.export(db, params)
                if path in {"/api/originals", "/api/original"}:
                    row = get_image(db, int(params["id"]))
                    if row["sample"] is not None:
                        return self.send_error(404)
                    with self.server.previews.workers:
                        if path == "/api/original":
                            return self.send(originals.browser_image(row, params["v"]), "image/png")
                        files = originals.choices(db, row, web=True)
                        for entry in files:
                            archive_index.decorate(db, entry["photo"])
                        return self.json(originals.decide(files, int(params.get("mb", originals.DEFAULT_MB))))
                if path in {"/api/item", "/api/preview"}:
                    row = get_image(db, params["id"])
                    if path == "/api/item":
                        return self.json(archive_index.decorate(db,row))
                    if row["sample"] is not None:
                        return self.send_error(404)
                    jpeg = self.server.previews.get(row, params.get("large") == "1")
                    return self.send(jpeg, "image/jpeg")
            return self.send_error(404)

        if path == "/favicon.ico":
            return self.send(b"", "image/x-icon", status=204, cache=True)
        if path.startswith("/data/") and path[6:] in ASSETS:
            file = DATA / path[6:]
        elif path in {"/", "/index.html"}:
            file = WEB / "index.html"
        elif re.fullmatch(r"/assets/[a-zA-Z0-9_-]+\.(js|css|woff2?|svg|png|webp|jpg)", path):
            file = WEB / path[1:]
        else:
            return self.send_error(404)
        try:
            file = regular_file(file)
        except (ValueError, OSError):
            return self.send_error(404)
        mime = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}.get(file.suffix)
        self.send(file.read_bytes(), mime or mimetypes.guess_type(file)[0] or "application/octet-stream",
                  cache=file.suffix != ".html")

    def region(self, params):
        if key := params.get("project"):
            if not isinstance(key, str):
                raise ValueError("شناسهٔ محدوده نامعتبر است.")
            if key.startswith("district:"):
                with catalog.connection(self.server.database) as db:
                    return districts.resolve(db, key)
            with self.server.project_lock:
                if key not in self.server.projects:
                    raise ValueError("محدودهٔ پروژه را دوباره وارد کنید.")
                return self.server.projects[key]
        if raw := params.get("bbox"):
            if not isinstance(raw, str):
                raise ValueError("محدوده نامعتبر است.")
            region = analysis.rectangle(*catalog.parse_bounds(raw))
            if region.area:  # A click on coincident markers is a point search.
                return region

    def save_project(self, region):
        key = secrets.token_hex(16)
        with self.server.project_lock:
            projects = self.server.projects
            if len(projects) >= 16:
                projects.pop(next(iter(projects)))
            projects[key] = region
        return key

    def measure(self, body, path):
        token = body.get("ticket")
        if not isinstance(token, str) or not 1 <= len(token) <= 64:
            raise ValueError("شناسهٔ سنجش نامعتبر است.")
        jobs = self.server.coverage_jobs
        with self.server.coverage_lock:
            if path.endswith("/cancel"):
                if token in jobs:
                    jobs[token].set()
                return {"cancelled": token in jobs}
            if token in jobs or len(jobs) >= 2:
                raise ValueError("دو سنجش هم‌زمان مجاز است. کمی بعد دوباره تلاش کنید.")
            event = jobs[token] = threading.Event()
        try:
            with catalog.connection(self.server.database) as db:
                budget = observations.Budget(event)
                if path == "/api/history":
                    return observations.history(db,body,budget)
                if path == "/api/scene":
                    return observations.scene(get_image(db,body["id"]),body,budget)
                if path == "/api/changes":
                    rows = [get_image(db,body[key]) for key in ("before","after")]
                    return self.server.changes.calculate(rows,body,event)
                if path == "/api/plan":
                    params = dict(parse_qsl(body["query"]))
                    return observations.plan_cover(db,params,self.region(params),body,budget)
                row = get_image(db, int(body["id"]))
            region = self.region(body)
            result = coverage.estimate(row, region, event)
            result["measured"] = int(time.time())
            with catalog.connection(self.server.database) as db:
                districts.remember(db, row, region, result)
            return result
        finally:
            with self.server.coverage_lock:
                jobs.pop(token, None)

    def manage_region(self, path, body):
        ticket = body.get("ticket")
        if not isinstance(ticket,str) or not 1 <= len(ticket) <= 64:
            raise ValueError("شناسهٔ درخواست نامعتبر است.")
        jobs = self.server.region_jobs
        with self.server.project_lock:
            if path.endswith("/cancel"):
                if ticket in jobs:
                    jobs[ticket].set()
                return {"cancelled": ticket in jobs}
            if jobs:
                raise ValueError("ذخیرهٔ محدودهٔ دیگری در حال انجام است.")
            stop = jobs[ticket] = threading.Event()
        try:
            region = self.region(body) if body.get("action") in ("create","reshape") else None
            with catalog.connection(self.server.database) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 500)
                result = districts.edit(db, body, region, stop)
                if stop.is_set():
                    raise ValueError("ذخیرهٔ محدوده متوقف شد.")
            self.server.scanner.notify()
            return result
        except sqlite3.OperationalError:
            if stop.is_set():
                raise ValueError("ذخیرهٔ محدوده متوقف شد.") from None
            raise
        finally:
            with self.server.project_lock:
                jobs.pop(ticket, None)

    def modify(self, path, body):
        if path == "/api/studio":
            with catalog.connection(self.server.database) as db:
                return studio.modify(db,self.server.scanner,body)
        if path in ("/api/regions","/api/regions/cancel"):
            return self.manage_region(path,body)
        if path == "/api/quality":
            with catalog.connection(self.server.database) as db:
                result = quality.configure(db,body.get("threshold"))
            self.server.scanner.notify()
            return result
        if path in {"/api/changes/start", "/api/changes/status", "/api/changes/cancel"}:
            token = body.get("ticket")
            if not isinstance(token,str) or not 1<=len(token)<=64:
                raise ValueError("شناسهٔ پردازش نامعتبر است.")
            jobs = self.server.changes
            if path.endswith("/cancel"):
                return jobs.cancel(token)
            if path.endswith("/status"):
                return jobs.status(token)
            with catalog.connection(self.server.database) as db:
                rows = [get_image(db,body[k]) for k in ("before","after")]
            return jobs.start(token,rows,body)
        if path in {"/api/coverage", "/api/coverage/cancel", "/api/history", "/api/scene", "/api/changes", "/api/plan"}:
            return self.measure(body,path)
        if path in ("/api/basemap", "/api/basemap/layers"):
            if not self.server.map_config.acquire(blocking=False):
                raise ValueError("تغییر نقشه در حال انجام است.")
            try:
                if path.endswith("/layers"):
                    return {"layers": self.server.basemap.tile_layers(body["path"])}
                return self.server.basemap.select(body["path"], body.get("bounds"), body.get("scheme", "auto"),
                                                  body.get("layer"), body.get("ecw_confirmed", False))
            finally:
                self.server.map_config.release()
        if path == "/api/basemap/choose":
            masks = ";".join("*" + suffix for suffix in sorted(FORMATS))
            return {"path": planet.choose("Offline maps\0" + masks + "\0\0")}
        if path == "/api/planet":
            return self.server.planet.select(body["path"])
        if path == "/api/planet/choose":
            return {"path":planet.choose()}
        if path == "/api/districts":
            with self.server.project_lock:
                layer = self.server.layers.get(body.get("key"))
            if layer is None:
                raise ValueError("لایه دیگر در حافظه نیست. شیپ‌فایل را دوباره وارد کنید.")
            with catalog.connection(self.server.database) as db:
                return districts.create(db, layer, body)
        if path == "/api/project":
            region = analysis.project(body)
            return dict(key=self.save_project(region), geometry=shapely.geometry.mapping(region))
        if path == "/api/compare":
            with catalog.connection(self.server.database) as db:
                rows = [get_image(db, int(body[key])) for key in ("before", "after")]
            with self.server.previews.workers:
                try:
                    return compare(rows, body)
                except (OSError, RasterioError) as exc:
                    raise ValueError("خواندن تصاویر ممکن نشد. اتصال درایو و فایل‌ها را بررسی کنید.") from exc
        scanner = self.server.scanner
        if path == "/api/choose":
            return {"path": choose_directory()}
        if path in ("/api/archive", "/api/reveal"):
            from . import archive_actions
            if path == "/api/reveal" and set(body) == {"id"}:
                return archive_actions.request(scanner, {"action":"reveal", "id":body["id"]})
            if path == "/api/archive" and body.get("action") in ("report", "hide", "restore"):
                return archive_actions.request(scanner, body)
            raise ValueError("عملیات آرشیو مجاز نیست.")
        if path == "/api/sources":
            if "action" in body:
                if body["action"] != "remove" or set(body) != {"action","id","confirmed"}:
                    raise ValueError("عملیات پوشه معتبر نیست.")
                return scanner.remove_source(body["id"], confirmed=body["confirmed"])
            if "paths" in body:
                return scanner.connect_many(body["paths"])
            return scanner.enable(body.get("id"),body.get("enabled"))
        if path == "/api/scan":
            scanner.start(body["path"].strip().strip('"'))
            return scanner.snapshot()
        if path == "/api/cancel":
            scanner.stop.set()
            return scanner.snapshot()
        with catalog.connection(self.server.database) as db:
            image_id = int(body["id"])
            row = get_image(db, image_id)
            if path == "/api/favorite":
                db.execute("UPDATE images SET favorite=? WHERE id=?", (int(bool(body["favorite"])), image_id))
            else:
                raise ValueError("عملیات نامعتبر است.")
            return archive_index.decorate(db,get_image(db, image_id))

    def export(self, db, params):
        where, values = catalog.criteria(params)
        if params.get("view") == "hidden":
            raise ValueError("برای خروجی ابتدا تصویر را بازگردانید.")
        rows = db.execute(f"SELECT {','.join(EXPORT_FIELDS)},sample,{facets.MAP_OK} AS mappable FROM images WHERE {where}", values)
        spatial = params.get("format") == "geojson"
        suffix = "geojson" if spatial else "csv"
        self.send_response(200)
        self.send_header("Content-Type", "application/geo+json" if spatial else "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="BankTasvir.{suffix}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        if spatial:
            buffer.write('{"type":"FeatureCollection","features":[')
        else:
            buffer.write("\ufeff")
            writer.writerow(EXPORT_FIELDS)
        for i, row in enumerate(rows):
            if spatial:
                if i:
                    buffer.write(",")
                json.dump({"type": "Feature", "geometry": geometry(row), "properties": {k:row[k] for k in EXPORT_FIELDS}},
                          buffer, ensure_ascii=False, allow_nan=False)
            else:
                writer.writerow("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                                else v for v in (row[k] for k in EXPORT_FIELDS))
            if buffer.tell() > 65536:
                self.wfile.write(buffer.getvalue().encode())
                buffer.seek(0)
                buffer.truncate()
        if spatial:
            buffer.write("]}")
        self.wfile.write(buffer.getvalue().encode())
