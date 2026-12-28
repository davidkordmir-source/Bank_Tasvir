"""Persian desktop project manager. Catalog and file work runs off the GUI thread."""
from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path
import threading

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QScrollArea,
    QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from . import project_file, provenance
from .native_gallery import fa, icon
from .native_ui import Worker, button, bar
from .native_workspace import label
from .safety import directory, local_output, regular_file

TRANSFER = "پروندهٔ بانک تصویر (*.btproject)"
UNSAVED = "تغییرات ذخیره‌نشدهٔ پروژه کنار گذاشته شود؟"


def note(value, kind="hint"):
    widget = label(value, kind)
    widget.setWordWrap(True)
    widget.setMinimumWidth(0)
    widget.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return widget


def box(page=None):
    pane = page if page is not None else QWidget()
    layout = QVBoxLayout(pane)
    layout.setSpacing(9)
    layout.setContentsMargins(14, 14, 14, 14)
    return pane, layout


def scrolling():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setMinimumWidth(0)
    pane, layout = box()
    scroll.setWidget(pane)
    return scroll, layout


def choices(name):
    picker = QComboBox()
    picker.setAccessibleName(name)
    picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    picker.setMinimumContentsLength(6)
    picker.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return picker


def field(title, length=120):
    widget = QLineEdit()
    widget.setMaxLength(length)
    widget.setPlaceholderText(title)
    widget.setAccessibleName(title)
    widget.setMinimumWidth(60)
    return widget


def listing(title, height=116):
    widget = QListWidget()
    widget.setAccessibleName(title)
    widget.setMinimumHeight(height)
    widget.setMinimumWidth(96)
    widget.setTextElideMode(Qt.ElideMiddle)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return widget


def stamp(value):
    return fa(datetime.fromisoformat(value).astimezone().strftime("%Y/%m/%d   %H:%M"))


def confirm(parent, prompt):
    message = QMessageBox(QMessageBox.Question, "بانک تصویر", "", parent=parent)
    message.setTextFormat(Qt.PlainText)
    message.setText(prompt)
    accept = message.addButton("تأیید", QMessageBox.AcceptRole)
    message.setDefaultButton(message.addButton("انصراف", QMessageBox.RejectRole))
    message.exec()
    accepted = message.clickedButton() is accept
    message.deleteLater()
    return accepted


def review(parent, payload):
    """Preview is plain text. No rich-text resource fetch or external link."""
    doc = payload.get("preview")
    lines = []
    if doc:
        title, action = "پیش‌نمایش وارد کردن پروژه", "تأیید و وارد کردن"
        lines.extend([doc["title"], f'{fa(len(doc["items"]))} تصویر  •  {fa(len(doc["outputs"]))} خروجی',
                      doc["note"], "", "پرونده‌ای مستقل ساخته می‌شود. اتصال هر منبع به تأیید جداگانه نیاز دارد."])
        for item in doc["items"]:
            lines.extend(["", item["name"] + ("  •  لایه" if item["layer"] else ""), item["note"], item["sha256"]])
        for item in doc["outputs"]:
            lines.extend(["", provenance.TOOLS[item["tool"]], *(file["name"] for file in item["files"])])
    else:
        title, action = "پیش‌نمایش اتصال دوباره", "تأیید اتصال"
        lines.append("هش فایل اصلی و فایل‌های جانبی یکسان بود و پس از تأیید دوباره بررسی می‌شود.")
        for item in payload["matches"]:
            lines.extend(["", f'{item["previous"]}  ←  {item["name"]}   •   شناسه {fa(item["image"])}', item["sha256"]])
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    _, layout = box(dialog)
    layout.addWidget(label(title, "section"))
    content = QPlainTextEdit()
    content.setReadOnly(True)
    content.setPlainText("\n".join(lines))
    layout.addWidget(content)
    accept = button(action, dialog.accept)
    accept.setObjectName("primary")
    cancel = button("انصراف", dialog.reject)
    cancel.setDefault(True)
    bar(layout, cancel, accept)
    dialog.resize(min(630, parent.width()-24), min(490, parent.height()-24))
    approved = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return approved


