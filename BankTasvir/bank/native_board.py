"""A small, persisted presentation board. Originals are always read-only."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QInputDialog, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from . import catalog, studio
from .native_gallery import fa, icon, preview, readable, tooltip
from .native_stage import Stage
from .native_ui import Worker, warn
from .native_workspace import action, flexible, label, page, row
from .safety import local_output


def export_html(database, destination):
    path = local_output(destination)
    if path.suffix.lower() != ".html":
        raise ValueError("پسوند گزارش باید html باشد.")
    with catalog.connection(database) as db:
        data = studio.report(db)
    try:
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError as exc:
        raise ValueError("این نام قبلاً استفاده شده است. نام تازه‌ای انتخاب کنید.") from exc
    return path


class Board(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.exporter = Worker(self)
        self.icons = Worker(self)
        self.entries = []
        self.active = None
        self.dirty = False
        self.exporting = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.count = label("۰ از ۲۴", "accent")
        self.export_button = action("گزارش تصویری", "FileImage", self.export, "گزارش مستقل HTML با پیش‌نمایش‌ها و یادداشت‌ها",
                                    "primary", owner.theme.on_accent)
        self.export_button.setEnabled(False)
        self.landscape = action("پوشش زمین", "Layers", self.open_landscape)
        row(layout, label("میز کار", "section"), self.count, None, self.landscape, self.export_button)
        panes = QHBoxLayout()
        layout.addLayout(panes, 1)
        left, items = page("inspector", 9)
        left.setFixedWidth(222)
        panes.addWidget(left)
        self.list = QListWidget()
        self.list.setIconSize(QSize(66, 46))
        self.list.setSpacing(3)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setAccessibleName("تصاویر میز کار")
        self.list.currentRowChanged.connect(self.switch)
        items.addWidget(self.list)
        self.unpin = action("برداشتن از میز", "Minus", self.remove,
                            "برداشتن یادداشت و تصویر از میز کار بدون تغییر فایل اصلی")
        items.addWidget(self.unpin)
        center, image = page()
        panes.addWidget(center, 1)
        self.title = flexible(label("", "heading"))
        self.original = action("۱:۱ واقعی", "Maximize2", self.open_original)
        row(image, self.title, self.original)
        self.stage = Stage(owner, annotations=True)
        self.stage.marked.connect(self.mark)
        image.addWidget(self.stage, 1)
        tip = label("برای افزودن توضیح روی تصویر کلیک کنید. این علامت‌ها فقط در میز کار و گزارش دیده می‌شوند.", "hint")
        tip.setWordWrap(True)
        image.addWidget(tip)
        self.editor, details = page("inspector", 13)
        self.editor.setFixedWidth(269)
        panes.addWidget(self.editor)
        details.addWidget(label("یادداشت تصویر", "heading"))
        self.note = QPlainTextEdit()
        self.note.setMinimumHeight(58)
        self.note.setPlaceholderText("توضیح یا عنوان برای گزارش…")
        self.note.textChanged.connect(self.edited)
        details.addWidget(self.note, 1)
        self.counter = label("", "hint")
        details.addWidget(self.counter)
        row(details, label("توضیحات روی تصویر", "heading"), None,
            action("", "Minus", self.remove_mark, "حذف توضیح انتخاب شده"))
        self.marks = QListWidget()
        self.marks.setMinimumHeight(50)
        self.marks.setWordWrap(True)
        self.marks.setAccessibleName("توضیحات تصویر، برای ویرایش دوبار کلیک کنید")
        self.marks.itemDoubleClicked.connect(self.edit_mark)
        details.addWidget(self.marks, 1)
        self.save = action("ذخیرهٔ یادداشت", "Check", self.persist, "ذخیره در آرشیو محلی")
        details.addWidget(self.save)
        self.show_entry(None)

    def open_landscape(self):
        if self.persist():
            from .native_landscape import show_landscape
            show_landscape(self, self.owner.host.db)

    def shutdown(self):
        self.stage.job.close()
        self.icons.close()
        self.exporter.close()

    def update_entries(self, entries):
        if self.entries == entries:
            return
        previous = self.active
        self.entries = entries
        self.list.blockSignals(True)
        self.list.clear()
        active = 0
        pending = []
        for i, item in enumerate(entries):
            if previous and item["id"] == previous["id"]:
                active = i
            name = item["name"]
            title = self.list.fontMetrics().elidedText(name, Qt.ElideMiddle, 112)
            caption = fa(item.get("acquired") or "تاریخ نامشخص") if item["available"] else "غیرفعال"
            card = QListWidgetItem(title + "\n" + caption)
            card.setToolTip(tooltip(name))
            card.setSizeHint(QSize(184, 62))
            card.setIcon(icon("Image" if item["available"] else "ImageOff", self.owner.theme.muted))
            self.list.addItem(card)
            if item["available"] and readable(item):
                pending.append((i, item))
        self.list.setCurrentRow(active)
        self.list.blockSignals(False)
        current = entries[active] if entries else None
        self.count.setText(fa(f"{len(entries)} از 24"))
        self.export_button.setEnabled(bool(entries) and not self.exporting)
        if not previous or not current or previous["id"] != current["id"]:
            self.show_entry(current)
        elif not self.dirty and previous != current:
            self.show_entry(current)
        self.icons.cancel()

        def load(stop, send):
            for i, item in pending:
                if stop.is_set():
                    return
                try:
                    photo = preview(item, stop)
                except Exception:
                    continue
                if photo is not None:
                    send((i, photo))

        def assign(pair):
            index, photo = pair
            self.list.item(index).setIcon(QIcon(QPixmap.fromImage(photo)))

        if pending and self.isVisible():
            self.icons.start(load, assign)

    def switch(self, index):
        if not 0 <= index < len(self.entries):
            return
        if not self.persist():
            self.list.blockSignals(True)
            self.list.setCurrentRow(next((i for i, item in enumerate(self.entries)
                                          if item["id"] == self.active["id"]), -1))
            self.list.blockSignals(False)
            return
        self.show_entry(self.entries[index])
        self.owner.follow()

    def show_entry(self, item):
        self.active = item
        self.editor.setEnabled(bool(item))
        self.unpin.setEnabled(bool(item))
        self.original.setEnabled(bool(item and item["available"] and readable(item)))
        self.title.setText(Path(item["name"]).stem if item else "آماده برای یک روایت تازه")
        self.note.setPlainText(item["note"] if item else "")
        self.stage.marks = [dict(m) for m in item["marks"]] if item else []
        self.refresh_marks()
        if item and self.original.isEnabled():
            self.stage.view([item])
        elif item:
            self.stage.view([], "تصویر در دسترس نیست. یادداشت‌ها نگهداری شده‌اند.")
        else:
            self.stage.view([], "در گالری روی «افزودن به میز» بزنید تا تصاویر را کنار هم نگه دارید.")
        self.edited()

    def open_original(self):
        if self.active:
            self.owner.open_photo(self.active)

    def edited(self):
        text = self.note.toPlainText()
        self.dirty = bool(self.active and (text != self.active["note"] or
                                           self.stage.marks != self.active["marks"]))
        self.counter.setText(fa(f"{len(text):,} از 2,000") + ("  •  ذخیره نشده" if self.dirty else ""))
        self.save.setEnabled(self.dirty)

    def refresh_marks(self):
        self.marks.clear()
        for i, mark in enumerate(self.stage.marks):
            self.marks.addItem(fa(i + 1) + "  ·  " + mark["text"])
        self.stage.update()
        self.edited()

    def mark(self, x, y, index=None):
        marks = self.stage.marks
        if index is None and len(marks) >= 32:
            return warn(self, "برای هر تصویر تا ۳۲ توضیح در دسترس است.")
        text, ok = QInputDialog.getText(self, "توضیح روی تصویر", "متن کوتاه • حداکثر ۱۲۰ نویسه",
                                        text=marks[index]["text"] if index is not None else "")
        if ok and text.strip():
            if len(text.strip()) > 120:
                return warn(self, "متن را به ۱۲۰ نویسه یا کمتر کاهش دهید.")
            mark = dict(x=x, y=y, text=text.strip())
            if index is None:
                marks.append(mark)
            else:
                marks[index] = mark
            self.refresh_marks()

    def edit_mark(self, item):
        i = self.marks.row(item)
        mark = self.stage.marks[i]
        self.mark(mark["x"], mark["y"], i)

    def remove_mark(self):
        index = self.marks.currentRow()
        if index >= 0:
            self.stage.marks.pop(index)
            self.refresh_marks()

    def persist(self):
        if not self.dirty:
            return True
        note = self.note.toPlainText()
        if len(note) > 2000:
            warn(self, "حداکثر طول یادداشت ۲٬۰۰۰ نویسه است.")
            return False
        body = dict(action="note", id=self.active["id"], note=note, marks=self.stage.marks)
        if not self.owner.modify(body):
            return False
        self.active.update(note=note, marks=[dict(m) for m in self.stage.marks])
        self.edited()
        return True

    def remove(self):
        if not self.active:
            return
        if QMessageBox.question(self, "برداشتن از میز کار",
                "تصویر از میز کار برداشته شود؟ یادداشت و توضیحات آن حذف می‌شوند. فایل اصلی باقی می‌ماند.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes:
            if self.owner.modify(dict(action="unpin", id=self.active["id"])):
                self.show_entry(None)

    def export(self):
        if not self.persist() or self.exporting:
            return
        name = QFileDialog.getSaveFileName(self, "گزارش تصویری جدید", "", "HTML (*.html)")[0]
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix(".html")
        self.export_button.setEnabled(False)
        self.exporting = True
        self.owner.message("در حال ساخت گزارش…")

        def finished(value):
            self.export_button.setEnabled(bool(self.entries))
            self.exporting = False
            if isinstance(value, Exception):
                warn(self, value)
            else:
                self.owner.message("گزارش ذخیره شد  •  " + str(value))

        database = self.owner.host.db
        self.exporter.start(lambda stop, send: send(export_html(database, path)), finished, finished)
