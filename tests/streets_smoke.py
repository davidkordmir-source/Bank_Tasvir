"""Browser test with Chromium offline. Route only requests to the loopback app.

Pass --iraq build/Iraq-v0.6.0.btmap to also test installing the separate Iraq pack.
"""
import argparse
import io
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import rasterio
import shapefile
from playwright.sync_api import expect, sync_playwright
from rasterio.warp import transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from district_smoke import launch
from test_districts import image
from test_layers import archive


def frame(page,w,s,e,n):
    area = {"type":"Polygon","coordinates":[[[w,s],[e,s],[e,n],[w,n],[w,s]]]}
    page.locator('[accept=".json,.geojson"]').set_input_files(
        {"name":"frame.geojson","mimeType":"application/json","buffer":json.dumps(area).encode()})


def projected_point():
    buffers = {key:io.BytesIO() for key in ("shp","shx","dbf")}
    with shapefile.Writer(**buffers) as writer:
        writer.field("name","C",size=32)
        writer.record("بغداد")
        x,y = transform("EPSG:4326","EPSG:3857",[44.4],[33.32])
        writer.point(x[0],y[0])
    files = {"point."+k:v.getvalue() for k,v in buffers.items()}
    files["point.prj"] = rasterio.CRS.from_epsg(3857).to_wkt(version="WKT1_ESRI").encode()
    return archive(files)


def offline(page):
    page.set_viewport_size({"width":1440,"height":1000})
    local = page.url.split("/")[2]
    page.context.set_offline(True)
    def serve(route):
        if route.request.url.startswith("http://"+local+"/"):
            route.fulfill(response=route.fetch())
        else:
            route.abort()
    page.route("**/*",serve)
    page.reload()
    assert not page.evaluate("navigator.onLine")


def aligned(page):
    # Leaflet replaces the marker when the viewport query completes. Observe
    # its coordinates atomically, after the zoom animation and DOM replacement.
    deadline = time.monotonic()+6
    while True:
        ok = page.evaluate("""()=>{
          const map=document.querySelector('.map'), m=map.getBoundingClientRect();
          const marker=map.querySelector('.geo-marker')?.getBoundingClientRect();
          return !!marker && !map.querySelector('.leaflet-zoom-anim') &&
            Math.abs(marker.x+27-m.x-m.width/2)<2 && Math.abs(marker.y+55-m.y-m.height/2)<2;
        }""")
        if ok:
            break
        assert time.monotonic()<deadline, "TIFF marker did not settle on the projected point"
        page.wait_for_timeout(50)
    # A projected Shapefile point remains at the same canvas pixel as the TIFF pin.
    assert page.locator(".map .leaflet-overlay-pane canvas").first.evaluate("""c=>{
        const m=document.querySelector('.map').getBoundingClientRect(), b=c.getBoundingClientRect();
        const x=(m.x+m.width/2-b.x)*c.width/b.width,y=(m.y+m.height/2-b.y)*c.height/b.height;
        const [r,g,blue,a]=c.getContext('2d').getImageData(x,y,1,1).data;
        // 20% orange Shapefile fill and 12% cyan AOI give a combined alpha of 0.296.
        return r>165 && r<190 && g>180 && g<205 && blue<130 && a>=73 && a<=77;
    }""")


def check(browser,tmp,args):
    catalog = tmp/"catalog"
    with launch(browser,catalog) as (page,reads):
        offline(page)
        page.locator(".archive-mode").click()
        page.wait_for_selector(".empty")
        tiles = []
        page.on("response",lambda r: tiles.append(r.url) if "/streets/" in r.url and r.ok else None)
        status = page.locator(".street-status")
        for name,bounds in (("city",(44.23,33.25,44.57,33.39)),("street",(44.385,33.31,44.415,33.33)),
                            ("outside",(48.00,30.4,48.05,30.43))):
            start = time.perf_counter()
            frame(page,*bounds)
            page.locator(".clear").click()
            area = page.locator(".street-canvas")
            if name=="city":
                expect(page.locator(".street-canvas")).to_have_attribute("data-zoom",re.compile(r"^10\."))
            if name=="street":
                expect(page.locator(".street-canvas")).to_have_attribute("data-zoom",re.compile(r"^13\."))
            expect(status).to_contain_text("موجود نیست" if name=="outside" else "بغداد")
            print(name,"zoom",area.get_attribute("data-zoom"),"ms",round((time.perf_counter()-start)*1000))
            page.wait_for_load_state("networkidle")
            if name!="outside":
                expect(page.locator(".coordinates")).to_contain_text("33.320° N   44.400° E")
                assert area.evaluate("""c=>{
                    const data=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
                    let water=0,road=0;
                    for(let i=0;i<data.length;i+=4){
                        if(data[i]===126 && data[i+1]===190) water++;
                        if(data[i]===255 && data[i+1]===208) road++;
                    }
                    return water>250 && road>250;
                }""")
            assert not page.locator(".relief-tiles").first.is_visible()
            if args.capture:
                page.locator(".atlas").screenshot(path=args.capture/(name+"-v060.png"))
        assert any("/10/" in url for url in tiles) and any("/12/" in url for url in tiles)
        assert not reads
        page.get_by_title("نقشه‌های آفلاین").click()
        page.get_by_text("خیابان‌های بغداد",exact=True).click()
        expect(status).to_contain_text("بغداد")
        folder = tmp/"test"
        folder.mkdir()
        image(folder/"center.tif",(44.399,33.319,44.401,33.321))
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(1,timeout=10000)
        page.locator(".shape-button").click()
        page.get_by_label("فایل‌های شیپ").set_input_files(
            {"name":"point.zip","mimeType":"application/zip","buffer":projected_point()})
        expect(page.locator(".shape-row")).to_contain_text("3857")
        page.get_by_label("بستن لایه‌ها").click()
        frame(page,44.385,33.31,44.415,33.33)
        expect(page.locator(".metrics")).to_have_count(1)
        aligned(page)
        page.get_by_title("نقشه‌های آفلاین").click()
        page.get_by_text("ماهواره‌ای",exact=True).click()
        page.get_by_title("بزرگ‌نمایی",exact=True).click()
        expect(page.locator(".street-canvas")).to_have_attribute("data-zoom",re.compile(r"^14\."))
        aligned(page)
        page.set_viewport_size({"width":390,"height":800})
        expect(page.locator(".street-credit")).to_be_visible()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
    if args.iraq:
        (catalog/"maps").mkdir()
        shutil.copyfile(args.iraq,catalog/"maps/Iraq.btmap")
        with launch(browser,catalog) as (page,reads):
            offline(page)
            frame(page,43.10,36.32,43.17,36.36)
            expect(page.locator(".street-status")).to_contain_text("عراق")
            page.get_by_title("نقشه‌های آفلاین").click()
            expect(page.get_by_text("گسترهٔ عراق",exact=True)).to_be_visible()
            expect(page.get_by_text("گسترهٔ بغداد",exact=True)).to_have_count(0)
            assert not reads
            print("Optional Iraq package loaded in Mosul.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--iraq",type=Path)
    parser.add_argument("--capture",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser,Path(tmp),args)
        browser.close()
        print("Offline street maps, fallback and overlay alignment passed.")
