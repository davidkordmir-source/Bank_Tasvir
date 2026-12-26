"""Defensive checks on isolated local fixtures, without network access."""
import gzip
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from pmtiles.tile import Compression, TileType, deserialize_header, serialize_header
from pmtiles.writer import write
from rasterio.errors import RasterioError

from bank import analysis, catalog, geo, planet, safety, scan, shapes, streets
from test_catalog import make_tiff
from test_layers import archive, fixture, payload


class SafeImports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except OSError:
            self.skipTest("Symlinks not available on this filesystem")

    def test_invalid_paths_rejected_before_io(self):
        values = ["./scene.tif", "https://example.invalid/map.tif", "file:///tmp/map.tif",
                  "/vsizip/archive.zip/map.tif", "/./VSICURL/example.invalid/map.tif",
                  r"\\.\pipe\map.tif", r"\\host@SSL\DavWWWRoot\map.tif",
                  str(self.root / ".." / "scene.tif"), str(self.root / "map.tif:stream")]
        with patch.object(Path, "lstat", side_effect=AssertionError("unexpected path access")):
            for value in values:
                with self.subTest(path=value), self.assertRaises(ValueError):
                    safety.regular_file(value, allow_share=True)
            share = r"\\server\images\scene.tif"
            with self.assertRaises(ValueError):
                safety.local_path(share)
            if os.name == "nt":
                self.assertEqual(safety.local_path(share, allow_share=True), Path(share))

    def test_linked_files_parents_and_masks(self):
        folder = self.root / "originals"
        folder.mkdir()
        scene = folder / "scene.tif"
        make_tiff(scene, 51, 35)
        self.link(self.root / "alias", folder)
        self.link(folder / "link.tif", scene)
        self.link(folder / "scene.tif.msk", scene)
        files, warning = scan.inventory(self.root, threading.Event())
        self.assertEqual((list(files), warning), ([str(scene)], ""))
        with patch("rasterio.open", side_effect=AssertionError("unexpected GDAL access")):
            for path in (self.root / "alias" / scene.name, folder / "link.tif", scene):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    with safety.open_tiff(path, sidecars=True):
                        self.fail("unsafe path opened")

    def test_saved_root_replaced_by_link_retains_catalog(self):
        folder = self.root / "images"
        folder.mkdir()
        make_tiff(folder / "scene.tif", 51, 35, crs=None)
        database = self.root / "catalog.sqlite"
        with catalog.connection(database) as db:
            db.executescript(catalog.SCHEMA)
        scanner = scan.Scanner(database, None)
        self.addCleanup(scanner.close)
        scanner.start(folder)
        scanner.worker.join(10)
        self.assertEqual(scanner.snapshot()["phase"], "done")
        old = folder.rename(self.root / "old")
        replacement = self.root / "replacement"
        replacement.mkdir()
        self.link(folder, replacement)
        for _ in range(2):
            scanner.run(folder, 1, set())
        self.assertEqual(scanner.snapshot()["offline"], [str(folder)])
        with catalog.connection(database) as db:
            self.assertEqual(catalog.results(db, {})["count"], 1)
        self.assertTrue((old / "scene.tif").is_file())

    def test_only_gtiff_and_bounded_blocks(self):
        disguised = self.root / "not-a-tiff.tif"
        disguised.write_text('<VRTDataset rasterXSize="10" rasterYSize="10">'
                             '<VRTRasterBand dataType="Byte" band="1"/></VRTDataset>')
        self.assertNotIn("width", geo.image_metadata(disguised, None))
        path = self.root / "local.tif"
        make_tiff(path, 51, 35)
        Path(str(path) + ".ovr").write_text("unrecognized overview")
        with safety.open_tiff(path) as ds:
            self.assertEqual(ds.driver, "GTiff")
            self.assertEqual(ds.files, [str(path)])
            with self.assertRaises(ValueError):
                geo.read_pixels(ds, 1_000_000, 1_000_000)
        with self.assertRaises((ValueError, RasterioError, OSError)):
            with safety.open_tiff(path, sidecars=True):
                self.fail("unsupported companion accepted")
        with patch("bank.safety.BLOCK_LIMIT", 1), self.assertRaises(ValueError):
            with safety.open_tiff(path):
                self.fail("block limit ignored")

    def test_archive_ambiguity_entry_limits_and_special_files(self):
        files = fixture()
        for extra in ({"..\\side.txt": b""}, {"a": b"", "A": b""},
                      {"large": bytes(65536)}, {str(i): b"" for i in range(33)}):
            with self.assertRaises(ValueError):
                shapes.read_layer(payload({"shapes.zip": archive({**files, **extra})}))
        for kind in (stat.S_IFLNK, stat.S_IFIFO):
            info = ZipInfo("other.txt")
            info.external_attr = (kind | 0o600) << 16
            with self.assertRaises(ValueError):
                list(shapes.zip_members(archive({info: b"ignored"})))
        with self.assertRaises(ValueError):
            safety.check_zip_directory(io.BytesIO(archive(files)), 32, 1)

    def test_external_projection_and_geojson_limits(self):
        files = fixture()
        files["نقشه.prj"] = b'PARAMETERFILE["grid","grid.bin"]'
        with patch("bank.shapes.CRS") as crs, self.assertRaises(ValueError):
            shapes.read_layer(payload(files))
        crs.from_wkt.assert_not_called()
        with patch("bank.analysis.shape", side_effect=AssertionError("unexpected geometry allocation")):
            with self.assertRaises(ValueError):
                analysis.project(dict(type="Polygon", coordinates=[[[0, 0]]*60001]))

    def test_pmtiles_overlap_and_link_after_selection(self):
        path = self.root / "map.pmtiles"
        with write(path) as writer:
            writer.write_tile(0, gzip.compress(b"test"))
            writer.finalize(dict(tile_type=TileType.MVT, tile_compression=Compression.GZIP),
                            dict(name="Protomaps Basemap", version="4.0",
                                 vector_layers=[dict(id=k) for k in ("water", "places", "roads")]))
        data = path.read_bytes()
        header = deserialize_header(data[:127])
        header["tile_data_offset"] = header["metadata_offset"]
        path.write_bytes(serialize_header(header) + data[127:])
        with self.assertRaises(ValueError):
            planet.Archive(str(path))
        path.write_bytes(data)
        source = planet.Archive(str(path))
        moved = path.rename(self.root / "moved.pmtiles")
        self.link(path, moved)
        with self.assertRaises(ValueError):
            source.tile(0, 0, 0)

    def test_street_package_rejects_unsafe_entries_and_invalid_geometry(self):
        with ZipFile(geo.DATA / "baghdad.btmap") as original:
            meta = json.loads(original.read("map.json"))
        for name in ("unsafe", "malformed"):
            with ZipFile(self.root / (name + ".btmap"), "w") as package:
                package.writestr("map.json", json.dumps(meta))
                package.writestr("ODbL-1.0.txt", b"")
                package.writestr("8/10/10.json", b'[[1, "", [[1,2,3]]]]')
                if name == "unsafe":
                    package.writestr("../outside", b"")
        maps = streets.Streets(self.root, self.root, self.root / "none")
        self.addCleanup(maps.close)
        self.assertEqual((maps.errors, len(maps.maps)), (1, 1))
        with self.assertRaises(ValueError):
            maps.tile(maps.maps[0]["id"], "8/10/10.json")
