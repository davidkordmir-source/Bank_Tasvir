r"""Launch the actual GUI host with a fresh catalog, then close only that window.

Run from the BankTasvir directory, in a disposable Windows test profile:
runtime\python.exe -B -I path\to\tests\windows_launch.py
"""
import ctypes as ct
from ctypes import wintypes as w
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from time import monotonic, sleep

if __name__ == "__main__":
    assert os.name=="nt" and ct.sizeof(w.HWND)==8
    root = Path.cwd()
    sys.path.insert(0,str(root))
    from bank import __version__
    sys.stdout.reconfigure(encoding="utf-8")
    user = ct.windll.user32
    callback = ct.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    user.EnumWindows.argtypes = [callback,w.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [w.HWND,ct.POINTER(w.DWORD)]
    user.GetWindowTextW.argtypes = [w.HWND,w.LPWSTR,ct.c_int]
    user.IsWindowVisible.argtypes = [w.HWND]
    user.PostMessageW.argtypes = [w.HWND,w.UINT,w.WPARAM,w.LPARAM]
    found = {}

    @callback
    def inspect(hwnd,_):
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd,ct.byref(pid))
        if pid.value == host.pid and user.IsWindowVisible(hwnd):
            title = ct.create_unicode_buffer(200)
            if user.GetWindowTextW(hwnd,title,len(title)):
                found[title.value] = hwnd
        return True

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)/"BankTasvir"
        with subprocess.Popen([str(root/"BankTasvir.exe")], env=dict(os.environ,LOCALAPPDATA=tmp)) as host:
            try:
                end = monotonic()+150
                while monotonic()<end and host.poll() is None:
                    user.EnumWindows(inspect,0)
                    title = next((title for title in found if __version__ in title and "بانک تصویر" in title),None)
                    if title and (folder/"catalog.sqlite").exists():
                        break
                    sleep(.15)
                else:
                    print("Startup status",host.poll(),list(found))
                    if (folder/"desktop.log").exists():
                        print((folder/"desktop.log").read_text(encoding="utf-8")[-900:])
                    raise AssertionError("executable failed to expose the versioned Qt workspace")
                print("GUI running",list(found),flush=True)
                sleep(6)
                assert user.PostMessageW(found[title],0x0010,0,0)  # WM_CLOSE, own process only
                assert host.wait(60)==0
            finally:
                if host.poll() is None:
                    host.terminate()
                    host.wait(timeout=15)
        log = (folder/"desktop.log").read_text(encoding="utf-8")
        assert "Traceback" not in log and "ImportError" not in log
        with sqlite3.connect(folder/"catalog.sqlite") as db:
            assert db.execute("PRAGMA quick_check").fetchone()==("ok",)
        db.close()
        print("PASS BankTasvir.exe, GUI, clean exit and temporary catalog", __version__,flush=True)
