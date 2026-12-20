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


def fixtures(folder):
    for name, crs, year in (("قدیم.tif", "EPSG:4326", 2010), ("جدید.btf", "EPSG:3857", 2025),
                            ("نامعلوم.tif", None, None)):
        bounds = (50, 35, 51, 36)
        if crs:
            bounds = transform_bounds("EPSG:4326", crs, *bounds)
        with rasterio.open(folder / name, "w", driver="GTiff", width=256, height=256,
                           count=1, crs=crs, transform=from_bounds(*bounds, 256, 256),
                           dtype="uint8", BIGTIFF="YES" if name.endswith(".btf") else "NO") as ds:
            ds.write(np.arange(256**2, dtype="uint8").reshape(256, 256), 1)
            if year:
                ds.update_tags(TIFFTAG_DATETIME=f"{year}:03:01 00:00:00")


def check(url, folder):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 1300, "height": 850})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") and
                not req.url.startswith(url) else None)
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
        expect(page.locator(".compare-toggle:disabled")).to_have_count(1)
        page.get_by_title("جست‌وجو در محدوده").click()
        box = page.locator(".map").bounding_box()
        page.mouse.move(box["x"] + box["width"]*.48, box["y"] + 30)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"]*.80, box["y"] + box["height"]*.8, steps=6)
        page.mouse.up()
        expect(page.get_by_label("مرتب‌سازی")).to_have_value("best")
        expect(page.locator(".metrics")).to_have_count(2)
        page.get_by_title("حذف محدودیت‌ها").click()
        project = {"type":"Polygon", "coordinates":[[[50,35],[52,35],[52,36],[50,36],[50,35]]]}
        page.locator('[type=file]').set_input_files({"name":"area.geojson", "mimeType":"application/json",
                                                      "buffer":json.dumps(project).encode()})
        expect(page.locator(".metrics").first).to_contain_text("۵۰٪")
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
