"""Native analysis controls using the same windowed readers as the classic UI."""

from base64 import b64decode

import numpy as np
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QLabel,
    QListWidget,
    QSlider,
    QSpinBox,
    QVBoxLayout,
)

from . import catalog
from . import observations as obs
from .compare import common_view
from .native_raster import Frame, render
from .native_ui import Worker, bar, button, image


class History(QDialog):
    def __init__(self, parent, point):
        super().__init__(parent)
        self.setWindowTitle("ماشین زمان نقطه")
        self.resize(700, min(650, self.screen().availableGeometry().height() - 50))
        self.request = dict(
            lon=point[0], lat=point[1], radius=max(0.00001, min(2, 160 / parent.map.scale))
        )
        self.job = Worker(self)
        self.finished.connect(lambda _: self.job.close())
        layout = QVBoxLayout(self)
        self.items = QListWidget()
        self.items.currentRowChanged.connect(self.choose)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.items)
        self.time = QSlider(Qt.Horizontal)
        self.time.valueChanged.connect(self.items.setCurrentRow)
        layout.addWidget(self.time)
        self.photo = QLabel()
        self.photo.setTextFormat(Qt.PlainText)
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumHeight(201)
        layout.addWidget(self.photo)
        layout.addWidget(self.status)
        self.next = button("بعدی", lambda: self.load(self.page + 1))
        bar(
            layout,
            button("قبلی", lambda: self.load(self.page - 1)),
            self.next,
            button("تصویر اصلی", self.original),
            button("بستن", self.reject),
        )
        self.load(1)

    def load(self, page):
        self.page = max(1, page)
        self.items.clear()
        self.photo.clear()
        self.status.setText("بررسی اعتبار نقطه…")
        self.next.setEnabled(False)
        params = dict(self.request, page=self.page)
        db_path = self.parent().db

        def work(stop, send):
            with catalog.connection(db_path) as db:
                send(obs.history(db, params, obs.Budget(stop)))

        self.job.start(work, self.show_page, lambda e: self.status.setText(str(e)))

    def show_page(self, data):
        self.data = data["items"]
        self.next.setEnabled(data["more"])
        self.status.setText(
            f"صفحهٔ {self.page} • فاقد مرجع مکانی {data['missing']} • زمان اخذ از فراداده"
        )
        labels = dict(
            valid="معتبر", unmasked="بدون ماسک، طبق دادهٔ ثبت‌شده", empty="نامعتبر", error="نامعلوم"
        )
        for row in self.data:
            self.items.addItem(
                f"{row['date'] or 'بدون تاریخ'}  •  {row['name']}  •  {labels[row['status']]}"
            )
        self.time.setRange(0, max(0, len(self.data) - 1))
        if self.data:
            self.items.setCurrentRow(0)

    def original(self):
        i = self.items.currentRow()
        if i >= 0:
            self.parent().photo(self.parent().row(self.data[i]["id"]))

    def choose(self, index):
        if index < 0:
            return
        self.time.setValue(index)
        self.job.cancel()
        entry = self.data[index]
        if entry["status"] not in ("valid", "unmasked"):
            self.photo.setText(entry.get("error", "پیکسل نامعتبر است."))
            return
        row = self.parent().row(entry["id"])
        self.photo.setText("خواندن کادر ثابت…")
        self.job.start(
            lambda stop, send: send(obs.scene(row, self.request, obs.Budget(stop))),
            lambda value: self.photo.setPixmap(QPixmap.fromImage(decode(value["png"]))),
            lambda e: self.photo.setText(str(e)),
        )


def decode(encoded):
    return QImage.fromData(b64decode(encoded), "PNG")


class SwipeLabel(QLabel):
    zoomed = Signal(int)
    resized = Signal()

    def event(self, e):
        result = super().event(e)
        if e.type() in (QEvent.Resize, QEvent.DevicePixelRatioChange):
            self.resized.emit()
        return result

    def wheelEvent(self, e):
        self.zoomed.emit(1 if e.angleDelta().y() > 0 else -1)
        e.accept()

    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        if self.pixmap() and e.buttons() & Qt.LeftButton:
            width = self.pixmap().deviceIndependentSize().width()
            if width > 0:
                self.slider.setValue(
                    round(50 + 100 * (e.position().x() - self.width() / 2) / width)
                )


