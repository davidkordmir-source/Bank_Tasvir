"""First-load offline UI with an oversized comparison, cancellation and retry."""
import argparse
import shutil
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from district_smoke import launch
from test_change_stream import pair


def run(browser,base,capture):
    folder=base/"تصاویر"
    folder.mkdir()
    pair(folder)
    originals={p:p.read_bytes() for p in folder.iterdir()}
    with launch(browser,base/"catalog",offline_start=True) as (page,reads):
        def shot(name):
            if capture:
                capture.mkdir(parents=True,exist_ok=True)
                page.locator("dialog").screenshot(path=capture/(name+".png"))
        starts=[]
        cancellations=[]
        def track(req):
            if req.url.endswith("/changes/start"):
                starts.append(req.post_data_json)
            if req.url.endswith("/changes/cancel"):
                cancellations.append(req.post_data_json["ticket"])
        page.on("request",track)
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(2,timeout=15000)
        for name in ("first.btf","second.tif"):
            page.locator("article").filter(has_text=name).locator(".compare-toggle").click()
        page.get_by_text("نقشهٔ تغییرات",exact=True).click()
        expect(page.locator(".change-progress")).to_contain_text("پنجره")
        page.get_by_text("لغو پردازش",exact=True).click()
        expect(page.locator("dialog [role=alert]")).to_contain_text("لغو شد")
        page.get_by_text("اجرای دوباره",exact=True).click()
        expect(page.locator(".change-progress")).to_contain_text("پنجره")
        shot("progress")
        expect(page.locator(".change-layer")).to_be_visible(timeout=30000)
        expect(page.locator(".change-count")).to_contain_text("۲۴٫۸۹٪")
        shot("result")
        assert cancellations==[starts[0]["ticket"]]
        page.get_by_label("وضوح مقایسه").select_option("768")
        expect(page.locator(".change-count")).to_contain_text("۲۹۴٬۹۱۲",timeout=30000)
        assert [r["side"] for r in starts]==[448,448,768]
        assert len({(r["before"],r["after"]) for r in starts})==1
        assert all((r["zoom"],r["x"],r["y"])==(1,.5,.5) for r in starts)
        page.get_by_label("وضوح مقایسه").select_option("224")
        expect(page.locator(".change-count")).to_contain_text("۲۵٬۰۸۸",timeout=30000)
        assert not reads
    assert originals=={p:p.read_bytes() for p in folder.iterdir()}
    print("Offline large comparison, progress, cancellation, retry, 448/768/224 and source integrity passed.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--capture",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=shutil.which("chromium"))
        run(browser,Path(tmp),args.capture)
        browser.close()
