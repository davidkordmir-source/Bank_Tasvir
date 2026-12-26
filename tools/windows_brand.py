"""Generate Windows multi-resolution resources from the same vector as both clients."""
import io
from pathlib import Path
import subprocess
import sys

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
ZIG = [sys.executable, "-m", "ziglang"]


def resources(out, version):
    svg = QSvgRenderer(str(ROOT/"bank/data/brand.svg"))
    if not svg.isValid():
        raise ValueError("Invalid SVG")
    image = QImage(1024,1024,QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        svg.render(p)
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer,"PNG")
    sizes = [(n,n) for n in (16,20,24,32,40,48,64,96,128,256)]
    Image.open(io.BytesIO(buffer.data().data())).save(out/"BankTasvir.ico",sizes=sizes,bitmap_format="bmp")
    number = version.replace(".",",")+",0"
    (out/"BankTasvir.rc").write_text(f'''1 ICON "BankTasvir.ico"
1 VERSIONINFO
FILEVERSION {number}
PRODUCTVERSION {number}
FILETYPE 1
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904b0"
    BEGIN
      VALUE "FileDescription", "Bank Tasvir offline satellite image archive"
      VALUE "FileVersion", "{version}"
      VALUE "ProductName", "Bank Tasvir"
      VALUE "ProductVersion", "{version}"
      VALUE "OriginalFilename", "BankTasvir.exe"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
''',encoding="ascii")
    subprocess.run([*ZIG,"rc","--","BankTasvir.rc","BankTasvir.res"],cwd=out,check=True)
    return out/"BankTasvir.res"