class Difference(QDialog):
    def __init__(self, parent, rows, region=None):
        super().__init__(parent)
        self.setWindowTitle("قبل و بعد • نقشهٔ تغییرات")
        screen = self.screen().availableGeometry()
        self.resize(min(960, screen.width() - 20), min(780, screen.height() - 50))
        self.rows = rows
        self.region = region
        self.job = Worker(self)
        self.finished.connect(lambda _: self.job.close())
        layout = QVBoxLayout(self)
        self.visual = Worker(self)
        self.high = None
        self.visual_timer = QTimer(self, singleShot=True, interval=90)
        self.visual_timer.timeout.connect(self.refine)
        self.finished.connect(self.shutdown_visual)
        layout.setSpacing(4)
        self.photo = SwipeLabel()
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumSize(360, 112)
        self.photo.setScaledContents(False)
        from PySide6.QtWidgets import QSizePolicy

        self.photo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.photo.setStyleSheet("background:#172435;color:white")
        self.photo.setTextFormat(Qt.PlainText)
        names = QLabel(
            "   |   ".join(r["name"] + "  " + (r["acquired"] or "تاریخ نامعلوم") for r in rows)
        )
        names.setTextFormat(Qt.PlainText)
        names.setWordWrap(True)
        layout.addWidget(names)
        self.scope = QComboBox()
        if region is not None:
            self.scope.addItem("محدودهٔ انتخابی نقشه یا دسته")
        self.scope.addItem("کل اشتراک دو تصویر")
        self.scope.setEnabled(region is not None)
        self.frame = QLabel()
        self.frame.setWordWrap(True)
        bar(
            layout,
            QLabel("مبنای کادر"),
            self.scope,
            button("بازنشانی نما", self.reset_view),
            self.frame,
        )
        layout.addWidget(self.photo, 1)
        self.swipe = QSlider(Qt.Horizontal)
        self.photo.slider = self.swipe
        self.photo.setCursor(Qt.SplitHCursor)
        self.photo.zoomed.connect(self.wheel_zoom)
        self.photo.resized.connect(self.resample)
        self.swipe.setRange(0, 100)
        self.swipe.setValue(50)
        self.swipe.setLayoutDirection(Qt.LeftToRight)
        self.swipe.valueChanged.connect(self.draw)
        layout.addWidget(self.swipe)
        self.mask = QCheckBox("تفاوت قرمز")
        self.mask.setToolTip("لایهٔ نمونه‌ای از شبکهٔ تحلیل، مستقل از وضوح نمایش")
        self.quality = QLabel()
        self.quality.setTextFormat(Qt.PlainText)
        self.quality.setWordWrap(True)
        layout.addWidget(self.quality)
        self.mask.toggled.connect(self.draw)
        self.threshold = QSlider(Qt.Horizontal)
        self.threshold.setRange(1, 255)
        self.threshold.setValue(40)
        self.threshold.valueChanged.connect(self.draw)
        self.step = QComboBox()
        self.step.addItems(["224", "448", "768"])
        self.step.setCurrentIndex(1)
        self.zoom, self.x, self.y = QSpinBox(), QSpinBox(), QSpinBox()
        self.zoom.setRange(1, 128)
        self.zoom.setToolTip("با چرخ ماوس روی تصویر نیز زوم کنید")
        for field in (self.x, self.y):
            field.setRange(0, 100)
            field.setValue(50)
        bar(
            layout,
            self.mask,
            QLabel("آستانه"),
            self.threshold,
            QLabel("تحلیل نمونه‌ای"),
            self.step,
            QLabel("زوم"),
            self.zoom,
            QLabel("افقی ٪"),
            self.x,
            QLabel("عمودی ٪"),
            self.y,
            button("محاسبه", self.load),
            button("توقف", self.cancel),
        )
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        legend = QLabel(
            '<span style="background:#172435;color:white"> بیرون محدوده </span>  '
            '<span style="background:#9ea8b6;color:#172435"> بدون دادهٔ معتبر مشترک </span>  '
            '<span style="color:#ff9482">قرمز، تفاوت بالای آستانه یا برابر آن</span>'
        )
        layout.addWidget(legend)
        note = QLabel(
            "تفاوت قرمز برآورد شبکهٔ تحلیل است • نمایش با نزدیک‌ترین پیکسل در WGS84 • زوم و جابه‌جایی درون کادر بالا اعمال می‌شوند. "
            "فصل، ابر، سایه، حسگر و خطای ثبت هم تفاوت می‌سازند. علت تغییر قطعی نیست."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.scope.currentIndexChanged.connect(self.reset_view)
        self.step.currentIndexChanged.connect(self.analysis_grid_changed)
        for field in (self.zoom, self.x, self.y):
            field.valueChanged.connect(self.invalidate)
        self.reset_view()

    def shutdown_visual(self, *_):
        self.visual_timer.stop()
        self.visual.close()
        self.high = self.valid = None

    def wheel_zoom(self, direction):
        self.zoom.setValue(
            self.zoom.value() * 2 if direction > 0 else max(1, self.zoom.value() // 2)
        )
        self.load()

    def refine(self):
        if self.view_bounds is None:
            return
        frame = Frame.fit(self.view_bounds, self.photo)
        region = self.region if self.scope.currentIndex() == 0 else None
        rows = self.rows

        def work(stop, send):
            send(render(rows, frame, stop, region, send))

        def receive(result):
            if isinstance(result, int):
                self.quality.setText(f"آماده‌سازی نمای دقیق {result}٪  •  پیش‌نمایش موقت")
                return
            self.high, steps, self.valid = result
            self.frame_dpr = frame.dpr
            self.quality.setText(
                f"نمای دیداری {frame.width} × {frame.height} پیکسل  •  گام منبع {steps[0]} و {steps[1]}  •  رنگ خودکار"
            )
            self.draw()

        self.visual.start(
            work,
            receive,
            lambda e: self.quality.setText("فقط پیش‌نمایش • خطای نمایش دقیق • " + str(e)),
        )

    def reset_view(self):
        self.zoom.setValue(1)
        self.x.setValue(50)
        self.y.setValue(50)
        self.load()

    def analysis_grid_changed(self):
        self.job.cancel()
        self.images = None
        self.frame.clear()
        self.status.setText("شبکهٔ تحلیل تغییر کرد • برای تحلیل «محاسبه» را بزنید.")
        if self.high:
            self.draw()
        else:
            self.photo.clear()

    def invalidate(self):
        # Never show an old result under newly edited view/grid controls.
        self.job.cancel()
        self.visual.cancel()
        self.visual_timer.stop()
        self.valid = None
        self.view_bounds = self.high = None
        self.quality.clear()
        self.images = None
        self.photo.clear()
        self.frame.clear()
        self.status.setText("برای دیدن نمای جدید «محاسبه» را بزنید.")

    def cancel(self):
        self.visual.cancel()
        self.visual_timer.stop()
        self.view_bounds = None
        self.quality.setText("نمای دقیق متوقف شد" if self.high is None else self.quality.text())
        self.job.cancel()
        self.status.setText("متوقف شد")

    def load(self):
        self.invalidate()
        self.status.setText("در حال خواندن…")
        region = self.region if self.scope.currentIndex() == 0 else None
        params = dict(
            side=int(self.step.currentText()),
            zoom=self.zoom.value(),
            x=self.x.value() / 100,
            y=self.y.value() / 100,
        )
        try:
            self.view_bounds = tuple(
                common_view(self.rows, params["zoom"], params["x"], params["y"], region=region)
            )
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.quality.setText("در حال خواندن نمای دقیق • پیش‌نمایش موقت")
        self.visual_timer.start()
        self.job.start(
            lambda stop, send: send(
                obs.changes(self.rows, params, obs.Budget(stop), send, region=region)
            ),
            self.receive,
            lambda error: self.status.setText(str(error)),
        )

    def receive(self, result):
        if "percent" in result:
            self.status.setText(f"پردازش {result['percent']}٪")
            return
        self.bounds = result["bounds"]
        west, south, east, north = self.bounds
        self.frame.setText(
            f"نمونه‌ها {result['width']} × {result['height']} • طول {west:.6f} تا {east:.6f} • عرض {south:.6f} تا {north:.6f}"
        )
        self.images = list(map(decode, result["images"]))
        self.scores = np.frombuffer(b64decode(result["scores"]), dtype="<u2").reshape(
            result["height"], result["width"]
        )
        self.note = "" if all(result["masks"]) else " • دست‌کم یک تصویر بدون ماسک، طبق دادهٔ ثبت‌شده"
        self.draw()

    def resample(self):
        if getattr(self, "view_bounds", None) is not None and not self.visual.closed:
            self.visual.cancel()
            self.high = None
            self.visual_timer.start()
            self.quality.setText("پیش‌نمایش موقت • بازسازی نمای دقیق…")
        self.draw()

    def draw(self):
        if not getattr(self, "images", None) and not getattr(self, "high", None):
            return
        a, b = self.high or self.images
        out = b.copy()
        p = QPainter(out)
        split = round(a.width() * self.swipe.value() / 100)
        p.setClipRect(0, 0, split, a.height())
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(0, 0, a)
        p.setClipping(False)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if self.images:
            outside = self.scores == obs.OUTSIDE
            missing = self.scores == obs.MISSING
            known = ~(outside | missing)
            changed = known & (self.scores >= self.threshold.value())
            if self.mask.isChecked() or not self.high:
                overlay = np.zeros((*known.shape, 4), dtype="uint8")
                if self.mask.isChecked():
                    overlay[changed] = [255, 37, 0, 170]
                if not self.high:
                    overlay[outside] = [23, 36, 53, 255]
                    overlay[missing] = [158, 168, 182, 255]
                if self.high:
                    # Clip the sampled red overlay to actual, co-valid display pixels.
                    mask = image(overlay).scaled(out.size())
                    bits = np.frombuffer(mask.bits(), dtype=np.uint8).reshape(
                        out.height(), out.width(), 4
                    )
                    bits[~self.valid, 3] = 0
                    p.drawImage(0, 0, mask)
                else:
                    p.drawImage(0, 0, image(overlay))
        if 0 < split < a.width():
            p.setPen(Qt.white)
            p.drawLine(split, 0, split, a.height())
        p.end()
        if self.high:
            out.setDevicePixelRatio(self.frame_dpr)
        else:
            out = out.scaled(self.photo.size(), Qt.KeepAspectRatio)
        self.photo.setPixmap(QPixmap.fromImage(out))
        if not self.images:
            return
        summary = (
            f"آستانه {self.threshold.value()} • {changed.sum()} تفاوت از {known.sum()} نمونهٔ مشترک"
            if known.any()
            else "در این نما نمونهٔ معتبر مشترک یافت نشد."
        )
        self.status.setText(
            summary + f" • بیرون {outside.sum()} • فاقد اشتراک معتبر {missing.sum()}" + self.note
        )
