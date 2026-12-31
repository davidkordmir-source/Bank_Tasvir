"""Atlas Dream in offline Chromium, through main.py and a real second local port."""
import hashlib
import re
from pathlib import Path
import shutil
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch
from desktop_workspace import examples


def check(browser, base, capture=None):
    if capture:
        capture.mkdir(exist_ok=True,parents=True)
    profile=base/"profile"
    folder=base/"samples"
    examples(folder)
    def digest():
        return {p.name:hashlib.sha256(p.read_bytes()).digest() for p in folder.iterdir()}
    before=digest()
    contrast_script=Path(__file__).with_name("dream_contrast.js").read_text()
    samples=[]

    def contrast(node):
        result=node.evaluate(contrast_script)
        assert not result["bad"],result
        assert result["count"]>0
        samples.append(result)

    def shot(name):
        if capture:
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(360)
            if name=="map":
                # Wait for the scan toast to disappear before illustrating the map.
                expect(page.locator(".notice")).not_to_be_visible(timeout=9000)
                expect(page.locator(".map img.leaflet-tile:not(.leaflet-tile-loaded)")).to_have_count(0,timeout=14000)
                page.wait_for_timeout(350)
            page.screenshot(path=str(capture/("web-"+name+".jpg")),type="jpeg",quality=92)

    def geometry(width,height):
        page.set_viewport_size(dict(width=width,height=height))
        page.evaluate("()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
        issues=page.evaluate("""()=>{
          const list=[...document.querySelectorAll('.top button, .top input, .brand .logo')].filter(e=>e.offsetWidth);
          const issues=[];
          for (let i=0;i<list.length;i++) {
            const a=list[i], r=a.getBoundingClientRect();
            const name=a.title||a.getAttribute('aria-label')||a.className;
            if (r.x<0||r.right>innerWidth+.5||r.y<0||r.bottom>innerHeight+.5||
                (a.matches('input')&&r.width<54)) issues.push([name,r.x,r.y,r.width,r.height]);
            for (const b of list.slice(i+1)) {
              const s=b.getBoundingClientRect();
              if (Math.min(s.right,r.right)-Math.max(s.x,r.x)>1&&Math.min(s.bottom,r.bottom)-Math.max(s.y,r.y)>1)
                issues.push([name,b.className]);
            }
          }
          if(document.body.scrollWidth>innerWidth) issues.push('page overflow');
          return issues;
        }""")
        assert not issues,(width,height,issues)

    with launch(browser,profile,offline_start=True) as (page,_):
        page.set_default_timeout(12000)
        page.evaluate("""()=>{
          window.traces=[];
          const monitor=new MutationObserver(records=>{
            for (const change of records) for(const node of change.addedNodes)
              if (node.nodeType===1&&node.matches('.dream-transition')) window.traces.push(node.getAnimations()[0]?.effect.getTiming().duration);
          });
          monitor.observe(document.body,{subtree:true,childList:true});
        }""")
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(12,timeout=20000)
        expect(page.locator(".style-link")).to_be_enabled()
        page.evaluate("document.fonts.ready")
        expect(page.locator(".scan-state")).to_have_count(0,timeout=16000)
        if page.locator(".notice").is_visible():
            page.locator(".notice").click()
        expect(page.locator("html")).to_have_attribute("data-dream","graphite")
        assert not page.evaluate("navigator.onLine")
        assert page.evaluate("document.fonts.check('16px \"Vazirmatn Variable\"','بانک تصویر')")
        first=page.locator("article .thumb img").first
        expect(first).to_be_visible()
        first.evaluate("x=>x.decode()")
        src=first.get_attribute("src")
        dimensions=[(360,760),(390,844),(540,800),(740,760),(800,455),(960,640),
                    (1040,650),(1220,690),(1366,768),(1440,900)]
        for width,height in dimensions:
            geometry(width,height)
        app=page.locator(".app")
        page.locator(".map-link").click()
        expect(app).to_have_attribute("data-scene","map")
        for width,height in dimensions:
            geometry(width,height)
            assert page.locator(".map").evaluate("x=>x.clientWidth===innerWidth && x.clientHeight===innerHeight")
            expect(page.locator(".back-link")).to_be_visible()
        shot("map")
        page.locator(".back-link").click()
        expect(app).to_have_attribute("data-scene","shared")
        # No keyboard accelerators while changing the archive text.
        page.keyboard.press("/")
        expect(page.locator(".top input")).to_be_focused()
        page.keyboard.press("Alt+p")
        expect(page.locator("dialog")).to_have_count(0)
        page.locator(".top input").blur()
        prefs=page.locator("dialog:has(.dream-settings)")
        save=prefs.get_by_text("ذخیرهٔ تنظیمات")
        for key,title in (("graphite","شب قطبی"),("ocean","آبی اقیانوسی"),("ice","مروارید روشن")):
            page.keyboard.press("Alt+t")
            expect(prefs).to_be_visible()
            prefs.locator(".theme-option").filter(has_text=title).click()
            contrast(prefs)
            if key=="ocean":
                shot("appearance")
            save.click()
            expect(prefs).to_have_count(0)
            expect(page.locator("html")).to_have_attribute("data-dream",key)
            assert page.evaluate("document.querySelector('.top .dream-route svg path').getTotalLength()>30")
            assert first.get_attribute("src")==src
            assert first.evaluate("x=>getComputedStyle(x).filter==='none'&&getComputedStyle(x).transform==='none'")
            geometry(1440,900)
            contrast(app)
            shot(key)
            if key=="ocean":
                geometry(390,844)
                shot("compact")
                geometry(1440,900)
            if key=="ice":
                page.locator(".projects-link").click()
                expect(page.locator(".pj-editor")).to_be_visible()
                expect(page.locator(".pj-body")).to_be_enabled()
                shot("project")
                contrast(page.locator("dialog.wb"))
                for tab in page.locator(".wb-tabs button").all():
                    tab.click()
                    page.wait_for_timeout(220)
                    contrast(page.locator("dialog.wb"))
                page.keyboard.press("Escape")
                expect(page.locator("dialog")).to_have_count(0)
        page.keyboard.press("Alt+g")
        expect(app).to_have_attribute("data-cinema","on")
        expect(app).to_have_attribute("data-scene","archive")
        expect(page.locator(".frame-index")).to_have_count(12)
        shot("cinema")
        first.hover()
        assert first.evaluate("x=>getComputedStyle(x).transform==='none'")
        first.click()
        large=page.locator(".large-preview img")
        expect(large).to_be_visible()
        large.evaluate("x=>x.decode()")
        expect(large).to_have_attribute("src", re.compile(re.escape(src.split("&")[0].replace("/preview?", "/original?")) + r"&v=[a-f0-9]{64}$"))
        assert large.evaluate("x=>getComputedStyle(x).filter==='none' && getComputedStyle(x).objectFit==='contain'")
        page.wait_for_timeout(210)
        assert page.evaluate("window.traces")==[185]
        shot("viewer")
        page.keyboard.press("Escape")
        page.locator(".focus-link").click()
        expect(app).to_have_attribute("data-focus","on")
        expect(page.locator(".focus-exit")).to_be_visible()
        expect(page.locator(".top")).not_to_be_visible()
        expect(first).to_be_visible()
        page.locator(".focus-exit").click()
        expect(app).to_have_attribute("data-focus","off")
        expect(app).to_have_attribute("data-scene","archive")
        page.keyboard.press("Alt+0")
        expect(app).to_have_attribute("data-scene","shared")
        page.keyboard.press("Control+Shift+f")
        expect(app).to_have_attribute("data-focus","on")
        expect(first).not_to_be_visible()
        page.keyboard.press("Escape")
        expect(app).to_have_attribute("data-focus","off")
        page.keyboard.press("Control+k")
        query=page.get_by_role("combobox",name="جست‌وجوی فرمان")
        expect(query).to_be_focused()
        query.fill("ميانبر")
        expect(page.locator("#dream-keys")).to_be_visible()
        query.fill("عبارت ناموجود")
        expect(page.locator(".dream-palette [role=status]")).to_contain_text("یافت نشد")
        query.fill("")
        query.press("ArrowDown")
        expect(query).to_have_attribute("aria-activedescendant","dream-archive")
        contrast(page.locator(".dream-palette"))
        shot("commands")
        query.fill("شناسنامه پردازش")
        query.press("Enter")
        expect(page.locator("dialog.wb")).to_have_attribute("data-page","processing")
        expect(page.locator(".pj-body")).to_be_enabled()
        page.keyboard.press("Escape")
        page.keyboard.press("Alt+k")
        prefs.get_by_label("انتخاب فرمان").select_option("projects")
        capture_key=prefs.get_by_label("ترکیب جدید")
        capture_key.press("Alt+m")
        expect(prefs.get_by_role("alert")).to_contain_text("تداخل")
        expect(save).to_be_disabled()
        shot("conflict")
        capture_key.press("Control+c")
        expect(prefs.get_by_role("alert")).to_contain_text("رزرو")
        capture_key.press("Alt+y")
        expect(capture_key).to_have_value("Alt+Y")
        prefs.get_by_role("button", name="ظاهر و حرکت", exact=True).click()
        prefs.get_by_label("کاهش حرکت",exact=False).check()
        page.route("**/api/appearance",lambda route:route.abort(), times=1)
        save.click()
        expect(prefs.get_by_role("alert")).to_contain_text("ارتباط")
        expect(page.locator("html")).to_have_attribute("data-motion","full")
        expect(prefs.get_by_label("کاهش حرکت",exact=False)).to_be_checked()
        expect(save).to_be_enabled()
        save.click()
        expect(prefs).to_have_count(0)
        expect(page.locator("html")).to_have_attribute("data-motion","reduce")
        page.keyboard.press("Alt+p")
        expect(page.locator("dialog")).to_have_count(0)
        page.keyboard.press("Alt+y")
        expect(page.locator("dialog.wb")).to_have_attribute("data-page","projects")
        expect(page.locator(".pj-body")).to_be_enabled()
        assert page.locator(".pj-nav").evaluate("x=>getComputedStyle(x).animationName==='none'")
        page.keyboard.press("Escape")
        page.keyboard.press("Alt+a")
        first.click()
        expect(large).to_be_visible()
        page.wait_for_timeout(210)
        assert page.evaluate("window.traces")==[185]
        page.keyboard.press("Escape")
        page.keyboard.press("Alt+t")
        prefs.get_by_label("کاهش حرکت",exact=False).uncheck()
        prefs.get_by_label("حالت کم‌مصرف",exact=False).check()
        save.click()
        expect(prefs).to_have_count(0)
        expect(page.locator("html")).to_have_attribute("data-economy","on")
        assert page.locator(".top").evaluate("x=>getComputedStyle(x).backdropFilter==='none'")
        page.goto("about:blank",wait_until="networkidle")
        page.unroute_all(behavior="wait")

    with launch(browser,profile,offline_start=True) as (page,_):
        expect(page.locator("html")).to_have_attribute("data-dream","ice")
        page.route("**/api/appearance",lambda route:route.abort(), times=2)
        page.reload()
        retry=page.locator(".style-link")
        expect(retry).to_have_attribute("title","تلاش دوباره برای خواندن تنظیمات")
        retry.click()
        expect(page.locator("html")).to_have_attribute("data-dream","ice")
        expect(page.locator("html")).to_have_attribute("data-motion","reduce")
        page.keyboard.press("Alt+y")
        expect(page.locator("dialog.wb")).to_have_attribute("data-page","projects")
        page.keyboard.press("Escape")
        page.keyboard.press("Alt+k")
        page.get_by_text("بازنشانی همه به پیش‌فرض").click()
        page.get_by_text("انصراف").click()
        page.keyboard.press("Alt+y")
        expect(page.locator("dialog.wb")).to_be_visible()
        page.keyboard.press("Escape")
        page.keyboard.press("Alt+k")
        page.get_by_text("بازنشانی همه به پیش‌فرض").click()
        page.get_by_text("ظاهر و حرکت",exact=True).click()
        page.get_by_label("حالت کم‌مصرف",exact=False).uncheck()
        page.get_by_text("ذخیرهٔ تنظیمات").click()
        expect(page.locator("html")).to_have_attribute("data-motion","full")
        page.emulate_media(reduced_motion="reduce")
        expect(page.locator("html")).to_have_attribute("data-motion","reduce")
        page.emulate_media(reduced_motion="no-preference")
        expect(page.locator("html")).to_have_attribute("data-motion","full")
        page.keyboard.press("Alt+p")
        expect(page.locator("dialog.wb")).to_be_visible()
        page.keyboard.press("Escape")
        times=page.evaluate("""async()=>{
          const ms=[];
          for(const name of ['map','archive','back','map','archive','back']){
            const start=performance.now();
            document.querySelector('.'+name+'-link').click();
            await new Promise(resolve=>requestAnimationFrame(resolve));
            if(document.querySelector('.app').dataset.scene!==(name==='back'?'shared':name)) throw Error('navigation');
            ms.push(+(performance.now()-start).toFixed(2));
          }
          return ms;
        }""")
        print("Chromium click to next frame callback ms",times,flush=True)
        assert max(times)<800
        page.goto("about:blank",wait_until="networkidle")
        page.unroute_all(behavior="wait")
    print("Computed text contrast checks",sum(x["count"] for x in samples),
          "minimum",round(min(x["minimum"] for x in samples),2),flush=True)
    assert before==digest()
    print("PASS offline Atlas Dream, themes, mobile, focus, shortcuts, transitions, viewer, preferences, reset and restart")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser,Path(tmp),Path(sys.argv[1]) if len(sys.argv)>1 else None)
        browser.close()
