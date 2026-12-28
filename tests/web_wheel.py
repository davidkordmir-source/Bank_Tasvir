"""Run after npm run build. Exercise native Chromium wheel events via main.py."""
from pathlib import Path
import shutil
import tempfile

from playwright.sync_api import expect, sync_playwright

from district_smoke import image, launch


def scroll_over(page, panel, field, delta, focused=True):
    field.evaluate("n=>n.scrollIntoView({block:'center'})")
    field.hover()
    if focused:
        field.focus()
    before = field.input_value()
    start = panel.evaluate("p=>p.scrollTop")
    page.mouse.wheel(0, delta)
    page.wait_for_function(
        "([pane, start, delta])=>(pane.scrollTop-start)*delta>0",
        arg=[panel.element_handle(), start, delta], timeout=6000,
    )
    assert field.input_value() == before
    assert field.evaluate("n=>n===document.activeElement") == focused


def nested(field):
    # Exercise both axes and scroll chaining in the live settings pane.
    # Narrow an existing block temporarily, leaving its real React handlers.
    field.evaluate("""n=>{
      const box=n.closest('.wb-block');
      const outer=n.closest('.wb-panelbody');
      const css=box.style.cssText;
      const wheel=(dy,dx=0,mode=0)=>{
        const ev = new WheelEvent('wheel',{deltaMode:mode,deltaY:dy,deltaX:dx,bubbles:true,cancelable:true});
        if(n.dispatchEvent(ev)) throw Error('parameter wheel not cancelled');
      };
      try {
        box.style.cssText='height:145px;overflow:auto;direction:rtl';
        box.querySelector('h3').style.width='530px';
        outer.scrollTop=80;
        box.scrollTop=0;
        for(let k=0;k<12;k++) wheel(.25);
        if(box.scrollTop!==3||outer.scrollTop!==80) throw Error('fractional trackpad');
        wheel(0,-8);
        if(box.scrollLeft!==-8) throw Error('RTL horizontal');
        wheel(1,0,1);
        if(box.scrollTop<=10) throw Error('line wheel');
        const top=box.scrollTop;
        wheel(1,0,2);
        if(box.scrollTop-top<80||outer.scrollTop!==80) throw Error('page wheel');
        box.scrollTop=box.scrollHeight;
        wheel(20);
        if(outer.scrollTop!==100) throw Error('nested scroll chaining');
        box.style.overscrollBehavior='contain';
        wheel(20);
        if(outer.scrollTop!==100) throw Error('contained scroll escaped');
      } finally {
        box.querySelector('h3').style.removeProperty('width');
        box.style.cssText=css;
      }
    }""")


def check(browser, base):
    folder = base/"آرشیو"
    folder.mkdir()
    path = folder/"meadow.tif"
    image(path, (7, 46, 8, 47))
    original = path.read_bytes()
    with launch(browser, base/"catalog", offline_start=True) as (page, _):
        page.set_default_timeout(45000)
        page.emulate_media(reduced_motion="reduce")
        scale = page.locator(".map-position b")
        expect(scale).to_be_visible()
        initial = scale.inner_text()
        page.locator(".map").hover()
        page.mouse.wheel(0, -150)
        expect(scale).not_to_have_text(initial)
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(1)
        page.set_viewport_size({"width":1280,"height":620})
        page.locator(".wb-link").click()
        deck = page.locator("dialog.wb")
        view = deck.locator(".wb-map")
        expect(view.locator(".wb-frame")).to_be_visible()
        view.hover()
        with page.expect_response(lambda r:r.url.endswith("/api/mosaic") and
                                  bool(r.request.post_data_json.get("bounds"))) as zoom:
            page.mouse.wheel(0, -120)
        west, _, east, _ = zoom.value.json()["bounds"]
        assert 0 < east-west < 1
        print("Map and raster mosaic wheel zoom passed", flush=True)
        panel = deck.locator(".wb-panel.right .wb-panelbody")
        priority = panel.get_by_label("اولویت")
        cloud = panel.get_by_label("حداکثر ابر")
        date = panel.get_by_label("از تاریخ برداشت")
        slider = panel.get_by_label("روشنایی")
        date.fill("2020-01-01")
        cloud.fill("42")
        scroll_over(page, panel, cloud, -89)
        cloud.press("ArrowUp")
        expect(cloud).to_have_value("43")
        cloud.press("ArrowDown")
        expect(cloud).to_have_value("42")
        scroll_over(page, panel, cloud, 4)
        scroll_over(page, panel, date, -60)
        scroll_over(page, panel, cloud, 45, focused=False)
        scroll_over(page, panel, slider, -65)
        slider.press("ArrowRight")
        expect(slider).to_have_value("1")
        scroll_over(page, panel, priority, 65)
        priority.click()
        if page.evaluate("CSS.supports('selector(:open)')"):
            assert priority.evaluate("q=>q.matches(':open')")
            assert priority.evaluate("""q=>q.dispatchEvent(new WheelEvent(
                'wheel',{deltaY:20,bubbles:true,cancelable:true}))""")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        expect(priority).to_have_value("clear")
        cloud.focus()
        nested(cloud)
        expect(cloud).to_have_value("42")
        expect(cloud).to_be_focused()
        print("Number, range, date, open/closed select, keyboard, focus, nested and RTL trackpad passed", flush=True)
        deck.get_by_title("بستن کارگاه").click()
        page.locator(".globe-link").click()
        globe = page.locator(".earth-shell")
        scale = globe.locator("output")
        initial = scale.inner_text()
        globe.locator("canvas").hover()
        page.mouse.wheel(0, -100)
        expect(scale).not_to_have_text(initial)
        page.keyboard.press("Escape")
        expect(globe).to_have_count(0)
        page.unroute_all(behavior="wait")
    assert path.read_bytes()==original
    print("Globe zoom, unchanged fixture and zero external requests passed", flush=True)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        expect.set_options(timeout=45000)
        try:
            check(browser, Path(tmp))
        finally:
            browser.close()
