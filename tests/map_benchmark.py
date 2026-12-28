"""Optional local map benchmark with 100,000 synthetic rows and no source TIFFs."""
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bank import catalog
from bank.server import LocalServer


def median_ms(request, repetitions):
    request()
    samples = []
    for _ in range(repetitions):
        start = time.perf_counter()
        request()
        samples.append((time.perf_counter()-start)*1000)
    return round(statistics.median(samples), 2)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory, LocalServer(Path(directory), 0) as server:
        def fetch(path):
            with urlopen(f"http://127.0.0.1:{server.server_port}/{path}", timeout=10) as response:
                return response.read()

        def tiles():
            return [fetch(tile) for tile in ("atlas/r/5/41/11.webp", "atlas/v/5/41/11.json")]

        def markers():
            return json.loads(fetch("api/map?step=10&viewport=-180,-90,180,90"))

        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            key = json.loads(fetch("streets"))["maps"][0]["id"]
            def street():
                level = 12
                x,y = int(224.4*2**level/180),int(56.68*2**level/180)
                return fetch(f"streets/{key}/{level}/{x}/{y}.json")

            sample = street()
            print("Empty catalog, Baghdad street tile HTTP median (ms):", median_ms(street,21))
            empty = tiles()
            print("Empty catalog, paired raster/vector tile HTTP median (ms):",median_ms(tiles, 21))
            with catalog.connection(server.database) as db:
                db.execute("INSERT INTO roots(id,path) VALUES (1,'synthetic')")
                db.executescript("""
                    WITH RECURSIVE seq(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM seq WHERE i<99999),
                    coords AS (SELECT i, (i%500)*0.72-179.64 x, (i/500)*0.9-89.55 y FROM seq)
                    INSERT INTO images (root_id, path, name, lon, lat, west, south, east, north, crs, geo_state, outline)
                SELECT 1, i||'.tif', i||'.tif', x,y,x-.01,y-.01,x+.01,y+.01,'EPSG:4326','native',
                printf('{"type":"Polygon","coordinates":[[[%f,%f],[%f,%f],[%f,%f],[%f,%f],[%f,%f]]]}',
                   x-.01,y-.01,x+.01,y-.01,x+.01,y+.01,x-.01,y+.01,x-.01,y-.01) FROM coords;
                """)
            assert empty == tiles()
            assert sample == street() and len(sample)>1000
            print("100k catalog, Baghdad street tile HTTP median (ms):", median_ms(street,21))
            assert sum(g["count"] for g in markers()) == 100000
            print("100k catalog, paired raster/vector tile HTTP median (ms):",median_ms(tiles, 21))
            print("100k catalog, world marker HTTP median (ms):",median_ms(markers, 5))
        finally:
            server.shutdown()
            worker.join()
