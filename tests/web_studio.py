"""Exercise the real web launcher while Chromium is disconnected except for loopback."""
from pathlib import Path
import shutil
import tempfile

import numpy as np
import rasterio
from playwright.sync_api import expect, sync_playwright
from rasterio.transform import from_bounds

from district_smoke import launch


def fixtures(folder):
    folder.mkdir()
    y,x = np.indices((64,96),dtype='uint8')
    for i in range(60):
        with rasterio.open(folder/f"دشت-{i:02}.tif","w",driver="GTiff",width=96,height=64,
                           count=3,dtype="uint8",crs="EPSG:4326",
                           transform=from_bounds(46,31,47,32,96,64)) as ds:
            ds.write(np.array([x+i,2*y+i,x+y+i]))
            ds.update_tags(DATE_ACQUIRED=f"{2019+i//12}-{i%12+1:02}-14",
                           SENSOR_ID="Synthetic RGB",CLOUD_COVER=str(i))
    shutil.copyfile(folder/"دشت-11.tif",folder/"همسان.tif")


def check(browser, base):
    catalog = base/"catalog"
    folder = base/"آرشیو"
    fixtures(folder)
    original = {f:f.read_bytes() for f in folder.iterdir()}
    with launch(browser,catalog,offline_start=True) as (p,_):
        p.set_default_timeout(120000)
        # Some raster reprojections may take longer than route.fetch's default.
        for endpoint in ('cartography','report','compare'):
            p.route(p.url.rstrip('/')+'/api/'+endpoint,
                    lambda route: route.fulfill(response=route.fetch(timeout=120000)))
        p.locator('button.add').click()
        p.locator('#folder').fill(str(folder))
        p.get_by_text('شروع فهرست‌سازی').click()
        expect(p.locator('article')).to_have_count(24,timeout=60000)
        p.locator('.studio-link').click()
        st = p.locator('dialog.studio').first
        print('Studio opened',flush=True)
        expect(st.locator('.st-catalog [role=status]')).to_contain_text('۶۱')
        expect(st.locator('.st-inspector')).to_contain_text('2023-12-14')
        assert 0 < st.locator('.st-card').count() < 61
        st.get_by_label('پرش به شمارهٔ تصویر').fill('۶۱')
        st.get_by_label('پرش به شمارهٔ تصویر').press('Enter')
        expect(st.locator('.st-inspector')).to_contain_text('2019-01-14')
        st.get_by_title('فیلترهای آرشیو').click()
        st.get_by_label('سنجنده').fill('Synthetic RGB')
        st.get_by_label('از تاریخ ثبت').fill('2023-10-01')
        st.get_by_label('حداکثر ابر').fill('58')
        st.get_by_text('اعمال فیلترها').click()
        expect(st.locator('.st-catalog [role=status]')).to_contain_text('۲ تصویر')
        st.get_by_title('ذخیرهٔ مجموعه').click()
        st.get_by_label('نام مجموعه').fill('پاییز دشت')
        st.get_by_text('ساخت مجموعه').click()
        expect(st.locator('.st-collection')).to_have_text('پاییز دشت')
        print('Saved collection',flush=True)
        st.get_by_title('خط زمان',exact=True).click()
        expect(st.locator('.st-cinema img')).to_be_visible()
        for i in range(2):
            st.locator('.st-card').nth(i).click()
            st.get_by_text('افزودن به میز کار',exact=True).click()
            expect(st.locator('.st-ok')).to_be_visible()
            st.get_by_text('انتخاب برای مقایسه',exact=True).click()
        st.locator('.st-heading button',has_text='قبل و بعد').click()
        expect(st.locator('.swipe img')).to_have_count(2,timeout=60000)
        st.get_by_label('جداکنندهٔ قبل و بعد').fill('75')
        st.locator('.dialog-content').get_by_label('بستن',exact=True).click()
        st.get_by_text('ثبت بازبینی',exact=True).click()
        expect(st.get_by_text('بازگردانی به صف',exact=True)).to_be_visible()
        st.get_by_title('پاک کردن جست‌وجو و فیلترها').click()
        st.locator('.st-queue[data-view=duplicates]').click()
        st.get_by_text('بررسی تکراری‌ها',exact=True).click()
        expect(st.locator('.st-catalog [role=status]')).to_contain_text('۲ تصویر',timeout=60000)
        st.get_by_title('سلامت آرشیو',exact=True).click()
        expect(st.locator('.st-source')).to_contain_text('۶۱ تصویر')
        print('Review queues and timeline passed',flush=True)
        st.get_by_title('میز کار',exact=True).click()
        expect(st.locator('.st-pinned')).to_have_count(2)
        st.get_by_label('یادداشت تصویر').fill('طبیعت <script>1</script>')
        st.get_by_label('عنوان نشانه').fill('رود')
        st.locator('.st-photo img').click()
        st.get_by_text('ذخیرهٔ یادداشت و نشانه‌ها').click()
        expect(st.get_by_text('ذخیره شد',exact=True)).to_be_visible()
        with p.expect_download() as download:
            st.get_by_text('دریافت گزارش تصویری').click()
        html = download.value.path().read_text(encoding='utf8')
        assert 'data:image/' in html and 'رود' in html and '<script>' not in html
        print('Board and report passed',flush=True)
        st.get_by_title('نقشه‌نگاری',exact=True).click()
        cart = p.locator('dialog.cart')
        img = cart.locator('.ct-image')
        expect(img).to_be_visible(timeout=60000)
        cart.get_by_title('نمایش لایه').click()
        cart.get_by_label('گروه',exact=True).fill('دشت')
        cart.get_by_label('ترکیب باندها').select_option('1')
        cart.get_by_label('شدت نمایش').fill('0.7')
        cart.get_by_title('اندازه‌گیری',exact=True).click()
        expect(cart.locator('.ct-controls [role=status]')).to_have_count(0,timeout=60000)
        for pos in [(30,30),(130,30),(130,115)]:
            img.click(position=dict(zip(('x','y'),pos)))
        expect(cart.locator('.ct-caption b')).to_contain_text('مساحت')
        cart.get_by_title('برش کادر').click()
        img.drag_to(img,source_position={'x':20,'y':20},target_position={'x':230,'y':180})
        cart.get_by_label('نام نشان').fill('رودخانه')
        cart.get_by_title('ذخیرهٔ نشان').click()
        expect(cart.locator('.ct-place')).to_contain_text('رودخانه')
        cart.get_by_label('سیستم مختصات').select_option('EPSG:3857')
        cart.get_by_label('عرض (پیکسل)').fill('320')
        with p.expect_download() as download:
            cart.get_by_text('ذخیرهٔ نسخهٔ جدید').click()
        with rasterio.open(download.value.path()) as ds:
            assert ds.crs.to_epsg()==3857 and ds.width==320 and ds.count==1
            assert ds.bounds.right-ds.bounds.left < 110000
        with p.expect_download() as download:
            cart.get_by_text('دریافت نقشهٔ چاپی').click()
        assert 'data:image/png' in download.value.path().read_text(encoding='utf8')
        print('Map layout and export passed',flush=True)
        cart.get_by_label('بستن نقشه‌نگاری').click()
        st.get_by_label('بستن گالری').click()
        p.goto("about:blank", wait_until="networkidle")
        p.unroute_all(behavior='wait')
    with launch(browser,catalog,offline_start=True) as (p,_):
        p.locator('.studio-link').click()
        p.locator('.st-collection').click()
        expect(p.locator('.st-catalog [role=status]')).to_contain_text('۲ تصویر',timeout=60000)
        p.get_by_title('میز کار',exact=True).click()
        expect(p.locator('.st-mark')).to_contain_text('رود')
        p.goto("about:blank", wait_until="networkidle")
        p.unroute_all(behavior='wait')
    assert {f:f.read_bytes() for f in folder.iterdir()}==original


if __name__ == '__main__':
    expect.set_options(timeout=60000)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which('chromium'))
        check(browser,Path(tmp))
        browser.close()
        print("Offline studio, review, timeline, workspace, cartography and restart passed.")
