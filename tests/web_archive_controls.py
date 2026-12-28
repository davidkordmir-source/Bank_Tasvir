"""Offline main.py browser regression. Only temporary synthetic rasters are used."""
import json
import os
from pathlib import Path
import shutil
import tempfile

from playwright.sync_api import expect, sync_playwright
from district_smoke import image, launch
from bank import catalog


def library(page, view):
    return page.locator(f".library [data-view='{view}']")


def add(page, folder):
    page.locator("button.add").click()
    page.locator("#folder").fill(str(folder))
    page.get_by_text("شروع فهرست‌سازی", exact=True).click()


def check(browser, base):
    profile = base/"profile"
    folder = base/"تصاویر محلی"
    child = folder/"مرتع 🌿"
    child.mkdir(parents=True)
    valid = child/"meadow.tif"
    missing = folder/"بدون مکان.tif"
    broken = folder/"خراب.tif"
    image(valid, (7, 46, 8, 47))
    image(missing, None)
    broken.write_bytes(b"synthetic unreadable TIFF")
    before = {p:p.read_bytes() for p in (valid,missing,broken)}

    with launch(browser, profile, offline_start=True) as (page, _):
        page.set_default_timeout(45000)
        add(page, folder)
        expect(page.locator("article")).to_have_count(3)
        expect(page.locator(".card-locate")).to_have_count(1)
        library(page, "failed").click()
        row = page.locator("article",has_text=broken.name)
        row.locator(".card").click(button="right")
        menu = page.locator("dialog.archive-menu")
        if os.name!="nt":
            expect(menu.locator(".reveal-file")).to_be_disabled()
        menu.get_by_text("گزارش بررسی تصویر").click()
        report = page.get_by_role("dialog",name="گزارش بررسی تصویر")
        expect(report.locator("details")).to_be_visible()
        with page.expect_download() as downloaded:
            report.get_by_text("ذخیرهٔ گزارش JSON").click()
        data = json.loads(downloaded.value.path().read_bytes())
        assert "name" not in data and data["code"]=="malformed" and data["reason"] and data["stage"]
        assert data["checked_at"] and data["diagnostics"] and data["advice"]
        assert str(folder) not in json.dumps(data,ensure_ascii=False) and "path" not in data
        report.get_by_label("نام تصویر در خروجی درج شود").check()
        with page.expect_download() as downloaded:
            report.get_by_text("ذخیرهٔ گزارش JSON").click()
        named = json.loads(downloaded.value.path().read_bytes())
        assert named=={**data,"name":broken.name}
        report.get_by_label("بستن",exact=True).click()
        library(page, "missing").click()
        expect(page.locator("article")).to_have_count(1)
        page.get_by_title("نمای فهرست",exact=True).click()
        card = page.locator("article",has_text=missing.name)
        card.locator(".card").click()
        detail = page.get_by_role("dialog",name=missing.name)
        expect(detail.get_by_text("نمایش روی نقشه")).to_have_count(0)
        expect(detail.locator("form")).to_have_count(0)
        detail.get_by_text("پنهان کردن از آرشیو").click()
        hide = page.get_by_role("dialog",name="پنهان کردن از آرشیو")
        expect(hide).to_contain_text(str(missing))
        hide.get_by_text("انصراف").click()
        detail.get_by_label("بستن",exact=True).click()
        expect(library(page,"hidden").locator("small")).to_have_text("۰")
        card.locator(".favorite").click()
        expect(card.locator(".favorite")).to_have_attribute("aria-pressed","true")
        card.locator(".card").click(button="right")
        menu.get_by_text("پنهان کردن از آرشیو").click()
        hide.get_by_text("فقط پنهان شود").click()
        expect(library(page,"hidden").locator("small")).to_have_text("۱")
        expect(card).to_have_count(0)
        page.locator("button.add").click()
        page.get_by_title("بررسی مجدد پوشه").click()
        expect(page.locator("article")).to_have_count(2)
        expect(library(page,"hidden").locator("small")).to_have_text("۱")
        page.unroute_all(behavior="wait")
        print("PASS local report, JSON privacy, list/grid context menu, cancellation, hide and rescan",flush=True)

    # Recreate an old manual point in the disposable profile before reopening it.
    with catalog.connection(profile/"catalog.sqlite") as db:
        db.execute("""UPDATE images SET manual=1,lon=8,lat=46,west=8,east=8,north=46,south=46,
                      country='synthetic marker' WHERE name=?""", (missing.name,))
    with launch(browser, profile, offline_start=True) as (page, _):
        page.set_default_timeout(45000)
        expect(library(page,"hidden").locator("small")).to_have_text("۱")
        library(page,"hidden").click()
        row = page.locator("article",has_text=missing.name)
        expect(row).to_have_count(1)
        expect(row.locator("img,.card-locate,.favorite")).to_have_count(0)
        expect(page.locator(".atlas")).to_be_hidden()
        expect(page.locator("button.export")).to_be_disabled()
        row.locator(".card").click(button="right")
        menu = page.locator("dialog.archive-menu")
        expect(menu.locator(".reveal-file")).to_have_count(0)
        menu.get_by_text("بازگردانی به آرشیو").click()
        page.get_by_text("بازگردانی تصویر",exact=True).click()
        expect(library(page,"hidden").locator("small")).to_have_text("۰")
        library(page,"missing").click()
        expect(row.locator(".favorite")).to_have_attribute("aria-pressed","true")
        expect(row.locator(".card-locate")).to_have_count(0)
        expect(page.locator(".geo-marker")).to_have_count(0)
        expect(row).not_to_contain_text("synthetic marker")
        page.locator(".studio-link").click()
        studio = page.locator("dialog.studio")
        tile = studio.locator(".st-card",has_text=missing.name)
        tile.click(button="right")
        menu.get_by_text("گزارش بررسی تصویر").click()
        report = page.get_by_role("dialog",name="گزارش بررسی تصویر")
        expect(report.locator("details")).to_be_visible()
        page.keyboard.press("Escape")
        expect(studio.get_by_title("نمایش روی کره")).to_have_count(0)
        studio.get_by_label("بستن گالری").click()
        library(page,"all").click()
        expect(page.locator(".card-locate")).to_have_count(1)
        print("PASS restart, restore, favorite retention, legacy-point isolation and Studio menu",flush=True)

        page.locator(".studio-link").click()
        meadow = studio.locator(".st-card",has_text=valid.name)
        meadow.click()
        studio.get_by_text("افزودن به میز کار",exact=True).click()
        expect(studio.locator(".st-ok")).to_be_visible()
        meadow.click(button="right")
        menu.get_by_text("پنهان کردن از آرشیو").click()
        page.get_by_text("فقط پنهان شود",exact=True).click()
        expect(studio.locator(".st-queue[data-view=hidden] small")).to_have_text("۱")
        expect(meadow).to_have_count(0)
        expect(studio.get_by_title("میز کار",exact=True).locator("small")).to_have_count(0)
        studio.locator(".st-queue[data-view=hidden]").click()
        hidden = page.locator(".hidden-photo",has_text=valid.name)
        expect(hidden.locator(".card-locate")).to_have_count(0)
        hidden.locator(".restore-file").click()
        page.get_by_text("بازگردانی تصویر",exact=True).click()
        expect(library(page,"hidden").locator("small")).to_have_text("۰")
        library(page,"all").click()
        expect(page.locator(".card-locate")).to_have_count(1)
        page.locator(".studio-link").click()
        expect(studio.get_by_title("میز کار",exact=True).locator("small")).to_have_text("۱")
        studio.get_by_label("بستن گالری").click()
        print("PASS Studio hide, restore and board retention",flush=True)

        add(page, child)
        expect(page.locator(".dialog-content [role=alert]")).to_contain_text("هم‌پوشانی")
        expect(page.locator(".source-list>div")).to_have_count(1)
        other = base/"باغ"
        other.mkdir()
        same_name = other/valid.name
        image(same_name,(9,46,10,47))
        kept = same_name.read_bytes()
        page.locator("#folder").fill(str(other))
        page.get_by_text("شروع فهرست‌سازی",exact=True).click()
        expect(page.locator("article")).to_have_count(4)
        page.locator("button.add").click()
        roots = page.locator(".source-list>div")
        expect(roots).to_have_count(2)
        top = roots.filter(has=page.get_by_text(str(folder),exact=True))
        top.locator(".remove-source").click()
        remove = page.get_by_role("dialog",name="حذف پوشه از فهرست")
        expect(remove).to_contain_text(str(folder))
        remove.get_by_text("انصراف").click()
        expect(roots).to_have_count(2)
        top.locator(".remove-source").click()
        remove.get_by_text("فقط از فهرست حذف شود").click()
        expect(roots).to_have_count(1)
        page.get_by_label("بستن",exact=True).click()
        expect(page.locator("article")).to_have_count(1)
        expect(page.locator("article")).to_contain_text(valid.name)
        add(page, folder)
        expect(page.locator("article")).to_have_count(4)
        expect(row.locator(".favorite")).to_have_attribute("aria-pressed","true")

        # Simulate the Windows capability and a refused reveal, never execute a shell.
        origin = page.url.rstrip("/")
        def windows(route):
            status = route.fetch().json()
            route.fulfill(json={**status,"windows":True})
        page.route(origin+"/api/status",windows)
        page.route(origin+"/api/reveal",lambda r:r.fulfill(status=400,json={"error":"پوشه در دسترس نیست"}))
        page.reload()
        page.locator("article",has_text=valid.name).first.locator(".card").click(button="right")
        with page.expect_request(origin+"/api/reveal") as sent:
            menu.locator(".reveal-file").click()
        request = sent.value
        assert request.method=="POST" and list(request.post_data_json)==["id"]
        assert type(request.post_data_json["id"]) is int
        expect(menu.get_by_role("alert")).to_have_text("پوشه در دسترس نیست")
        page.unroute_all(behavior="wait")
    assert before=={p:p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    assert same_name.read_bytes()==kept
    print("PASS overlap rejection, independent folder removal/cancellation/re-add, simulated reveal error, zero external requests, files unchanged",flush=True)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        expect.set_options(timeout=45000)
        try:
            check(browser,Path(tmp))
        finally:
            browser.close()
