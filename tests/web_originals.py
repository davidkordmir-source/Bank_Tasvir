"""Exercise the ordinary local gallery in built Chromium UI with an isolated profile."""
from io import BytesIO
import os
from pathlib import Path
from shutil import which
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["PROJ_NETWORK"] = "OFF"
from bank.server import LocalServer, WEB


def fixtures(folder):
    folder.mkdir()
    original = Image.new("RGB", (1920, 1080), "#1c3d80")
    original.putpixel((123, 456), (255, 250, 120))
    original.save(folder / "photo_original.png")
    original.resize((128, 72)).save(folder / "photo_preview.tif", compression="raw")
    assert (folder / "photo_original.png").stat().st_size < (folder / "photo_preview.tif").stat().st_size
    Image.new("RGB", (2000, 1125), "gray").save(folder / "unrelated.bmp")
    for ext, color in (("png", "green"), ("jpg", "red")):
        Image.new("RGB", (480, 320), color).save(folder / ("alt_original." + ext))
    Image.new("RGB", (96, 64), "red").save(folder / "alt_preview.tif")
    (folder / "broken.tif").write_bytes(b"invalid image")


def exercise(page, url, folder):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.locator("button.add").click()
    page.locator("#folder").fill(str(folder))
    page.get_by_role("button", name="شروع فهرست‌سازی").click()
    cards = page.locator(".gallery button.card")
    expect(cards).to_have_count(len(list(folder.iterdir())), timeout=30000)
    page.get_by_role("button", name="گالری سینمایی").click()

    dialog = page.get_by_role("dialog")
    files = dialog.locator(".original-files label")
    image = dialog.locator(".large-preview img")
    limit = dialog.locator('input[name="mb"]')
    warning = files.locator(".small-file")
    requests = []
    page.on("request", lambda r: requests.append(r.url) if urlsplit(r.url).path == "/api/original" else None)

    def choose(name):
        return files.filter(has_text=name).get_by_role("radio")

    def check_image(name, action):
        with page.expect_response(lambda r: urlsplit(r.url).path == "/api/original") as download:
            action()
        response = download.value
        assert response.ok and response.headers["content-type"].startswith("image/png")
        expect(choose(name)).to_be_checked()
        assert parse_qs(urlsplit(response.url).query)["id"] == [choose(name).get_attribute("value")]
        expect(dialog.locator(".file-path")).to_have_text(str(folder / name))
        expect(image).to_have_attribute("alt", name)
        expect(image).to_be_visible()
        with Image.open(folder / name) as source, Image.open(BytesIO(response.body())) as output:
            assert output.size == source.size
            assert output.convert("RGB").tobytes() == source.convert("RGB").tobytes()
            assert image.evaluate("async el => {await el.decode(); return [el.naturalWidth,el.naturalHeight]}") == list(source.size)

    def close():
        dialog.get_by_role("button", name="بستن").click()
        expect(dialog).to_have_count(0)
        requests.clear()

    preview = cards.filter(has_text="photo_preview.tif")
    expect(preview.locator(".thumb img")).to_be_visible()
    check_image("photo_original.png", preview.click)
    expect(files).to_have_count(2)
    expect(choose("photo_preview.tif")).to_be_disabled()
    original = files.filter(has_text="photo_original.png")
    expect(original).to_contain_text("×")
    expect(original).to_contain_text("مگابایت")
    expect(limit).to_have_value("50")
    expect(original.locator(".small-file")).to_be_visible()
    close()

    cards.filter(has_text="alt_preview.tif").click()
    expect(files).to_have_count(3)
    expect(dialog.locator("input:checked")).to_have_count(0)
    expect(image).to_have_count(0)
    assert not requests
    check_image("alt_original.jpg", choose("alt_original.jpg").check)
    expect(warning).to_have_count(2)
    selected_id = choose("alt_original.jpg").get_attribute("value")
    selected_url = image.get_attribute("src")
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/originals"
                              and parse_qs(urlsplit(r.url).query).get("mb") == ["0"]) as refreshed:
        limit.fill("0")
    assert refreshed.value.ok and refreshed.value.json()["selected"] is None
    expect(limit).to_have_value("0")
    expect(warning).to_have_count(0)
    expect(choose("alt_original.jpg")).to_be_checked()
    expect(choose("alt_original.jpg")).to_have_attribute("value", selected_id)
    expect(image).to_have_attribute("src", selected_url)
    expect(dialog.locator(".file-path")).to_have_text(str(folder / "alt_original.jpg"))
    check_image("alt_original.png", choose("alt_original.png").check)
    close()

    cards.filter(has_text="broken.tif").click()
    expect(files.locator(".error")).to_be_visible()
    expect(choose("broken.tif")).to_be_disabled()
    expect(image).to_have_count(0)
    assert not requests
    close()
    assert not errors, errors


if __name__ == "__main__":
    assert (WEB / "index.html").is_file(), "Run npm ci and npm run build first"
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        folder = root / "pictures"
        fixtures(folder)
        with LocalServer(root, 0) as server, sync_playwright() as playwright:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                browser = playwright.chromium.launch(executable_path=which("chromium"))
                page = browser.new_page(viewport={"width": 1440, "height": 950}, reduced_motion="reduce")
                exercise(page, f"http://127.0.0.1:{server.server_port}/", folder)
                browser.close()
            finally:
                server.shutdown()
                thread.join()
    print("PASS web gallery • exact PNG • 50 MB → 0 • manual JPEG/PNG choice • invalid TIFF")
