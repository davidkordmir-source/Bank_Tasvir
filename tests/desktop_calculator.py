"""Real offline Window → Workbench → pixel probe and durable batch export."""
import argparse
import hashlib
from pathlib import Path
import tempfile
from unittest.mock import patch

from desktop_smoke import QApplication, Window, style, wait
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
import rasterio
from rasterio.windows import Window as RasterWindow
from bank.geo import DATA
from test_studio import write


def landscape(folder):
    # Optional bundled, processed RGB visual reference. No inferred wavelength.
    relief = DATA/"satellite.tif"
    source = folder/"Blue Marble • Alps.tif"
    if relief.exists():
        with rasterio.open(relief) as src:
            area = RasterWindow(*reversed(src.index(8,47)),600,320)
            values,transform = src.read(window=area),src.window_transform(area)
        with rasterio.open(source,"w",driver="GTiff",width=600,height=320,
                           count=3,dtype="uint8",crs="EPSG:4326",transform=transform) as ds:
            ds.write(values)
    else:
        write(source)
    return source


def run(root,capture):
    folder = root/"scenes"
    folder.mkdir()
    source = landscape(folder)
    digest = hashlib.sha256(source.read_bytes()).digest()
    write(folder/"البرز • نمونه.tif")
    with rasterio.open(source) as src:
        center = src.width//2,src.height//2
        expected = src.read(window=RasterWindow(*center,1,1))[:,0,0]
    host = Window(root)
    host.show()
    try:
        host.scanner.start(str(folder))
        wait(lambda:not host.scanner.worker.is_alive())
        host.reload()
        wait(lambda:len(host.items)==2)
        host.open_workbench()
        work = host.workbench
        work.shortcuts["calculator"].click()
        wait(lambda:work.results.count()==2)
        n = next(i for i in range(2) if work.results.item(i).data(Qt.UserRole)["name"]==source.name)
        work.results.setCurrentRow(n)
        calc = work.calculator
        wait(lambda:calc.images.currentData()==work.selected["id"] and calc.data)
        calc.formula.setText("nd(B3,B1)")
        calc.run.click()
        wait(lambda:calc.data)
        assert [b["value"] for b in calc.data["bands"]]==expected.tolist()
        red,_,blue = map(int,expected)
        assert calc.data["value"]==(blue-red)/(blue+red)
        if capture:
            assert work.grab().save(str(capture/"calculator.png"))
        area = calc.source.extent()
        point = QPoint(round(area.left()+area.width()*.22),round(area.center().y()))
        x = calc.source.x0+int((point.x()-area.left())*calc.source.w/area.width())
        QTest.mouseClick(calc.source,Qt.LeftButton,pos=point)
        wait(lambda:calc.data and calc.data["x"]==x)
        with rasterio.open(source) as src:
            raw = src.read(window=RasterWindow(x,calc.data["y"],1,1))[:,0,0]
            assert [b["value"] for b in calc.data["bands"]]==raw.tolist()
        QTest.mouseClick(calc.chart,Qt.LeftButton,pos=QPoint(round(calc.chart.x(2)),40))
        assert calc.values.currentIndex()==2
        calc.formula.setText("B1.__class__")
        calc.run.click()
        wait(lambda:"معتبر نیست" in calc.info.text())
        assert not calc.data
        calc.formula.setText("B2 - B1")
        calc.tabs.button(1).click()
        wait(lambda:not calc.pending)
        calc.scope.setCurrentIndex(1)
        assert calc.scope.currentData()[0]=="page"
        calc.start.click()
        wait(lambda:calc.jobs and calc.jobs[0]["phase"] in ("failed","done"))
        final = calc.jobs[0]
        assert final["done"]==2,final
        assert calc.progress.value()==100
        assert len(list(Path(final["output"]).glob("*.tif")))==2
        calc.output.setCurrentIndex(1)
        calc.start.click()
        wait(lambda:len(calc.jobs)==2 and calc.jobs[0]["phase"] in ("failed","done"))
        assert calc.jobs[0]["done"]==2
        assert len(list(Path(calc.jobs[0]["output"]).glob("*.json")))==2
        if capture:
            assert work.grab().save(str(capture/"batch.png"))
        assert hashlib.sha256(source.read_bytes()).digest()==digest
        work.close()
        QApplication.processEvents()
        assert host.workbench is None
        host.open_workbench()
        host.workbench.show_panel("calculator")
        reopened = host.workbench.calculator
        reopened.tabs.button(1).click()
        wait(lambda:len(reopened.jobs)==2)
        assert all(j["phase"]=="done" for j in reopened.jobs)
    finally:
        host.close()
        QApplication.processEvents()


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture",type=Path)
    args = parser.parse_args()
    app = QApplication([])
    style(app)
    with tempfile.TemporaryDirectory() as tmp, patch("socket.socket.connect",side_effect=AssertionError):
        run(Path(tmp),args.capture)
    print("Qt Workbench: native values, mouse probe, syntax errors, 2 × GeoTIFF + 2 × JSON, reopen OK")
