"""Classic offline UI with actual map drag, GeoJSON replacement, live changes and restart."""
from pathlib import Path
import shutil
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch, category
from streets_smoke import frame
from test_regions import image, populate, INNER


def run(browser, root, capture=False):
    data = root/"catalog"
    folder = root/"scenes"
    populate(folder)
    with launch(browser,data,offline_start=True) as (page,reads):
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        cards = page.locator("article")
        expect(cards).to_have_count(11,timeout=20000)
        frame(page,44.2,33.2,44.9,33.9)
        expect(cards).to_have_count(8,timeout=10000)
        page.locator(".draw-region").click()
        expect(page.locator(".draw-message")).to_be_visible()
        box = page.locator(".map").bounding_box()
        cx,cy = box["x"]+box["width"]/2, box["y"]+box["height"]/2
        page.mouse.move(cx-100,cy-95)
        page.mouse.down()
        page.mouse.move(cx+100,cy+95,steps=6)
        page.mouse.up()
        expect(page.locator(".draw-message")).to_have_count(0)
        expect(cards).to_have_count(8)
        page.locator(".edit-region").click()
        page.get_by_label("نام محدوده",exact=True).fill("روستای آفتاب")
        page.get_by_label("مسیر والد (اختیاری)").fill("استان / شهرستان")
        page.locator("dialog .primary").click()
        expect(category(page,"روستای آفتاب")).to_contain_text("۸",timeout=10000)
        expect(cards).to_have_count(8)
        if capture:
            page.wait_for_load_state("networkidle")
            page.screenshot(path="/tmp/b14-web.png")
        scope = page.get_by_label("فیلتر در محدوده")
        scope.select_option("cloudy")
        expect(cards).to_have_count(5)
        page.locator(".threshold").click()
        page.locator("dialog input").fill("۴۵")
        page.locator("dialog .primary").click()
        expect(cards).to_have_count(2)
        scope.select_option("estimated")
        expect(cards).to_have_count(1)
        expect(cards).to_contain_text("RGB.tif")
        page.locator(".edit-region").click()
        page.get_by_label("نام محدوده",exact=True).fill("روستای جدید")
        page.locator("dialog .primary").click()
        expect(category(page,"روستای جدید")).to_contain_text("۸")
        image(folder/"new.tif",INNER)
        expect(cards).to_have_count(9,timeout=15000)
        (folder/"new.tif").rename(root/"removed.tif")
        expect(cards).to_have_count(8,timeout=20000)
        expect(category(page,"روستای جدید")).to_contain_text("۸")
        assert not reads
        page.unroute_all(behavior="wait")
    with launch(browser,data,offline_start=True) as (page,reads):
        page.on("dialog",lambda dialog:dialog.accept())
        for key,name in (("missing","missing.tif"),("failed","broken.tif")):
            page.locator('[data-view="'+key+'"]').click()
            expect(page.locator("article")).to_have_count(1)
            expect(page.locator("article")).to_contain_text(name)
        category(page,"روستای جدید").click()
        expect(page.locator("article")).to_have_count(8)
        frame(page,45.1,34.1,45.3,34.3)
        expect(page.locator("article")).to_have_count(1)
        page.locator(".edit-region").click()
        page.locator("dialog select").select_option(index=1)
        page.locator("dialog .primary").click()
        expect(category(page,"روستای جدید")).to_contain_text("۱")
        expect(page.locator("article")).to_contain_text("outside.tif")
        page.set_viewport_size({"width":390,"height":800})
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        page.locator(".edit-region").click()
        page.locator(".remove-region").click()
        expect(page.locator(".district-list button")).to_have_count(0)
        expect(page.locator("article")).to_have_count(11)
        page.set_viewport_size({"width":1440,"height":1000})
        a,b = root/"two",root/"three"
        for path in (a,b):
            path.mkdir()
            image(path/"extra.tif",INNER)
        page.locator("button.add").click()
        page.locator("#folder").fill(str(a)+"\n"+str(b))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(13,timeout=18000)
        page.locator("button.add").click()
        toggle = page.locator(".toggle-source")
        expect(toggle).to_have_count(3)
        toggle.first.click()
        expect(page.locator("article")).to_have_count(2)
        expect(toggle.first).to_have_text("اتصال دوباره")
        toggle.first.click()
        expect(page.locator("article")).to_have_count(13)
        assert not reads
        page.unroute_all(behavior="wait")
    assert len(list(folder.iterdir())) == 11


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        run(browser,Path(tmp),"--capture" in sys.argv)
        browser.close()
    print("PASS disconnected Chromium, real drag, save, scope, threshold, live files, restart, GeoJSON reshape and delete")
