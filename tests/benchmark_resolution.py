"""Offline benchmark. Run with PYTHONPATH=. python tests/benchmark_resolution.py.

The NASA checks require the optional Blue Marble pyramid. The process peak
includes Python, the numerical libraries, GDAL, fixtures and output validation.
"""
import json
import math
from pathlib import Path
import tempfile
from time import perf_counter
from unittest.mock import patch

import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import from_origin

from bank import catalog, scan
from bank.safety import open_tiff
from resolution_fixtures import vegetation, digest
from test_mosaic import Atlas


def send(service, action, settings):
    now = perf_counter()
    task = service.request(dict(settings, action=action))
    service.worker.join(timeout=900)
    status = service.request({"action":"status"})
    assert status["job"] == task["job"] and status["phase"] == "done", status["message"]
    return status, perf_counter()-now


def create(service, path, mode, scale):
    settings = dict(mode=mode, paths=[str(path)], scale=scale)
    before, preview_time = send(service, "preview", settings)
    status, elapsed = send(service, "start", dict(settings, preview_job=before["job"]))
    result = status["result"]
    final = Path(result["path"])/"resolution.tif"
    assert result["output_sha256"] == digest(final)
    assert result["after"] == before["result"]["after"]
    return final, dict(mode=mode, scale=scale, preview_s=round(preview_time, 3), export_s=round(elapsed, 3),
                       bytes=final.stat().st_size, shape=(result["height"], result["width"]),
                       sample_mask_sha256=result["sample_and_mask_sha256"])


def error(result, truth):
    rmse = float(np.sqrt(np.mean((result.astype(float)-truth)**2)))
    return dict(rmse=round(rmse, 5), psnr_db=round(20*math.log10(255/rmse), 3) if rmse else None)


def heldout(root, service):
    # Same withheld public 640 x 480 RGB view, degraded by exact area means.
    for area, x, y in (("NZ", 83500, 31960), ("Amazon", 28200, 22200)):
        for scale in (2, 4):
            path, truth = vegetation(root, scale, x, y)
            if path is None:
                print("No packaged BMNG pyramid, skipping held-out checks.")
                return
            product, info = create(service, path, "ai", scale)
            with open_tiff(product) as out, open_tiff(path) as src:
                assert src.bounds == out.bounds and out.crs == src.crs
                reduced = Image.fromarray(np.moveaxis(src.read(), 0, 2))
                for method in (Image.Resampling.NEAREST, Image.Resampling.BICUBIC):
                    baseline = np.moveaxis(np.asarray(reduced.resize((640,480), method)), 2, 0)
                    info[method.name] = error(baseline, truth)
                info["FSRCNN"] = error(out.read(), truth)
            print(json.dumps(dict(info, area=area)), flush=True)


def stress(root, service):
    # Generate analytic orchard-like patterns in windows, never allocate the
    # entire enlarged raster. Include holes at tile seams and valid zeros.
    path = root/"orchard.tif"
    with rasterio.open(path,"w",driver="GTiff",width=2048,height=1536,count=3,dtype="uint8",
                       tiled=True,blockxsize=256,blockysize=256,crs=32631,
                       transform=from_origin(520000,5100000,4,4)) as dst:
        for _, w in dst.block_windows(1):
            y, x = np.indices((int(w.height), int(w.width)))
            x, y = x+int(w.col_off), y+int(w.row_off)
            signal = 115+26*np.sin(x*.48)+22*np.cos(y*.25)+15*np.sign(np.cos(x/37+y/18))
            data = np.stack((signal*.81, signal*1.17, signal*.67)).astype("uint8")
            data[:,x%241==0] = 0
            dst.write(data,window=w)
            dst.write_mask(255*((x-896)**2+(y-512)**2>=82**2).astype("uint8"),window=w)
    original = digest(path)
    for mode in ("science", "ai"):
        final, info = create(service, path, mode, 4)
        with open_tiff(path) as src, open_tiff(final) as out:
            assert out.bounds == src.bounds and out.crs == src.crs
            for _, window in src.block_windows(1):
                target = rasterio.windows.Window(*(4*n for n in window.flatten()))
                mask = src.dataset_mask(window=window).repeat(4,0).repeat(4,1)
                np.testing.assert_array_equal(mask,out.dataset_mask(window=target))
                if mode == "science":
                    np.testing.assert_array_equal(out.read(window=target),
                                                  src.read(window=window).repeat(4,1).repeat(4,2))
        assert digest(path) == original
        print(json.dumps(info), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect", side_effect=AssertionError("network")):
        root = Path(tmp)
        db = root/"catalog.sqlite"
        catalog.initialize(db, Atlas())
        worker = scan.Scanner(db, Atlas())
        try:
            heldout(root, worker.resolution)
            stress(root, worker.resolution)
        finally:
            worker.close()
    try:
        import resource
        print("ru_maxrss (KiB on Linux)", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except ImportError:
        pass
