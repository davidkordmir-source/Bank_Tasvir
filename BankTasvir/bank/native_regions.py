"""Named coverage and screening controls shared by the map and the archive panel."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QLineEdit, QMessageBox, QSpinBox, QVBoxLayout

from . import catalog, districts, quality
from .native_gallery import fa
from .native_ui import bar, button


def note(layout, text, kind="hint"):
    line = QLabel()
    line.setTextFormat(Qt.PlainText)
    line.setObjectName(kind)
    line.setWordWrap(True)
    line.setText(text)
    layout.addWidget(line)
    return line


def control(layout, caption, widget):
    label = note(layout, caption)
    label.setBuddy(widget)
    widget.setAccessibleName(caption)
    widget.setMinimumHeight(35)
    layout.addWidget(widget)
    return widget


def confirm(parent, text):
    dialog = QMessageBox(parent)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setWindowTitle("تأیید تغییر محدوده")
    dialog.setText(text)
    yes = dialog.addButton("تأیید", QMessageBox.AcceptRole)
    cancel = dialog.addButton("انصراف", QMessageBox.RejectRole)
    dialog.setDefaultButton(cancel)
    dialog.exec()
    return dialog.clickedButton() == yes


class RegionDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("ویرایش محدوده" if window.project else "ذخیرهٔ محدوده")
        self.setFixedWidth(446)
        self.target = window.project
        self.original = window.groups.currentData(Qt.UserRole + 1) or ""
        self.values = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)
        note(layout, "محدوده‌های من", "accent")
        note(layout, self.original if self.target else "این بخش از نقشه را با چه نامی نگه داریم؟", "heading")
        note(layout, "همهٔ تصاویر زمین‌مرجع با اشتراک مساحتی، حتی پس از همگام‌سازی. تماس با مرز کافی نیست. فایل‌ها در پوشهٔ اصلی می‌مانند.")
        self.mode = None
        if not self.target and window.groups.count() > 1:
            self.mode = control(layout, "کاربرد مرز انتخابی", QComboBox())
            self.mode.addItem("ساخت محدودهٔ تازه", None)
            for idx in range(1, window.groups.count()):
                self.mode.addItem("جایگزینی مرز • " + window.groups.itemData(idx, Qt.UserRole + 1),
                                  window.groups.itemData(idx, Qt.UserRole + 2))
        self.name = control(layout, "نام محدوده", QLineEdit())
        self.parent_path = control(layout, "مسیر والد (اختیاری)", QLineEdit())
        self.parent_path.setPlaceholderText("مثلاً ایران / گیلان / رشت")
        self.name.setPlaceholderText("مثلاً روستای سقالکسار")
        self.name.setMaxLength(120)
        self.parent_path.setMaxLength(600)
        self.info = note(layout, "", "accent")
        self.name.textChanged.connect(self.preview)
        self.parent_path.textChanged.connect(self.preview)
        self.save = button("ذخیرهٔ تغییرات" if self.target else "ذخیره و نمایش", self.submit)
        self.save.setDefault(True)
        self.save.setObjectName("primary")
        self.save.setMinimumHeight(38)
        buttons = bar(layout, self.save, button("انصراف", self.reject))
        if self.target:
            buttons.addWidget(button("حذف محدوده", self.delete))
            note(layout, "برای تغییر مرز، کادر تازه‌ای بکشید یا چندضلعی وارد کنید. هنگام ذخیره «جایگزینی مرز» را انتخاب کنید.")
        if self.mode:
            self.mode.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()
        self.name.setFocus()
        self.name.selectAll()

    def preview(self):
        self.info.setText(" ← ".join(v.strip() for v in
            [*self.parent_path.text().split("/"), self.name.text()] if v.strip()))

    def mode_changed(self):
        replace = self.mode is not None and self.mode.currentIndex() > 0
        path = self.mode.currentData()["path"] if replace else self.original
        parts = path.split(" / ")
        self.name.setText(parts[-1])
        self.parent_path.setText(" / ".join(parts[:-1]))
        self.name.setEnabled(not replace)
        self.parent_path.setEnabled(not replace)
        if self.mode:
            self.save.setText("جایگزینی مرز" if replace else "ذخیره و نمایش")
        self.preview()

    def submit(self):
        if self.mode and self.mode.currentData():
            target = self.mode.currentData()
            if not confirm(self, "مرز قبلی «" + target["path"] + "» تغییر کند؟ عضویت تصاویر دوباره بررسی می‌شود."):
                return
            self.values = dict(action="reshape", target=target["key"], oldPath=target["path"])
        else:
            try:
                name = districts.part(self.name.text())
                parent = " / ".join(districts.parents(self.parent_path.text()))
            except ValueError as error:
                self.info.setText(str(error))
                return
            self.values = dict(action="rename" if self.target else "create",
                               name=name, parent=parent, target=self.target, oldPath=self.original)
        self.accept()

    def delete(self):
        if confirm(self, "فقط دستهٔ «" + self.original + "» حذف شود؟\nتصاویر، فایل‌ها و دیگر دسته‌ها حفظ می‌شوند."):
            self.values = dict(action="delete", target=self.target, oldPath=self.original)
            self.accept()


class ScreeningDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("پوشش ابر و مختصات")
        self.setFixedWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22,20,22,20)
        layout.setSpacing(12)
        note(layout, "فیلترهای خودکار آرشیو", "heading")
        self.percent = control(layout, "حداقل پوشش ابر (%)", QSpinBox())
        self.percent.setRange(1,100)
        with catalog.connection(window.db) as db:
            self.percent.setValue(quality.threshold(db))
        note(layout, "این آستانه برای کل آرشیو ذخیره می‌شود. دادهٔ فایل از درصد ثبت‌شده یا نمونهٔ باند QA_PIXEL لندست است.")
        note(layout, "برآورد RGB اطمینان کمی دارد و ممکن است برف یا زمین روشن را اشتباه بگیرد. ابر نامشخص به معنی آسمان صاف نیست.")
        note(layout, "مختصات دستی جای مرجع جغرافیایی فایل را نمی‌گیرد. فایل ناخوانا در «خطای خواندن» قرار می‌گیرد.")
        save = button("اعمال آستانه", self.accept)
        save.setObjectName("primary")
        save.setDefault(True)
        save.setMinimumHeight(36)
        bar(layout, save, button("انصراف", self.reject))


class RegionControls:
    def configure_quality(self):
        dialog = ScreeningDialog(self)
        if dialog.exec():
            with catalog.connection(self.db) as db:
                quality.configure(db, dialog.percent.value())
            self.reload()
        dialog.deleteLater()

    def manage_region(self):
        if self.region is None:
            self.draw.setChecked(True)
            self.feedback("روی نقشه کادر بکشید و «ذخیرهٔ محدوده» را بزنید.")
            return
        dialog = RegionDialog(self)
        accepted = dialog.exec()
        values = dialog.values
        dialog.deleteLater()
        if not accepted:
            return
        region = self.region

        def work(stop, send):
            with catalog.connection(self.db) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 500)
                result = districts.edit(db, values, region, stop)
                if stop.is_set():
                    raise ValueError("توقف ذخیرهٔ محدوده")
            send(result)

        def done(data):
            self.analyzing = False
            if "deleted" in data:
                self.set_region(None, query=False)
                self.reload()
                self.feedback("محدوده حذف شد. فایل‌ها دست‌نخورده‌اند.")
            else:
                self.show_group(data, True)
                self.feedback("محدوده ذخیره شد • " + fa(data["counts"]["total"]) + " تصویر مرتبط")

        self.analyzing = True
        self.feedback("در حال تطبیق مرز با آرشیو…", True)
        self.job.start(work, done, self.analysis_failed)
