"""Optional offline end-to-end test. Build first, then run python tests/ui_smoke.py."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import rasterio
from playwright.sync_api import expect, sync_playwright
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_layers import archive, fixture


def fixtures(folder):
    for name, crs, year in (("قدیم.tif", "EPSG:4326", 2010), ("جدید.btf", "EPSG:3857", 2025),
                            ("نامعلوم.tif", None, None)):
        bounds = (50, 35, 51, 36)
        if crs:
            bounds = transform_bounds("EPSG:4326", crs, *bounds)
        with rasterio.open(folder / name, "w", driver="GTiff", width=256, height=256,
                           count=1, crs=crs, transform=from_bounds(*bounds, 256, 256),
                           dtype="uint8", nodata=0 if year==2010 else None, BIGTIFF="YES" if name.endswith(".btf") else "NO") as ds:
            data = np.arange(256**2, dtype="uint8").reshape(256,256)
            if year == 2010:
                data[data == 0] = 1
                data[64:192,64:192] = 0
            ds.write(data,1)
            if year:
                ds.update_tags(TIFFTAG_DATETIME=f"{year}:03:01 00:00:00")


def check_layers(page, folder):
    files = fixture("line",3857)
    for name,raw in files.items():
        (folder/name).write_bytes(raw)
    (folder/"area.zip").write_bytes(archive(fixture("polygon",32639)))
    before = digest(folder)
    page.locator(".shape-button").click()
    picker = page.get_by_label("فایل‌های شیپ")
    picker.set_input_files([folder/f for f in files if not f.endswith(".prj")])
    expect(page.locator(".shape-panel [role=alert]")).to_contain_text(".prj")
    picker.set_input_files([folder/f for f in files])
    expect(page.locator(".shape-row")).to_contain_text("3857")
    expect(page.get_by_text("محدودهٔ تحلیل",exact=True)).to_have_count(0)
    checkbox = page.locator(".shape-row input")
    checkbox.uncheck()
    expect(checkbox).not_to_be_checked()
    checkbox.check()
    page.get_by_title("زوم به گسترهٔ لایه").click()
    expect(page.locator(".shape-panel")).to_have_count(0)
    page.locator(".shape-button").click()
    picker.set_input_files(folder/"area.zip")
    expect(page.locator(".shape-row")).to_have_count(2)
    expect(page.locator(".shape-row").last).to_contain_text("32639")
    page.get_by_text("محدودهٔ تحلیل",exact=True).click()
    expect(page.locator(".metrics")).to_have_count(2)
    expect(page.locator(".metrics").first).to_contain_text("۱۰۰٪")
    expect(page.get_by_label("مرتب‌سازی")).to_have_value("best")
    page.get_by_title("حذف محدودیت‌ها").click()
    page.locator(".shape-button").click()
    page.get_by_title("حذف لایه از نقشه").first.click()
    page.get_by_title("حذف لایه از نقشه").click()
    expect(page.locator(".shape-row")).to_have_count(0)
    page.get_by_label("بستن لایه‌ها").click()
    assert digest(folder) == before


def check_live_folder(page, folder):
    expect(page.locator(".scan-state")).to_have_count(0)
    added, renamed = folder / "تازه.TIF", folder / "نام تازه.tif"
    shutil.copyfile(folder / "قدیم.tif", added)
    card = page.locator("article").filter(has_text=added.name)
    expect(card).to_have_count(1, timeout=15000)
    card.locator(".favorite").click()
    expect(card.locator(".favorite")).to_have_attribute("aria-pressed", "true")
    card.locator(".card").click()
    added.rename(renamed)
    expect(page.locator("dialog .file-path")).to_contain_text(renamed.name, timeout=15000)
    expect(page.locator("dialog .favorite")).to_have_attribute("aria-pressed", "true")
    renamed.rename(folder.parent / renamed.name)
    expect(page.locator("dialog")).to_have_count(0, timeout=15000)
    expect(page.locator("article")).to_have_count(3, timeout=15000)


def check(url, folder):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 1300, "height": 850})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") and
                not req.url.startswith(url) else None)
        measurements = []
        page.on("request",lambda req: measurements.append(req.url) if req.url.endswith("/api/coverage") else None)
        tiles = []
        page.on("response", lambda r: tiles.append(r.url) if "/atlas/" in r.url and r.ok else None)
        page.goto(url)
        expect(page.locator("html")).to_have_attribute("dir", "rtl")
        expect(page.locator("article")).to_have_count(12)
        page.locator("button.help").click()
        version = json.loads((ROOT / "package.json").read_text())["version"]
        expect(page.locator("dialog")).to_contain_text(f"v{version}")
        page.keyboard.press("Escape")
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(3, timeout=10000)
        check_live_folder(page, folder)
        expect(page.locator(".compare-toggle:disabled")).to_have_count(1)
        page.get_by_title("جست‌وجو در محدوده").click()
        box = page.locator(".map").bounding_box()
        # Begin on the Leaflet canvas, below the coordinate and layer controls.
        page.mouse.move(box["x"] + box["width"]*.48, box["y"] + box["height"]*.23)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"]*.80, box["y"] + box["height"]*.8, steps=6)
        page.mouse.up()
        expect(page.get_by_label("مرتب‌سازی")).to_have_value("best")
        expect(page.locator(".metrics")).to_have_count(2)
        page.get_by_title("حذف محدودیت‌ها").click()
        layers = folder.parent / "شیپ"
        layers.mkdir()
        check_layers(page,layers)
        # Satellite uses the separate admin tiles. Physical linework is
        # requested only on the terrain and dark maps. Exercise both paths.
        def expect_tile(prefix):
            for _ in range(150):
                if any(prefix in tile for tile in tiles):
                    return
                page.wait_for_timeout(100)
            raise AssertionError(f"Missing successful tile response for {prefix}")

        expect_tile("/atlas/b/0/")
        expect_tile("/atlas/b/5/")
        page.get_by_title("نقشه‌های آفلاین",exact=True).click()
        page.get_by_text("نقشهٔ طبیعی",exact=True).click()
        expect_tile("/atlas/r/5/")
        expect_tile("/atlas/v/5/")
        page.get_by_title("نمای جهان",exact=True).click()
        expect_tile("/atlas/v/0/")
        assert not measurements
        full = {"type":"Polygon", "coordinates":[[[50,35],[51,35],[51,36],[50,36],[50,35]]]}
        page.locator('[type=file]').set_input_files({"name":"full.geojson", "mimeType":"application/json",
                                                      "buffer":json.dumps(full).encode()})
        old = page.locator("article").filter(has_text="قدیم.tif")
        newer = page.locator("article").filter(has_text="جدید.btf")
        expect(old.locator(".coverage-pair")).to_contain_text("۱۰۰٪")
        expect(old.locator(".coverage-pair strong").last).to_have_text("—")
        assert not measurements
        old.locator(".measure").click()
        expect(old.locator(".coverage-pair strong").last).to_contain_text("۷۵٪")
        expect(old.locator(".pixel-coverage")).to_contain_text("NoData")
        expect(newer.locator(".coverage-pair strong").last).to_have_text("—")
        assert len(measurements)==1
        old.locator("summary").click()
        expect(old.locator("details")).to_contain_text("ابر را تشخیص نمی‌دهد")
        old.locator("summary").click()
        newer.locator(".measure").click()
        expect(newer.locator(".pixel-coverage")).to_contain_text("طبق دادهٔ ثبت‌شده")
        original = folder / "قدیم.tif"
        detached = folder.parent / "disconnected.tif"
        original.rename(detached)
        try:
            old.locator(".measure").click()
            expect(old.locator("[role=alert]")).to_be_visible()
            expect(old.locator(".coverage-pair strong").last).to_have_text("نامعلوم")
        finally:
            detached.rename(original)
        project = {"type":"Polygon", "coordinates":[[[50,35],[52,35],[52,36],[50,36],[50,35]]]}
        page.locator('[type=file]').set_input_files({"name":"area.geojson", "mimeType":"application/json",
                                                      "buffer":json.dumps(project).encode()})
        expect(page.locator(".metrics").first).to_contain_text("۵۰٪")
        expect(old.locator(".coverage-pair strong").last).to_have_text("—")
        old.locator(".measure").click()
        expect(old.locator(".coverage-pair strong").last).to_contain_text("۳۷٫۵٪")
        page.locator('[type=file]').set_input_files({"name":"bad.geojson", "mimeType":"application/json",
                                                      "buffer":b'{"type":"Point","coordinates":[0,0]}'})
        expect(page.locator(".notice")).to_contain_text("GeoJSON")
        page.locator(".notice").click()
        expect(page.locator(".metrics").first).to_contain_text("۵۰٪")
        page.get_by_text("نقشهٔ کمبود آرشیو").click()
        expect(page.locator(".legend")).to_contain_text("۵۰٪")
        expect(page.locator(".gap-map path").first).to_be_visible()
        page.locator("input[type=date]").fill("2026-01-01")
        page.locator("input[type=number]").fill("1000")
        expect(page.locator(".legend span").filter(has_text="فقط قدیمی")).to_contain_text("۵۰٪")
        page.keyboard.press("Escape")
        for i in range(2):
            page.locator(".compare-toggle").nth(i).click()
        page.locator(".analysis-bar button").filter(has_text="قبل و بعد").click()
        slider = page.get_by_role("slider")
        expect(slider).to_be_visible()
        expect(page.locator(".scene-labels > div").first).to_contain_text("قدیم")
        slider.press("ArrowRight")
        expect(slider).to_have_value("51")
        bounds = slider.bounding_box()
        page.mouse.move(bounds["x"]+bounds["width"]*.51, bounds["y"]+bounds["height"]/2)
        page.mouse.down()
        page.mouse.move(bounds["x"]+bounds["width"]*.8, bounds["y"]+bounds["height"]/2, steps=8)
        page.mouse.up()
        assert int(slider.input_value()) > 70
        original = page.locator(".extent").inner_text()
        page.get_by_text("بزرگ‌نمایی +").click()
        expect(page.locator(".extent")).to_be_visible()
        expect(page.locator(".extent")).not_to_have_text(original)
        expect(page.get_by_role("slider")).to_be_visible()
        expect(page.locator(".swipe img")).to_have_count(2)
        page.wait_for_function("Array.from(document.querySelectorAll('.swipe img')).every(i=>i.naturalWidth>0)")
        assert page.locator(".swipe img").evaluate_all("""imgs => {
          const [a,b] = imgs.map(el=>el.getBoundingClientRect());
          return a.x===b.x && a.y===b.y && a.width===b.width && a.height===b.height;
        }""")
        page.keyboard.press("Escape")
        page.get_by_title("نمای فهرست").click()
        expect(page.locator(".list .metrics")).to_have_count(2)
        page.set_viewport_size({"width":390,"height":800})
        expect(page.locator(".analysis-bar")).to_be_visible()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


def digest(folder):
    return {f.name: hashlib.sha256(f.read_bytes()).digest() for f in folder.iterdir()}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp) / "تصاویر"
        folder.mkdir()
        fixtures(folder)
        before = digest(folder)
        process = subprocess.Popen([sys.executable, "main.py", "--no-browser", "--port", "0",
                                    "--data", str(Path(temp) / "catalog")], cwd=ROOT,
                                   stdout=subprocess.PIPE, text=True)
        try:
            check(process.stdout.readline().strip().split()[-1], folder)
        finally:
            process.terminate()
            process.wait(timeout=10)
        assert before == digest(folder)
        print("Offline browser flow passed. Original TIFFs unchanged.")
