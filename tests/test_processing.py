"""Receipts from the real production services, projects, and HTTP boundary."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from bank import __version__, catalog, provenance, recovery, server
from bank.native_cartography import save_map
from resolution_fixtures import fields, digest
from test_projects import profile, index, ref


class ProcessingTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.base/"private"
        self.folder.mkdir()
        self.path = fields(self.folder/"آزمون.tif")
        self.before = digest(self.path)
        self.scanner = profile(self.base/"data")
        self.addCleanup(self.scanner.close)
        self.database = self.scanner.database
        index(self.scanner, self.folder)
        self.project = self.scanner.project_manager.request
        self.image = self.project(dict(action="choices"))["items"][0]["image"]
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))

    def tearDown(self):
        self.assertEqual(self.before, digest(self.path))

    def history(self, action="list", **kwargs):
        return provenance.request(self.database, dict(action=action, **kwargs))

    def submit(self, service, action, expected="done", **fields):
        service.request(dict(action=action, **fields))
        service.worker.join(15)
        result = service.request(dict(action="status"))
        self.assertEqual(result["phase"], expected, result)
        return result

    def resolution(self):
        service = self.scanner.resolution
        body = dict(ids=[self.image], mode="science", scale=2, output="tif", focus=[25, 45], bands=[3, 2, 1])
        preview = self.submit(service, "preview", **body)
        self.assertFalse(self.history()["runs"])
        result = self.submit(service, "start", preview_job=preview["job"], **body)
        return Path(result["result"]["path"])

    def test_hashes_parent_history_settings_and_modified_output(self):
        folder = self.resolution()
        entry, = self.history(image=self.image)["runs"]
        self.assertEqual(entry["version"], __version__)
        self.assertFalse(self.history(image=self.image+1)["runs"])
        data = self.history("detail", id=entry["id"], verify=True)
        self.assertEqual(data["inputs"][0]["sha256"], self.before)
        self.assertEqual(data["metrics"]["effective_resolution"], None)
        self.assertIn("تقریبی", data["text"])
        self.assertIn("نامعلوم", data["text"])
        self.assertNotIn(str(self.base), json.dumps(data, ensure_ascii=False))
        self.assertEqual({f["name"]:f["sha256"] for f in data["outputs"]},
                         {p.name:digest(p) for p in folder.iterdir()})
        self.assertTrue(all(f["state"] == "هش تأیید شد" for f in data["outputs"]))
        with self.assertRaises(ValueError):
            self.history("recipe", id=entry["id"])
        recipe = self.history("recipe", id=entry["id"], confirmed=True)
        self.assertEqual(recipe["settings"]["focus"], [25, 45])
        self.assertEqual(recipe["settings"]["bands"], [3, 2, 1])
        self.assertFalse({"ids","paths","action","preview_job","scene_confirmed"} & recipe["settings"].keys())
        self.assertEqual(len(list(folder.parent.iterdir())), 1)
        ortho = self.submit(self.scanner.ortho, "start", mode="ortho", paths=[str(folder/"resolution.tif")],
                            method="bilinear", ortho_confirmed=True)
        latest = self.history()["runs"][0]
        self.assertEqual(latest["tool"], "ortho")
        other = self.history("detail", id=latest["id"])
        self.assertEqual(other["parents"][0]["id"], entry["id"])
        self.assertNotIn(str(self.base), json.dumps(other))
        self.assertEqual(other["outputs"][0]["sha256"], ortho["result"]["output_sha256"])
        (folder/"before.png").write_bytes(b"synthetic change")
        (folder/"after.png").unlink()
        status = self.history("detail", id=entry["id"], verify=True)
        states = {v["name"]:v["state"] for v in status["outputs"]}
        self.assertEqual(states["before.png"], "محتوا تغییر کرده")
        self.assertEqual(states["after.png"], "در دسترس نیست")

    def test_project_output_identity_and_export(self):
        folder = self.resolution()
        entry, = self.history()["runs"]
        saved = self.project(dict(action="save", title="محصول", items=[dict(image=self.image)],
                                  outputs=[dict(run=entry["id"])]))
        copied = self.project(dict(action="transfer", **ref(saved), include=True, confirmed=True))
        package = self.database.parent/copied["folder"]
        self.assertEqual(copied["references"], 1)
        self.assertEqual(copied["copied"], 4)
        self.assertFalse(list(package.rglob("report.json")))
        self.assertEqual(digest(next(package.rglob("resolution.tif"))), digest(folder/"resolution.tif"))
        raw = (package/"project.btproject").read_text()
        self.assertNotIn(str(self.base), raw)
        self.assertNotIn(entry["id"], raw)
        self.assertNotIn(folder.name, raw)
        preview = self.project(dict(action="preview", content=raw))
        imported = self.project(dict(action="import", ticket=preview["ticket"], confirmed=True))
        output, = imported["outputs"]
        self.assertIsNone(output["run"])
        self.assertEqual(output["inputs"], [self.before])
        self.assertEqual(output["settings"]["scale"], 2)
        self.assertEqual(len(self.history()["runs"]), 1)

    def test_batch_clear_is_independent_and_no_implicit_replay(self):
        queue = self.scanner.batch
        queue.request(dict(action="start", ids=[self.image], format="json", formula="B1 + B2"))
        if thread := queue.thread:
            thread.join(10)
        job, = queue.request(dict(action="status"))["jobs"]
        self.assertEqual(job["phase"], "done")
        queue.request(dict(action="clear"))
        self.scanner.close()
        other = profile(self.database.parent)
        self.addCleanup(other.close)
        entry, = self.history()["runs"]
        details = self.history("detail", id=entry["id"])
        self.assertEqual(details["settings"]["formula"], "B1 + B2")
        self.assertEqual(details["inputs"][0]["sha256"], self.before)
        self.assertEqual(details["outputs"][0]["sha256"], digest(next(Path(job["output"]).glob("*.json"))))
        self.history("recipe", id=entry["id"], confirmed=True)
        self.assertIsNone(other.batch.thread)
        self.assertEqual(other.batch.request(dict(action="status"))["jobs"], [])
        self.assertEqual(len(self.history()["runs"]), 1)

    def test_failure_cancel_and_no_replay_of_confirmations(self):
        body = dict(mode="ortho", paths=[str(self.path)], method="nearest", ortho_confirmed=True)
        self.submit(self.scanner.ortho, "start", expected="failed", **dict(body, ortho_confirmed=False))
        with patch("bank.orthophoto.prepare", side_effect=InterruptedError):
            self.submit(self.scanner.ortho, "start", expected="cancelled", **body)
        entries = self.history()["runs"]
        self.assertEqual([x["phase"] for x in entries], ["cancelled", "failed"])
        for entry in entries:
            data = self.history("detail", id=entry["id"])
            self.assertFalse(data["outputs"])
            self.assertNotIn(str(self.base), json.dumps(data))
            self.assertNotIn("ortho_confirmed", data["settings"])
            self.assertIsNone(data["inputs"][0]["sha256"])
        self.assertFalse(self.scanner.ortho.folder.exists())

    def test_native_map_exports_do_not_overwrite(self):
        dest = self.base/"map.png"
        body = dict(layers=[dict(id=self.image)], format="png", width=512, crs="EPSG:4326")
        save_map(self.database, str(dest), body)
        with self.assertRaises(ValueError):
            save_map(self.database, str(dest), body)
        with self.assertRaises(ValueError):
            save_map(self.database, str(self.path), dict(body, format="tif"))
        item, = self.history()["runs"]
        data = self.history("detail", id=item["id"])
        self.assertEqual(data["outputs"][0]["sha256"], digest(dest))
        self.assertNotIn(str(self.base), json.dumps(data))

    def test_restored_receipts_and_printable_export(self):
        self.resolution()
        body = dict(layers=[dict(id=self.image)], format="html", width=512, crs="EPSG:4326")
        save_map(self.database, str(self.base/"sheet.html"), body)
        entry = self.history()["runs"][0]
        self.assertFalse(self.history("detail", id=entry["id"])["reusable"])
        with self.assertRaises(ValueError):
            self.history("recipe", id=entry["id"], confirmed=True)
        with catalog.connection(self.database) as db:
            recovery.verify(db, recovery.progress)
            raw = db.execute("SELECT record FROM processing_runs WHERE id=?", (entry["id"],)).fetchone()[0]
            for bad in (dict(folder="../bad"), dict(tool="unknown"), dict(metrics={"model":"/home/private"})):
                forged = dict(json.loads(raw), **bad)
                db.execute("UPDATE processing_runs SET record=? WHERE id=?", (json.dumps(forged),entry["id"]))
                with self.assertRaises(ValueError):
                    recovery.verify(db, recovery.progress)
            db.rollback()

    def test_keyset_pagination_and_defensive_recipe(self):
        for i in range(52):
            receipt = provenance.Receipt(self.database, "batch", dict(ids=[self.image], formula="B1", format="tif"))
            self.assertEqual(receipt.finish("failed"), "")
        first = self.history()
        second = self.history(before=first["before"])
        self.assertEqual((len(first["runs"]),len(second["runs"])), (50,2))
        self.assertTrue(first["runs"][-1]["seq"] > second["runs"][0]["seq"])
        entry = first["runs"][0]
        with catalog.connection(self.database) as db:
            data = json.loads(db.execute("SELECT record FROM processing_runs WHERE id=?", (entry["id"],)).fetchone()[0])
            data["settings"].update(formula="load('external')", ids=[42], action="start")
            db.execute("UPDATE processing_runs SET record=? WHERE id=?", (json.dumps(data), entry["id"]))
        with self.assertRaises(ValueError):
            self.history("recipe", id=entry["id"], confirmed=True)


class LoopbackTest(unittest.TestCase):
    def test_projects_and_history_require_local_origin_and_header(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = self.enterContext(server.LocalServer(folder, 0))
        thread = threading.Thread(target=app.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(app.shutdown)
        for endpoint in ("projects", "processing"):
            for headers, code in (({}, 403), ({"X-Bank-Tasvir":"1", "Origin":"https://external.invalid"}, 403),
                                  ({"X-Bank-Tasvir":"1"}, 200)):
                with self.subTest(endpoint=endpoint, code=code):
                    conn = HTTPConnection(*app.server_address, timeout=5)
                    try:
                        conn.request("POST", "/api/"+endpoint, '{"action":"list"}',
                                     {**headers, "Content-Type":"application/json"})
                        response = conn.getresponse()
                        self.assertEqual(response.status, code)
                        if code == 200:
                            self.assertEqual(response.headers["Cache-Control"], "no-store")
                            self.assertNotIn(str(folder), response.read().decode())
                    finally:
                        conn.close()
