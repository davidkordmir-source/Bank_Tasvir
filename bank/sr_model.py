"""FSRCNN on display luminance. Only two hash-pinned packaged graphs are accepted."""
import hashlib
from pathlib import Path

import numpy as np
from rasterio.windows import Window

from .safety import regular_file
from .sr_common import read, repeat, uint8

MODELS = Path(__file__).parent / "data" / "fsrcnn"
HASHES = {
    2: "366b33f0084c7b3f2bf6724f0a2c77bca94fcec9d7b6d72389d330073b380d5c",
    4: "5c68d18db561aed8ead4ffedf1b897ea615baaf60ebf6c35f8e641f8fa4a21bf",
}
# Greater than the receptive radius, including the final sub-pixel convolution.
HALO = 16
UNAVAILABLE = "مدل معتبر FSRCNN یا OpenCV محلی در دسترس نیست. بستهٔ کامل آفلاین را بررسی کنید."
FAILED = "اجرای محلی FSRCNN ممکن نشد. حافظه، نسخهٔ OpenCV و سلامت بسته را بررسی کنید."
FALLBACK = "شتاب OpenCL قابل استفاده نبود. محاسبه روی CPU انجام شد."
DISPLAY_ONLY = ("FSRCNN با عکس‌های عمومی آموزش دیده است. بافت و لبهٔ تخمینی ممکن است نادرست باشد. "
                "خروجی ۸ بیتی فقط برای نمایش است و برای اندازه‌گیری طیفی معتبر نیست.")


def weights(scale):
    try:
        path = regular_file(MODELS / f"FSRCNN_x{scale}.pb")
        with path.open("rb") as f:
            data = f.read(65537)
        if len(data) <= 65536 and hashlib.sha256(data).hexdigest() == HASHES[scale]:
            return data
    except (OSError, ValueError, KeyError):
        pass
    raise ValueError(UNAVAILABLE)


def available():
    result = {}
    for scale in HASHES:
        try:
            import cv2
            result[str(scale)] = bool(cv2.dnn_superres.DnnSuperResImpl_create and weights(scale))
        except (ImportError, OSError, ValueError, AttributeError):
            result[str(scale)] = False
    return dict(models=result, model_help=UNAVAILABLE)


class Engine:
    """CPU by default. An explicit OpenCL request may fall back at any tile."""
    def __init__(self, scale, gpu, notes):
        self.data = weights(scale)
        self.scale = scale
        self.notes = notes
        self.gpu = False
        self.requested = gpu
        self.cpu_tiles = self.opencl_tiles = 0
        try:
            import cv2
            self.cv = cv2
            cv2.setNumThreads(2)
            # Register the TensorFlow DepthToSpace implementation in opencv_contrib.
            # Import from the verified bytes, including in Unicode install locations.
            self.registration = cv2.dnn_superres.DnnSuperResImpl_create()
        except (ImportError, AttributeError, OSError) as exc:
            raise ValueError(UNAVAILABLE) from exc
        if gpu:
            try:
                if cv2.ocl.haveOpenCL():
                    cv2.ocl.setUseOpenCL(True)
                    if cv2.ocl.useOpenCL() and cv2.ocl.Device_getDefault().type() & cv2.ocl.Device_TYPE_GPU:
                        self._load(True)
                        return
            except Exception:
                pass
            notes.append(FALLBACK)
        self._load(False)

    def _load(self, gpu):
        cv = self.cv
        try:
            self.net = cv.dnn.readNetFromTensorflow(np.frombuffer(self.data, dtype="uint8"))
            self.net.setPreferableBackend(cv.dnn.DNN_BACKEND_OPENCV)
            self.net.setPreferableTarget(cv.dnn.DNN_TARGET_OPENCL if gpu else cv.dnn.DNN_TARGET_CPU)
            self.gpu = gpu
        except Exception as exc:
            raise ValueError(FAILED) from exc

    def _infer(self, luma):
        self.net.setInput(np.ascontiguousarray(luma[None, None], dtype="float32"))
        result = self.net.forward()[0, 0]
        if result.shape != tuple(n*self.scale for n in luma.shape) or not np.isfinite(result).all():
            raise ValueError(FAILED)
        if self.gpu:
            self.opencl_tiles += 1
        else:
            self.cpu_tiles += 1
        return result

    def infer(self, luma):
        try:
            return self._infer(luma)
        except Exception as exc:
            if not self.gpu:
                raise ValueError(FAILED) from exc
        self.notes.append(FALLBACK)
        self._load(False)
        try:
            return self._infer(luma)
        except Exception as exc:
            raise ValueError(FAILED) from exc

    def describe(self):
        return dict(model=f"FSRCNN_x{self.scale}", sha256=HASHES[self.scale], opencv=self.cv.__version__,
                    training_domain="general photographs", display_only=True, halo=HALO,
                    gpu_requested=self.requested, cpu_tiles=self.cpu_tiles, opencl_target_tiles=self.opencl_tiles,
                    backend="OpenCL target (individual layers may run on CPU)" if self.opencl_tiles else "CPU")

    def render(self, ds, bands, limits, win):
        x, y, w, h = map(int, win.flatten())
        x0, y0 = max(0, x-HALO), max(0, y-HALO)
        x1, y1 = min(ds.width, x+w+HALO), min(ds.height, y+h+HALO)
        raw, _, valid = read(ds, Window(x0, y0, x1-x0, y1-y0), bands)
        image = uint8(raw, limits)
        crop = (slice(y-y0, y-y0+h), slice(x-x0, x-x0+w))
        before, good = image[(slice(None), *crop)], valid[crop]
        s = self.scale
        out = repeat(before, s)
        out[:, ~repeat(good, s)] = 0
        # A hole must not influence the luminance model or chroma interpolation.
        # Nearby valid pixels fall back to their own replicated observation.
        radius = HALO*2+1
        safe = self.cv.erode(valid.astype("uint8"), np.ones((radius, radius), "uint8"),
                             borderType=self.cv.BORDER_REPLICATE)[crop].astype(bool)
        if safe.any():
            padding = ((HALO-y+y0, HALO+y+h-y1), (HALO-x+x0, HALO+x+w-x1))
            source = np.pad(image, ((0, 0), *padding), mode="reflect").astype("float32") / 255.
            color = len(bands) == 3
            if color:
                ycc = self.cv.cvtColor(np.moveaxis(source, 0, 2), self.cv.COLOR_RGB2YCrCb)
                luma = ycc[:, :, 0]
            else:
                luma = source[0]
            enhanced = self.infer(luma)
            if color:
                ycc = self.cv.resize(ycc, None, fx=s, fy=s, interpolation=self.cv.INTER_CUBIC)
                ycc[:, :, 0] = enhanced
                predicted = np.moveaxis(self.cv.cvtColor(ycc, self.cv.COLOR_YCrCb2RGB), 2, 0)
            else:
                predicted = enhanced[None]
            edge = s*HALO
            predicted = predicted[:, edge:-edge, edge:-edge]
            use = repeat(safe, s)
            out[:, use] = np.rint(255*predicted[:, use]).clip(0, 255).astype("uint8")
        return out, before, good, safe
