"""UI through the public loopback entry point in offline Chromium, using only synthetic data."""
import json
from pathlib import Path
import shutil
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch
from resolution_fixtures import fields, digest
from web_ortho import select_file


def button(scope, title):
    return scope.get_by_role("button", name=title, exact=True)


def check(browser, base, capture=None):
    folder = base/"باغ خصوصی"
    folder.mkdir()
    ref = fields(folder/"دشت یک.tif")
    alt = fields(folder/"دشت دو.tif", invert=True)
    originals = {p:digest(p) for p in (ref, alt)}
    profile = base/"data"
    with launch(browser, profile, offline_start=True) as (page, _):
        page.set_default_timeout(12000)
        page.on("dialog", lambda dialog: dialog.accept())
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(2)
        page.locator(".projects-link").click()
        wb = page.locator("dialog.wb")
        tabs = wb.locator(".wb-tabs")
        pj = wb.locator(".pj")
        title = pj.get_by_label("عنوان پروژه", exact=True)
        title.fill("بهار • مرور نمونه‌ها")
        pj.get_by_label("یادداشت پروژه").fill("انتخاب برای مرور آفلاین")
        source = pj.get_by_label("انتخاب تصویر آرشیو")
        select_file(source, ref.name)
        button(pj, "افزودن تصویر").click()
        pj.get_by_label("لایهٔ نقشه").check()
        pj.get_by_label("یادداشت تصویر").fill("ثبت مستقل در پروژه")
        pj.get_by_role("button",name="ویرایش لایه‌ها").click()
        cart = pj.locator("dialog.cart")
        cart.get_by_label("گروه", exact=True).fill("لایه‌های بهار")
        cart.get_by_label("شدت نمایش").fill("0.62")
        button(cart, "اعمال در پروژه").click()
        button(pj, "ذخیرهٔ پروژه").click()
        expect(pj.get_by_role("status")).to_contain_text("ذخیره شد")
        button(pj, "بررسی هش منابع").click()
        expect(pj.locator(".pj-image")).to_contain_text("هش تأیید شد")
        if capture:
            page.evaluate("document.fonts.ready")
            page.screenshot(path=str(capture/"web-projects.png"))
        button(tabs, "افزایش وضوح").click()
        panel = wb.locator(".sr")
        select_file(panel.get_by_label("تصویر ورودی", exact=True), ref.name)
        button(panel, "۴×").click()
        button(panel, "پیش‌نمایش").click()
        button(panel, "تولید خروجی").click()
        expect(panel.locator(".wb-path")).to_be_visible(timeout=30000)
        product = Path(panel.locator(".wb-path").text_content())
        button(tabs, "شناسنامه پردازش تصاویر").click()
        expect(pj.locator("pre")).to_contain_text(originals[ref])
        expect(pj.locator("pre")).to_contain_text(digest(product/"resolution.tif"))
        button(pj, "بررسی خروجی‌ها").click()
        expect(pj.locator("pre")).to_contain_text("هش تأیید شد")
        if capture:
            page.screenshot(path=str(capture/"web-history.png"))
        button(pj, "افزودن خروجی به پروژه").click()
        button(pj, "ذخیرهٔ پروژه").click()
        expect(pj.get_by_role("status")).to_contain_text("ذخیره شد")
        button(tabs, "شناسنامه پردازش تصاویر").click()
        button(pj, "تکرار تنظیمات").click()
        expect(button(panel, "۴×")).to_have_attribute("aria-pressed", "true")
        expect(button(panel, "تولید خروجی")).to_be_disabled()
        expect(button(panel, "پیش‌نمایش")).to_be_disabled()
        assert len(list(product.parent.iterdir())) == 1
        button(tabs, "مدیر پروژه‌ها").click()
        with page.expect_download() as downloaded:
            button(pj, "دریافت پروندهٔ سبک").click()
        name = base/"project.btproject"
        downloaded.value.save_as(name)
        raw = name.read_text()
        assert str(base) not in raw and alt.name not in raw
        doc = json.loads(raw)
        assert doc["items"][0]["layer"]["group"] == "لایه‌های بهار"
        assert doc["items"][0]["layer"]["opacity"] == .62
        assert doc["outputs"][0]["files"][0]["name"] == "resolution.tif"
        pj.get_by_label("پروندهٔ پروژه").set_input_files(name)
        expect(pj.locator(".pj-review")).to_contain_text(ref.name)
        button(pj, "انصراف").click()
        expect(pj.locator(".pj-entry")).to_have_count(1)
        pj.get_by_label("پروندهٔ پروژه").set_input_files(name)
        button(pj, "تأیید و وارد کردن").click()
        expect(pj.locator(".pj-entry")).to_have_count(2)
        expect(pj.locator(".pj-image")).to_contain_text("نیاز به اتصال")
        button(pj, "یافتن منابع جابه‌جا شده").click()
        expect(pj.locator(".pj-review")).to_contain_text(originals[ref])
        button(pj, "تأیید اتصال").click()
        expect(pj.locator(".pj-image")).to_contain_text("در دسترس")
        for width, height in ((1050, 670), (800, 455), (390, 844)):
            page.set_viewport_size(dict(width=width, height=height))
            page.wait_for_load_state("networkidle")
            assert pj.evaluate("x=>x.scrollWidth<=x.clientWidth+1")
            assert pj.locator(".pj-body").evaluate("x=>x.scrollWidth<=x.clientWidth+1")
        page.goto("about:blank", wait_until="networkidle")
        page.unroute_all(behavior="wait")
    with launch(browser, profile, offline_start=True) as (page, _):
        page.locator(".projects-link").click()
        pj = page.locator(".pj")
        expect(pj.locator(".pj-entry")).to_have_count(2)
        pj.locator(".pj-entry").first.click()
        expect(pj.get_by_label("یادداشت تصویر")).to_have_value("ثبت مستقل در پروژه")
        pj.get_by_role("button", name="ویرایش لایه‌ها").click()
        expect(pj.locator("dialog.cart").get_by_label("گروه", exact=True)).to_have_value("لایه‌های بهار")
        expect(pj.locator("dialog.cart img").first).to_be_visible()
        page.goto("about:blank", wait_until="networkidle")
        page.unroute_all(behavior="wait")
    assert {p:digest(p) for p in folder.iterdir()} == originals
    print("PASS offline main.py, archive selection, cartography, history, repeat without execution, manifest transfer, relink, responsive and restart")


if __name__ == "__main__":
    expect.set_options(timeout=12000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp), Path(sys.argv[1]) if len(sys.argv)>1 else None)
        browser.close()