class ProjectManager(QDialog):
    def __init__(self, host, history=False):
        super().__init__(host, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setWindowTitle("مدیر پروژه‌ها و شناسنامه پردازش تصاویر  •  بانک تصویر")
        self.setWindowIcon(host.windowIcon())
        self.host = host
        self.manager = host.scanner.project_manager
        self.worker = Worker(self)
        self.busy = self.dirty = self.loading = False
        self.abort = threading.Event()
        self.document = self.receipt = self.catalog = self.folder = None
        self.cursor = self.filter = None
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        head = bar(root, label("بانک تصویر", "section"))
        self.status = note("آفلاین", "accent")
        head.addWidget(self.status, 1)
        self.cancel = button("توقف", lambda: self.abort.set())
        self.cancel.hide()
        head.addWidget(self.cancel)
        head.addWidget(button("بازگشت", self.reject))
        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("پرونده و فهرست پردازش")
        root.addWidget(self.tabs, 1)
        self.tabs.addTab(self.build_editor(), "مدیر پروژه‌ها")
        self.tabs.addTab(self.build_history(), "شناسنامه پردازش تصاویر")
        self.restyle(host.theme)
        self.tabs.setCurrentIndex(int(history))
        self.tabs.currentChanged.connect(self.switch)
        QShortcut("Ctrl+S", self, activated=lambda: self.save_btn.click() if self.tabs.currentIndex()==0 else None)
        self.finished.connect(lambda *_: self.worker.close())
        screen = host.screen().availableGeometry()
        self.resize(min(1170, screen.width()-18), min(790, screen.height()-32))
        self.new()
        self.refresh(initial=True)

    def restyle(self, t):
        self.setStyleSheet(f"""
            QTabWidget::pane {{border:1px solid {t.line};border-radius:{t.radius}px}}
            QTabBar::tab {{background:{t.card};color:{t.muted};padding:8px 11px}}
            QTabBar::tab:selected {{color:{t.accent};background:{t.selected};border-bottom:2px solid {t.accent}}}
            QListWidget {{border:1px solid {t.line};border-radius:{max(5,t.radius-5)}px;background:{t.card};padding:3px}}
            QListWidget::item {{border-radius:6px;padding:7px;border-bottom:1px solid {t.line}}}
            QListWidget::item:selected {{color:{t.accent};background:{t.selected}}}
            QPushButton {{min-height:26px}}
            QLineEdit,QComboBox {{min-height:26px}}
            QScrollArea {{border:0}}
        """)
        self.tabs.setTabIcon(0,icon("AtlasProjects", t.accent))
        self.tabs.setTabIcon(1,icon("AtlasHistory", t.accent))

    def build_editor(self):
        widget = QWidget()
        panels = QHBoxLayout(widget)
        self.side = QTabWidget()
        self.side.setMinimumWidth(277)
        self.side.setMaximumWidth(360)
        panels.addWidget(self.side, 2)
        library, tools = scrolling()
        self.side.addTab(library, "پرونده‌ها")
        self.new_btn = button("پروژهٔ جدید", self.new)
        self.import_btn = button("وارد کردن", self.import_file)
        bar(tools, self.new_btn, self.import_btn)
        tools.addWidget(note("پروژه‌های این رایانه", "heading"))
        self.projects = listing("فهرست پروژه‌ها", 130)
        self.projects.itemDoubleClicked.connect(lambda *_: self.reopen())
        tools.addWidget(self.projects, 1)
        self.open_btn = button("باز کردن پروژه", self.reopen)
        bar(tools, self.open_btn, button("تازه‌سازی", self.refresh))
        tools.addWidget(note("برای افزودن تصویر، برگهٔ «آرشیو» را باز کنید. پروژه از میز کار و فیلترهای زنده مستقل است."))
        archive, tools = scrolling()
        self.side.addTab(archive, "آرشیو")
        self.term = field("جست‌وجو در آرشیو")
        self.term.returnPressed.connect(self.find)
        bar(tools, self.term, button("جست‌وجو", self.find))
        self.sets = choices("مجموعهٔ هوشمند")
        self.sets.activated.connect(lambda _: self.search())
        tools.addWidget(self.sets)
        self.images = listing("انتخاب از آرشیو", 118)
        self.images.itemDoubleClicked.connect(lambda *_: self.add_selected())
        tools.addWidget(self.images, 1)
        self.back = button("قبلی", lambda: self.search(self.catalog["page"]-1))
        self.forward = button("بعدی", lambda: self.search(self.catalog["page"]+1))
        self.numbers = label("", "hint")
        bar(tools, self.back, self.numbers, self.forward)
        self.add_btn = button("افزودن تصویر", self.add_selected)
        bar(tools, self.add_btn, button("این صفحه", lambda: self.add(self.catalog["items"])))
        self.current_btn = button("افزودن انتخاب پنجرهٔ اصلی", self.add_current)
        tools.addWidget(self.current_btn)
        self.board_btn = button("افزودن میز کار با یادداشت‌ها", lambda: self.add(self.catalog["board"]))
        tools.addWidget(self.board_btn)
        self.manual = button("تطبیق دو تصویر انتخاب‌شده", lambda: self.suggest(True))
        tools.addWidget(self.manual)
        tools.addWidget(note("برای اتصال دستی، ابتدا تصویر گمشده را در پروژه و سپس نسخهٔ سالم را در این فهرست انتخاب کنید."))
        transfer, tools = scrolling()
        self.side.addTab(transfer, "انتقال")
        tools.addWidget(label("اتصال منابع", "heading"))
        self.verify_btn = button("بررسی هش منابع", self.verify)
        self.match_btn = button("یافتن منابع جابه‌جا شده", self.suggest)
        tools.addWidget(self.verify_btn)
        tools.addWidget(self.match_btn)
        tools.addWidget(note("ابتدا پوشهٔ منتقل‌شده را در آرشیو ثبت کنید. اگر نام فایل تغییر کرده، از تطبیق دستی در برگهٔ آرشیو استفاده کنید."))
        tools.addSpacing(9)
        tools.addWidget(label("انتقال به رایانهٔ دیگر", "heading"))
        self.light_btn = button("ذخیرهٔ پروندهٔ سبک", self.export_file)
        self.bundle_btn = button("ساخت پوشه با تصاویر منتخب", self.transfer)
        self.folder_btn = button("نمایش پوشهٔ انتقال", self.open_folder)
        for b in (self.light_btn, self.bundle_btn, self.folder_btn):
            tools.addWidget(b)
        tools.addWidget(note("پروندهٔ سبک شامل تنظیمات، نام‌ها، یادداشت‌ها و هش‌هاست. پوشهٔ کامل، تصاویر و محصولات ثبت‌شدهٔ در دسترس را نیز دارد. گزارش‌های خصوصی و خروجی‌های خارج از برنامه فقط ارجاع دارند."))
        tools.addStretch()

        scroll, panel = scrolling()
        panels.addWidget(scroll, 4)
        self.title = field("عنوان پروژه")
        self.title.textEdited.connect(self.edited)
        self.save_btn = button("ذخیرهٔ پروژه", self.save)
        self.save_btn.setObjectName("primary")
        bar(panel, label("عنوان", "heading"), self.title, self.save_btn)
        self.note = QPlainTextEdit()
        self.note.setAccessibleName("یادداشت پروژه")
        self.note.setPlaceholderText("یادداشت پروژه")
        self.note.setFixedHeight(68)
        self.note.textChanged.connect(self.edited)
        panel.addWidget(self.note)
        self.heading = label("تصاویر منتخب", "heading")
        self.map_btn = button("ویرایش لایه‌ها", self.open_map)
        bar(panel, self.heading, self.map_btn)
        self.items = listing("تصاویر منتخب پروژه", 108)
        self.items.currentRowChanged.connect(self.select)
        self.items.itemDoubleClicked.connect(lambda *_: self.inspect())
        panel.addWidget(self.items, 1)
        self.inspect_btn = button("نمایش تصویر", self.inspect)
        self.up = button("بالا ↑", lambda: self.move(-1))
        self.down = button("پایین ↓", lambda: self.move(1))
        self.remove = button("کنار گذاشتن از پروژه", lambda: self.move(0))
        bar(panel, self.inspect_btn, self.up, self.down, self.remove)
        self.layer = QCheckBox("لایهٔ نقشه")
        self.layer.clicked.connect(self.toggle_layer)
        self.image_history = button("شناسنامهٔ این تصویر", self.filter_image)
        self.details_btn = button("شناسه و مسیر نسبی", self.details)
        bar(panel, self.layer, self.image_history, self.details_btn)
        self.image_note = QPlainTextEdit()
        self.image_note.setFixedHeight(65)
        self.image_note.setPlaceholderText("یادداشت تصویر")
        self.image_note.setAccessibleName("یادداشت تصویر")
        self.image_note.textChanged.connect(self.edit_image)
        panel.addWidget(self.image_note)
        self.output = choices("خروجی‌های مرتبط")
        self.output_details = button("مشخصات", self.output_info)
        self.detach = button("کنار گذاشتن", self.detach_output)
        bar(panel, label("خروجی‌ها", "heading"), self.output, self.output_details, self.detach)
        panel.addWidget(button("انتخاب خروجی از شناسنامه", lambda: self.tabs.setCurrentIndex(1)))
        return widget

    def build_history(self):
        widget = QWidget()
        body = QHBoxLayout(widget)
        side, controls = box()
        side.setMaximumWidth(370)
        body.addWidget(side, 2)
        bar(controls, button("تازه‌سازی", self.load_history), button("همهٔ تصاویر", self.all_history))
        self.runs = listing("فهرست پردازش‌ها")
        self.runs.itemClicked.connect(lambda *_: self.inspect_run())
        self.runs.itemActivated.connect(lambda *_: self.inspect_run())
        controls.addWidget(self.runs, 1)
        self.older = button("قدیمی‌تر", lambda: self.load_history(self.cursor))
        controls.addWidget(self.older)
        center, col = box()
        body.addWidget(center, 4)
        self.reuse_btn = button("تکرار تنظیمات", self.reuse)
        self.reuse_btn.setObjectName("primary")
        self.attach_btn = button("افزودن خروجی به پروژه", self.attach)
        self.check_btn = button("بررسی خروجی‌ها", lambda: self.inspect_run(True))
        bar(col, self.reuse_btn, self.attach_btn, self.check_btn)
        self.parents = choices("منشأ با هش یکسان")
        self.parent_btn = button("مشاهدهٔ منشأ", lambda: self.inspect_run(key=self.parents.currentData()))
        bar(col, self.parents, self.parent_btn)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("جزئیات پردازش")
        col.addWidget(self.text, 1)
        self.show_record(None)
        return widget

    def task(self, work, done, cancellable=False):
        if self.busy:
            return
        self.busy = True
        self.tabs.setEnabled(False)
        self.abort = threading.Event()
        self.cancel.setVisible(cancellable)
        self.status.setText("در حال بررسی فایل‌های محلی…")
        def receive(value):
            self.busy = False
            self.tabs.setEnabled(True)
            self.cancel.hide()
            self.status.clear()
            if isinstance(value, Exception):
                if self.abort.is_set():
                    self.status.setText("عملیات متوقف شد.")
                elif isinstance(value, ValueError):
                    self.status.setText(str(value)[:230])
                else:
                    self.status.setText("انجام نشد. دسترسی، اتصال و فضای آزاد را بررسی کنید.")
            else:
                done(value)
        self.worker.start(lambda stop,send:send(work(self.abort)), receive, receive)

    def request(self, body, done, cancellable=False):
        self.task(lambda stop:self.manager.request(body, stop), done, cancellable)

    def refresh(self, initial=False, message=""):
        def work(stop):
            return (self.manager.request(dict(action="list"), stop),
                    self.manager.request(dict(action="choices"), stop) if initial else None)
        def done(data):
            self.projects.clear()
            for item in data[0]["projects"]:
                row = QListWidgetItem(f'{item["title"]}\n{fa(item["images"])} تصویر  •  {fa(item["outputs"])} خروجی  •  ویرایش {fa(item["revision"])}\n{stamp(item["modified"])}')
                row.setData(Qt.UserRole, item["id"])
                self.projects.addItem(row)
                if item["id"] == self.document.get("id"):
                    self.projects.setCurrentItem(row)
            if self.projects.currentRow() < 0 and self.projects.count():
                self.projects.setCurrentRow(0)
            if data[1] is not None:
                self.populate(data[1])
            self.status.setText(message)
            if initial and self.tabs.currentIndex() == 1:
                self.load_history()
        self.task(work, done)

    def populate(self, data):
        self.catalog = data
        old = self.sets.currentData()
        self.sets.clear()
        self.sets.addItem("آرشیو فعال", None)
        for collection in data["collections"]:
            self.sets.addItem(collection["name"], collection["id"])
        self.sets.setCurrentIndex(max(0, self.sets.findData(old)))
        self.images.clear()
        for item in data["items"]:
            self.images.addItem(f'{item["name"]}  •  {fa(item["image"])}')
        if self.images.count():
            self.images.setCurrentRow(0)
        self.add_btn.setEnabled(bool(data["items"]))
        self.board_btn.setEnabled(bool(data["board"]))
        self.numbers.setText(f'{fa(data["page"])} / {fa(data["pages"])}')
        self.back.setEnabled(data["page"]>1)
        self.forward.setEnabled(data["page"]<data["pages"])

    def find(self):
        self.sets.setCurrentIndex(0)
        self.search()

    def search(self, page=1):
        self.request(dict(action="choices", q=self.term.text(), page=page, collection=self.sets.currentData()), self.populate)

    def edited(self, *_):
        if not self.loading:
            self.dirty = True
            self.status.setText("تغییرات ذخیره نشده است.")
            self.controls()

    def controls(self):
        saved = bool(self.document.get("id")) and not self.dirty
        self.save_btn.setEnabled(bool(self.title.text().strip()) and self.dirty)
        for btn in (self.verify_btn, self.match_btn, self.light_btn, self.bundle_btn):
            btn.setEnabled(saved)
        self.folder_btn.setEnabled(bool(self.folder))
        self.manual.setEnabled(saved and bool(self.current()))
        self.details_btn.setEnabled(bool(self.current() and self.current().get("key")))
        self.map_btn.setEnabled(any(i["layer"] for i in self.document["items"]))
        self.detach.setEnabled(self.output.count()>0)
        self.output_details.setEnabled(self.output.count()>0)

    def current(self):
        n = self.items.currentRow()
        if 0 <= n < len(self.document["items"]):
            return self.document["items"][n]

    def render(self, index=0):
        self.items.blockSignals(True)
        self.items.clear()
        items = self.document["items"]
        for i in items:
            layer = "  •  لایه" if i["layer"] else ""
            name = i.get("current_name") or i["name"]
            state = i.get("status", "منتخب")
            self.items.addItem(f'{name}   •   {state}{layer}')
        self.heading.setText(f'تصاویر منتخب  •  {fa(len(items))}    /    لایه‌ها  •  {fa(sum(bool(i["layer"]) for i in items))}')
        self.items.setCurrentRow(min(index, len(items)-1))
        self.items.blockSignals(False)
        self.output.clear()
        for out in self.document["outputs"]:
            self.output.addItem(out["title"] + "  •  " + out["files"][0]["name"])
        self.select()

    def select(self, *_):
        item = self.current()
        i = self.items.currentRow()
        self.loading = True
        self.image_note.setPlainText(item["note"] if item else "")
        self.layer.setChecked(bool(item and item["layer"]))
        self.layer.setEnabled(bool(item and (item["layer"] or item["mappable"])))
        self.image_note.setEnabled(bool(item))
        self.inspect_btn.setEnabled(bool(item and item["image"]))
        self.image_history.setEnabled(bool(item and item["image"]))
        self.remove.setEnabled(bool(item))
        self.up.setEnabled(i>0)
        self.down.setEnabled(bool(item and i+1<self.items.count()))
        self.loading = False
        self.controls()

    def edit_image(self):
        if not self.loading and self.current():
            self.current()["note"] = self.image_note.toPlainText()
            self.edited()

    def add(self, rows):
        items = self.document["items"]
        new = [deepcopy(r) for r in rows if r["image"] not in {i["image"] for i in items}]
        if not new or len(items)+len(new) > project_file.MAX_IMAGES:
            self.status.setText("این انتخاب خالی یا تکراری است یا شمار تصاویر از ۲۵۶ بیشتر می‌شود.")
            return
        n = len(items)
        items.extend(new)
        self.edited()
        self.render(n)

    def add_selected(self):
        if self.images.currentRow() >= 0:
            self.add([self.catalog["items"][self.images.currentRow()]])

    def add_current(self):
        from .projects import choice
        try:
            row = self.host.row()
            if row["hidden"] or row["error"] or row["sample"] is not None:
                raise ValueError("یک تصویر فعال آرشیو انتخاب کنید.")
            self.add([choice(row)])
        except ValueError as exc:
            self.status.setText(str(exc))

    def move(self, offset):
        n = self.items.currentRow()
        items = self.document["items"]
        item = items.pop(n)
        if offset:
            items.insert(n+offset, item)
        self.edited()
        self.render(n+offset)

    def toggle_layer(self, enabled):
        item = self.current()
        if enabled and sum(bool(i["layer"]) for i in self.document["items"]) >= 8:
            self.layer.setChecked(False)
            self.status.setText("حداکثر ۸ لایه در هر پروژه مجاز است.")
            return
        item["layer"] = dict(provenance.layer_style({}), label=item["name"][:100], group="") if enabled else None
        self.edited()
        self.render(self.items.currentRow())

    def identity(self):
        return {k:self.document.get(k) for k in ("id", "revision")}

    def replace(self, doc, message):
        self.document, self.loading, self.dirty = doc, True, False
        self.title.setText(doc["title"])
        self.note.setPlainText(doc["note"])
        self.loading = False
        self.folder = None
        self.render()
        self.status.setText(message)

    def new(self):
        if self.dirty and not confirm(self, UNSAVED):
            return
        self.replace(dict(title="", note="", settings=dict(project_file.DEFAULTS), items=[], outputs=[]), "")
        self.title.setFocus()

    def reopen(self):
        if self.projects.currentItem() and (not self.dirty or confirm(self, UNSAVED)):
            key = self.projects.currentItem().data(Qt.UserRole)
            self.request(dict(action="open", id=key), lambda doc:self.replace(doc, "پروژه باز شد."))

    def saved(self, doc, message="پروژه ذخیره شد."):
        self.replace(doc, message)
        self.refresh(message=message)

    def save(self):
        items = []
        for i in self.document["items"]:
            key = "key" if i.get("key") else "image"
            items.append({k:i[k] for k in (key, "note", "marks", "layer")})
            if key == "image":
                items[-1]["stamp"] = i["stamp"]
        outputs = [dict(key=o["key"]) if o.get("key") else dict(run=o["run"]) for o in self.document["outputs"]]
        body = dict(action="save", **self.identity(), title=self.title.text(), note=self.note.toPlainText(),
                    items=items, outputs=outputs, settings=self.document["settings"])
        self.request(body, self.saved, True)

    def verify(self):
        def done(doc):
            missing = sum(not i["image"] for i in doc["items"])
            self.replace(doc, f'بررسی شد  •  {fa(missing)} منبع نیازمند اتصال')
        self.request(dict(action="open", id=self.document["id"], verify=True), done, True)

    def import_file(self):
        if self.dirty and not confirm(self, UNSAVED):
            return
        path, _ = QFileDialog.getOpenFileName(self, "وارد کردن پروژه", "", TRANSFER,
                                              options=QFileDialog.DontResolveSymlinks)
        if not path:
            return
        def read(stop):
            with regular_file(path, suffixes={".btproject"}).open("rb") as stream:
                raw = stream.read(project_file.LIMIT+1)
            return self.manager.request(dict(action="preview", content=raw), stop)
        self.task(read, self.approve)

    def suggest(self, manual=False):
        body = dict(action="suggest", **self.identity())
        if manual:
            if self.images.currentRow() < 0:
                self.status.setText("یک تصویر از آرشیو انتخاب کنید.")
                return
            body.update(key=self.current()["key"], image=self.catalog["items"][self.images.currentRow()]["image"])
        self.request(body, self.approve, True)

    def approve(self, payload):
        if review(self, payload):
            action = "import" if "preview" in payload else "relink"
            message = ("پروژه وارد شد. برای اتصال، پوشهٔ تصاویر را در آرشیو ثبت کنید." if action == "import"
                       else "اتصال تأیید شد.")
            self.request(dict(action=action, ticket=payload["ticket"], confirmed=True),
                         lambda doc:self.saved(doc, message), action == "relink")

    def export_file(self):
        if not confirm(self, "نام‌ها، یادداشت‌ها، تنظیمات و هش‌ها در پروندهٔ سبک قرار می‌گیرند. ادامه می‌دهید؟"):
            return
        path, _ = QFileDialog.getSaveFileName(self, "پروندهٔ سبک با نام جدید", "project.btproject", TRANSFER,
                                              options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        dest = Path(path)
        if not dest.suffix:
            dest = dest.with_suffix(".btproject")
        args = dict(action="manifest", **self.identity())
        def write(stop):
            if dest.suffix.lower() != ".btproject":
                raise ValueError("پسوند باید btproject باشد.")
            data = self.manager.request(args, stop)["content"]
            try:
                with local_output(dest).open("xb") as stream:
                    stream.write(data.encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                raise ValueError("این فایل وجود دارد. نام تازه‌ای انتخاب کنید.") from None
            return "پروندهٔ سبک ساخته شد."
        self.task(write, self.status.setText)

    def transfer(self):
        if not confirm(self, "تصاویر منتخب، ماسک‌ها و خروجی‌های تصویری موجود در پوشه‌ای تازه کپی شوند؟ "
                       "فایل‌ها، فراداده و یادداشت‌ها ممکن است خصوصی باشند."):
            return
        def done(data):
            self.folder = self.host.db.parent/data["folder"]
            self.status.setText(f'{fa(data["copied"])} تصویر و محصول  •  {fa(data["references"])} ارجاع  •  {data["folder"]}')
            self.controls()
        self.request(dict(action="transfer", **self.identity(), include=True, confirmed=True), done, True)

    def open_folder(self):
        try:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory(self.folder)))):
                raise OSError
        except (ValueError, OSError):
            self.status.setText("پوشهٔ انتقال در دسترس نیست.")

    def info(self, title, lines):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        _, col = box(dialog)
        display = QPlainTextEdit()
        display.setReadOnly(True)
        display.setPlainText("\n".join(lines))
        col.addWidget(display)
        col.addWidget(button("بازگشت", dialog.reject))
        dialog.resize(min(616,self.width()-20), min(425,self.height()-20))
        dialog.exec()
        dialog.deleteLater()

    def details(self):
        item = self.current()
        self.info("شناسه و مسیر نسبی", [item["name"], item["relative"], "SHA-256", item["sha256"],
                  *(f'{fa(i)}  •  {m["text"]}  ({m["x"]:.1%}, {m["y"]:.1%})' for i,m in enumerate(item["marks"],1))])

    def output_info(self):
        out = self.document["outputs"][self.output.currentIndex()]
        lines = [out["title"] + "   •   " + out["version"], stamp(out["finished"])]
        for file in out["files"]:
            lines.extend(["", file.get("relative", file["name"]), file["sha256"] or provenance.UNKNOWN])
        if out.get("inputs"):
            lines.extend(["", "شناسهٔ ورودی‌ها", *(sha or provenance.UNKNOWN for sha in out["inputs"])])
        if not out.get("run"):
            lines.extend(["", "اطلاعات از پروندهٔ واردشده است و در این رایانه تأیید نشده است."])
        if out.get("description"):
            lines.extend(["", "تنظیمات درخواست", out["description"]])
        self.info("خروجی مرتبط", lines)

    def detach_output(self):
        self.document["outputs"].pop(self.output.currentIndex())
        self.edited()
        self.render(self.items.currentRow())

    def guard_images(self, items, done):
        fields = [{k:i.get(k) for k in ("key","image","stamp")} for i in items]
        self.request(dict(action="inspect", items=fields, **self.identity()), lambda _:done())

    def inspect(self):
        if self.current() and self.current()["image"]:
            self.guard_images([self.current()], self.show_image)

    def show_image(self):
        item = self.current()
        if not item or not item["image"]:
            return
        try:
            row = self.host.row(item["image"])
            if row["hidden"]:
                raise ValueError("تصویر دیگر در فهرست فعال نیست.")
            self.host.photo(row)
        except ValueError as exc:
            self.status.setText(str(exc))

    def open_map(self):
        chosen = [i for i in self.document["items"] if i["layer"]]
        if any(not i["image"] or not i["mappable"] for i in chosen):
            self.status.setText("ابتدا اتصال لایه‌های گمشده را بررسی کنید.")
            return
        self.guard_images(chosen, self.show_map)

    def show_map(self):
        from .native_cartography import CartographyDialog
        from .facets import reliable
        items = self.document["items"]
        chosen = [i for i in items if i["layer"]]
        try:
            photos = [self.host.row(i["image"]) for i in chosen]
            if not all(map(reliable, photos)):
                raise ValueError("لایه‌های فعال و مختصات‌دار انتخاب کنید.")
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        layers = [dict(deepcopy(i["layer"]), id=i["image"]) for i in chosen]
        dialog = CartographyDialog(self.host, project=dict(photos=photos, layers=layers, settings=self.document["settings"]))
        if dialog.exec() == QDialog.Accepted:
            self.document["settings"] = dict(width=dialog.pixels.value(), format=dialog.format.currentData(),
                                             bounds=dialog.bounds, crs=dialog.crs.currentData() if dialog.format.currentData() == "tif" else "EPSG:4326")
            ordered = []
            for item in items:
                item["layer"] = None
            for layer in dialog.layers:
                item = next(i for i in items if i["image"] == layer["id"])
                item["layer"] = {k:v for k,v in layer.items() if k != "id"}
                ordered.append(item)
            self.document["items"] = ordered + [i for i in items if i["layer"] is None]
            self.edited()
            self.render()
        dialog.deleteLater()

    def switch(self, index):
        if index == 1:
            self.load_history()
        elif self.dirty:
            self.status.setText("تغییرات ذخیره نشده است.")
        else:
            self.status.clear()

    def all_history(self):
        self.filter = None
        self.load_history()

    def filter_image(self):
        self.filter = self.current()["image"]
        self.tabs.setCurrentIndex(1)

    def load_history(self, before=None):
        def done(result):
            self.runs.clear()
            for item in result["runs"]:
                row = QListWidgetItem(f'{item["title"]}  •  {item["status"]}\n{item["label"]}\n{stamp(item["finished"])}')
                row.setData(Qt.UserRole, item["id"])
                self.runs.addItem(row)
            self.cursor = result["before"]
            self.older.setEnabled(self.cursor is not None)
            if self.runs.count():
                self.runs.setCurrentRow(0)
                self.inspect_run()
            else:
                self.show_record(None)
        body = dict(action="list", before=before, image=self.filter)
        self.task(lambda _:provenance.request(self.host.db, body), done)

    def inspect_run(self, verify=False, key=None):
        if not key:
            if verify and self.receipt:
                key = self.receipt["id"]
            elif self.runs.currentItem():
                key = self.runs.currentItem().data(Qt.UserRole)
            else:
                return
        body = dict(action="detail", id=key, verify=verify)
        self.task(lambda _:provenance.request(self.host.db, body), self.show_record)

    def show_record(self, data):
        self.receipt = data
        self.parents.clear()
        if data:
            self.text.setPlainText(data["text"])
            for p in data["parents"]:
                self.parents.addItem("منشأ هم‌هش  •  "+p["label"], p["id"])
        else:
            self.text.setPlainText("هنوز سابقه‌ای از تولید خروجی در این فهرست ثبت نشده است.\n"
                                   "پس از پردازش، مشخصات ورودی و خروجی در اینجا دیده می‌شوند.")
        self.reuse_btn.setEnabled(bool(data and data["reusable"]))
        self.check_btn.setEnabled(bool(data and data["outputs"]))
        self.attach_btn.setEnabled(bool(data and data["outputs"] and
                                       not any(o.get("run")==data["id"] for o in self.document["outputs"])))
        self.parents.setVisible(bool(self.parents.count()))
        self.parent_btn.setVisible(bool(self.parents.count()))

    def attach(self):
        data = self.receipt
        self.document["outputs"].append(dict(run=data["id"], title=data["title"], files=data["outputs"],
                                       version=data["version"], finished=data["finished"],
                                       description=provenance.settings_text(data["settings"]),
                                       inputs=[f["sha256"] for f in data["inputs"]]))
        self.tabs.setCurrentIndex(0)
        self.edited()
        self.render(self.items.currentRow())
        self.output.setCurrentIndex(self.output.count()-1)

    def reuse(self):
        if confirm(self, "تنظیمات در فرم ابزار قرار بگیرد؟ فرم قبلی آن ابزار بازنشانی می‌شود. "
                   "ورودی‌ها و مجوزها را دوباره انتخاب کنید. هیچ خروجی خودکار ساخته نمی‌شود."):
            body = dict(action="recipe", confirmed=True, id=self.receipt["id"])
            self.task(lambda _:provenance.request(self.host.db, body), self.apply_recipe)

    def apply_recipe(self, data):
        tool, settings = data["tool"], data["settings"]
        host = self.host
        if tool == "map":
            layers = [item["layer"] for item in self.document["items"] if item["layer"]]
            if len(layers) != len(settings["layers"]):
                self.status.setText("ابتدا در پروژه به تعداد لایه‌های این شناسنامه، لایه انتخاب کنید.")
                return
            for target, style in zip(layers, settings["layers"]):
                target.update(style)
            self.document["settings"].update(width=settings["width"], crs=settings["crs"],
                                             format=settings["format"])
            self.tabs.setCurrentIndex(0)
            self.edited()
            self.render()
            return
        if tool == "batch":
            host.open_workbench()
            host.workbench.show_panel("calculator")
            calc = host.workbench.calculator
            calc.formula.setText(settings["formula"])
            calc.output.setCurrentIndex(calc.output.findData(settings["format"]))
            calc.switch(0)
            calc.formula_changed()
            calc.formula.setFocus()
            return
        service = getattr(host.scanner, tool)
        if service.request({"action":"status"})["phase"] == "running":
            self.status.setText("ابتدا منتظر پایان کار جاری این ابزار بمانید.")
            return
        if tool == "resolution":
            host.open_resolution()
            dialog = host.resolution_dialog
        else:
            host.open_ortho()
            dialog = host.ortho_dialog
        if dialog.running:
            self.status.setText("ابتدا منتظر پایان کار جاری این ابزار بمانید.")
            return
        dialog.mode.setCurrentIndex(dialog.mode.findData(settings["mode"]))
        dialog.delivery.setCurrentIndex(dialog.delivery.findData(settings["output"]))
        if tool == "resolution":
            dialog.entries = []
            dialog.authorized.setChecked(False)
            dialog.factor.button(settings["scale"]).setChecked(True)
            dialog.gpu.setChecked(settings["gpu"])
            dialog.x.setValue(settings["focus"][0])
            dialog.y.setValue(settings["focus"][1])
            dialog.bands.setText(", ".join(map(str, settings["bands"])))
            dialog.limits.setText(", ".join(map(str, settings["limits"])))
            dialog.refresh()
        else:
            for entries in dialog.sources.values():
                entries.clear()
            dialog.dem = None
            for checkbox in (dialog.heights, dialog.confirm, dialog.write_license, dialog.external):
                checkbox.setChecked(False)
            dialog.rpc.clear()
            dialog.checkpoints.clear()
            dialog.method.setCurrentIndex(dialog.method.findData(settings["method"]))
            dialog.epsg.setText(str(settings["epsg"] or ""))
            dialog.pixel.setText(str(settings["pixel"] or ""))
            dialog.refresh_list()
            dialog.step(0)
        dialog.notify("تنظیمات بازیابی شد. ورودی تازه انتخاب و پیش‌نمایش را بررسی کنید.")

    def reject(self):
        if self.busy:
            self.status.setText("تا پایان عملیات صبر کنید.")
            return
        if not self.dirty or confirm(self, UNSAVED):
            super().reject()
