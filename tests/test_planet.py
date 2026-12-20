import gzip
import io
import tempfile
import unittest
from pathlib import Path

from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

from bank.planet import Archive, Planet, MAX_BLOCK, directory, inflate, read_at


class PlanetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/"نقشه محلی.pmtiles"
        self.create()

    def create(self, version="4.15.1", kind=TileType.MVT):
        with write(self.path) as source:
            source.write_tile(0,gzip.compress(b"overview"))
            source.write_tile(zxy_to_tileid(15,0,0),gzip.compress(b"first"))
            source.write_tile(zxy_to_tileid(15,32767,32767),gzip.compress(b"last"))
            source.finalize(dict(tile_type=kind,tile_compression=Compression.GZIP),
                            dict(name="Protomaps Basemap",version=version,
                                 vector_layers=[dict(id=k) for k in ("roads","water","places")]))

    def test_extract_edges_and_missing_tiles(self):
        archive = Archive(str(self.path))
        self.assertFalse(archive.full)
        self.assertEqual(archive.tile(15,0,0),b"first")
        self.assertEqual(archive.tile(15,32767,32767),b"last")
        self.assertIsNone(archive.tile(15,1,0))
        self.assertIsNone(archive.tile(16,0,0))
        for tile in [(15,32768,0),(0,0,-1),(-1,0,0),(21,0,0)]:
            with self.assertRaises(ValueError):
                archive.tile(*tile)

    def test_change_is_atomic_and_disconnect_persists(self):
        source = self.path.read_bytes()
        state = Planet(self.root)
        info = state.select(str(self.path))
        for value in ["https://example.org/map.pmtiles","//share/map.pmtiles",
                      "relative.pmtiles",str(self.root/"missing.pmtiles"),None]:
            with self.assertRaises(ValueError):
                state.select(value)
            self.assertEqual(state.info(),info)
        state = Planet(self.root)
        self.assertEqual(state.info(),info)
        self.assertEqual(state.tile(info["key"],0,0,0),b"overview")
        state.select("")
        with self.assertRaises(ValueError):
            state.tile(info["key"],0,0,0)
        self.assertNotIn("key",Planet(self.root).info())
        self.assertEqual(source,self.path.read_bytes())

    def test_missing_or_replaced_file(self):
        state = Planet(self.root)
        key = state.select(str(self.path))["key"]
        self.path.write_bytes(self.path.read_bytes()[:-5])
        with self.assertRaises(ValueError):
            state.tile(key,0,0,0)
        with self.assertRaises(ValueError):
            Archive(str(self.path))
        self.path.unlink()
        self.assertTrue(Planet(self.root).info()["error"])

    def test_incompatible_and_invalid_files(self):
        self.create(version="3.0.0")
        with self.assertRaises(ValueError):
            Archive(str(self.path))
        self.create(kind=TileType.PNG)
        with self.assertRaises(ValueError):
            Archive(str(self.path))
        self.path.write_bytes(b"0"*127)
        with self.assertRaises(ValueError):
            Archive(str(self.path))

    def test_limits(self):
        stream = io.BytesIO(b"abc")
        with self.assertRaises(ValueError):
            read_at(stream,1,MAX_BLOCK+1)
        self.assertEqual(stream.tell(),0)
        with self.assertRaises(ValueError):
            read_at(stream,1,3)
        with self.assertRaises(ValueError):
            inflate(gzip.compress(bytes(2048)),1024)
        with self.assertRaises(ValueError):
            directory(gzip.compress(b"\x02\x01"))
