"""Go To Coordinate through the real web launcher. No external network."""
from pathlib import Path
import shutil
import tempfile

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch


def check(browser, catalog):
    with launch(browser, catalog, offline_start=True) as (page, _):
        page.set_default_timeout(12000)
        dialog = page.get_by_role("dialog", name="رفتن به مختصات")
        text = dialog.get_by_label("مختصات ورودی")
        marker = page.locator(".coordinate-marker")
        button = page.locator(".coordinate-open")
        status = dialog.locator(".coordinate-result")

        def convert(value, valid=True):
            text.fill(value)
            with page.expect_response("**/api/coordinates") as res:
                dialog.get_by_text("بررسی مختصات").click()
            assert res.value.request.method == "POST"
            assert "?" not in res.value.url
            result = res.value.json()
            if valid:
                assert res.value.ok, result
                expect(status).to_contain_text(result["decimal"])
            else:
                assert not res.value.ok
                expect(dialog.get_by_role("alert")).to_be_visible()
                expect(status).to_have_count(0)
            return result

        def center(result):
            dialog.get_by_text("نمایش روی نقشه").click()
            expect(dialog).to_have_count(0)
            expect(marker).to_have_count(1)
            expect(page.locator(".coordinate-pin")).to_contain_text(result["decimal"])
            pin = marker.bounding_box()
            bounds = page.locator(".atlas .map").bounding_box()
            for axis, length in (("x", "width"), ("y", "height")):
                assert abs(pin[axis] + pin[length]/2 - bounds[axis] - bounds[length]/2) < 2

        expect(button).to_be_visible()
        page.keyboard.press("Alt+j")
        expect(dialog).to_be_visible()
        convert("۳۵٫۵ ۵۱٫۲۵", valid=False)
        expect(marker).to_have_count(0)
        dialog.get_by_label("ترتیب جغرافیایی").select_option("latlon")
        value = convert("۳۵٫۵ ۵۱٫۲۵")
        assert value["lat"] == 35.5 and value["lon"] == 51.25
        expect(marker).to_have_count(0)
        center(value)
        before = marker.bounding_box()
        button.click()
        convert("99 N 53 E", valid=False)
        assert before == marker.bounding_box()
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        assert before == marker.bounding_box()
        print("Offline shortcut, ambiguity, Persian digits, explicit order, invalid input and marker passed")

        button.click()
        for example in dialog.locator("details button").all():
            text.fill("")
            dialog.locator("summary").click()
            example.click()
            value = convert(text.input_value())
            assert value["utm"] and value["dm"] and value["dms"]
            if value["format"] == "geo":
                assert (value["lat"], value["lon"]) == (35.5, 51.25)
            else:
                assert abs(value["lon"]-51) < 1e-6 and 35 < value["lat"] < 36
        dialog.get_by_label("قالب ورودی").select_option("epsg")
        dialog.get_by_label("سامانهٔ مبدأ").fill("EPSG:۴۳۲۶")
        dialog.get_by_label("ترتیب جغرافیایی").select_option("lonlat")
        assert convert("51.25 35.5")["lon"] == 51.25
        dialog.get_by_label("سامانهٔ مبدأ").fill("EPSG:32639")
        projected = convert("500000 3900000")
        assert abs(projected["lon"] - 51) < 1e-6
        center(projected)
        page.get_by_title("نمای جهان").click()
        page.get_by_label("بازگشت به نشان موقت").click()
        expect(page.locator(".map-position b")).to_have_text("Z 9.0")
        page.get_by_label("حذف نشان موقت").click()
        expect(marker).to_have_count(0)
        print("DMS, decimal minutes, UTM, EPSG, recentering and clearing passed")

        page.locator(".map-toggle").click()
        page.keyboard.press("Alt+j")
        dialog.get_by_label("ترتیب جغرافیایی").select_option("lonlat")
        value = convert("151.2 -33.8")
        assert value["lon"] == 151.2 and value["lat"] == -33.8
        center(value)
        page.set_viewport_size({"width": 390, "height": 844})
        button.click()
        expect(dialog).to_be_visible()
        assert dialog.evaluate("el=>el.scrollWidth===el.clientWidth")
        page.keyboard.press("Escape")
        page.reload()
        expect(button).to_be_visible()
        expect(marker).to_have_count(0)
        page.goto("about:blank", wait_until="networkidle")
        page.unroute_all(behavior="wait")
        print("Hidden map recovery, mobile dialog and temporary marker lifetime passed")


if __name__ == "__main__":
    expect.set_options(timeout=12000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp)/"catalog")
        browser.close()
