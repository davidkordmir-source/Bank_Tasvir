r"""Verify per-user install in the disposable, hosted Windows release runner.

Only an unused version directory, fresh shortcuts and a fresh catalog location
are accepted. The one marker is disposable, and no existing data is touched.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0,str(Path.cwd()))
from bank import __version__


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file,"sha256").digest()


def run():
    if (os.name!="nt" or os.environ.get("GITHUB_ACTIONS")!="true" or
            os.environ.get("RUNNER_OS")!="Windows" or os.environ.get("ATLAS_FRESH_RUNNER")!="github-hosted"):
        raise RuntimeError("Only a disposable GitHub-hosted Windows worker is supported")
    source=Path.cwd()
    local=Path(os.environ["LOCALAPPDATA"])
    installed=local/"Programs"/"BankTasvir"/__version__
    profile=local/"BankTasvir"
    desktop=Path(os.environ["USERPROFILE"])/"Desktop"/"Bank Tasvir.lnk"
    start=Path(os.environ["APPDATA"])/"Microsoft"/"Windows"/"Start Menu"/"Programs"/"Bank Tasvir.lnk"
    if any(p.exists() for p in (installed,profile,desktop,start)):
        raise RuntimeError("The test expects a completely fresh installation profile")
    profile.mkdir()
    marker=profile/"atlas-test.txt"
    marker.write_bytes(b"synthetic data")
    subprocess.run([str(source/"Setup-BankTasvir.exe"),"/S"],timeout=240,check=True)
    assert desktop.is_file() and start.is_file()
    assert (installed/"Uninstall.exe").is_file()
    checked=0
    for relative in ("BankTasvir.exe","runtime/python.exe","bank/__init__.py","bank/data/atlas-dream.json",
                     "bank/projects.py","bank/native_projects.py","bank/project_file.py","bank/provenance.py",
                     "bank/web/index.html","bank/data/satellite.tif.001","bank/data/satellite.tif.006"):
        assert digest(installed/relative)==digest(source/relative),relative
        checked+=1
    print("PASS silent per-user setup, shortcuts and",checked,"representative hashes",flush=True)
    subprocess.run([str(installed/"runtime"/"python.exe"),"-I","-B",str(Path(__file__).with_name("windows_launch.py"))],
                   cwd=installed,timeout=240,check=True)
    assert marker.read_bytes()==b"synthetic data"
    subprocess.run([str(installed/"Uninstall.exe"),"/S"],cwd=source,timeout=240,check=True)
    end=time.monotonic()+180
    while (desktop.exists() or start.exists() or (installed/"BankTasvir.exe").exists()) and time.monotonic()<end:
        time.sleep(.2)
    assert not desktop.exists() and not start.exists() and not (installed/"BankTasvir.exe").exists()
    assert marker.read_bytes()==b"synthetic data"
    print("PASS installed launch, silent uninstall and independent profile preserved",flush=True)


if __name__=="__main__":
    run()
