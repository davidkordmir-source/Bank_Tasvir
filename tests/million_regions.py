"""Reproducible offline catalogue benchmark. No TIFF generation, filesystem scan or raster I/O."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import shapely as shp

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bank import catalog, districts, facets, studio, scan


def benchmark(directory):
    path = directory / "million.sqlite"
    if path.exists():
        raise ValueError("Choose an empty benchmark directory")
    stats = {}

    def timed(key, operation):
        t = time.perf_counter()
        result = operation()
        stats[key] = round(time.perf_counter()-t, 6)
        print(key, stats[key], flush=True)
        return result

    with catalog.connection(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(catalog.SCHEMA)
        facets.initialize(db)
        db.execute("INSERT INTO roots VALUES(1,'synthetic',NULL)")
        db.commit()

        def populate():
            # 500 x 250 independent locations, eight distinct acquisition dates per site.
            for start in range(0, 1_000_000, 10_000):
                with db:
                    db.execute("""WITH RECURSIVE sequence(i) AS (
                      SELECT ? UNION ALL SELECT i+1 FROM sequence WHERE i+1 < ?),
                      positions AS (SELECT i, (i/8%500)*0.6-150 x, (i/4000)*0.6-75 y FROM sequence)
                      INSERT INTO images(root_id,path,name,date,acquired,lon,lat,west,south,east,north,
                          outline,crs,geo_state,cloud_pct,cloud_source,resolution,date_source,country,region,iso)
                      SELECT 1,i||'.tif',i||'.tif','2025-03-0'||(1+i%8),'2025-03-0'||(1+i%8),
                         x,y,x-.01,y-.01,x+.01,y+.01,
                         printf('{"type":"Polygon","coordinates":[[[%.4f,%.4f],[%.4f,%.4f],[%.4f,%.4f],[%.4f,%.4f],[%.4f,%.4f]]]}',
                            x-.01,y-.01,x+.01,y-.01,x+.01,y+.01,x-.01,y+.01,x-.01,y-.01),
                         'EPSG:4326','native',i%8*10,'CLOUD_COVER',10,'tiff','Test','Region','XX'
                      FROM positions""", (start, start+10000))
                if (start + 10000) % 100000 == 0:
                    print("indexed",start+10000,flush=True)

        timed("insert_and_index_s", populate)
        assert timed("summary_s",lambda: catalog.summary(db,False))["total"] == 1_000_000
        assert len(timed("archive_page_s",lambda: catalog.results(db,{}))["items"]) == 24
        timer = scan.Scanner(path,None)
        assert timed("dashboard_s",lambda: studio.state(db,timer))["counts"]["total"] == 1_000_000
        newest = timed("newest_page_s",lambda: catalog.results(db,dict(sort="newest")))
        assert newest["items"][0]["acquired"]=="2025-03-08"
        last = timed("deep_timeline_s",lambda: catalog.results(db,dict(sort="timeline",page=41667)))
        assert len(last["items"])==16 and last["items"][-1]["id"]==1_000_000
        world = timed("world_points_s",lambda: catalog.markers(db,dict(step=10,viewport="-180,-90,180,90")))
        assert sum(p["count"] for p in world) == 1_000_000
        region = shp.box(50.98,32.98,51.02,33.02)
        def save():
            with db:
                return districts.edit(db,dict(action="create",parent="ایران / نمونه",name="روستای آزمایشی"),region)
        with patch("rasterio.open", side_effect=AssertionError("unexpected TIFF access")):
            first = timed("save_commit_s",save)
            params = dict(project=first["key"],sort="best")
            assert first["counts"]["total"] == 8
            filters = dict(project=first["key"],max_cloud="25",acquired_from="2025-03-02",sort="timeline")
            with db:
                studio.modify(db,timer,dict(action="save",name="کم‌ابر",filters=filters))
            saved = studio.state(db,timer)["collections"][0]["filters"]
            assert timed("smart_query_s",lambda: catalog.results(db,saved))["count"]==2
            rows = timed("named_page_s",lambda: catalog.results(db,params))
            assert rows["count"] == 8 and len(rows["items"]) == 8
            assert timed("named_cloud_s",lambda:catalog.results(db,dict(params,view="cloudy")))["count"] == 6
            markers = timed("named_map_s",lambda: catalog.markers(db,dict(params,viewport="50,32,52,34",step=.01)))
            assert sum(x["count"] for x in markers) == 8
            def drawn():
                options = {"sort":"best"}
                catalog.select_area(db,options,region)
                return catalog.results(db,options)
            assert timed("drawn_page_s",drawn)["count"] == 8
            db.commit()
    with catalog.connection(path) as db:
        assert timed("reopen_s",lambda: districts.project(db,1))["counts"]["total"] == 8
        def pause():
            with db:
                db.execute("INSERT INTO paused_roots VALUES(1)")
            assert catalog.results(db,{})["count"] == 0 and districts.listing(db)[0]["count"]==0
        timed("pause_s",pause)
        with db:
            db.execute("DELETE FROM paused_roots")
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
    stats["db_bytes"] = path.stat().st_size
    print(json.dumps(stats),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep",type=Path)
    args=parser.parse_args()
    if args.keep:
        args.keep.mkdir(parents=True,exist_ok=True)
        benchmark(args.keep)
    else:
        with tempfile.TemporaryDirectory() as root:
            benchmark(Path(root))
