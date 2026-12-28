"""Real main.py process, disposable files, failed jobs and restart recovery."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

import numpy as np
import rasterio
from rasterio.transform import from_origin

from district_smoke import ROOT


@contextmanager
def server(profile):
    cmd = [sys.executable,"main.py","--no-browser","--port","0","--data",str(profile)]
    with subprocess.Popen(cmd,cwd=ROOT,stdout=subprocess.PIPE,text=True,
                          env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1")) as proc:
        try:
            url = urlsplit(proc.stdout.readline().strip().split()[-1])
            assert url.hostname=="127.0.0.1"
            def request(action,body=None):
                conn = HTTPConnection(url.hostname,url.port,timeout=45)
                try:
                    headers = {"X-Bank-Tasvir":"1","Content-Type":"application/json","Origin":"http://"+url.netloc}
                    conn.request("GET" if body is None else "POST","/api/"+action,
                                 None if body is None else json.dumps(body),headers)
                    result = conn.getresponse()
                    data = json.loads(result.read())
                    assert result.status==200,(action,result.status,data)
                    return data
                finally:
                    conn.close()
            yield request
        finally:
            proc.terminate()
            proc.wait(15)


def until(get,check):
    deadline = time.monotonic()+90
    while time.monotonic()<deadline:
        state = get()
        if check(state):
            return state
        time.sleep(.06)
    raise AssertionError(str(state)[:350])


def exercise(base):
    profile = base/"پروفایل"
    profile.mkdir()
    (profile/"last-restore.json").write_bytes(b'{"phase":')
    source = base/"تصاویر"
    for i in range(5):
        source /= "دشت بهاری 🌱 "*5+str(i)
    source.mkdir(parents=True)
    image = source/"رودخانه #01.tif"
    grid = from_origin(500000,4990000,2,2)
    y,x = np.indices((256,256),dtype="uint16")
    with rasterio.open(image,"w",driver="GTiff",width=256,height=256,count=1,
                       dtype="uint16",transform=grid,crs=32632) as target:
        target.write(x+2*y,1)
        target.update_tags(CLOUD_COVER="9",DATE_ACQUIRED="2022-06-01")
    original = sha256(image.read_bytes()).hexdigest()

    with server(profile) as api:
        assert api("maintenance")["job"]["phase"]=="error"
        api("scan",dict(path=str(source)))
        item = until(lambda:api("images"),lambda r:r["count"]==1)["items"][0]
        assert item["name"]==image.name and item["geo_state"]=="native"
        key = item["id"]
        settings = dict(mode="ortho",ids=[key],ortho_confirmed=True,epsg=32632)
        status = lambda:api("ortho",dict(action="status"))
        def wait(expected):
            state = until(status,lambda s:s["phase"]!="running")
            assert state["phase"]==expected,(expected,state["message"])
            return state

        api("ortho",dict(settings,action="preview",pixel=.01))
        wait("done")
        api("ortho",dict(settings,action="preview",pixel=.08))
        job = wait("done")["job"]
        api("ortho",dict(settings,action="start",pixel=.08,preview_job=job))
        running = until(status,lambda s:s["progress"]>=10 or s["phase"]!="running")
        assert running["phase"]=="running"
        api("ortho",dict(action="cancel",job=running["job"]))
        wait("cancelled")
        assert not list((profile/"Orthophotos").iterdir())
        print("PASS real worker cancellation during tiled export, no incomplete files",flush=True)

        api("ortho",dict(settings,action="preview",output="jp2"))
        job = wait("done")["job"]
        api("ortho",dict(settings,action="start",output="jp2",preview_job=job))
        out = wait("done")["result"]
        directory = Path(out["path"])
        for ext,digest in [("tif",out["output_sha256"]),("jp2",out["extra"]["sha256"])]:
            path = directory/("ortho."+ext)
            assert sha256(path.read_bytes()).hexdigest()==digest
            with rasterio.open(path) as ds:
                assert ds.crs.to_epsg()==32632 and ds.transform==grid and ds.dataset_mask().all()
                np.testing.assert_array_equal(ds.read(1),x+2*y)
        print("PASS retry, reopen both files, physical zero, 65536 samples each, hashes, path length",len(str(image)),flush=True)

        api("favorite",dict(id=key,favorite=True))
        api("maintenance",dict(action="backup",name="پیش از ویرایش"))
        catalog = until(lambda:api("maintenance"),lambda r:r["job"]["phase"]=="done")
        backup = catalog["backups"][0]
        api("favorite",dict(id=key,favorite=False))
        api("maintenance",dict(action="restore",id=backup["id"],confirm=True))
        until(lambda:api("maintenance"),lambda r:r["pending"]==backup["id"])
    with server(profile) as api:
        state = api("maintenance")
        assert state["job"]["phase"]=="done" and len(state["backups"])==2
        assert api("images")["count"]==0
        api("sources",dict(id=item["root_id"],enabled=True))
        restored = until(lambda:api("images"),lambda r:r["count"]==1)["items"][0]
        assert restored["favorite"] and restored["id"]==key
        assert sha256(image.read_bytes()).hexdigest()==original
        print("PASS damaged receipt, backup, restore after restart, safety copy, reconnect and original unchanged")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
