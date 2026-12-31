"""Archive UI test with ordinary synthetic images only. Also runs inside the portable ZIP."""
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import traceback
from unittest.mock import patch

if (Path.cwd() / "BankTasvir.exe").exists():
    root = Path.cwd()
    lib = root/"runtime"/"Lib"/"site-packages"
    sys.path[:0] = [str(root), str(lib)]
    handles = [os.add_dll_directory(str(lib/name)) for name in ("PySide6", "shiboken6")]
    os.environ["QT_PLUGIN_PATH"] = str(lib/"PySide6"/"plugins")
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ["PROJ_NETWORK"] = "OFF"
os.environ["BANK_SOFTWARE"] = "1"
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from PIL import Image
from PySide6.QtCore import QTimer
from bank import wavelet
from bank.desktop import QApplication, QFileDialog, Window, style
from bank.native_view import Photo


def wait(check, why):
    deadline = monotonic() + 45
    while not check():
        QApplication.processEvents()
        sleep(.02)
        if monotonic() > deadline:
            raise TimeoutError(why())


def fixtures(folder):
    folder.mkdir()
    full = Image.new("RGB", (2000, 1000), "green")
    full.save(folder/"one_original.tif", compression="tiff_deflate")
    thumb = full.resize((160, 80))
    thumb.save(folder/"one_preview.tif", compression="raw")
    assert (folder/"one_original.tif").stat().st_size < (folder/"one_preview.tif").stat().st_size
    full.save(folder/"two_original.png")
    thumb.save(folder/"two_preview.tiff")
    big = Image.new("RGB", (2050, 1200), "blue")
    big.save(folder/"other.bmp")
    full.save(folder/"alias.tif", "PNG")
    full.save(folder/"untitled", "JPEG")
    thumb.save(folder/"web.webp", lossless=True)
    thumb.save(folder/"lone_preview.tif")
    thumb.save(folder/"alt_preview.tif")
    for ext, color in (("png", "red"), ("jpg", "blue")):
        Image.new("RGB", (512, 256), color).save(folder/("alt_original."+ext))
    (folder/"broken.tif").write_bytes(b"not an image")
    available = wavelet.formats()
    print("JP2OpenJPEG", available["jp2"], "ECW installed", available["ecw_installed"], "ECW enabled", available["ecw"])
    if not available["ecw"]:
        (folder/"unavailable.ecw").write_bytes(b"synthetic driver diagnostic")
    assert available["jp2"]
    sample = Image.new("RGB", (512, 256), (24, 88, 130))
    sample.save(folder/"book_original.Jpg2", "JPEG2000")
    sample.save(folder/"page.jp2", "JPEG2000")
    thumb.save(folder/"book_preview.jpg")


def exercise(root):
    folder = root/"تصاویر"
    fixtures(folder)

    def hashes():
        return {p.name: sha256(p.read_bytes()).digest() for p in folder.iterdir()}

    before = hashes()
    window = Window(root)
    window.show()
    errors = []
    try:
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)):
            window.folder()
        wait(lambda: len(window.items) == len(before) and not window.poll.isActive(),
             lambda: (window.scanner.snapshot(), [r["name"] for r in window.items]))
        assert {row["name"] for row in window.items} == set(before)
        print("PASS folder picker and archive", len(before), "files", flush=True)

        def visit(name, check, route="table"):
            idx = next(i for i, row in enumerate(window.items) if row["name"] == name)
            window.table.setCurrentCell(idx, 0)
            inspected = []

            def inspect():
                dialog = QApplication.activeModalWidget()
                try:
                    assert isinstance(dialog, Photo), type(dialog)
                    wait(lambda: dialog.files, lambda: dialog.values.text())
                    check(dialog)
                    inspected.append(True)
                except BaseException:
                    errors.append(traceback.format_exc())
                finally:
                    if dialog:
                        dialog.reject()

            QTimer.singleShot(60, inspect)
            if route == "gallery":
                window.gallery.setCurrentRow(idx)
                window.gallery.itemDoubleClicked.emit(window.gallery.item(idx))
            elif route == "direct":
                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(folder/name), "")):
                    window.direct()
            else:
                window.table.cellDoubleClicked.emit(idx, 0)
            assert not errors, errors
            assert inspected
            print("PASS", route, name, flush=True)

        def opened(name, fmt):
            def check(view):
                wait(lambda: view.info and view.keys and all(key in view.cache for key in view.keys),
                     lambda: (view.values.text(), view.reason.text(), view.status.text()))
                assert view.row["path"] == str(folder/name), view.row["name"]
                assert view.file_choice.currentData() == view.row["id"]
                assert name in view.windowTitle() and str(folder/name) in view.reason.text()
                assert fmt in view.file_choice.currentText() and " MB" in view.file_choice.currentText()
                with Image.open(folder/name) as image:
                    assert image.size == (view.info["width"], view.info["height"])
                    key = view.keys[0]
                    displayed = view.cache[key].pixelColor(0, 0).getRgb()[:3]
                    expected = image.convert("RGB").getpixel((key[1], key[2]))
                    assert max(abs(a-b) for a,b in zip(displayed, expected)) <= 1, (displayed, expected)
            return check

        def choose(view):
            assert view.info is None and view.file_choice.currentIndex() == -1
            assert view.threshold.value() == 50 and "دستی" in view.reason.text()
            assert len(view.files) == 3
            for name, fmt in (("alt_original.jpg", "JPEG"), ("alt_original.png", "PNG")):
                index = next(i for i, f in enumerate(view.files) if f["photo"]["name"] == name)
                view.file_choice.setCurrentIndex(index)
                view.file_choice.activated.emit(index)
                opened(name, fmt)(view)
                view.threshold.setValue(0)
                assert view.row["name"] == name and view.file_choice.currentData() == view.row["id"]

        def blocked(text):
            def check(view):
                assert view.info is None and view.file_choice.currentIndex() == -1
                assert text in view.reason.text(), view.reason.text()
            return check

        visit("one_preview.tif", opened("one_original.tif", "TIFF"))
        visit("two_preview.tiff", opened("two_original.png", "PNG"), "gallery")
        visit("book_preview.jpg", opened("book_original.Jpg2", "JPEG 2000"))
        visit("page.jp2", opened("page.jp2", "JPEG 2000"))
        visit("web.webp", opened("web.webp", "WEBP"))
        visit("untitled", opened("untitled", "JPEG"))
        visit("alias.tif", opened("alias.tif", "PNG"), "direct")
        visit("other.bmp", opened("other.bmp", "BMP"))
        visit("alt_preview.tif", choose)
        visit("broken.tif", blocked("خراب"))
        visit("lone_preview.tif", blocked("فقط پیش‌نمایش"))
        if "unavailable.ecw" in before:
            visit("unavailable.ecw", blocked("ECW"))
    finally:
        window.close()
        QApplication.processEvents()
    assert before == hashes()
    print("PASS original identities and all file bytes unchanged")


if __name__ == "__main__":
    app = QApplication([])
    style(app)
    with TemporaryDirectory() as temp:
        exercise(Path(temp).resolve())
