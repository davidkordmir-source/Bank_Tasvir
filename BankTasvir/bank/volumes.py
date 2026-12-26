"""Random access to the bundled Blue Marble GeoTIFF split for GitHub distribution.

Only the bundled data folder can use this layout. No caller-supplied manifest,
virtual path or GDAL sidecar is read. The files concatenate to satellite.tif.
"""
from bisect import bisect_right
from contextlib import ExitStack
from pathlib import Path

from .safety import regular_file

CHUNK = 64 * 1024**2
INVALID = "بخش‌های نقشهٔ همراه ناقص‌اند. بسته را کامل استخراج کنید."


class Volumes:
    def __init__(self, first):
        self.files = []
        self.starts = []
        self.size = self.position = 0
        self.stack = ExitStack()
        try:
            for number in range(1, 17):
                item = Path(first).with_suffix(f".{number:03d}")
                try:
                    stream = self.stack.enter_context(regular_file(item).open("rb"))
                except FileNotFoundError:
                    break
                length = stream.seek(0, 2)
                if not 0 < length <= CHUNK:
                    raise ValueError(INVALID)
                self.starts.append(self.size)
                self.files.append(stream)
                self.size += length
            if len(self.files) < 2:
                raise ValueError(INVALID)
        except Exception:
            self.close()
            raise

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        target = (0, self.position, self.size)[whence] + offset
        if target < 0:
            raise OSError(INVALID)
        self.position = target
        return target

    def read(self, size=-1):
        length = self.size - self.position
        if size >= 0:
            length = min(length, size)
        if length > CHUNK:
            raise OSError(INVALID)
        blocks = []
        while length > 0:
            i = bisect_right(self.starts, self.position)-1
            file = self.files[i]
            file.seek(self.position-self.starts[i])
            data = file.read(length)
            if not data:
                raise OSError(INVALID)
            blocks.append(data)
            self.position += len(data)
            length -= len(data)
        return b"".join(blocks)

    def close(self):
        self.stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
