"""Offline UI test with real Shapefile upload, two launches and an incremental scan."""
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_districts import WEST, EAST, districts_zip, fixtures, image


@contextmanager
def launch(browser, catalog, *, offline_start=False):
    process = subprocess.Popen([sys.executable,"main.py","--no-browser","--port","0","--data",str(catalog)],
                               cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        url = process.stdout.readline().strip().split()[-1]
        page = browser.new_page(viewport={"width":1366,"height":840})
        errors, reads = [], []
        page.on("pageerror",lambda exc: errors.append(str(exc)))
        page.on("request",lambda req: errors.append(req.url) if req.url.startswith("http") and
                not req.url.startswith(url) else None)
        page.on("request",lambda req: reads.append(req.url) if req.url.endswith("/api/coverage") else None)
        if offline_start:
            page.set_viewport_size({"width":1440,"height":1000})
            page.context.set_offline(True)
            def loopback(route):
                if route.request.url.startswith(url.rstrip("/")+"/"):
                    route.fulfill(response=route.fetch())
                else:
                    route.abort()
            page.route("**/*",loopback)
        page.goto(url)
        if offline_start:
            assert not page.evaluate("navigator.onLine")
        yield page, reads
        assert not errors, errors
        page.close()
    finally:
        process.terminate()
        process.wait(timeout=10)


def category(page, name):
    return page.locator(".district-list button").filter(has_text=name)


def check(browser, base):
    catalog = base/"catalog"
    folder = base/"تصاویر"
    folder.mkdir()
    fixtures(folder)
    area = base/"الأحياء.zip"
    area.write_bytes(districts_zip())
    originals = {f:f.read_bytes() for f in [area,*folder.iterdir()]}
    with launch(browser,catalog) as (page,reads):
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(6, timeout=10000)
        page.locator(".shape-button").click()
        page.get_by_label("فایل‌های شیپ").set_input_files(area)
        page.get_by_text("ساخت دسته از شیپ‌فایل",exact=True).click()
        page.get_by_label("فیلد کشور یا استان").select_option("COUNTRY")
        page.get_by_label("فیلد شهر").select_option("CITY")
        page.get_by_label("فیلد نام دسته").select_option("LABEL")
        expect(page.locator(".district-path")).to_have_text("عراق ← بغداد ← "+WEST)
        page.get_by_text("ذخیره و دسته‌بندی تصاویر").click()
        expect(page.locator(".district-banner")).to_contain_text(WEST)
        expect(page.locator("article")).to_have_count(2)
        expect(page.locator(".district-list button")).to_have_count(2)
        expect(page.locator(".district-list .parent")).to_have_text("عراق ← بغداد")
        expect(page.locator("article").filter(has_text="inside.tif")).to_have_count(1)
        card = page.locator("article").filter(has_text="shared.tif")
        expect(card).to_have_count(1)
        assert not reads
        card.locator(".measure").click()
        expect(card.locator(".pixel-coverage")).to_contain_text("NoData")
        category(page,EAST).click()
        expect(page.locator(".district-banner")).to_contain_text(EAST)
        expect(page.locator("article")).to_have_count(1)
        expect(card.locator(".coverage-pair strong").last).to_have_text("—")
        category(page,WEST).click()
        expect(card.locator(".pixel-coverage")).to_contain_text("آخرین سنجش")
        assert len(reads)==1
        page.locator(".shape-button").click()
        page.get_by_text("ساخت دسته از شیپ‌فایل",exact=True).click()
        page.get_by_label("پوشهٔ والد").fill("عراق / آزمایش")
        page.get_by_label("نام دستی دسته").fill("هر دو محله")
        page.get_by_text("ذخیره و دسته‌بندی تصاویر").click()
        expect(page.locator(".district-banner")).to_contain_text("هر دو محله")
        expect(page.locator("article")).to_have_count(2)
        expect(card.locator(".coverage-pair strong").last).to_have_text("—")
    area.unlink()
    with launch(browser,catalog) as (page,reads):
        expect(page.locator(".district-list button")).to_have_count(3)
        category(page,WEST).click()
        expect(page.locator("article").filter(has_text="shared.tif")).to_contain_text("آخرین سنجش")
        image(folder/"new.tif",(45.1,33.2,45.3,33.6))
        page.locator("button.add").click()
        page.get_by_title("بررسی مجدد پوشه").click()
        expect(category(page,EAST).locator("small")).to_have_text("۲",timeout=10000)
        category(page,EAST).click()
        expect(page.locator("article")).to_have_count(2)
        expect(page.locator("article").filter(has_text="new.tif")).to_have_count(1)
        page.set_viewport_size({"width":390,"height":800})
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert not reads
    assert all(f.read_bytes()==data for f,data in originals.items() if f!=area)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser,Path(tmp))
        browser.close()
        print("Offline district import, overlap, cache, restart and rescan passed.")
