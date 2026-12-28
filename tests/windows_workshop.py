r"""Run with the extracted Windows runtime, without installing QtTest or external data.

From the directory containing BankTasvir.exe on Windows:
runtime\python.exe -I -B path\to\tests\windows_workshop.py
"""
from pathlib import Path
import os
import sys
import tempfile
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path.cwd()
TESTS = Path(__file__).resolve().parent
assert (ROOT/"BankTasvir.exe").is_file()
LIB = ROOT/"runtime"/"Lib"/"site-packages"
sys.path[:0] = [str(ROOT), str(LIB), str(TESTS)]
handles = [os.add_dll_directory(str(LIB/name)) for name in ("PySide6", "shiboken6")]
os.environ["QT_PLUGIN_PATH"] = str(LIB/"PySide6"/"plugins")
os.environ["PROJ_NETWORK"] = "OFF"
os.environ["BANK_SOFTWARE"] = "1"
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import cv2
import numpy as np
import rasterio
from PySide6.QtWidgets import QApplication
from bank import __version__
from bank.desktop import Window, style
from bank.safety import open_raster
from resolution_fixtures import fields, digest, vegetation
from tile_fixtures import tree, mb, gpkg, pm, PIXELS


def wait(condition, message):
    end = monotonic()+120
    while not condition():
        if monotonic() > end:
            raise TimeoutError(message)
        QApplication.processEvents()
        sleep(.025)
    QApplication.processEvents()


def exercise(base):
    src = base/"زمینه"
    src.mkdir()
    a = fields(src/"پوشش گیاهی.tif")
    b = fields(src/"fields.tif", dx=.5, dy=.5)
    original = digest(a), digest(b)
    w = Window(base)
    try:
        w.show()
        w.resize(1310,750)
        w.reduce_motion(True)
        w.toggle_boundary("countries",False)
        w.toggle_boundary("provinces",False)
        wait(lambda:w.map.base and "NASA" in w.credit.text(), "NASA")
        w.scan(str(src))
        wait(lambda:len(w.items)==2, "index")
        w.resolution_btn.click()
        d = w.resolution_dialog
        wait(d.isVisible, "workshop")
        print("PASS Windows QPA startup, map, catalog and workshop", flush=True)

        def finish(btn):
            assert btn.isEnabled(), (d.help.text(),d.message.text())
            btn.click()
            wait(lambda:not d.running, "job")
            status = d.service.request(dict(action="status"))
            assert status["phase"]=="done", status
            return status["result"]

        for mode, factor in [("science",2), ("multi",2), ("ai",4), ("ai",2)]:
            d.mode.setCurrentIndex(d.mode.findData(mode))
            d.factor.button(factor).click()
            d.delivery.setCurrentIndex(d.delivery.findData("jp2" if mode=="ai" else "tif"))
            d.entries = []
            d.add([("paths",str(p),str(p)) for p in ([a,b] if mode=="multi" else [a])])
            if mode=="multi":
                d.confirm.setChecked(True)
            result = finish(d.preview)
            assert result["scope"]=="preview" and not d.canvas.after.isNull()
            result = finish(d.generate)
            folder = Path(result["path"])
            assert (folder/"report.json").is_file()
            assert result["output_sha256"]==digest(folder/"resolution.tif")
            with open_raster(folder/"resolution.tif") as product, open_raster(a) as ref:
                assert product.bounds==ref.bounds and product.width==ref.width*factor
                if mode=="science":
                    np.testing.assert_array_equal(product.read()[:,::factor,::factor],ref.read())
                if mode=="multi":
                    assert (folder/"support.tif").is_file() and result["multiple_pct"]>80
                if mode=="ai":
                    assert result["model"]["backend"]=="CPU"
                    assert result["extra"]["pixel_check"]=="exact"
            print("PASS",mode,factor,result["dtype"],result["coverage"],flush=True)
        public, truth = vegetation(base, 2)
        assert public and truth.shape == (3,480,640)
        initial = digest(public)
        d.add([("paths",str(public),str(public))])
        d.gpu.setChecked(True)
        check = finish(d.preview)
        assert check["units"]=="degree" and check["nominal_center_metres"] and check["model"]["gpu_requested"]
        product = finish(d.generate)
        with open_raster(Path(product["path"])/"resolution.jp2") as jp2:
            assert jp2.crs.to_epsg()==4326
            rmse = float(np.sqrt(np.mean((jp2.read().astype(float)-truth)**2)))
            assert 0<rmse<16
        assert digest(public)==initial
        print("PASS NASA reference, optional OpenCL request",product["model"]["backend"],"RMSE",round(rmse,5),flush=True)
        d.close()
        for path, scheme in ((tree(base/"north"),"xyz"), (tree(base/"south","tms","WEBP"),"tms"),
                             (gpkg(base/"map.gpkg"),"auto"), (mb(base/"m.mbtiles"),"auto"),
                             (pm(base/"m.pmtiles"),"auto")):
            prev = w.map.base[0]
            w.select_basemap(str(path),scheme=scheme)
            wait(lambda: w.source_btn.isEnabled() and path.name in w.credit.text() and w.map.base[0] is not prev, str(path))
            im = w.map.base[0]
            for i, lat in enumerate((33,-33)):
                for j, lon in enumerate((-55,55)):
                    p = w.map.xy(lon,lat)*im.devicePixelRatioF()
                    color = im.pixelColor(round(p.x()),round(p.y())).getRgb()[:3]
                    np.testing.assert_allclose(color, PIXELS[i][j],atol=5)
            print("PASS",path.name,scheme,flush=True)
    finally:
        w.close()
        QApplication.processEvents()
    assert original==(digest(a),digest(b))


if __name__=="__main__":
    print(__version__,sys.version,"OpenCV",cv2.__version__,"GDAL",rasterio.__gdal_version__,flush=True)
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect",side_effect=AssertionError("network")):
        exercise(Path(tmp))
    print("PASS desktop workflow using Windows x64 binaries and unmodified input",flush=True)
