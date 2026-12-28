"""Offline Chromium workflow from main.py. Only disposable synthetic landscape data."""
from hashlib import sha256
from pathlib import Path
import os
import shutil
import tempfile

import numpy as np
from playwright.sync_api import expect, sync_playwright
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform

from district_smoke import launch
from test_ortho_model import make_scene


def fixtures(folder):
    _, _, rpc = make_scene(folder, size=512)
    raw, _, _ = make_scene(folder.parent / "external", size=512, embedded=False)
    raw.rename(folder / "grassland.btf")
    for i in range(2):
        with rasterio.open(folder / f"field-{i}.tif", "w", driver="GTiff", width=320, height=160,
                           count=1, dtype="uint16", crs=32632, tiled=True,
                           transform=from_origin(500000 + 320*i, 4970000, 2, 2)) as ds:
            ds.write(np.arange(320*160, dtype="uint16").reshape(160, 320)+100*i, 1)
    return rpc


def checkpoints():
    # Independent fixture grid. Measured columns are displaced one pixel east.
    points = [(25, 25), (205, 80), (420, 140)]
    lon, lat = transform(32632, 4326, [500001 + 2*x for x, y in points], [4969999 - 2*y for x, y in points])
    return "id,lon,lat,column,row\n" + "".join(
        f"plot{i},{lon[i]},{lat[i]},{x+1},{y}\n" for i, (x, y) in enumerate(points))


def select_file(select, name):
    choice = select.locator("option").filter(has_text=name)
    expect(choice).to_have_count(1)
    select.select_option(choice.get_attribute("value"))


def hashes(folder):
    return {f: sha256(f.read_bytes()).digest() for f in folder.iterdir()}


def check(browser, base):
    folder = base / "دشت"
    rpc = fixtures(folder)
    original = hashes(folder)
    with launch(browser, base / "catalog", offline_start=True) as (page, _):
        page.set_default_timeout(20000)
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(5, timeout=45000)
        page.locator(".wb-link").click()
        page.get_by_role("button", name="تولید ارتوفوتو", exact=True).click()
        panel = page.locator(".ortho")
        stage = panel.locator(".ortho-stage")
        preview = panel.get_by_role("button", name="پیش‌نمایش", exact=True)
        create = panel.get_by_role("button", name="تولید GeoTIFF")
        source = panel.get_by_label("تصویر ماهواره‌ای")
        spacing = panel.get_by_label("اندازهٔ پیکسل")
        confirmed = panel.get_by_role("checkbox")
        expect(preview).to_be_disabled()
        select_file(source, "meadow.tif")
        select_file(panel.get_by_label("مدل ارتفاع تک‌باند"), "terrain.tif")
        expect(preview).to_be_disabled()
        confirmed.check()
        spacing.fill("۰")
        preview.click()
        expect(stage.get_by_role("alert")).to_be_visible()
        spacing.fill("۳")
        panel.get_by_label("بازنمونه‌گیری").select_option("bilinear")
        preview.click()
        expect(create).to_be_enabled()
        expect(stage.locator("img")).to_be_visible()
        expect(stage.locator(".ortho-numbers")).to_contain_text("32632")
        expect(stage.locator(".wb-path")).to_have_count(0)
        panel.get_by_label("کد EPSG").fill("۳۲۶۳۲")
        expect(create).to_be_disabled()
        preview.click()
        expect(create).to_be_enabled()
        if shot := os.getenv("BANK_ORTHO_SCREENSHOT"):
            page.screenshot(path=shot)
        create.click()
        expect(stage.locator(".wb-path")).to_be_visible()
        first = Path(stage.locator(".wb-path").inner_text())
        assert all((first / name).is_file() for name in ("ortho.tif", "preview.png", "report.json"))
        with rasterio.open(first / "ortho.tif") as ds:
            assert ds.crs.to_epsg() == 32632 and ds.res == (3, 3)
            assert ds.count == 3 and np.mean(ds.dataset_mask() > 0) > .65
        print("Embedded RPC, terrain, Persian grid fields, bilinear preview, invalidation and export passed")

        select_file(source, "grassland.btf")
        confirmed.check()
        preview.click()
        expect(stage.get_by_role("alert")).to_be_visible()
        expect(create).to_be_disabled()
        panel.get_by_text("مدل سنجندهٔ داخل تصویر یا JSON").click()
        panel.get_by_label("فایل مدل RPC").set_input_files(
            {"name": "rpc.json", "mimeType": "application/json", "buffer": rpc.encode()})
        expect(panel.get_by_label("مدل RPC", exact=True)).to_have_value(rpc)
        preview.click()
        expect(create).to_be_enabled()
        print("Missing model rejected, external local JSON model preview passed")

        panel.get_by_role("button", name="ارتوفوتوی آماده").click()
        panel.get_by_text("جست‌وجو در تمام پوشه‌های متصل").click()
        panel.get_by_label("جست‌وجوی فایل").fill("field")
        panel.get_by_role("button", name="جست‌وجو", exact=True).click()
        expect(panel.locator(".ortho-search p")).to_contain_text("۲ فایل")
        options = panel.get_by_label("افزودن ارتوفوتو")
        select_file(options, "field-0")
        select_file(options, "field-1")
        panel.get_by_label("افزایش اولویت").last.click()
        expect(panel.locator(".ortho-source").first).to_contain_text("field-1")
        confirmed.check()
        spacing.fill("2")
        panel.get_by_label("بازنمونه‌گیری").select_option("nearest")
        preview.click()
        expect(create).to_be_enabled()
        create.click()
        expect(stage.locator(".wb-path")).to_be_visible()
        second = Path(stage.locator(".wb-path").inner_text())
        assert first != second
        with rasterio.open(second / "ortho.tif") as ds:
            assert ds.shape == (160, 480) and ds.dataset_mask().all()
            assert ds.read(1)[0, 170] == 110  # First valid input wins in overlap.
        panel.get_by_text("بررسی دقت با نقاط مستقل").click()
        panel.get_by_label("نقاط بررسی", exact=True).fill(checkpoints())
        panel.get_by_text("ثبت گزارش دقت").click()
        expect(stage.locator(".ortho-accuracy")).to_contain_text("۲ متر")
        reports = list(second.glob("check-*.json"))
        assert len(reports) == 1
        panel.get_by_label("نقاط بررسی", exact=True).fill("id,lon,lat,column,row")
        expect(stage.locator(".ortho-accuracy")).to_contain_text("آخرین گزارش موفق ذخیره‌شده")
        panel.get_by_text("ثبت گزارش دقت").click()
        expect(stage.get_by_role("alert")).to_be_visible()
        expect(stage.locator(".ortho-accuracy")).to_contain_text(reports[0].name)
        assert list(second.glob("check-*.json")) == reports
        print("Search, orthomosaic priority, output mask, known checkpoint residual and report passed")
        page.set_viewport_size({"width": 390, "height": 844})
        assert panel.evaluate("x=>x.scrollWidth<=x.clientWidth")
        page.get_by_title("بستن کارگاه").click()
        page.locator(".wb-link").click()
        page.get_by_role("button", name="تولید ارتوفوتو", exact=True).click()
        expect(stage.locator(".wb-path")).to_have_text(str(second))
        expect(create).to_be_disabled()
        page.unroute_all(behavior="wait")
    assert hashes(folder) == original
    print("Mobile layout, reopen, unchanged sources and zero external requests passed")


if __name__ == "__main__":
    expect.set_options(timeout=20000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp))
        browser.close()
