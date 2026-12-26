"""Small Qt helpers and a latest-request-wins single worker."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, BoundedSemaphore

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QMessageBox


def button(text, callback):
    item = QPushButton(text)
    item.clicked.connect(lambda: callback())
    item.setAutoDefault(False)
    return item


def bar(layout, *widgets):
    row = QHBoxLayout()
    layout.addLayout(row)
    for widget in widgets:
        row.addWidget(widget)
    return row


def image(data):
    return QImage(
        data.data, data.shape[1], data.shape[0], data.strides[0], QImage.Format_RGBA8888
    ).copy()


def warn(parent, error):
    dialog = QMessageBox(QMessageBox.Warning, "بانک تصویر", "", parent=parent)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(str(error))
    dialog.exec()
    dialog.deleteLater()


class Worker(QObject):
    message = Signal(object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(1)
        self.stop = Event()
        self.future = None
        self.closed = False
        self.pending = BoundedSemaphore(8)
        self.message.connect(self.deliver)

    def cancel(self):
        self.stop.set()
        if self.future:
            self.future.cancel()

    def close(self):
        self.closed = True
        self.cancel()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def start(self, work, done, failed=None):
        if self.closed:
            return
        self.cancel()
        self.stop = event = Event()
        self.done, self.failed = done, failed

        def send(value):
            # Backpressure even when the UI thread is busy or closing.
            while not event.is_set():
                if self.pending.acquire(timeout=0.05):
                    self.message.emit(event, value)
                    return

        def run():
            try:
                work(event, send)
            except Exception as error:
                send(error)

        self.future = self.pool.submit(run)

    @Slot(object, object)
    def deliver(self, event, value):
        self.pending.release()
        if event is self.stop and not event.is_set():
            try:
                if isinstance(value, Exception):
                    if self.failed:
                        self.failed(value)
                    else:
                        warn(self.parent(), value)
                else:
                    self.done(value)
            except Exception as error:
                warn(self.parent(), error)
