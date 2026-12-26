"""In-memory, local comparison queue. No raster copies or disk-backed jobs."""
import threading
from collections import OrderedDict

from . import observations
from .coverage import check_cancelled


class ChangeJobs:
    """One map reader, one waiting slot. Only the last two unclaimed results survive."""
    def __init__(self):
        self.lock = threading.Lock()
        self.gate = threading.BoundedSemaphore(1)
        self.active = {}
        self.finished = OrderedDict()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            for event, _ in self.active.values():
                event.set()
            self.finished.clear()

    def calculate(self, rows, body, event, report=None):
        while not self.gate.acquire(timeout=.1):
            check_cancelled(event)
        try:
            check_cancelled(event)
            return observations.changes(rows, body, observations.Budget(event), report)
        finally:
            self.gate.release()

    def start(self, token, rows, body):
        with self.lock:
            if self.closed or token in self.active or token in self.finished or len(self.active)>=2:
                raise ValueError("صف نقشهٔ تغییرات پر است. پس از پایان یا لغو کار قبلی دوباره تلاش کنید.")
            event = threading.Event()
            self.active[token] = (event,dict(phase="waiting",percent=0))

        def report(progress):
            with self.lock:
                self.active[token] = (event,progress)

        def run():
            try:
                result = dict(result=self.calculate(rows,body,event,report))
            except ValueError as error:
                result = dict(error=str(error))
            except MemoryError:
                result = dict(error="حافظهٔ کافی برای ساخت نقشه در دسترس نیست.")
            except Exception:
                result = dict(error="پردازش نقشه کامل نشد. ساختار و مرجع مکانی دو تصویر را بررسی کنید.")
            with self.lock:
                self.active.pop(token,None)
                if not event.is_set() and not self.closed:
                    self.finished[token] = result
                    if len(self.finished)>2:
                        self.finished.popitem(last=False)

        try:
            threading.Thread(target=run,daemon=True,name="change-map").start()
        except RuntimeError:
            with self.lock:
                self.active.pop(token,None)
            raise ValueError("شروع پردازش نقشه ممکن نشد.") from None
        return dict(phase="waiting",percent=0)

    def status(self, token):
        with self.lock:
            if token in self.active:
                return self.active[token][1]
            if token in self.finished:
                return self.finished.pop(token)
        raise ValueError("این پردازش دیگر در صف نیست. دوباره اجرا کنید.")

    def cancel(self, token):
        with self.lock:
            if token in self.active:
                self.active[token][0].set()
                return dict(cancelled=True)
            return dict(cancelled=self.finished.pop(token,None) is not None)
