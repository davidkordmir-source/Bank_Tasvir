"""Disconnected Chromium through the normal launcher, including an artificial DEM."""
from pathlib import Path
import shutil
import tempfile
from playwright.sync_api import sync_playwright, expect
from district_smoke import launch
from test_globe import scene
from test_landscape import fixture
from bank import catalog, scan, studio, geo


def check(browser,root):
    folder,cabinet = root/"samples",root/"catalog"
    folder.mkdir()
    cabinet.mkdir()
    path = cabinet/"catalog.sqlite"
    atlas = geo.Atlas()
    catalog.initialize(path,atlas)
    for year in (2019,2022):
        fixture(folder/f"Season {year}.tif",year)
    scene(folder/"Synthetic height.tif",True)
    scanner = scan.Scanner(path,atlas)
    try:
        scanner.start(folder)
        scanner.worker.join(60)
        assert scanner.snapshot()["phase"]=="done"
        with catalog.connection(path) as db:
            for item in catalog.results(db,{"q":"season"})["items"]:
                studio.modify(db,scanner,dict(action="pin",id=item["id"]))
    finally:
        scanner.close()
    with launch(browser,cabinet,offline_start=True) as (page,_):
        page.set_default_timeout(120000)
        origin = page.url.rstrip("/")
        page.route(origin+"/api/globe**",lambda r:r.fulfill(response=r.fetch(timeout=120000)))
        page.route(origin+"/api/landscape",lambda r:r.fulfill(response=r.fetch(timeout=120000)))
        expect(page.locator("article")).to_have_count(3,timeout=60000)
        page.locator(".studio-link").click()
        page.get_by_title("میز کار",exact=True).click()
        page.get_by_title("پوشش زمین",exact=True).click()
        dialog = page.get_by_role("dialog",name="پوشش زمین و تفاوت فصلی")
        dialog.locator("select").first.select_option(index=1)
        dialog.locator("select").last.select_option(index=2)
        dialog.get_by_text("تحلیل پهنه",exact=True).click()
        result = dialog.locator("section")
        expect(result).to_contain_text("2022-07-15",timeout=60000)
        expect(result).to_contain_text("۲۵٪",timeout=60000)
        dialog.get_by_label("بستن",exact=True).click()
        page.get_by_label("بستن گالری",exact=True).click()
        print("PASS web paired landscape summary",flush=True)
        page.locator(".globe-link").click()
        shell = page.locator(".earth-shell")
        shell.locator("select").last.select_option(label="Synthetic height.tif")
        status = shell.get_by_role("status").first
        expect(status).to_contain_text("زمین‌نما",timeout=120000)
        shell.get_by_text("چرخش زمین‌نما").click()
        expect(status).to_contain_text("45°",timeout=120000)
        page.keyboard.press("Escape")
        expect(shell).to_have_count(0,timeout=30000)
        page.unroute_all(behavior="wait")
        print("PASS offline globe and DEM rotation")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        try:
            check(browser,Path(tmp))
        finally:
            browser.close()
