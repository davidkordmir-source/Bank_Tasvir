"""One fixed-drive Windows recycle operation. No permanent-delete fallback."""
from contextlib import ExitStack
import ctypes as ct
import os
import sys
import uuid

UNAVAILABLE = "سطل بازیافت مطمئن فقط برای درایو ثابت محلی ویندوز در دسترس است. از پنهان‌کردن استفاده کنید."
STOPPED = "انتقال به سطل بازیافت تأیید نشد. مجوز، فضای سطل، پوشه و فایل را بررسی کنید."
P = ct.c_void_p
D = ct.c_uint32
HR = ct.c_int32
GUID = ct.c_ubyte * 16


def _guid(text):
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def available(path):
    if (os.name != "nt" or sys.getwindowsversion().major < 10 or len(path.drive)!=2
            or path.drive[1] != ":" or not path.is_absolute()):
        raise ValueError(UNAVAILABLE)
    drive = ct.c_wchar_p(path.anchor)
    if ct.windll.kernel32.GetDriveTypeW(drive)!=3:  # DRIVE_FIXED; reject mapped drives
        raise ValueError(UNAVAILABLE)
    # SHQUERYRBINFO uses native alignment on x64 (24 bytes).
    class Info(ct.Structure):
        _fields_ = [("size",D),("bytes",ct.c_int64),("items",ct.c_int64)]
    info = Info(ct.sizeof(Info),0,0)
    if ct.windll.shell32.SHQueryRecycleBinW(drive,ct.byref(info)) != 0:
        raise ValueError(UNAVAILABLE)


def _call(ptr, slot, *args):
    method = ct.cast(ptr,ct.POINTER(ct.POINTER(P)))[0][slot]
    return ct.WINFUNCTYPE(HR,P,*(type(a) for a in args))(method)(ptr,*args)


def _check(hr):
    if hr != 0:
        raise ValueError(f"{STOPPED} (0x{hr & 0xffffffff:08X})")


def _pin(path, stack):
    # Deny directory renames for the duration. Hold the original against
    # replacement/writes through confirmation, up to Shell's PreDeleteItem.
    kernel = ct.WinDLL("kernel32")
    create = kernel.CreateFileW
    create.restype = P
    for part in (*reversed(path.parents), path):
        share = 1 if part == path else 3  # READ, optionally WRITE, never DELETE
        handle = create(ct.c_wchar_p(str(part)),0x80,share,None,3,0x02200000,None)
        if handle == P(-1).value:
            raise ValueError(STOPPED)
        if part == path:
            file = ExitStack()
            file.callback(kernel.CloseHandle,P(handle))
            stack.callback(file.close)
            return file
        stack.callback(kernel.CloseHandle,P(handle))


class _Sink:
    """IFileOperationProgressSink. Veto permanent, redirected or additional items."""
    def __init__(self, path, valid, release_file):
        self.path, self.valid, self.release_file = path, valid, release_file
        self.refs = 1
        self.started = self.recycled = False
        # The package is Windows x64 only. Use exact arity including 'this'.
        def callback(func, *args):
            return ct.WINFUNCTYPE(HR,P,*args)(func)
        ok = lambda *_: 0
        deny = lambda *_: -2147467260  # E_ABORT
        self.callbacks = [
            callback(self.query,P,ct.POINTER(P)),callback(self.add),callback(self.release),
            callback(ok),callback(ok,HR),
            callback(deny,D,P,P),callback(ok,D,P,P,HR,P),
            callback(deny,D,P,P,P),callback(ok,D,P,P,P,HR,P),
            callback(deny,D,P,P,P),callback(ok,D,P,P,P,HR,P),
            callback(self.before,D,P),callback(self.after,D,P,HR,P),
            callback(deny,D,P,P),callback(ok,D,P,P,P,D,HR,P),
            callback(ok,D,D),callback(ok),callback(ok),callback(ok)]
        self.table = (P*len(self.callbacks))(*(ct.cast(c,P) for c in self.callbacks))
        self.vtable = ct.cast(self.table,P)
        self.ptr = ct.cast(ct.pointer(self.vtable),P)

    def query(self, this, iid, result):
        result[0] = None
        if ct.string_at(iid,16) not in (
                uuid.UUID("00000000-0000-0000-C000-000000000046").bytes_le,
                uuid.UUID("04B0F1A7-9490-44BC-96E1-4296A31252E2").bytes_le):
            return -2147467262
        result[0] = this
        self.add(this)
        return 0

    def add(self, _):
        self.refs += 1
        return self.refs

    def release(self, _):
        self.refs -= 1
        return self.refs

    def before(self, _, flags, item):
        try:
            if not self.started and flags & 0x80:  # TSF_DELETE_RECYCLE_IF_POSSIBLE
                display = P()
                _check(_call(P(item),5,D(0x80058000),ct.pointer(display)))  # SIGDN_FILESYSPATH
                try:
                    same = os.path.normcase(ct.wstring_at(display)) == os.path.normcase(str(self.path))
                finally:
                    ct.windll.ole32.CoTaskMemFree(display)
                if same and self.valid():
                    self.started = True
                    self.release_file()
                    if self.valid():
                        return 0
        except Exception:
            pass  # never let ctypes convert an exception into implicit success
        return -2147467260

    def after(self, _, flags, item, hr, created):
        self.recycled = self.started and hr==0 and bool(created)
        return 0


def move(path, valid):
    available(path)
    ole = ct.windll.ole32
    with ExitStack() as stack:
        if ole.CoInitializeEx(None,2) not in (0,1):  # single-threaded apartment
            raise ValueError(UNAVAILABLE)
        stack.callback(ole.CoUninitialize)
        file = _pin(path,stack)
        if not valid():
            raise ValueError(STOPPED)
        op, item = P(), P()
        cls = _guid("3AD05575-8857-4850-9277-11B85BDB8E09")
        iid = _guid("947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8")
        shell_item = _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")
        _check(ole.CoCreateInstance(ct.byref(cls),None,1,ct.byref(iid),ct.byref(op)))
        stack.callback(_call,op,2)
        _check(ct.windll.shell32.SHCreateItemFromParsingName(ct.c_wchar_p(str(path)),None,
                                                            ct.byref(shell_item),ct.byref(item)))
        stack.callback(_call,item,2)
        # RECYCLEONDELETE | EARLYFAILURE | ALLOWUNDO | NO_UI | NORECURSION |
        # NO_CONNECTED_ELEMENTS | NORECURSEREPARSE. Never request elevation.
        _check(_call(op,5,D(0x80000|0x100000|0x40|0x614|0x1000|0x2000|0x8000)))
        sink = _Sink(path,valid,file.close)
        _check(_call(op,18,item,sink.ptr))
        _check(_call(op,21))
        aborted = ct.c_int()
        _check(_call(op,22,ct.pointer(aborted)))
        if aborted.value or not sink.recycled:
            raise ValueError(STOPPED)
