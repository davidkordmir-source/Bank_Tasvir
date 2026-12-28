"""Disconnected browser, main.py and actual catalog/worker/output path."""
import json
from pathlib import Path
import shutil
import sys
import tempfile

import numpy as np
from playwright.sync_api import expect, sync_playwright
import rasterio

from district_smoke import launch
from resolution_fixtures import fields, vegetation, digest
from web_ortho import select_file


def check(browser, base, capture):
    folder = base/"باغ"
    folder.mkdir()
    ref = fields(folder/"دشت اول.tif")
    alt = fields(folder/"دشت دوم.tif", -.5, .25)
    nasa, reference = vegetation(folder, 4)
    original = {p:digest(p) for p in folder.iterdir()}
    with launch(browser, base/"catalog", offline_start=True) as (page, _):
        page.set_default_timeout(45000)
        # A browser must use a live catalog ID, even for an otherwise valid path.
        bad = page.evaluate("""async path=>{
          const r=await fetch('/api/resolution',{method:'POST',
            headers:{'X-Bank-Tasvir':'1','Content-Type':'application/json'},
            body:JSON.stringify({action:'preview',paths:[path],mode:'science',scale:2})});
          return [r.status,(await r.json()).error]
        }""",str(ref))
        assert bad[0]==400 and "شناسه" in bad[1] and str(ref) not in bad[1]
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(len(original))
        page.locator(".wb-link").click()
        page.get_by_role("button", name="افزایش وضوح", exact=True).click()
        panel = page.locator(".sr")
        stage = panel.locator(".ortho-stage")
        source = panel.get_by_label("تصویر ورودی", exact=True)
        preview = panel.get_by_role("button", name="پیش‌نمایش", exact=True)
        export = panel.get_by_role("button", name="تولید خروجی", exact=True)
        expect(preview).to_be_disabled()
        select_file(source, ref.name)
        expect(export).to_be_disabled()
        preview.click()
        expect(export).to_be_enabled()
        expect(stage).to_contain_text("۳ × ۴ متر")
        panel.get_by_role("button", name="۴×", exact=True).click()
        expect(export).to_be_disabled()
        panel.get_by_text("تنظیم باند و روشنایی", exact=True).click()
        bands = panel.get_by_label("باندها", exact=True)
        bands.fill("۹")
        preview.click()
        expect(stage.get_by_role("alert")).to_contain_text("باند")
        bands.fill("۳، ۲، ۱")
        preview.click()
        expect(export).to_be_enabled()
        export.click()
        path = stage.locator(".wb-path")
        expect(path).to_be_visible()
        with rasterio.open(Path(path.text_content())/"resolution.tif") as out, rasterio.open(ref) as ds:
            assert out.bounds == ds.bounds
            np.testing.assert_array_equal(out.read()[:,::4,::4], ds.read())
            np.testing.assert_array_equal(out.read_masks()[:,::4,::4], ds.read_masks())
        bands.fill("")
        panel.get_by_text("تنظیم باند و روشنایی", exact=True).click()
        panel.get_by_role("button", name="چندتصویری", exact=True).click()
        select_file(source, alt.name)
        expect(preview).to_be_disabled()
        panel.get_by_role("checkbox", name="ثبت هندسی").check()
        preview.click()
        expect(stage).to_contain_text("مشارکت حداقل دو تصویر")
        export.click()
        expect(path).to_be_visible()
        assert (Path(path.text_content())/"support.tif").is_file()
        panel.get_by_role("button", name="هوش مصنوعی", exact=True).click()
        select_file(source, (nasa or alt).name)
        panel.get_by_role("checkbox", name="شتاب OpenCL").check()
        output = panel.get_by_label("قالب خروجی")
        output.select_option("ecw")
        expect(preview).to_be_disabled()
        output.select_option("jp2")
        preview.click()
        expect(stage).to_contain_text("FSRCNN_x4")
        slider = stage.get_by_role("slider")
        slider.press("ArrowRight")
        expect(slider).to_have_value("51")
        stage.locator(".sr-photo").click(position={"x":120,"y":50})
        assert int(slider.input_value()) < 50
        slider.fill("50")
        expect(stage.locator("img").first).to_be_visible()
        if capture:
            page.set_viewport_size({"width":1440,"height":1090})
            page.evaluate("document.fonts.ready")
            page.screenshot(path=str(capture))
        export.click()
        expect(path).to_be_visible()
        final = Path(path.text_content())
        report = json.loads((final/"report.json").read_text())
        assert report["model"]["model"] == "FSRCNN_x4"
        assert digest(final/"resolution.jp2") == report["extra"]["sha256"]
        if nasa:
            with rasterio.open(final/"resolution.tif") as out:
                rmse = float(np.sqrt(np.mean((out.read().astype(float)-reference)**2)))
            print(f"NASA vegetation UI 4x, held-out display RMSE {rmse:.5f}/255")
        for width, height in ((1000, 680), (390, 844)):
            page.set_viewport_size({"width":width,"height":height})
            assert panel.evaluate("x=>x.scrollWidth<=x.clientWidth")
        page.get_by_title("بستن کارگاه").click()
        page.locator(".wb-link").click()
        page.get_by_role("button", name="افزایش وضوح", exact=True).click()
        expect(stage.locator(".wb-path")).to_have_text(str(final))
        expect(export).to_be_disabled()
        page.unroute_all(behavior="wait")
    assert {p:digest(p) for p in folder.iterdir()} == original
    print("PASS offline browser, three modes, data and mask identity, JP2, validation, responsive UI, no external requests")


if __name__ == "__main__":
    expect.set_options(timeout=45000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp), Path(sys.argv[1]) if len(sys.argv)>1 else None)
        browser.close()
