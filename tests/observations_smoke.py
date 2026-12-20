"""Offline first-run workflow using real TIFF, BigTIFF and a local AOI."""
import argparse
import shutil
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch
from streets_smoke import frame
from test_observations import fixtures


def run(browser,base,capture):
    folder=base/"نمونه"
    folder.mkdir()
    fixtures(folder)
    originals={p:p.read_bytes() for p in folder.iterdir()}

    with launch(browser,base/"catalog",offline_start=True) as (page,reads):
        def shot(name):
            if capture:
                capture.mkdir(parents=True,exist_ok=True)
                page.wait_for_load_state("networkidle")
                page.locator("dialog").screenshot(path=capture/(name+".png"))
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(5,timeout=12000)
        frame(page,50,35,51,36)
        expect(page.locator(".metrics")).to_have_count(4)
        page.get_by_text("ماشین زمان محله",exact=True).click()
        page.wait_for_selector(".atlas.drawing")
        box=page.locator(".map").bounding_box()
        page.mouse.click(box["x"]+box["width"]/2+5,box["y"]+box["height"]/2)
        expect(page.locator(".time-frame img")).to_have_attribute("alt","first.tif")
        expect(page.locator(".time-list")).to_contain_text("تاریخ نامعلوم")
        expect(page.locator(".time-list")).to_contain_text("اعتبار نامعلوم")
        original=page.locator(".time-frame img").get_attribute("src")
        initial=page.locator(".extent").inner_text()
        page.get_by_label("نوار زمان",exact=True).press("ArrowRight")
        expect(page.locator(".time-frame img")).to_have_attribute("alt","second.btf")
        expect(page.locator(".extent")).to_have_text(initial)
        assert page.locator(".time-frame img").get_attribute("src")!=original
        shot("timeline")
        page.keyboard.press("Escape")
        for name in ("first.tif","second.btf"):
            page.locator("article").filter(has_text=name).locator(".compare-toggle").click()
        page.get_by_text("نقشهٔ تغییرات",exact=True).click()
        expect(page.locator(".change-layer")).to_be_visible()
        # Half of the Mercator raster spans 223 of 448 WGS84 rows.
        expect(page.locator(".change-count")).to_contain_text("۲۴٫۸۹٪")
        shot("changes")
        page.locator('dialog input[type=range]').press("Home")
        expect(page.locator(".change-count")).to_contain_text("۰٪")
        page.get_by_text("بازبینی دستی قبل و بعد").click()
        expect(page.locator(".swipe img")).to_have_count(2)
        page.keyboard.press("Escape")
        page.get_by_text("پوشش بیشتر با عکس کمتر",exact=True).click()
        page.get_by_label("هدف پوشش").fill("100")
        page.get_by_label("سقف تصاویر").fill("2")
        page.get_by_text("پیشنهاد تصاویر").click()
        expect(page.locator(".choices li")).to_have_count(2)
        expect(page.locator(".choices li").last).to_contain_text("۲۵٪")
        expect(page.locator(".plan-summary")).to_contain_text("۱۰۰٪")
        expect(page.locator(".review-map canvas.leaflet-zoom-animated").last).to_be_attached()
        shot("plan")
        page.get_by_label("سقف تصاویر").fill("1")
        page.get_by_text("پیشنهاد تصاویر").click()
        expect(page.locator(".plan-summary")).to_contain_text("۷۵٪")
        shot("remaining")
        assert not reads
    assert originals=={p:p.read_bytes() for p in folder.iterdir()}
    print("Offline point, timeline, change sensitivity, swipe and greedy AOI passed. Sources unchanged.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--capture",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=shutil.which("chromium"))
        run(browser,Path(tmp),args.capture)
        browser.close()
