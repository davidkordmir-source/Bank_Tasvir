"""One set of local file actions for the archive list, filmstrip and Studio."""
import json
from pathlib import Path
from threading import Thread

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QPlainTextEdit, QVBoxLayout

from . import archive_actions
from .native_gallery import key, tooltip
from .native_regions import note
from .native_ui import bar, button, warn
from .safety import local_output


def save_report(report, destination, include_name=False):
    """Use a new local file only. The service supplies path-free diagnostics."""
    path = local_output(destination)
    if path.suffix.lower() != ".json":
        raise ValueError("پسوند فایل گزارش باید JSON باشد.")
    record = dict(report)
    if not include_name:
        record.pop("name", None)
    data = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(data)
    except FileExistsError as exc:
        raise ValueError("فایلی با این نام وجود دارد. نام تازه‌ای انتخاب کنید.") from exc


def display_path(path):
    # Prevent adjacent Persian path components and the extension from reversing.
    return path.translate(str.maketrans({ch: "\u200e" + ch + "\u200e" for ch in "/\\."}))


class PathText(QPlainTextEdit):
    def createMimeDataFromSelection(self):
        data = super().createMimeDataFromSelection()
        data.setText(data.text().replace("\u200e", ""))
        return data


class Report(QDialog):
    def __init__(self, owner, report):
        super().__init__(owner)
        self.report = report
        self.setWindowTitle("گزارش بررسی تصویر")
        self.resize(550, 458)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        title = note(layout, "", "heading")
        title.setText(title.fontMetrics().elidedText(
            "گزارش بررسی تصویر  •  " + display_path(report["name"]), Qt.ElideMiddle, self.width() - 85))
        title.setToolTip(tooltip(report["name"]))
        title.setAccessibleName(report["name"])
        note(layout, f"مرحله  •  {report['stage']}   ({report['code']})", "accent")
        note(layout, report["reason"] + "\n" + report["advice"], "")
        times = []
        for field, caption in (("checked_at", "آخرین بررسی"), ("modified_at", "آخرین تغییر فایل")):
            stamp = (report[field] or "نامشخص").replace("T", " ").replace("+00:00", " UTC")
            times.append(caption + "  •  \u2066" + stamp + "\u2069")
        note(layout, "\n".join(times))
        note(layout, "جزئیات فنی", "accent")
        content = QPlainTextEdit()
        content.setLayoutDirection(Qt.LeftToRight)
        content.setReadOnly(True)
        content.setAccessibleName("جزئیات فنی")
        content.setPlainText(json.dumps(report["diagnostics"], ensure_ascii=False, indent=2))
        layout.addWidget(content, 1)
        self.include_name = QCheckBox("نام تصویر در خروجی درج شود")
        layout.addWidget(self.include_name)
        self.status = note(layout, "گزارش بدون مسیر فایل ذخیره می‌شود. پیش از اشتراک، جزئیات فنی را بررسی کنید.")
        self.export = button("ذخیرهٔ گزارش JSON", self.save)
        self.export.setObjectName("primary")
        bar(layout, self.export, button("بستن", self.accept))

    def save(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "ذخیره در فایل تازه", "image-report.json", "JSON (*.json)",
            options=QFileDialog.DontResolveSymlinks | QFileDialog.DontConfirmOverwrite,
        )
        if path:
            try:
                save_report(self.report, path, self.include_name.isChecked())
            except (OSError, ValueError) as exc:
                warn(self, exc)
            else:
                self.status.setText("گزارش ذخیره شد. مسیر اصلی تصویر در خروجی درج نشده است.")


class Decision(QDialog):
    """A scrollable, selectable path, including long and mixed-direction names."""
    def __init__(self, owner, title, path, explanation, choices, default="cancel"):
        super().__init__(owner)
        self.setWindowTitle(title)
        self.setMinimumWidth(476)
        self.choice = "cancel"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        note(layout, title, "heading")
        self.path = PathText()
        self.path.setLayoutDirection(Qt.LeftToRight)
        self.path.setPlainText(display_path(path))
        self.path.setReadOnly(True)
        self.path.setAccessibleName("مسیر کامل")
        lines = 1 + len(path) // 40
        self.path.setFixedHeight(max(86, min(200, 26 + lines * self.path.fontMetrics().lineSpacing())))
        layout.addWidget(self.path)
        note(layout, explanation)
        self.buttons = {value: button(text, lambda v=value: self.select(v))
                        for value, text in choices}
        self.buttons["cancel"] = button("انصراف", self.reject)
        self.buttons[default].setDefault(True)
        self.buttons[default].setFocus()
        self.buttons[default].setObjectName("primary")
        bar(layout, *self.buttons.values())

    def select(self, value):
        self.choice = value
        self.accept()

    def ask(self):
        accepted = self.exec()
        self.deleteLater()
        return self.choice if accepted else "cancel"


