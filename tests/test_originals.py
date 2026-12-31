"""Archive file identity only. Ordinary synthetic pictures and an isolated file list."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
import warnings

from PIL import Image, PngImagePlugin
from rasterio.errors import NotGeoreferencedWarning

from bank import image_files, originals


class OriginalsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(warnings.catch_warnings())
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name).resolve()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE images(id INTEGER PRIMARY KEY, path TEXT UNIQUE, size, mtime, file_key,
                                root_id DEFAULT 1, hidden DEFAULT 0, absent DEFAULT 0, sample);
            CREATE TABLE paused_roots(root_id INTEGER PRIMARY KEY);
        """)

    def register(self, path):
        info = path.stat()
        cursor = self.db.execute("INSERT INTO images(path,size,mtime,file_key) VALUES(?,?,?,?)",
                                 (str(path), info.st_size, info.st_mtime_ns, f"{info.st_dev}:{info.st_ino}"))
        return dict(self.db.execute("SELECT * FROM images WHERE id=?", (cursor.lastrowid,)).fetchone())

    def save(self, name, size=(160, 120), **options):
        path = self.folder / name
        path.parent.mkdir(exist_ok=True)
        Image.new("RGB", size, "#1b3f7a").save(path, **options)
        return self.register(path)

    def resolve(self, row):
        return originals.decide(originals.choices(self.db, row))

    def test_reduced_tiff_flag_and_smaller_compressed_original(self):
        reduced = self.save("print.tif", (96, 72), tiffinfo={254: 1}, compression="raw")
        master = self.save("print_original.tiff", (512, 384), compression="tiff_deflate")
        self.assertLess(master["size"], reduced["size"])
        self.assertEqual(originals.inspect(reduced)[0]["role"], "preview")
        self.assertIsNone(originals.decide(originals.choices(None, reduced))["selected"])
        self.assertEqual(self.resolve(reduced)["selected"], master["id"])

    def test_exact_role_labels(self):
        for name, description, role in [
            ("card.tif", "  Original ", "original"),
            ("postcard.tif", "PREVIEW", "preview"),
            ("previewer.tif", "original painting", "unknown"),
            ("note_original.tif", "thumbnail", "conflict"),
        ]:
            with self.subTest(name=name):
                row = self.save(name, tiffinfo={270: description})
                item, _ = originals.inspect(row)
                self.assertEqual(item["role"], role)
                if role in ("preview", "conflict"):
                    self.assertIsNone(self.resolve(row)["selected"])

    def test_multiple_files_require_manual_choice(self):
        preview = self.save("card_preview.tif", (40, 30))
        first = self.save("card.png")
        second = self.save("card.jpg", (320, 240))
        result = self.resolve(preview)
        self.assertIsNone(result["selected"])
        self.assertEqual({f["photo"]["id"] for f in result["files"]}, {first["id"], second["id"], preview["id"]})
        self.assertTrue(result["reason"])

    def test_mismatched_dimensions_require_manual_choice(self):
        preview = self.save("poster_thumbnail.png", (64, 64))
        self.save("poster_original.jpg", (256, 128))
        self.assertIsNone(self.resolve(preview)["selected"])

    def test_decimal_limit_is_only_a_hint(self):
        # Synthetic byte counts exercise the exact boundary without writing large files.
        left = originals.inspect(self.save("a.png", (320, 240)))[0]
        right = originals.inspect(self.save("b.jpg"))[0]
        a, b = left["photo"], right["photo"]
        a["size"], b["size"] = 50_000_000, 50_000_001
        self.assertEqual(originals.decide([left])["selected"], a["id"])
        result = originals.decide([left, right])
        self.assertIsNone(result["selected"])
        self.assertEqual(result["files"], [right, left])
        self.assertEqual(originals.decide([left, right], mb=0)["files"], [left, right])
        for mb in (-1, 10001):
            with self.assertRaises(ValueError):
                originals.decide([left], mb=mb)

    def test_actual_format_and_dimensions_override_extension(self):
        for name, fmt in [("a.tif", "PNG"), ("b.png", "TIFF"), ("c.bin", "JPEG"),
                          ("d", "WEBP"), ("e.jpg", "BMP"), ("f.jpeg", "GIF")]:
            with self.subTest(fmt=fmt):
                row = self.save(name, (83, 57), format=fmt)
                self.assertTrue(image_files.candidate(row["path"]))
                item, _ = originals.inspect(row)
                self.assertNotIn("error", item)
                self.assertEqual(item["format"], fmt)
                self.assertEqual((item["photo"]["width"], item["photo"]["height"]), (83, 57))

    def test_changed_file_is_never_substituted(self):
        row = self.save("color.png")
        for field, value in [("mtime", row["mtime"] + 1), ("size", row["size"] + 1),
                             ("file_key", "0:0"), ("width", 999)]:
            with self.subTest(field=field):
                stale = dict(row, height=120, **{field: value})
                result = self.resolve(stale)
                self.assertIsNone(result["selected"])
                self.assertEqual(result["files"][0]["error"], image_files.CHANGED)

    def test_browser_cannot_reuse_another_version_or_preview(self):
        row = self.save("card_original.png")
        preview = self.save("card_preview.tif", (40, 30))
        with self.assertRaisesRegex(ValueError, "تغییر"):
            originals.browser_image(row, originals.version(preview))
        with self.assertRaisesRegex(ValueError, "پیش‌نمایش"):
            originals.browser_image(preview, originals.version(preview))
        with self.assertRaisesRegex(ValueError, "تغییر"):
            originals.browser_image(dict(row, seen=1234), originals.version(row))

    def test_sidecar_is_not_an_original(self):
        for name in ("blue.tif.ovr", "blue.tif.msk"):
            row = self.save(name, format="TIFF")
            self.assertFalse(image_files.candidate(row["path"]))
            self.assertIsNone(self.resolve(row)["selected"])

    def test_corrupt_tiff_is_not_a_picture(self):
        path = self.folder / "bad.tif"
        path.write_bytes(b"this is not an image")
        row = self.register(path)
        self.assertTrue(image_files.candidate(path))
        self.assertEqual(image_files.header(path), "")
        result = self.resolve(row)
        self.assertIsNone(result["selected"])
        self.assertEqual(result["files"][0]["error"], image_files.BAD_IMAGE)

    def test_hidden_absent_and_other_folders_are_isolated(self):
        row = self.save("page_preview.png", (40, 30))
        self.save("other/page_original.jpg")
        hidden = self.save("page_original.png")
        absent = self.save("page.bmp")
        self.db.execute("UPDATE images SET hidden=1 WHERE id=?", (hidden["id"],))
        self.db.execute("UPDATE images SET absent=1 WHERE id=?", (absent["id"],))
        self.assertEqual(len(self.resolve(row)["files"]), 1)
        self.assertIsNone(self.resolve(row)["selected"])
        master = self.save("page_original.jpg")
        self.assertEqual(self.resolve(row)["selected"], master["id"])
        self.db.execute("INSERT INTO paused_roots VALUES(1)")
        self.assertIsNone(self.resolve(row)["selected"])

    def test_conflicting_asset_ids_are_independent(self):
        rows = []
        for name, size, asset in [("item_preview.png", (40, 30), "one"), ("item_original.png", (160, 120), "two")]:
            tags = PngImagePlugin.PngInfo()
            tags.add_text("asset_id", asset)
            rows.append(self.save(name, size, pnginfo=tags))
        self.assertIsNone(self.resolve(rows[0])["selected"])
        self.assertEqual(len(self.resolve(rows[1])["files"]), 1)


if __name__ == "__main__":
    unittest.main()
