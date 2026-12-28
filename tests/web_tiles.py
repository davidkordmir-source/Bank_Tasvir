"""Check pixels of the visible map tiles from the local offline browser entry point."""
from pathlib import Path
import shutil
import tempfile

import numpy as np
from playwright.sync_api import expect, sync_playwright

from district_smoke import launch
from tile_fixtures import PIXELS, tree, mb, gpkg, pm
from web_offline import edit


def check(browser, base):
    with launch(browser, base/"catalog", offline_start=True) as (page, _):
        page.set_default_timeout(45000)
        dialog = page.locator("dialog")
        apply = dialog.locator("button.primary")
        def select(path, scheme=None, ambiguous=False, inverted=False, layer=None):
            edit(page)
            dialog.locator("#basemap-path").fill(str(path))
            if ambiguous:
                apply.click()
                expect(dialog.get_by_role("alert")).to_contain_text("XYZ")
            if scheme:
                dialog.get_by_label("ترتیب ردیف کاشی").select_option(scheme)
            if layer:
                apply.click()
                dialog.get_by_label("لایهٔ تصویری").select_option(layer)
            with page.expect_response(lambda r:r.request.method == "POST" and r.url.endswith("/api/basemap")) as event:
                apply.click()
            cfg = event.value.json()
            assert cfg.get("custom") and cfg.get("scheme"), cfg
            expect(dialog).to_have_count(0)
            page.wait_for_function("""key=>{
              const t=document.querySelectorAll('.satellite-tiles img');
              return t.length>0&&[...t].every(i=>i.naturalWidth===256&&i.src.includes('/'+key+'/'));
            }""",arg=cfg["key"])
            colors = page.evaluate("""() => {
              const images=[...document.querySelectorAll('.satellite-tiles img')];
              const canvas=document.createElement('canvas');canvas.width=canvas.height=256;
              const ctx=canvas.getContext('2d',{willReadFrequently:true});
              const sample=(lon,lat)=>{
                for(const im of images) {
                  const [z,x,y]=im.src.split('/').slice(-3).map(v=>parseInt(v,10));
                  const step=180/(2**z),i=(lon+180)/step-x,j=(90-lat)/step-y;
                  if(i>=0&&i<1&&j>=0&&j<1) {
                    ctx.drawImage(im,0,0);
                    return Array.from(ctx.getImageData(Math.floor(i*256),Math.floor(j*256),1,1).data).slice(0,3);
                  }
                }
              };
              return [33,-33].map(lat=>[-55,55].map(lon=>sample(lon,lat)));
            }""")
            np.testing.assert_allclose(colors, PIXELS[::-1] if inverted else PIXELS, atol=4)
            assert not page.locator(".source-warning").count()
            print("PASS browser", cfg["kind"],cfg["scheme"],cfg.get("layer"),colors[0][0], flush=True)
            return cfg

        path = tree(base/"کاشی باغ","xyz","PNG")
        first = select(path, "xyz", ambiguous=True)
        other = select(path, "tms", inverted=True)
        assert first["key"] != other["key"]
        select(tree(base/"جنگل", "tms", "JPEG", 512, meta=True))
        select(mb(base/"map.mbtiles", "tms"))
        select(pm(base/"map.pmtiles", "WEBP"))
        select(gpkg(base/"map.gpkg", ("land","wetland")), layer="wetland")
        edit(page)
        expect(dialog.locator(".source-summary")).to_contain_text("wetland")
        dialog.locator("#basemap-path").fill("https://example.invalid/{z}/{x}/{y}.png")
        apply.click()
        expect(dialog.get_by_role("alert")).to_be_visible()
        dialog.get_by_text("بازگشت به نقشهٔ ناسا").click()
        expect(dialog).to_have_count(0)
        edit(page)
        expect(dialog.locator(".source-summary")).to_contain_text("Blue Marble")
        page.unroute_all(behavior="wait")
    print("PASS browser rendered north/south swatches offline, layer choice, URL rejection and NASA reset")


if __name__ == "__main__":
    expect.set_options(timeout=45000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser, Path(tmp))
        browser.close()
