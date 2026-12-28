"""Reproject a public New Zealand BMNG crop into two local tile trees.

A zoomed desktop view must be identical across XYZ/TMS. Compare against
the original WGS84 raster, independently of the tile matrix arithmetic.
Requires the optional Blue Marble pyramid. No external tile sources.
"""
import json
import math
from pathlib import Path
import sys
import tempfile
from threading import Event
from unittest.mock import patch

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject

from bank import basemap, geo
from desktop_smoke import QApplication, Window, style, wait


def generate(folder, src):
    # Local EPSG:3857 tiles at z8 cover South Island, New Zealand.
    n = 2**8
    half = 6378137.0*math.pi
    w, s, e, top = [(2*k/n-1)*half for k in (245,-165+256,253,-158+256)]
    shape = 3, 7*256, 8*256
    result = np.empty(shape, "uint8")
    reproject(rasterio.band(src,(1,2,3)), result, dst_crs=3857,
              dst_transform=from_bounds(w,s,e,top,shape[2],shape[1]),
              resampling=Resampling.bilinear, warp_mem_limit=32)
    roots = []
    for scheme in ("xyz","tms"):
        root = folder/("NASA Blue Marble • "+scheme.upper())
        roots.append(root)
        for i in range(8):
            col = root/"8"/str(245+i)
            col.mkdir(parents=True)
            for j in range(7):
                row = 158+j if scheme=="xyz" else n-1-158-j
                data = result[:, j*256:(j+1)*256, i*256:(i+1)*256]
                Image.fromarray(np.moveaxis(data,0,2)).save(col/(str(row)+".png"))
        (root/"metadata.json").write_text(json.dumps(dict(scheme=scheme,crs="EPSG:3857")))
    return roots


def test(root, capture):
    packed = geo.DATA/"satellite.tif"
    if not packed.is_file():
        packed = geo.DATA/"satellite.tif.001"
    if not packed.is_file():
        print("Skipped. Full Blue Marble layer required for this extra check.")
        return
    with basemap.open_image(packed) as ds:
        xyz, tms = generate(root, ds)
    w = Window(root)
    try:
        w.show()
        w.show_tab(1)
        w.resize(1470,870)
        w.reduce_motion(True)
        w.toggle_boundary("countries",False)
        w.toggle_boundary("provinces",False)
        m = w.map
        wait(lambda: m.base and "NASA" in w.credit.text())
        view = (166.0,-45.75,174.35,-40.7)
        expected = np.asarray(m.basemap.render(view, 1002,606,Event()))
        first = None
        for path in (xyz,tms):
            old = m.base[0]
            w.select_basemap(str(path))
            wait(lambda: w.source_btn.isEnabled() and path.name in w.credit.text() and m.base[0] is not old)
            data = np.asarray(m.basemap.render(view,1002,606,Event()))
            assert (data[:,:,3]==255).all()
            rmse = float(np.sqrt(np.mean((data[:,:,:3].astype(float)-expected[:,:,:3])**2)))
            print(path.name, "full RGB vs WGS84 display RMSE", round(rmse,4), flush=True)
            assert rmse < 14
            m.fit(view)
            m.zoom(1.19)
            wait(lambda: m.base[1]==m.center and m.base[2]==m.scale)
            QApplication.processEvents()
            if first is None:
                first = data, m.base[0].copy()
            else:
                np.testing.assert_array_equal(first[0], data)
                assert first[1] == m.base[0]
                if capture:
                    assert w.grab().save(capture)
        print("PASS identical XYZ and TMS pixels in zoomed Qt view and independently projected public crop")
    finally:
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect", side_effect=AssertionError("network")):
        test(Path(tmp), sys.argv[1] if len(sys.argv)>1 else None)
