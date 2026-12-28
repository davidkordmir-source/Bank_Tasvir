"""Non-destructive x64 ABI test. Nothing is submitted for deletion to the OS."""
import ctypes as ct
from contextlib import ExitStack
from pathlib import Path
import tempfile
import sys
import os

if __name__=="__main__":
    if os.name!="nt" or ct.sizeof(ct.c_void_p)!=8:
        raise SystemExit("Requires 64-bit Windows CPython")
    sys.path.insert(0,str(Path(sys.argv[1]).absolute()/"bank"))
    import windows_recycle as recycle
    from windows_recycle import _call, _check, _guid, _pin, _Sink, P, D, HR
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        path = Path(folder)/"leaf,01.tif"
        path.write_bytes(b"disposable")
        print("Drive fixed check",ct.windll.kernel32.GetDriveTypeW(ct.c_wchar_p(path.anchor)))
        try:
            recycle.available(path)
            print("Recycle API available")
        except ValueError:
            print("No confirmed recycle API. User file operation refused.")
        file = _pin(path,stack)
        ole = ct.windll.ole32
        assert ole.CoInitializeEx(None,2) in (0,1)
        stack.callback(ole.CoUninitialize)
        item = P()
        iid = _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")
        _check(ct.windll.shell32.SHCreateItemFromParsingName(ct.c_wchar_p(str(path)),None,ct.byref(iid),ct.byref(item)))
        stack.callback(_call,item,2)
        sink = _Sink(path,lambda:True,file.close)
        assert _call(sink.ptr,11,D(0),item)<0
        assert not sink.started
        other = _Sink(path,lambda:False,file.close)
        assert _call(other.ptr,11,D(0x80),item)<0
        assert not other.started
        assert _call(sink.ptr,11,D(0x80),item)==0 and sink.started
        assert _call(sink.ptr,11,D(0x80),item)<0
        assert _call(sink.ptr,12,D(0x80),item,HR(0),P())==0 and not sink.recycled
        assert _call(sink.ptr,12,D(0x80),item,HR(0),item)==0 and sink.recycled
        assert path.read_bytes()==b"disposable"
        print("PASS x64 temporary file lock, actual IShellItem path, veto permanent, stale and repeated callbacks, receipt. No OS delete invoked.")
