"""After npm run build, run with Playwright & Chromium. Only loopback is routed."""
import io
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from PIL import Image, features
from playwright.sync_api import expect, sync_playwright
from rasterio.crs import CRS
from district_smoke import image, launch


def fixtures(folder):
    raster = Image.new("RGB", (256, 256), (29, 184, 171))
    for ext in ("png", "jpg", "webp"):
        raster.save(folder / ("map." + ext))
    if features.check("jpg_2000"):
        raster.save(folder / "map.jp2")
    image(folder / "map.tif", (49, 34, 51, 36))
    raster.save(folder / "sidecar.jpg")
    (folder / "sidecar.jgw").write_text("0.0078125\n0\n0\n-0.0078125\n49.00390625\n35.99609375")
    (folder / "sidecar.prj").write_text(CRS.from_epsg(4326).to_wkt())
    buf = io.BytesIO()
    raster.save(buf, "PNG")
    with sqlite3.connect(folder / "map.mbtiles") as db:
        db.execute("CREATE TABLE metadata(name TEXT, value TEXT)")
        db.execute("INSERT INTO metadata VALUES('bounds','49,34,51,36')")
        db.execute("CREATE TABLE tiles(zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB)")
        db.execute("INSERT INTO tiles VALUES(0,0,0,?)", (buf.getvalue(),))


def edit(page):
    page.get_by_title("نقشه‌های آفلاین").click()
    page.get_by_text("انتخاب فایل نقشه", exact=True).click()


def inspect(page, path, manual=False):
    edit(page)
    page.locator("#basemap-path").fill(str(path))
    apply = page.locator("dialog button.primary")
    if manual:
        if path.suffix == ".png":
            apply.click()
            expect(page.locator("dialog [role=alert]")).to_be_visible()
        page.locator(".bounds-check input").check()
        for field, value in zip(page.locator(".bounds-grid input").all(), ("۴۹", "۳۴", "۵۱", "۳۶")):
            field.fill(value)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/basemap")) as event:
        apply.click()
    config = event.value.json()
    assert config.get("custom") and config["available"], config
    expect(page.locator("dialog")).to_have_count(0)
    expect(page.locator(".map")).to_have_class(re.compile(r"custom-base"))
    page.wait_for_function("""key=>{
      const tiles = document.querySelectorAll('.satellite-tiles img');
      return tiles.length && [...tiles].every(t=>t.src.includes('/'+key+'/') && t.naturalWidth===256)
    }""", arg=config["key"])
    expect(page.locator(".source-warning")).to_have_count(0)
    print("Local background passed", path.name, flush=True)


def check(browser, tmp):
    fixtures(tmp)
    originals = {p: p.read_bytes() for p in tmp.iterdir()}
    data = tmp / "catalog"
    with launch(browser, data, offline_start=True) as (page, _):
        assert not page.evaluate("navigator.onLine")
        expect(page.locator(".attribution")).to_contain_text("NASA")
        expect(page.locator(".satellite-tiles .leaflet-tile-loaded").first).to_be_visible()
        expect(page.locator("a[href^='http']")).to_have_count(0)
        page.wait_for_load_state("networkidle")
        box = page.locator(".map").bounding_box()
        scale = page.locator(".map-position b")
        before = float(scale.inner_text().split()[-1])
        x, y = box["x"] + box["width"]*.42, box["y"] + box["height"]*.5
        page.mouse.move(x, y)
        for _ in range(4):
            page.mouse.wheel(0,-75)
        page.wait_for_function("z=>parseFloat(document.querySelector('.map-position b').innerText.slice(2))>z+1.5", arg=before)
        page.wait_for_load_state("networkidle")
        # Outside the installed city maps, zooming past the NASA imagery's
        # native resolution should still show imagery, not the opaque grid.
        for _ in range(3):
            page.mouse.wheel(0, -270)
        page.wait_for_function("""()=>{
            const z = parseFloat(document.querySelector('.map-position b').innerText.slice(2));
            const tiles = document.querySelectorAll('.satellite-tiles img');
            const city = document.querySelector('.street-canvas');
            return z > 8 && tiles.length && [...tiles].every(t=>t.naturalWidth===256)
              && Number(city.dataset.zoom)>8 && !city.getContext('2d').getImageData(0,0,1,1).data[3]
        }""")
        expect(page.locator(".attribution")).to_contain_text("NASA")
        page.wait_for_load_state("networkidle")
        page.emulate_media(reduced_motion="reduce")
        center = page.locator(".coordinates").inner_text()
        page.mouse.down()
        page.mouse.move(x+110, y+35, steps=6)
        page.mouse.up()
        expect(page.locator(".coordinates")).not_to_have_text(center)
        page.wait_for_load_state("networkidle")
        page.get_by_title("نمای جهان").click()
        page.wait_for_load_state("networkidle")
        handle = page.get_by_role("separator", name="ارتفاع نقشه")
        handle.press("ArrowDown")
        assert page.locator(".map").bounding_box()["height"] > box["height"]
        handle.press("Enter")
        for filename in ("map.png", "map.jpg", "map.webp", "map.jp2", "sidecar.jpg", "map.tif", "map.mbtiles"):
            if (tmp / filename).exists():
                inspect(page, tmp / filename, filename in {"map.png", "map.jpg", "map.webp", "map.jp2"})
        page.unroute_all(behavior="wait")
    with launch(browser, data, offline_start=True) as (page, _):
        expect(page.locator(".map.custom-base .satellite-tiles .leaflet-tile-loaded").first).to_be_visible()
        edit(page)
        expect(page.locator(".source-summary")).to_contain_text("map.mbtiles")
        page.get_by_text("بازگشت به نقشهٔ ناسا").click()
        expect(page.locator(".attribution")).to_contain_text("NASA")
        page.wait_for_load_state("networkidle")
        for width, height in ((390, 844), (1024, 768), (1280, 720)):
            page.set_viewport_size(dict(width=width, height=height))
            page.wait_for_load_state("networkidle")
            assert page.evaluate("document.body.scrollWidth <= innerWidth")
        page.unroute_all(behavior="wait")
    assert all(p.read_bytes() == raw for p, raw in originals.items())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        expect.set_options(timeout=15000)
        check(browser, Path(temp))
        browser.close()
        print("Offline basemaps, zoom and workspace checks passed.")
