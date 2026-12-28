"""Offline v0.16 workbench through main.py, with a disposable catalogue and rasters."""
from hashlib import sha256
from pathlib import Path
import shutil
import tempfile

import numpy as np
from playwright.sync_api import expect, sync_playwright
import rasterio
from rasterio.transform import from_bounds

from district_smoke import launch


def fixtures(folder):
    folder.mkdir()
    y, x = np.indices((768, 1024), dtype='uint16')
    for i in range(12):
        with rasterio.open(folder/f"دشت-{i:02}.tif", "w", driver="GTiff", width=1024, height=768,
                           count=3, dtype="uint16", crs="EPSG:4326", tiled=True, compress="deflate",
                           predictor=2, transform=from_bounds(46, 31, 48, 32.5, 1024, 768)) as ds:
            ds.write(np.array([x, y, x+y+i]))
            ds.update_tags(DATE_ACQUIRED=f"{2010+i}-01-01", SENSOR_ID="Synthetic RGB", CLOUD_COVER=str(5*i))


def hashes(folder):
    return {f: sha256(f.read_bytes()).digest() for f in folder.iterdir()}


def check(browser, base):
    catalog, folder = base/"catalog", base/"آرشیو"
    fixtures(folder)
    original = hashes(folder)
    with launch(browser, catalog, offline_start=True) as (p, _):
        p.set_default_timeout(20000)
        p.on("dialog", lambda dialog: dialog.accept())
        p.locator("button.add").click()
        p.locator("#folder").fill(str(folder))
        p.get_by_text("شروع فهرست‌سازی").click()
        expect(p.locator("article")).to_have_count(12, timeout=60000)
        p.locator(".wb-link").click()
        wb = p.locator("dialog.wb")
        ranks = wb.locator(".wb-rank")
        expect(ranks).to_have_count(12)
        wb.get_by_label("اولویت").select_option("clear")
        expect(ranks.first).to_contain_text("دشت-00")
        wb.get_by_label("از تاریخ برداشت").fill("2014-01-01")
        wb.get_by_label("حداکثر ابر").fill("25")
        expect(ranks).to_have_count(2)
        expect(ranks.first).to_contain_text("دشت-04")
        wb.get_by_label("پردازش رنگ").select_option("cpu")
        expect(wb.locator(".wb-bottom strong")).to_have_text("CPU")
        canvas = wb.locator(".wb-frame canvas:visible")
        pixel = "el => Array.from(el.getContext('2d').getImageData(180, 90, 1, 1).data)"
        before = canvas.evaluate(pixel)
        wb.get_by_label("روشنایی").press("End")
        p.wait_for_function("""() => {
            const c=document.querySelector('.wb-frame canvas:not([hidden])')
            return c && c.getContext('2d').getImageData(180,90,1,1).data[0]===255;
        }""")
        assert before[0] < 255 and before[3] == 255
        wb.get_by_title("بازنشانی رنگ").click()
        # Ignore late replies from initial sizing/filter requests. The first
        # explicit view bounds come from the zoom action, then from the pan.
        view=wb.locator(".wb-map")
        expect(view).to_have_attribute("aria-busy","false")
        def changed_view(response):
            return response.url.endswith("/api/mosaic") and bool(response.request.post_data_json.get("bounds"))
        with p.expect_response(changed_view) as zoom:
            wb.get_by_title("نزدیک‌تر").click()
        assert zoom.value.json()["bounds"] == [46.5, 31.375, 47.5, 32.125]
        expect(view).to_have_attribute("aria-busy","false")
        with p.expect_response(changed_view) as pan:
            view.press("ArrowRight")
        assert pan.value.json()["bounds"][0] > 46.5
        expect(view).to_have_attribute("aria-busy","false")
        print("Mosaic, ranking, filtering, display and keyboard pan/zoom passed")
        wb.get_by_title("شناور کردن پنل").first.click()
        floating = wb.locator(".wb-panel.floating")
        expect(floating).to_have_count(1)
        initial = floating.bounding_box()
        grip = floating.locator(".wb-grip").bounding_box()
        p.mouse.move(grip["x"]+10, grip["y"]+12)
        p.mouse.down()
        p.mouse.move(grip["x"]-130, grip["y"]+47, steps=4)
        p.mouse.up()
        assert floating.bounding_box()["x"] < initial["x"] - 50
        wb.get_by_title("چیدمان پنل‌ها").click()
        wb.get_by_label("نام چیدمان").fill("تحلیل دشت")
        wb.get_by_text("ذخیرهٔ چیدمان فعلی").click()
        expect(wb.locator(".wb-preset")).to_contain_text("تحلیل دشت")
        wb.get_by_text("پیش‌فرض", exact=True).click()
        expect(floating).to_have_count(0)
        wb.get_by_title("محاسبه روی این تصویر").first.click()
        expect(wb.locator(".wb-spectrum circle")).to_have_count(3)
        wb.get_by_label("ستون X").fill("10")
        wb.get_by_label("سطر Y").fill("20")
        wb.get_by_label("فرمول باندها").fill("B2 - B1")
        wb.get_by_text("محاسبهٔ پیش‌نمایش").click()
        expect(wb.locator(".wb-band strong")).to_have_text(["10", "20", "34"])
        expect(wb.locator(".wb-native ~ div strong")).to_have_text("10")
        wb.locator(".wb-native button").click(position={"x": 70.5, "y": 45.5})
        expect(wb.get_by_label("ستون X")).to_have_value("70")
        expect(wb.get_by_label("سطر Y")).to_have_value("45")
        wb.get_by_label("فرمول باندها").fill("invalid(B1)")
        wb.get_by_text("محاسبهٔ پیش‌نمایش").click()
        expect(wb.locator(".wb-stage [role=alert]")).to_be_visible()
        wb.get_by_label("فرمول باندها").fill("nd(B2, B1)")
        wb.get_by_text("محاسبهٔ پیش‌نمایش").click()
        expect(wb.locator(".wb-spectrum")).to_be_visible()
        print("Floating dock, saved layout, native values, formula and invalid input passed")
        wb.get_by_text("افزودن به صف").click()
        job = wb.locator(".wb-job").first
        expect(job).to_have_attribute("data-phase", "done")
        output = next(Path(job.locator(".wb-path").inner_text()).glob("*.tif"))
        with rasterio.open(output) as ds:
            assert ds.crs.to_epsg() == 4326 and ds.dtypes == ("float32",)
            assert abs(float(ds.read(1)[20, 10]) - 1/3) < 1e-6
        wb.get_by_text("پردازش جدید").click()
        wb.get_by_label("دامنهٔ پردازش").select_option("page")
        wb.get_by_text("افزودن به صف").click()
        job.get_by_text("مکث").click()
        expect(job).to_have_attribute("data-phase", "paused")
        job.get_by_text("ادامه").click()
        job.get_by_text("لغو کار").click()
        expect(job).to_have_attribute("data-phase", "cancelled")
        wb.get_by_text("پاک‌کردن سوابق پایان‌یافته").click()
        expect(wb.locator(".wb-job")).to_have_count(0)
        assert output.is_file()
        print("Batch processing, output values, pause, resume, cancel and clear passed")
        wb.get_by_text("پشتیبان و نمایه").click()
        expect(wb.locator(".wb-scan")).to_contain_text(str(folder))
        wb.get_by_label("نام پشتیبان").fill("ذخیرهٔ آزمایشی")
        wb.get_by_text("ساخت پشتیبان").click()
        expect(wb.locator(".wb-backup")).to_contain_text("ذخیرهٔ آزمایشی")
        wb.locator(".wb-backup button").click()
        expect(wb.locator(".wb-pending")).to_be_visible()
        wb.get_by_text("لغو بازیابی").click()
        expect(wb.locator(".wb-pending")).to_have_count(0)
        wb.locator(".wb-backup button").click()
        expect(wb.locator(".wb-pending")).to_be_visible()
        p.goto("about:blank",wait_until="networkidle")
        p.unroute_all(behavior="wait")
    with launch(browser, catalog, offline_start=True) as (p, _):
        p.set_default_timeout(20000)
        p.locator(".wb-link").click()
        wb = p.locator("dialog.wb")
        wb.get_by_text("پشتیبان و نمایه").click()
        expect(wb.locator(".wb-scan")).to_have_attribute("data-phase", "paused")
        expect(wb.locator(".wb-pending")).to_have_count(0)
        expect(wb.locator(".wb-backup")).to_have_count(2)
        wb.get_by_text("اتصال دوباره",exact=True).click()
        expect(wb.get_by_text("قطع پوشه",exact=True)).to_be_visible()
        wb.get_by_text("موزاییک مجازی").click()
        expect(wb.locator(".wb-rank")).to_have_count(12)
        wb.get_by_title("چیدمان پنل‌ها").click()
        wb.get_by_text("تحلیل دشت").click()
        expect(wb.locator(".wb-panel.floating")).to_have_count(1)
        p.set_viewport_size({"width": 390, "height": 844})
        wb.locator(".wb-drawers").get_by_text("رتبهٔ تصاویر").click()
        expect(wb.locator(".wb-panel.drawer .wb-rank")).to_have_count(12)
        wb.locator(".wb-panel.drawer").get_by_title("بستن پنل").click()
        assert wb.evaluate("el=>el.scrollWidth===el.clientWidth")
        wb.get_by_title("بستن کارگاه").click()
        expect(p.locator("article")).to_have_count(12)
        p.goto("about:blank",wait_until="networkidle")
        p.unroute_all(behavior="wait")
    assert hashes(folder) == original
    print("Offline safety backup, restore, reconnect, saved layout, mobile panels, originals passed")


if __name__ == "__main__":
    expect.set_options(timeout=20000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp))
        browser.close()
