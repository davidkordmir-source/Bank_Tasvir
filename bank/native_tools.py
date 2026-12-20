"""Native analysis controls using the same windowed readers as the classic UI."""

from base64 import b64decode
import numpy as np

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QLabel,
    QListWidget,
    QSlider,
    QCheckBox,
    QComboBox,
    QSpinBox,
)

from . import observations as obs, catalog
from .native_ui import Worker, bar, button, image


class History(QDialog):
    def __init__(self, parent, point):
        super().__init__(parent)
        self.setWindowTitle("ماشین زمان نقطه")
        self.resize(700, 650)
        self.request = dict(
            lon=point[0], lat=point[1], radius=max(0.00001, min(2, 160 / parent.map.scale))
        )
        self.job = Worker(self)
        self.finished.connect(lambda _: self.job.close())
        layout = QVBoxLayout(self)
        self.items = QListWidget()
        self.items.currentRowChanged.connect(self.choose)
        self.status = QLabel()
        layout.addWidget(self.items)
        self.time = QSlider(Qt.Horizontal)
        self.time.valueChanged.connect(self.items.setCurrentRow)
        layout.addWidget(self.time)
        self.photo = QLabel()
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


class Difference(QDialog):
    def __init__(self, parent, rows):
        super().__init__(parent)
        self.setWindowTitle("قبل و بعد • نقشهٔ تغییرات")
        self.resize(960, 780)
        self.rows = rows
        self.job = Worker(self)
        self.finished.connect(lambda _: self.job.close())
        layout = QVBoxLayout(self)
        self.photo = QLabel()
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumSize(420, 240)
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
        layout.addWidget(self.photo, 1)
        self.swipe = QSlider(Qt.Horizontal)
        self.swipe.setRange(0, 100)
        self.swipe.setValue(50)
        self.swipe.setLayoutDirection(Qt.LeftToRight)
        self.swipe.valueChanged.connect(self.draw)
        layout.addWidget(self.swipe)
        self.mask = QCheckBox("تفاوت قرمز")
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
        for field in (self.x, self.y):
            field.setRange(0, 100)
            field.setValue(50)
        bar(
            layout,
            self.mask,
            QLabel("آستانه"),
            self.threshold,
            QLabel("شبکه"),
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
        layout.addWidget(self.status)
        note = QLabel(
            "شبکهٔ نمونهٔ مشترک WGS84 • فقط پیکسل‌های معتبر مشترک • فصل، ابر، سایه، حسگر و خطای ثبت هم تفاوت می‌سازند. علت تغییر قطعی نیست."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.load()

    def cancel(self):
        self.job.cancel()
        self.status.setText("متوقف شد")

    def load(self):
        self.images = None
        self.photo.clear()
        self.status.setText("در حال خواندن…")
        params = dict(
            side=int(self.step.currentText()),
            zoom=self.zoom.value(),
            x=self.x.value() / 100,
            y=self.y.value() / 100,
        )
        self.job.start(
            lambda stop, send: send(obs.changes(self.rows, params, obs.Budget(stop), send)),
            self.receive,
            lambda error: self.status.setText(str(error)),
        )

    def receive(self, result):
        if "percent" in result:
            self.status.setText(f"پردازش {result['percent']}٪")
            return
        self.images = list(map(decode, result["images"]))
        self.scores = np.frombuffer(b64decode(result["scores"]), dtype="<u2").reshape(
            result["height"], result["width"]
        )
        self.note = "" if all(result["masks"]) else " • دست‌کم یک تصویر بدون ماسک، طبق دادهٔ ثبت‌شده"
        self.draw()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.draw()

    def draw(self):
        if not getattr(self, "images", None):
            return
        a, b = self.images
        out = b.copy()
        p = QPainter(out)
        split = round(a.width() * self.swipe.value() / 100)
        p.setClipRect(0, 0, split, a.height())
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(0, 0, a)
        p.setClipping(False)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        known = self.scores != 65535
        changed = known & (self.scores >= self.threshold.value())
        if self.mask.isChecked():
            overlay = np.zeros((*known.shape, 4), dtype="uint8")
            overlay[changed] = [255, 37, 0, 170]
            p.drawImage(0, 0, image(overlay))
        p.setPen(Qt.white)
        p.drawLine(split, 0, split, a.height())
        p.end()
        self.photo.setPixmap(QPixmap.fromImage(out.scaled(self.photo.size(), Qt.KeepAspectRatio)))
        self.status.setText(
            f"آستانه {self.threshold.value()} • {changed.sum()} تفاوت از {known.sum()} نمونهٔ مشترک"
            + self.note
        )
