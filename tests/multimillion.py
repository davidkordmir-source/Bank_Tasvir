"""Offline scale test. Synthetic filesystem signatures and geographic metadata, no TIFF I/O."""
from pathlib import Path
import tempfile
from threading import Event
from time import perf_counter
from bank import catalog, facets, scan

COUNT = 2_000_000


def run(folder):
    path = folder / "test.sqlite"
    start = perf_counter()

    def elapsed(label):
        nonlocal start
        print(label, round(perf_counter()-start,4), "s", flush=True)
        start = perf_counter()

    with catalog.connection(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(catalog.SCHEMA)
        facets.initialize(db)
        db.execute("INSERT INTO roots VALUES(1,'/synthetic',NULL)")
        db.commit()
        items = scan.Inventory()
        for i in range(COUNT):
            items[f"/synthetic/{i:08}.tif"] = (1000+i,i,str(i))
        assert not items.memory and len(items)==COUNT
        elapsed("disk inventory")
        assert scan.Scanner.enqueue(db,1,"synthetic",items.items(),dict(total=COUNT,completed=0,skipped=0),Event())
        items.close()
        elapsed("durable queue")
        scan.apply_batch(db,[],[],0,(1,128,128))
    with catalog.connection(path) as db:
        assert db.execute("SELECT completed FROM scan_progress").fetchone()[0]==128
        assert db.execute("SELECT min(seq),count(*) FROM scan_work").fetchone()[:]==(129,COUNT-128)
        elapsed("reopen and verify")
        # Populate the production indexes without manufacturing two million files.
        for begin in range(0, COUNT, 10_000):
            with db:
                db.execute("""WITH RECURSIVE seq(i) AS (SELECT ? UNION ALL SELECT i+1 FROM seq WHERE i+1<?),
                    sites AS (SELECT i, (i/8%500)*0.6-150 x, (i/4000)*0.3-75 y FROM seq)
                    INSERT INTO images(root_id,path,name,date,acquired,lon,lat,west,south,east,north,
                    crs,geo_state,outline,cloud_pct,cloud_source,resolution,date_source,country,region,iso)
                    SELECT 1,i||'.tif',i||'.tif','2025-03-0'||(1+i%8),'2025-03-0'||(1+i%8),
                    x,y,x-.01,y-.01,x+.01,y+.01,'EPSG:4326','native',
                    printf('{"type":"Polygon","coordinates":[[[%f,%f],[%f,%f],[%f,%f],[%f,%f],[%f,%f]]]}',
                      x-.01,y-.01,x+.01,y-.01,x+.01,y+.01,x-.01,y+.01,x-.01,y-.01),i%8*10,'CLOUD_COVER',
                    10,'tiff','Test','Region','XX' FROM sites""",(begin,begin+10_000))
        elapsed("catalog and spatial indexes")
        assert catalog.summary(db,False)["total"]==COUNT
        assert len(catalog.results(db,dict(sort="newest"))["items"])==24
        elapsed("summary and first page")
        assert len(catalog.results(db,dict(sort="timeline",page=83334))["items"])==8
        elapsed("last timeline page")
        assert len(db.execute("SELECT image_id FROM footprints WHERE west<51.02 AND east>50.98 AND north>32.98 AND south<33.02").fetchall())==8
        elapsed("find 8 intersecting footprints")
        assert db.execute("PRAGMA quick_check(1)").fetchone()[0]=="ok"
        elapsed("quick check")
        print("DB bytes",path.stat().st_size)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as working:
        run(Path(working))
