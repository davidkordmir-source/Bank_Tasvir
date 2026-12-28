"""Exercise upgrades using Python sources from three trusted, extracted packages.

From a test venv, pass the BankTasvir directories for 0.20.0, 1.2.4 r2 and
1.2.5 in order. Each Qt window runs in a separate process sharing a
temporary test profile. No installed catalog is used.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


def check_state(db, legacy):
    assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert db.execute("SELECT COUNT(*) FROM images WHERE root_id>0").fetchone()[0] == 1
    assert [r[0] for r in db.execute("SELECT name FROM smart_sets")] == ["مجموعهٔ قبلی"]
    card, = db.execute("SELECT note,marks FROM board")
    assert card["note"] == "یادداشت قدیمی"
    assert json.loads(card["marks"]) == [{"x": .5, "y": .3, "text": "نمونه"}]
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    added = {"work_projects", "processing_runs"}
    if legacy:
        assert names.isdisjoint(added)
    else:
        assert added <= names
        assert db.execute("SELECT COUNT(*) FROM processing_runs").fetchone()[0] == 0


def exercise(base, step):
    # Load the program being tested before importing any of the test helpers.
    sys.path[:0] = [str(Path.cwd()), str(Path(__file__).resolve().parent)]
    from bank import __version__, catalog, desktop, recovery, studio
    from PySide6.QtWidgets import QApplication
    from resolution_fixtures import fields, digest

    assert Path(desktop.__file__).resolve() == Path.cwd() / "bank" / "desktop.py"
    assert __version__ == ("0.20.0", "1.2.4", "1.2.5", "1.2.4", "1.2.5", "0.20.0")[step]
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    desktop.style(app)

    def ready(check):
        deadline = time.monotonic() + 40
        while not check():
            if time.monotonic() >= deadline:
                raise TimeoutError("Qt operation did not finish")
            app.processEvents()
            time.sleep(.015)
        app.processEvents()

    profile = base / ("recovered" if step == 5 else "active")
    picture = base / "images" / "نمونه.tif"
    if step == 0:
        profile.mkdir()
        picture.parent.mkdir()
        fields(picture)
        (base / "before").write_text(digest(picture))
    original = (base / "before").read_text()
    with patch("socket.socket.connect", side_effect=AssertionError("network")) as net:
        w = desktop.Window(profile)
        try:
            w.show()
            if step == 0:
                w.scan(str(picture.parent))
                w.set_theme("ice")
                w.reduce_motion(True)
            ready(lambda: w.map.base and len(w.items) == 1 and not w.poll.isActive())
            if step != 5:
                assert w.settings.value("theme") == "ice" and w.map.reduced_motion
            with catalog.connection(w.db) as db:
                if step == 0:
                    item = db.execute("SELECT id FROM images WHERE root_id>0").fetchone()[0]
                    studio.modify(db, w.scanner, dict(action="save", name="مجموعهٔ قبلی"))
                    studio.modify(db, w.scanner, dict(action="pin", id=item))
                    studio.modify(db, w.scanner, dict(action="note", id=item, note="یادداشت قدیمی",
                                                     marks=[dict(x=.5, y=.3, text="نمونه")]))
                check_state(db, step in (0, 5))
            if step in (1, 2, 3, 4):
                if step == 2:
                    w.set_theme("ocean")
                if step in (2, 4):
                    assert w.theme.key == "ocean"
                previous, = w.scanner.maintenance.state()["backups"]
                if step == 1:
                    (base / "backup").write_text(previous["id"])
                    restored = base / "recovered"
                    restored.mkdir()
                    recovery.unpack(profile / "Backups", previous["id"], restored / "catalog.sqlite")
                    with catalog.connection(restored / "catalog.sqlite") as db:
                        check_state(db, True)
                else:
                    assert previous["id"] == (base / "backup").read_text()
                w.projects_btn.click()
                ready(lambda: w.projects_dialog and not w.projects_dialog.busy)
                p = w.projects_dialog
                if step == 1:
                    p.title.setText("پروژهٔ ارتقا")
                    p.side.setCurrentIndex(1)
                    p.current_btn.click()
                    assert p.items.count() == 1
                    p.layer.click()
                    p.save_btn.click()
                    ready(lambda: not p.busy)
                    assert p.document and p.document.get("revision") == 1, p.status.text()
                else:
                    assert p.projects.count() == 1
                    p.projects.setCurrentRow(0)
                    p.open_btn.click()
                    ready(lambda: not p.busy)
                    assert p.title.text() == "پروژهٔ ارتقا" and p.layer.isChecked()
                p.side.setCurrentIndex(2)
                p.verify_btn.click()
                ready(lambda: not p.busy)
                assert p.current()["state"] == "verified" and p.current()["sha256"] == original
                p.close()
                with catalog.connection(w.db) as db:
                    check_state(db, False)
        finally:
            if getattr(w, "projects_dialog", None):
                w.projects_dialog.dirty = False
            w.close()
            app.processEvents()
        net.assert_not_called()
    assert digest(picture) == original
    print("PASS Qt", __version__, "recovered" if step == 5 else "active", "catalog, smart set, board, marks and TIFF")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("legacy", "projects", "dream"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PROJ_NETWORK="OFF", BANK_SOFTWARE="1")
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    with tempfile.TemporaryDirectory() as tmp:
        order = args.legacy, args.projects, args.dream, args.projects, args.dream, args.legacy
        for index, root in enumerate(order):
            subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--exercise", tmp,
                            str(index)], cwd=root.resolve(), env=env, timeout=100, check=True)
    print("PASS 0.20.0 -> 1.2.4 r2 -> 1.2.5 -> 1.2.4 r2 -> 1.2.5, ocean theme and 0.20.0 recovery")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--exercise":
        exercise(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        main()
