"""Portable project and migration invariants with disposable archives."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import rasterio

from bank import catalog, project_file, projects, recovery, scan, studio
from resolution_fixtures import fields, digest
from test_mosaic import Atlas


def profile(folder):
    folder.mkdir(exist_ok=True)
    database = folder/"catalog.sqlite"
    catalog.initialize(database, Atlas())
    return scan.Scanner(database, Atlas())


def index(scanner, folder):
    scanner.start(folder)
    scanner.worker.join(10)
    assert scanner.snapshot()["phase"] == "done", scanner.snapshot()


def ref(project):
    return dict(id=project["id"], revision=project["revision"])


class FingerprintTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "هش.tif"
        self.path.write_bytes(b"synthetic raster bytes")
        self.before = digest(self.path)
        self.stop = threading.Event()
        info = self.path.stat()
        self.path_info = dict(st_dev=info.st_dev, st_ino=info.st_ino or 321, st_size=info.st_size,
                              st_mtime_ns=info.st_mtime_ns, st_ctime_ns=info.st_ctime_ns)
        self.open_info = dict(self.path_info, st_ctime_ns=info.st_ctime_ns + 49_602_800)

    def simulate(self, *, windows=True, path_change=None, handle_change=None, opened=None):
        fd = self.open_info if opened is None else opened
        path_stats = [SimpleNamespace(**entry) for entry in (self.path_info, self.path_info | (path_change or {}))]
        handle_stats = [SimpleNamespace(**entry) for entry in (fd, fd | (handle_change or {}))]
        with (patch.object(projects, "WINDOWS", windows),
              patch.object(Path, "stat", side_effect=path_stats),
              patch.object(projects.os, "fstat", side_effect=handle_stats)):
            return projects.read_hash(self.path, self.stop)

    def test_windows_path_and_handle_can_have_different_stable_ctimes(self):
        self.assertEqual(self.simulate(), self.before)
        with self.assertRaises(ValueError):
            self.simulate(windows=False)
        self.path_info["st_ino"] = self.open_info["st_ino"] = 0
        with self.assertRaises(ValueError):
            self.simulate()

    def test_reject_different_file_or_metadata_on_open(self):
        for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.simulate(opened=self.open_info | {key:self.open_info[key] + 1})

    def test_reject_path_or_handle_changed_during_hash(self):
        for key in self.path_info:
            with self.subTest(key=key, source="path"), self.assertRaises(ValueError):
                self.simulate(path_change={key:self.path_info[key] + 1})
            with self.subTest(key=key, source="handle"), self.assertRaises(ValueError):
                self.simulate(handle_change={key:self.open_info[key] + 1})
        self.assertEqual(digest(self.path), self.before)


class ProjectTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.base/"private folder"
        self.folder.mkdir()
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=False):
            self.first = fields(self.folder/"بهار.tif")
        self.unused = fields(self.folder/"unused.tif", invert=True)
        self.originals = {f:digest(f) for f in self.folder.iterdir()}
        self.scanner = profile(self.base/"profile")
        self.addCleanup(self.scanner.close)
        self.db = self.scanner.database
        index(self.scanner, self.folder)
        self.ask = self.scanner.project_manager.request
        self.choices = self.ask(dict(action="choices"))
        self.image = next(i["image"] for i in self.choices["items"] if i["name"] == self.first.name)
        self.layer = dict(label="لایه", group="گروه یک", hidden=False, opacity=0.25, brightness=12, contrast=90,
                          bands=[2, 1, 3])
        self.fields = dict(note="نخست", title="باغ", items=[dict(image=self.image, note="نمونه",
                           marks=[dict(x=0.2, y=0.5, text="نقطه")], layer=self.layer)])
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))

    def save(self):
        return self.ask(dict(action="save", **self.fields))

    def test_isolated_snapshot_reopen_stale_update(self):
        with catalog.connection(self.db) as db:
            studio.modify(db, self.scanner, dict(action="pin", id=self.image))
            studio.modify(db, self.scanner, dict(action="note", id=self.image, note="میز"))
            studio.modify(db, self.scanner, dict(action="save", name="مجموعهٔ یک", filters={"q":"بهار"}))
            recovery.layouts(db, "web", dict(layouts=[dict(name="آزمایش", config="{}")]))
        choices = self.ask(dict(action="choices", collection=1))
        self.assertEqual(len(choices["items"]), 1)
        self.assertEqual(choices["board"][0]["note"], "میز")
        project = self.save()
        self.assertEqual(project["items"][0]["sha256"], self.originals[self.first])
        self.scanner.close()
        other = profile(self.db.parent)
        self.addCleanup(other.close)
        ask = other.project_manager.request
        reopened = ask(dict(action="open", id=project["id"], verify=True))
        self.assertEqual(reopened["items"][0]["state"], "verified")
        self.assertEqual(reopened["items"][0]["layer"], self.layer)
        update = dict(action="save", **ref(project), title="تابستان", note="بعد", items=[{"key":project["items"][0]["key"]}])
        self.assertEqual(ask(update)["revision"], 2)
        with self.assertRaises(ValueError):
            ask(update)
        with catalog.connection(self.db) as db:
            self.assertEqual(studio.board(db)[0]["note"], "میز")
            self.assertEqual(db.execute("SELECT name FROM smart_sets").fetchone()[0], "مجموعهٔ یک")
            self.assertEqual(recovery.layouts(db,"web")["layouts"][0]["name"], "آزمایش")
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
        self.assertEqual(self.originals, {f:digest(f) for f in self.folder.iterdir()})

    def test_portable_selective_transfer_second_machine(self):
        project = self.save()
        args = dict(action="transfer", **ref(project), include=True)
        with self.assertRaises(ValueError):
            self.ask(args)
        bundle = self.ask(dict(args, confirmed=True))
        another = self.ask(dict(args, confirmed=True))
        self.assertNotEqual(bundle["folder"], another["folder"])
        package = self.db.parent/bundle["folder"]
        self.assertEqual(bundle["copied"], 1)
        raw = (package/"project.btproject").read_text()
        self.assertNotIn(str(self.folder), raw)
        self.assertNotIn(self.unused.name, raw)
        self.assertNotIn("file_key", raw)
        self.assertNotIn('"image":', raw)
        self.assertEqual(len(list(package.rglob("*.tif"))), 1)
        self.assertEqual(len(list(package.rglob("*.msk"))), 1)
        moved = self.base/"رایانه دوم"
        shutil.copytree(package, moved)
        scanner = profile(self.base/"other")
        self.addCleanup(scanner.close)
        ask = scanner.project_manager.request
        preview = ask(dict(action="preview", content=raw))
        self.assertEqual(ask(dict(action="list"))["projects"], [])
        self.assertEqual(preview["preview"]["title"], "باغ")
        confirm = dict(action="import", ticket=preview["ticket"])
        with self.assertRaises(ValueError):
            ask(confirm)
        imported = ask(dict(confirm, confirmed=True))
        self.assertNotEqual(imported["id"], project["id"])
        self.assertIsNone(imported["items"][0]["image"])
        with self.assertRaises(ValueError):
            ask(dict(confirm, confirmed=True))
        index(scanner, moved)
        proposal = ask(dict(action="suggest", **ref(imported)))
        self.assertEqual(proposal["matches"][0]["sha256"], self.originals[self.first])
        self.assertEqual(ask(dict(action="open", id=imported["id"]))["items"][0]["state"], "unlinked")
        link = dict(action="relink", ticket=proposal["ticket"])
        with self.assertRaises(ValueError):
            ask(link)
        attached = ask(dict(link, confirmed=True))
        self.assertEqual(attached["items"][0]["state"], "ready")
        self.assertEqual(attached["items"][0]["marks"][0]["text"], "نقطه")
        self.assertEqual(attached["note"], "نخست")
        self.assertEqual(attached["items"][0]["layer"], self.layer)
        self.assertEqual(ask(dict(action="open", id=attached["id"], verify=True))["items"][0]["state"], "verified")
        self.assertEqual(self.originals, {f:digest(f) for f in self.folder.iterdir()})

    def test_disconnected_missing_and_renamed(self):
        project = self.save()
        opened = dict(action="open", id=project["id"])
        self.scanner.enable(1, False)
        self.assertEqual(self.ask(opened)["items"][0]["state"], "offline")
        with self.assertRaises(ValueError):
            self.ask(dict(action="transfer", **ref(project), include=True, confirmed=True))
        self.scanner.enable(1, True)
        renamed = self.first.with_name("نام تازه.tif")
        self.first.rename(renamed)
        Path(str(self.first)+".msk").rename(Path(str(renamed)+".msk"))
        self.assertEqual(self.ask(opened)["items"][0]["state"], "missing")
        index(self.scanner, self.folder)
        self.assertIsNone(self.ask(opened)["items"][0]["image"])
        image = self.ask(dict(action="choices", q="تازه"))["items"][0]["image"]
        fields = dict(action="suggest", **ref(project), key=project["items"][0]["key"])
        wrong = self.ask(dict(action="choices", q="unused"))["items"][0]["image"]
        with self.assertRaises(ValueError):
            self.ask(dict(fields, image=wrong))
        preview = self.ask(dict(fields, image=image))
        Path(str(renamed)+".msk").unlink()
        with self.assertRaises(ValueError):
            self.ask(dict(action="relink", ticket=preview["ticket"], confirmed=True))
        self.assertEqual(self.ask(opened)["revision"], 1)
        self.assertEqual(digest(renamed), self.originals[self.first])

    def test_invalid_or_hostile_project_is_inert(self):
        project = self.save()
        raw = self.ask(dict(action="manifest", **ref(project)))["content"]
        doc = json.loads(raw)
        invalid = [raw.replace('"title":', '"title":"hidden","title":'), "[", "null", "x"*(project_file.LIMIT+1)]
        for field, value in (("version",2), ("title","https://external.invalid"), ("note",r"C:\Users\secret"),
                             ("note","/home/private/file"), ("note","folder=/home/user"), ("note","x=\\private\\leaf"), ("note","file:///tmp/b"), ("script","run"),
                             ("items",doc["items"]*257), ("settings",{"width":"inf"})):
            invalid.append(json.dumps(dict(doc, **{field:value})))
        for k, v in (("image",1), ("relative","../other.tif"), ("name",r"\\remote\file.tif"),
                     ("name","CON.tif"), ("sha256","?"), ("size",True), ("layer", dict(self.layer, opacity=float("nan"))),
                     ("layer",dict(self.layer,path="/private")), ("marks",[{"x":0,"y":1,"text":"https://external.invalid"}])):
            edited = deepcopy(doc)
            edited["items"][0][k] = v
            invalid.append(json.dumps(edited))
        with patch.object(projects, "stamped", side_effect=AssertionError("untrusted file read")):
            for n, content in enumerate(invalid):
                with self.subTest(n=n), self.assertRaises(ValueError):
                    self.ask(dict(action="preview", content=content))
        self.assertEqual(len(self.ask(dict(action="list"))["projects"]), 1)
        with self.assertRaises(ValueError):
            self.ask(dict(action="save", **self.fields, outputs=[{"run":"../../secret"}]))
        self.assertEqual(self.originals, {f:digest(f) for f in self.folder.iterdir()})

    def test_cancelled_and_failed_transfer_does_not_replace(self):
        project = self.save()
        blocked = self.db.parent/"Projects"
        blocked.symlink_to(self.folder, target_is_directory=True)
        args = dict(action="transfer", **ref(project), include=True, confirmed=True)
        with self.assertRaises(ValueError):
            self.ask(args)
        blocked.unlink()
        with patch.object(projects, "read_hash", side_effect=OSError("private directory")):
            with self.assertRaises(ValueError) as error:
                self.ask(args)
            self.assertNotIn("private", str(error.exception))
        self.assertEqual(list(blocked.iterdir()), [])
        stop = threading.Event()
        stop.set()
        with self.assertRaises(ValueError):
            self.ask(args, stop)
        self.assertEqual(list(blocked.iterdir()), [])
        self.assertEqual(self.originals, {f:digest(f) for f in self.folder.iterdir()})

    def test_stale_selection_companion_and_revision_guards(self):
        item = next(i for i in self.choices["items"] if i["image"] == self.image)
        selection = dict(image=self.image, stamp=item["stamp"])
        self.assertTrue(self.ask(dict(action="inspect", items=[selection]))["ready"])
        for action in ("inspect", "save"):
            with self.assertRaises(ValueError):
                self.ask(dict(action=action, title="آزمایش", items=[dict(selection, stamp="a"*64)]))
        project = self.save()
        for action in ("manifest", "transfer", "suggest"):
            with self.assertRaises(ValueError):
                self.ask(dict(action=action, id=project["id"], revision=None, confirmed=True))
        mask = Path(str(self.first)+".msk")
        mask.write_bytes(mask.read_bytes() + b"test")
        opened = self.ask(dict(action="open", id=project["id"]))
        self.assertEqual(opened["items"][0]["state"], "changed")
        with self.assertRaises(ValueError):
            self.ask(dict(action="inspect", **ref(project), items=[dict(selection, key=project["items"][0]["key"])]))
        self.assertEqual(digest(self.first), self.originals[self.first])

    def test_transfer_sibling_of_connected_root_and_catalog_validation(self):
        project = self.save()
        args = dict(action="transfer", **ref(project), confirmed=True, include=True)
        old = self.ask(args)
        bundle = self.db.parent/old["folder"]
        index(self.scanner, bundle/"Images")
        copy = self.ask(args)
        self.assertNotEqual(copy["folder"], old["folder"])
        with catalog.connection(self.db) as db:
            with patch.object(projects, "stamped", side_effect=AssertionError("restore opened a file")):
                recovery.verify(db, recovery.progress)
                db.execute("UPDATE work_projects SET bindings=?", (json.dumps({"bad":{"url":"file:///test"}}),))
                with self.assertRaises(ValueError):
                    recovery.verify(db, recovery.progress)

    def test_old_profile_guard_snapshot_and_restore(self):
        folder = self.base/"legacy"
        folder.mkdir()
        path = folder/"catalog.sqlite"
        with catalog.connection(path) as db:
            db.executescript(catalog.PREVIOUS_SCHEMA)
            db.execute("INSERT INTO smart_sets(name,filters) VALUES('پیشین','{}')")
            db.execute("INSERT INTO profile_state VALUES('generation','previous')")
        with patch.object(recovery, "snapshot", side_effect=OSError("disk full")), self.assertRaises(OSError):
            catalog.initialize(path, Atlas())
        with catalog.connection(path) as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_schema WHERE name='work_projects'").fetchone())
        scanner = profile(folder)
        self.addCleanup(scanner.close)
        backup, = scanner.maintenance.state()["backups"]
        old = folder/"last.sqlite"
        recovery.unpack(folder/"Backups", backup["id"], old)
        with catalog.connection(old) as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_schema WHERE name='work_projects'").fetchone())
            self.assertEqual(db.execute("SELECT name FROM smart_sets").fetchone()[0], "پیشین")
        p = scanner.project_manager.request(dict(action="save", title="نو", items=[]))
        catalog.initialize(path, Atlas())
        self.assertEqual(len(scanner.maintenance.state()["backups"]), 1)
        new = recovery.snapshot(path, folder/"Backups", "جدید")
        for entry, count in ((backup, 0), (new, 1)):
            scanner.maintenance.request(dict(action="restore", id=entry["id"], confirm=True))
            scanner.maintenance.thread.join(10)
            self.assertEqual(scanner.maintenance.state()["job"]["phase"], "done")
            scanner.close()
            scanner = profile(folder)
            self.addCleanup(scanner.close)
            self.assertEqual(len(scanner.project_manager.request(dict(action="list"))["projects"]), count)
        self.assertEqual(scanner.project_manager.request(dict(action="open", id=p["id"]))["title"], "نو")
