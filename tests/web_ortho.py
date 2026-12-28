"""Offline Chromium workflow from main.py. Only disposable synthetic landscape data."""
from hashlib import sha256
import json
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
from test_ortho_formats import make_jp2
from test_ortho_model import make_scene


def fixtures(folder):
    _, _, rpc = make_scene(folder, size=512)
    raw, _, _ = make_scene(folder.parent / "external", size=512, embedded=False)
    raw.rename(folder / "grassland.btf")
    make_jp2(folder / "pasture.JP2", value=311)
    make_jp2(folder / "river.j2k", size=512, georef=False, value=217)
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
        page.set_default_timeout(45000)
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(7, timeout=45000)
        page.locator(".wb-link").click()
        with page.expect_response(lambda r:r.url.endswith('/api/ortho') and
                                  r.request.post_data_json.get('action')=='formats') as capabilities:
            page.get_by_role("button", name="تولید ارتوفوتو", exact=True).click()
        drivers = capabilities.value.json()
        assert drivers['jp2'] and drivers['jp2_write']
        panel = page.locator(".ortho")
        guide = panel.locator(".ortho-formats")
        expect(guide.locator("summary")).to_contain_text("JP2 فعال")
        expect(guide.locator("summary")).to_contain_text("ECW فعال" if drivers['ecw'] else "ECW غیرفعال")
        guide.locator("summary").click()
        expect(guide).to_contain_text("OpenJPEG")
        if not drivers['ecw_installed']:
            expect(guide).to_contain_text("GeoTIFF")
        guide.locator("summary").click()
        output = panel.get_by_label("قالب خروجی")
        expect(output).to_have_value("tif")
        # Check HTMLOptionElement.disabled directly across Playwright versions.
        expect(output.locator("option[value=jp2]")).to_have_js_property("disabled", False)
        if not drivers['ecw_write']:
            expect(output.locator("option[value=ecw]")).to_have_js_property("disabled", True)
        stage = panel.locator(".ortho-stage")
        preview = panel.get_by_role("button", name="پیش‌نمایش", exact=True)
        create = panel.get_by_role("button", name="تولید GeoTIFF")
        source = panel.get_by_label("تصویر ماهواره‌ای")
        spacing = panel.get_by_label("اندازهٔ پیکسل")
        confirmed = panel.get_by_role("checkbox")
        dem = panel.get_by_label("مدل ارتفاع تک‌باند")
        expect(dem.locator("option").filter(has_text="pasture.JP2")).to_have_count(0)
        expect(preview).to_be_disabled()
        select_file(source, "meadow.tif")
        select_file(dem, "terrain.tif")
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
        panel.get_by_text("مدل سنجندهٔ داخل تصویر یا فایل RPC").click()
        panel.get_by_label("فایل مدل RPC").set_input_files(
            {"name": "rpc.json", "mimeType": "application/json", "buffer": rpc.encode()})
        expect(panel.get_by_label("مدل RPC", exact=True)).to_have_value(rpc)
        preview.click()
        expect(create).to_be_enabled()
        print("Missing model rejected, external local JSON model preview passed")

        select_file(source, "river.j2k")
        expect(confirmed).not_to_be_checked()
        expect(panel.get_by_label("مدل RPC", exact=True)).to_have_value("")
        confirmed.check()
        preview.click()
        expect(stage.get_by_role("alert")).to_be_visible()
        expect(create).to_be_disabled()
        panel.get_by_label("فایل مدل RPC").set_input_files(
            {"name": "oversize.txt", "mimeType": "text/plain", "buffer": b"x"*65537})
        expect(panel.locator(".ortho-text [role=alert]")).to_be_visible()
        expect(preview).to_be_disabled()
        xml = "<RPC>" + "".join(f"<{k}>{v}</{k}>" for k,v in json.loads(rpc).items()) + "</RPC>"
        panel.get_by_label("فایل مدل RPC").set_input_files(
            {"name": "river.xml", "mimeType": "application/xml", "buffer": xml.encode()})
        expect(panel.get_by_label("مدل RPC", exact=True)).to_have_value(xml)
        expect(preview).to_be_enabled()
        preview.click()
        expect(create).to_be_enabled()
        output.select_option("jp2")
        expect(create).to_be_disabled()
        preview.click()
        expect(create).to_be_enabled()
        create.click()
        expect(stage.locator(".wb-path")).to_be_visible()
        sensor = Path(stage.locator(".wb-path").inner_text())
        assert sensor != first
        with rasterio.open(sensor / "ortho.tif") as ds:
            assert ds.crs.to_epsg()==32632 and ds.count==1 and ds.dtypes==("uint16",)
            assert np.mean(ds.dataset_mask()>0)>.65
            np.testing.assert_array_equal(ds.read(1,masked=True).compressed(),217)
            with rasterio.open(sensor / "ortho.jp2") as copy:
                assert copy.driver=="JP2OpenJPEG" and copy.crs==ds.crs and copy.transform.almost_equals(ds.transform)
                np.testing.assert_array_equal(copy.read(1),ds.read(1))
                np.testing.assert_array_equal(copy.read(copy.count)>0,ds.dataset_mask()>0)
        expect(stage.locator(".ortho-extra")).to_contain_text("ortho.jp2")
        stage.locator(".ortho-extra summary").click()
        expect(stage.locator(".ortho-extra code")).to_have_text(sha256((sensor/"ortho.jp2").read_bytes()).hexdigest())
        print("JPEG 2000 codestream: RPC required, XML + DEM, GeoTIFF and JP2 with alpha passed")

        panel.get_by_role("button", name="ارتوفوتوی آماده").click()
        expect(page.get_by_title("بستن کارگاه")).to_be_in_viewport()
        options = panel.get_by_label("افزودن ارتوفوتو")
        expect(options.locator("option").filter(has_text="river.j2k")).to_have_js_property("disabled", True)
        select_file(options, "pasture.JP2")
        expect(confirmed).not_to_be_checked()
        expect(preview).to_be_disabled()
        confirmed.check()
        spacing.fill("2")
        panel.get_by_label("بازنمونه‌گیری").select_option("nearest")
        preview.click()
        expect(create).to_be_enabled()
        create.click()
        expect(stage.locator(".wb-path")).to_be_visible()
        converted = Path(stage.locator(".wb-path").inner_text())
        assert converted not in (first, sensor)
        with rasterio.open(converted / "ortho.tif") as ds:
            assert ds.driver=="GTiff" and ds.crs.to_epsg()==32632 and ds.shape==(128,128)
            assert ds.transform==from_origin(500000,4990000,2,2) and ds.dataset_mask().all()
            np.testing.assert_array_equal(ds.read(1),311)
        with rasterio.open(converted / "ortho.jp2") as ds:
            assert ds.driver=="JP2OpenJPEG" and ds.crs.to_epsg()==32632 and ds.shape==(128,128)
            np.testing.assert_array_equal(ds.read(1),311)
        output.select_option("tif")
        panel.get_by_label("خروج از موزاییک").click()
        print("Real JP2 matched source grid and pixels; DEM exclusion and decoder guide passed")
        panel.get_by_text("جست‌وجو در تمام پوشه‌های متصل").click()
        panel.get_by_label("جست‌وجوی فایل").fill("field")
        panel.get_by_role("button", name="جست‌وجو", exact=True).click()
        expect(panel.locator(".ortho-search p")).to_contain_text("۲ فایل")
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
    expect.set_options(timeout=45000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp))
        browser.close()
