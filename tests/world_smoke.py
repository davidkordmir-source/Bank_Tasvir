"""Offline test of an extract from tools/world_sample.py. Takes the scratch directory."""
import argparse
import gzip
from types import SimpleNamespace
from unittest.mock import patch
import re
import shutil
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from streets_smoke import aligned, frame, offline, projected_point
from district_smoke import launch
from test_districts import image
from tools.world_sample import CITIES, SIZE
from bank.planet import Archive
from pmtiles.reader import all_tiles, MemorySource


def verify_ranges(folder):
    """Replay the original planet byte addresses without a huge sparse file."""
    blocks = {int(f.stem.split("-")[0]): f.read_bytes() for f in folder.glob("*.bin")}

    class Ranges:
        def seek(self,offset):
            self.pos = offset

        def read(self,n):
            for start,data in blocks.items():
                i = self.pos-start
                if 0 <= i and i+n <= len(data):
                    return data[i:i+n]
            raise AssertionError((self.pos,n))

        def fileno(self):
            return 1

        def __enter__(self):
            return self

        def __exit__(self,*args):
            pass

    sample = folder.resolve()/"sample.pmtiles"
    tiles = list(all_tiles(MemorySource(sample.read_bytes())))
    info = SimpleNamespace(st_size=SIZE,st_mtime_ns=1,st_ino=1)
    with patch.object(Path,"open",return_value=Ranges()), patch("bank.planet.os.fstat",return_value=info):
        original = Archive(str(sample))
        assert original.full and original.version=="4.15.1"
        for zxy,data in tiles:
            assert original.tile(*zxy)==gzip.decompress(data)
        assert len(tiles)==150 and len(original.leaves)==4
    print("Original offsets and payloads verified",len(tiles),flush=True)



def check(browser,root,args):
    db = root/"catalog"
    source = args.folder.resolve()/"sample.pmtiles"
    before = source.stat()
    with launch(browser,db) as (page,reads):
        offline(page)
        page.locator(".archive-mode").click()
        page.wait_for_selector(".empty")
        button=page.locator(".planet-button")
        expect(button).to_contain_text("غیرفعال")
        button.click()
        expect(page.locator("dialog a[href^='http']")).to_have_count(0)
        expect(page.locator("#planet-file")).to_be_visible()
        if args.capture:
            page.screenshot(path=args.capture/"choose.png")
        page.locator("#planet-file").fill(str(root/"missing.pmtiles"))
        page.get_by_text("فعال‌سازی نقشه",exact=True).click()
        expect(page.locator("dialog [role=alert]")).to_be_visible()
        page.locator("#planet-file").fill(str(source))
        page.get_by_text("فعال‌سازی نقشه",exact=True).click()
        expect(button).to_contain_text("پوشش محدود")
        canvas = page.locator(".street-canvas")
        calls = []
        page.on("response",lambda r: calls.append((r.status,r.url)) if "/planet/" in r.url else None)
        for city,(x,y) in CITIES.items():
            calls.clear()
            t=time.monotonic()
            frame(page,x-.008,y-.0035,x+.008,y+.0035)
            page.locator(".clear").click()
            page.wait_for_load_state("networkidle")
            expect(canvas).to_have_attribute("data-zoom",re.compile(r"^15\."))
            expect(page.locator(".street-status")).to_contain_text("برش محلی")
            expect(page.locator(".street-credit")).to_contain_text("Protomaps")
            expect(canvas).to_have_attribute("data-roads",re.compile("[1-9]"))
            expect(canvas).to_have_attribute("data-buildings",re.compile("[1-9]"))
            assert calls and all(code==200 and "/15/" in url for code,url in calls),calls
            print(city,len(calls),canvas.get_attribute("data-roads"),canvas.get_attribute("data-buildings"),
                  round(time.monotonic()-t,2),flush=True)
            if args.capture:
                page.locator(".atlas").screenshot(path=args.capture/(city+".png"))
        assert not reads
        page.unroute_all(behavior="wait")
    with launch(browser,db) as (page,reads):
        offline(page)
        expect(page.locator(".planet-button")).to_contain_text("پوشش محدود")
        folder=root/"images"
        folder.mkdir()
        image(folder/"center.tif",(44.399,33.319,44.401,33.321))
        page.locator("button.add").click()
        page.locator("#folder").fill(str(folder))
        page.get_by_text("شروع فهرست‌سازی").click()
        expect(page.locator("article")).to_have_count(1,timeout=10000)
        page.locator(".shape-button").click()
        page.get_by_label("فایل‌های شیپ").set_input_files(
            {"name":"point.zip","mimeType":"application/zip","buffer":projected_point()})
        expect(page.locator(".shape-row")).to_contain_text("3857")
        page.get_by_label("بستن لایه‌ها").click()
        frame(page,44.385,33.31,44.415,33.33)
        expect(page.locator(".metrics")).to_have_count(1)
        expect(page.locator(".street-status")).to_contain_text("برش محلی")
        aligned(page)
        page.get_by_title("بزرگ‌نمایی",exact=True).click()
        expect(page.locator(".street-canvas")).to_have_attribute("data-zoom",re.compile(r"^14\."))
        aligned(page)
        page.locator(".planet-button").click()
        page.get_by_text("بازگشت به حالت سبک").click()
        expect(page.locator(".street-status")).to_contain_text("بغداد")
        expect(page.locator(".planet-button")).to_contain_text("غیرفعال")
        assert not reads
        page.unroute_all(behavior="wait")
    assert source.stat().st_mtime_ns==before.st_mtime_ns and source.stat().st_size==before.st_size


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--capture",type=Path)
    args=parser.parse_args()
    verify_ranges(args.folder)
    if args.capture:
        args.capture.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(browser,Path(tmp),args)
        browser.close()
        print("Offline local planet extract passed.")
