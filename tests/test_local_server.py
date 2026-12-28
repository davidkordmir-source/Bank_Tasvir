"""Regression tests for the offline browser boundary and local profile."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from bank import catalog
from bank.server import LocalServer


class LocalBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.server = LocalServer(Path(tmp.name), 0)
        cls.addClassCleanup(cls.server.server_close)
        thread = threading.Thread(target=cls.server.serve_forever)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, url="/api/basemap", body=None, **headers):
        conn = HTTPConnection(*self.server.server_address, timeout=10)
        try:
            conn.request("GET" if body is None else "POST", url, body, headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_loopback_headers_and_no_exposed_assets(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, headers, data = self.request()
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)["available"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(headers["Cache-Control"], "no-store")
        for rule in ("connect-src 'self'", "default-src 'none'", "frame-ancestors 'none'", "script-src 'self'"):
            self.assertIn(rule, headers["Content-Security-Policy"])
        for path in ("/data/satellite.tif", "/data/../server.py", "/assets/../main.py",
                     "/assets/%2e%2e/catalog.sqlite", "/catalog.sqlite", "/basemap/badkey/0/0/0.png"):
            self.assertEqual(self.request(path)[0], 404)

    def test_cross_site_and_mutation_limits(self):
        for headers in ({"Host": "external.invalid"}, {"Origin": "https://external.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Transfer-Encoding": "chunked"}):
            self.assertEqual(self.request(**headers)[0], 403)
        self.assertEqual(self.request(body="{}")[0], 403)
        ok = {"X-Bank-Tasvir": "1", "Origin": f"http://127.0.0.1:{self.server.server_port}"}
        self.assertEqual(self.request(body="{}", **ok)[0], 400)
        ok["Content-Type"] = "application/json"
        self.assertEqual(self.request(body="0"*65537, **ok)[0], 403)
        self.assertEqual(self.request(body='{"path":"https://external.invalid/map.png"}', **ok)[0], 400)
        self.assertEqual(self.request(body='{"path":""}', **ok)[0], 200)

    def test_ortho_loopback_accepts_only_catalog_references(self):
        url = "/api/ortho"
        headers = {"X-Bank-Tasvir":"1","Content-Type":"application/json"}
        status = json.dumps({"action":"status"})
        self.assertEqual(self.request(url,status)[0],403)
        self.assertEqual(self.request(url,status,Origin="https://example.invalid",**headers)[0],403)
        for field in ("paths","dem_path"):
            data = json.dumps({"action":"start",field:"/tmp/unknown.tif"})
            self.assertEqual(self.request(url,data,**headers)[0],400)
        code,h,reply = self.request(url,status,**headers)
        self.assertEqual(code,200)
        self.assertEqual(h["Cache-Control"],"no-store")
        self.assertEqual(json.loads(reply)["phase"],"idle")

    def test_appearance_requires_local_bounded_json(self):
        path = "/api/appearance"
        get = json.dumps({"action":"get"})
        headers = {"X-Bank-Tasvir":"1","Content-Type":"application/json"}
        self.assertNotEqual(self.request(path)[0], 200)
        self.assertEqual(self.request(path, get)[0], 403)
        self.assertEqual(self.request(path, get, Origin="https://external.invalid", **headers)[0], 403)
        self.assertEqual(self.request(path, " "*4097, **headers)[0], 403)
        self.assertEqual(self.request(path, "[]", **headers)[0], 400)
        code, h, raw = self.request(path, get, **headers)
        self.assertEqual(code, 200)
        self.assertEqual(h["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", h)
        clean = json.loads(raw)
        self.assertEqual(set(clean), {"version","theme","reduced","economy","keys"})
        self.assertNotIn(str(self.server.database),raw.decode())
        def save(**changes):
            return self.request(path, json.dumps(dict(action="save",value={**clean,**changes})), **headers)
        self.assertEqual(save(theme="ocean",keys={"projects":"Alt+Y"})[0],200)
        for changes in ({"theme":"https://external.invalid/style"}, {"keys":{"projects":"Alt+M"}},
                        {"keys":{"projects":"&external"}}, {"path":"/tmp/test"}):
            self.assertEqual(save(**changes)[0],400)
        result = json.loads(self.request(path, get, **headers)[2])
        self.assertEqual(result["theme"], "ocean")
        self.assertEqual(result["keys"], {"projects":"Alt+Y"})

    def test_local_coordinate_entry(self):
        headers = {"X-Bank-Tasvir":"1","Content-Type":"application/json",
                   "Origin":f"http://127.0.0.1:{self.server.server_port}"}
        path = "/api/coordinates"
        body = json.dumps(dict(text="۳۹N ۵۰۰۰۰۰ ۰",format="utm",order="auto"))
        self.assertEqual(self.request(path,body,**{**headers,"Origin":"https://external.invalid"})[0],403)
        self.assertEqual(self.request(path,body)[0],403)
        status,h,result = self.request(path,body,**headers)
        self.assertEqual(status,200,result)
        self.assertEqual(h["Cache-Control"],"no-store")
        self.assertAlmostEqual(json.loads(result)["lon"],51,places=6)
        self.assertAlmostEqual(json.loads(result)["lat"],0,places=6)
        for text in ("12 34","EPSG:4326 1 2","https://external.invalid/grid","0"*32000):
            self.assertEqual(self.request(path,json.dumps(dict(text=text,order="auto")),**headers)[0],400)

    def test_linked_catalog_and_preview_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "target"
            path.write_bytes(b"unchanged")
            link = Path(tmp) / "catalog.sqlite"
            try:
                link.symlink_to(path)
            except OSError:
                self.skipTest("symlinks not permitted")
            with self.assertRaises(ValueError), catalog.connection(link):
                pass
            cache = self.server.previews.cache / "0"
            cache.mkdir()
            (cache / "1.jpg").symlink_to(path)
            with self.assertRaises(ValueError):
                self.server.previews.get(dict(id=1, mtime=path.stat().st_mtime_ns), False)
            self.assertEqual(path.read_bytes(), b"unchanged")