class ArchiveActions(QObject):
    finished = Signal(object)
    messages = {
        "hide": "تصویر پنهان شد. از فیلتر «پنهان‌شده‌ها» می‌توانید آن را برگردانید.",
        "restore": "تصویر به آرشیو برگشت.",
        "recycle": "یک فایل اصلی به سطل بازیافت منتقل شد.",
        "reveal": "درخواست نمایش فایل به مدیر فایل ارسال شد.",
    }

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.pending = None
        self.finished.connect(self.receive)

    def add_actions(self, menu, owner, item):
        # Capture the clicked row itself; a background rescan can move the selection.
        menu.addSeparator()
        if not item.get("hidden"):
            menu.addAction("نمایش فایل در پوشه", lambda: self.run(owner, item, "reveal"))
        menu.addAction("گزارش بررسی و خطا…", lambda: self.run(owner, item, "report"))
        menu.addSeparator()
        if item.get("hidden"):
            menu.addAction("بازگرداندن به آرشیو", lambda: self.run(owner, item, "restore"))
        else:
            menu.addAction("حذف یا پنهان‌کردن…", lambda: self.remove(owner, item))

    def remove(self, owner, item):
        if not item or self.pending or item.get("hidden"):
            return
        choice = Decision(
            owner, "حذف از آرشیو  •  ۱ تصویر", item["path"],
            "پنهان‌کردن فقط نمایش در آرشیو را متوقف می‌کند. فایل و اطلاعات آن باقی می‌مانند "
            "و از فیلتر «پنهان‌شده‌ها» قابل بازگردانی هستند. حذف فایل اصلی تأیید جداگانه دارد.",
            [("hide", "فقط پنهان کن"), ("prepare_recycle", "حذف فایل اصلی…")], "hide",
        ).ask()
        if choice != "cancel":
            self.run(owner, item, choice)

    def run(self, owner, item, action, **values):
        if self.pending:
            return warn(owner, "عملیات قبلی هنوز در حال اجراست.")
        try:
            current = self.host.row(item["id"])
            if (key(current)[:4] != key(item)[:4] or current["hidden"] != item["hidden"]
                    or current.get("file_key") != item.get("file_key")):
                raise ValueError("فایل یا وضعیت آن تغییر کرده است. دوباره انتخاب کنید.")
        except ValueError as exc:
            return warn(owner, exc)
        body = dict(action=action, id=item["id"], **values)
        if action in ("hide", "recycle"):
            body["confirmed"] = True
        self.pending = owner, item, action
        self.notify(owner, "در حال بررسی درخواست…")
        scanner = self.host.scanner

        def work():
            try:
                result = archive_actions.request(scanner, body)
            except Exception as exc:
                result = exc
            try:
                self.finished.emit(result)
            except RuntimeError:
                pass  # The host closed while a share was unavailable.

        Thread(target=work, daemon=True).start()

    def notify(self, owner, message):
        if owner is self.host:
            self.host.feedback(message)
        elif owner is self.host.studio:
            owner.message(message)
        else:
            owner.readout.setText(message)

    @Slot(object)
    def receive(self, result):
        owner, item, action = self.pending
        self.pending = None
        if not self.host.isVisible():
            return
        if (owner is not self.host and owner is not self.host.studio
                and (owner is not self.host.workbench or not owner.isVisible())):
            if action in ("report", "prepare_recycle"):
                return
            owner = self.host
        if isinstance(result, Exception):
            self.notify(owner, "درخواست انجام نشد.")
            return warn(owner, result)
        if action == "report":
            self.notify(owner, "گزارش بررسی آماده شد.")
            dialog = Report(owner, result)
            dialog.exec()
            dialog.deleteLater()
        elif action == "prepare_recycle":
            self.notify(owner, "برای انتقال فایل به سطل بازیافت تأیید نهایی لازم است.")
            if result["count"] != 1 or Path(result["path"]) != Path(item["path"]):
                return warn(owner, "مسیر یا تعداد فایل‌ها تغییر کرده است. درخواست لغو شد.")
            choice = Decision(
                owner, "تأیید نهایی  •  ۱ فایل اصلی", result["path"],
                "این فایل از پوشهٔ اصلی خارج می‌شود. بازگردانی آن فقط از سطل بازیافت سیستم ممکن است. "
                "فایل‌های جانبی و پوشه دست‌نخورده می‌مانند. در صورت نبود سطل بازیافت، حذف دائمی انجام نمی‌شود.",
                [("recycle", "انتقال ۱ فایل به سطل بازیافت")],
            ).ask()
            if choice == "recycle":
                self.run(owner, item, choice, token=result["token"])
            else:
                self.notify(owner, "انتقال فایل لغو شد.")
        else:
            if action != "reveal":
                self.host.sync_folders()
                if self.host.studio:
                    self.host.studio.poll()
            self.notify(owner, self.messages[action])
