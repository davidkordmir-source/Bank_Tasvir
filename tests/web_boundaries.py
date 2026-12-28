"""Run after npm run build. Exercise the real map disconnected via main.py."""
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch


def check(browser, base):
    with launch(browser, base/"profile", offline_start=True) as (page, _):
        page.set_default_timeout(45000)
        page.emulate_media(reduced_motion="reduce")
        page.get_by_title("تمام‌صفحه", exact=True).first.click()
        expect(page.locator(".country-name").first).to_be_visible(timeout=30000)
        expect(page.locator(".province-name")).to_have_count(0)
        # Observe canvas pixels, not just toggle state or DOM presence.
        def drawn(level):
            page.wait_for_function("""level=>{
              const c=document.querySelector('.leaflet-'+level+'-pane:not([hidden]) canvas');
              if(!c||!c.width||!c.height) return false;
              const a=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
              for(let i=3;i<a.length;i+=4) if (a[i]>150) return true;
              return false;
            }""",arg=level)
        drawn("country")
        page.get_by_title("نقشه‌های آفلاین", exact=True).click()
        province, country = page.locator(".boundary-province"), page.locator(".boundary-country")
        expect(page.locator(".boundary-note")).to_be_visible()
        country.click()
        expect(page.locator(".country-name")).to_have_count(0)
        expect(page.locator(".leaflet-country-pane")).to_be_hidden()
        page.get_by_title("نقشه‌های آفلاین", exact=True).click()
        for _ in range(4):
            value = page.locator(".map-position b").inner_text()
            page.get_by_title("بزرگ‌نمایی",exact=True).first.click()
            expect(page.locator(".map-position b")).not_to_have_text(value)
        drawn("province")
        expect(page.locator(".province-name").first).to_be_visible(timeout=30000)
        page.get_by_title("نقشه‌های آفلاین",exact=True).click()
        expect(province).to_have_attribute("aria-pressed","true")
        expect(country).to_have_attribute("aria-pressed","false")
        country.click()
        drawn("country")
        if "--capture" in sys.argv:
            page.wait_for_function("""()=>{
              const layer=document.querySelector('.satellite-tiles');
              const tiles=layer?.querySelectorAll('img');
              return tiles?.length && getComputedStyle(layer).opacity==='1' &&
                [...tiles].every(tile=>tile.naturalWidth===256);
            }""")
            page.locator(".atlas").screenshot(path="/tmp/web19-map.png")
        province.click()
        expect(page.locator(".province-name")).to_have_count(0)
        expect(page.locator(".leaflet-province-pane")).to_be_hidden()
        drawn("country")
        page.reload()
        page.get_by_title("نقشه‌های آفلاین",exact=True).click()
        expect(province).to_have_attribute("aria-pressed","false")
        expect(country).to_have_attribute("aria-pressed","true")
        page.goto("about:blank",wait_until="networkidle")
        page.unroute_all(behavior="wait")
        print("PASS offline Chromium main.py, actual canvas, independent toggles, label zoom, reload")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        try:
            check(browser,Path(tmp))
        finally:
            browser.close()
