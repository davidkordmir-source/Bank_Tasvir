"""Verify a complete local or downloaded archive. Requires pefile and 7z."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pefile

ROOT = Path(__file__).resolve().parents[1]


def check(path,seven):
    version = json.loads((ROOT/"package.json").read_bytes())["version"]
    with ZipFile(path) as z, TemporaryDirectory() as tmp:
        base = next(n for n in z.namelist() if n.endswith("/Setup-BankTasvir.exe")).rsplit("/",1)[0]+"/"
        assert base.endswith("BankTasvir/")
        def read(name):
            return z.read(base+name)

        installer = "Setup-BankTasvir.exe"
        icon = read("BankTasvir.ico")
        assert icon[:4]==b"\0\0\1\0"
        edges = [icon[i] or 256 for i in range(6,6+16*int.from_bytes(icon[4:6],"little"),16)]
        assert edges==[16,20,24,32,40,48,64,96,128,256]
        for program in ("BankTasvir.exe",installer):
            pe = pefile.PE(data=read(program))
            assert pe.OPTIONAL_HEADER.Subsystem==2
            resources = {entry.id:entry.directory.entries for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
            assert len(resources[3])==len(edges) and len(resources[14])==1
            assert pe.FileInfo[0][0].StringTable[0].entries[b"ProductVersion"].decode()==version
            if program==installer:
                manifest = resources[24][0].directory.entries[0].data.struct
                assert b"asInvoker" in pe.get_data(manifest.OffsetToData,manifest.Size)
            else:
                assert pe.FILE_HEADER.Machine==0x8664

        setup = Path(tmp)/installer
        setup.write_bytes(read(installer))
        subprocess.run([seven,"e","-y",str(setup)],cwd=tmp,check=True,stdout=subprocess.DEVNULL)
        payload = (Path(tmp)/"payload.exe").read_bytes()
        helper = pefile.PE(data=payload)
        assert helper.FILE_HEADER.Machine==0x8664 and b"bcrypt.dll" in {lib.dll.lower() for lib in helper.DIRECTORY_ENTRY_IMPORT}
        assert version.encode("utf-16le") in payload
        assert read("runtime/python313.dll")[:2]==b"MZ" and read("runtime/Lib/site-packages/PySide6/plugins/platforms/qwindows.dll")[:2]==b"MZ"
        assert read("Guide-FA.txt").decode("utf-8-sig")== (ROOT/"README.md").read_text(encoding="utf-8")
        for name in ("desktop.py","main.py","bank/data/brand.svg","bank/data/borders.zip",
                     "bank/data/atlas-dream.json","bank/atlas_dream.py","bank/native_dream.py","bank/web/index.html"):
            assert read(name)==(ROOT/name).read_bytes(),name
        for item in [*(ROOT/"bank").glob("*.py"),*(ROOT/"bank/web/assets").glob("*.css"),
                     *(ROOT/"bank/web/assets").glob("*.js")]:
            assert read(item.relative_to(ROOT).as_posix())==item.read_bytes(),item.name
        for item in (ROOT/"bank/data/fsrcnn").iterdir():
            assert read(item.relative_to(ROOT).as_posix())==item.read_bytes()
        cv = "runtime/Lib/site-packages/cv2/"
        assert read(cv+"cv2.pyd")[:2]==b"MZ"
        assert read(cv+"LICENSE.txt") and read(cv+"LICENSE-3RD-PARTY.txt")
        assert not any(n.startswith((base+cv+"opencv_videoio_",base+cv+"data/haarcascade_")) for n in z.namelist())
        nasa = hashlib.sha256()
        for i in range(1,7):
            nasa.update(read(f"bank/data/satellite.tif.{i:03d}"))
        assert nasa.hexdigest()=="0302852832e469fdcdebe7c4100214ef4865242219f95d4e737f1a513e3e290f"
        seen = set()
        for item in z.infolist():
            if item.is_dir():
                continue
            assert item.filename.startswith(base)
            name = item.filename[len(base):]
            assert ".." not in PurePosixPath(name).parts and name.casefold() not in seen
            seen.add(name.casefold())
            if name==installer:
                continue
            with z.open(item) as src:
                digest = hashlib.file_digest(src,"sha256").digest()
            assert digest in payload and name.replace("/","\\").encode("utf-16le")+b"\0\0" in payload, name
        print("PASS",version,len(seen),"members. PE icons, version, per-user manifest, x64 host, embedded payload checksums, boundaries, NASA layer, OpenCV, FSRCNN.")


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path",type=Path)
    parser.add_argument("--seven",default="7z")
    args = parser.parse_args()
    check(args.path,args.seven)
