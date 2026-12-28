"""Persian archive Studio, sharing the live catalogue with the map workspace."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout, QInputDialog, QLineEdit, QMenu, QMessageBox,
    QPushButton, QSlider, QStackedWidget, QVBoxLayout,
)

from . import catalog, districts, quality, studio
from .facets import reliable
from .native_board import Board
from .native_catalogue import Health, Inspector, SearchOptions, picker, set_choice
from .native_display import Detached, LinkedView
from .native_gallery import fa, icon, key, readable, tooltip
from .native_grid import ContactSheet
from .native_stage import Stage
from .native_ui import Worker, warn
from .native_workspace import action, flexible, label, page, row


class Studio(Detached):
    GALLERY, TIME, REVIEW, BOARD, HEALTH = range(5)

    def __init__(self, host):
        super().__init__(host, "gallery")
        self.setWindowTitle("استودیوی آرشیو  •  بانک تصویر")
        self.item = self.ref = self.linked = self.collection = None
        self.state, self.extra = {}, {}
        self.mode = self.GALLERY
        self.status_job = Worker(self)
        self.last_snapshot = None
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(17, 12, 17, 10)
        self.layout_box.setSpacing(10)
        self.header()
        self.pages = QStackedWidget()
        self.layout_box.addWidget(self.pages, 1)
        self.gallery()
        self.board = Board(self)
        self.health = Health(self)
        self.pages.addWidget(self.board)
        self.pages.addWidget(self.health)
        self.status = flexible(label("", "hint"))
        row(self.layout_box, self.status, label("●  آرشیو محلی", "live")).setStretch(0, 1)
        self.debounce = QTimer(self, singleShot=True, interval=320)
        self.debounce.timeout.connect(self.search)
        self.q.textChanged.connect(lambda *_: self.debounce.start())
        for box in (self.view, self.region, self.reviewed, self.order):
            box.activated.connect(lambda *_: self.search())
        self.watch = QTimer(self, interval=1200)
        self.watch.timeout.connect(self.poll)
        self.watch.start()
        self.finished.connect(self.shutdown)
        self.position_window()
        self.restore({**host.params(), "sort": "newest"})
        self.update_mode()
        self.poll()
        for keyseq, fn in [("Ctrl+F", self.focus_search), ("Ctrl+1", self.open_photo),
                           ("Ctrl+Shift+D", self.detach)]:
            QShortcut(keyseq, self, activated=fn)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)

    def restyle(self, theme):
        self.theme = self.grid.theme = self.stage.theme = theme
        self.grid.viewport().update()
        self.stage.update()
        self.search_icon.setIcon(icon("AtlasFind", theme.muted))
        for tab in self.tabs:
            tab.setIcon(icon(tab.symbol, theme.on_accent if tab.isChecked() else theme.muted))

    def header(self):
        self.brand = label("استودیوی آرشیو", "brand")
        self.logo = label()
        self.logo.setPixmap(self.windowIcon().pixmap(40, 40))
        switch, modes = page("switch", 4, 0)
        self.tabs = []
        for i, (text, symbol) in enumerate((
            ("گالری", "Grid2X2"), ("خط زمان", "History"), ("بازبینی", "Check"),
            ("میز کار", "GalleryHorizontalEnd"), ("سلامت", "ChartPie"),
        )):
            btn = action(text, symbol, lambda n=i: self.switch(n), kind="mode")
            self.tabs.append(btn)
            btn.setCheckable(True)
        row(modes, *self.tabs, spacing=3)
        self.detach_btn = action("نمای جدا", "SquareSplitHorizontal", self.detach,
                                 "نمای همگام روی نمایشگر دوم  •  Ctrl+Shift+D")
        self.detach_btn.setCheckable(True)
        row(self.layout_box, self.logo, self.brand, None, switch, None, self.detach_btn,
            action("", "X", self.close, "بستن استودیو", "quiet"), spacing=9)

    def gallery(self):
        shell, layout = page()
        self.pages.addWidget(shell)
        self.q = QLineEdit()
        self.q.setMaxLength(256)
        self.q.setFixedHeight(35)
        self.q.setClearButtonEnabled(True)
        self.q.setPlaceholderText("جست‌وجوی نام، منطقه، حسگر یا مسیر…")
        self.q.setAccessibleName("جست‌وجو در آرشیو")
        self.search_icon = self.q.addAction(icon("AtlasFind", self.theme.muted), QLineEdit.LeadingPosition)
        self.region = picker("منطقه", {"": "همهٔ مناطق"}, 124)
        self.view = picker("کیفیت و دسته", {**quality.LABELS, "duplicates": "نسخه‌های همسان"}, 132)
        self.reviewed = picker("بازبینی", {"": "همهٔ وضعیت‌ها", "pending": "در انتظار", "done": "بازبینی شده"}, 120)
        self.order = picker("ترتیب نمایش", {"newest": "تازه‌ترین برداشت", "timeline": "قدیمی‌ترین برداشت",
                                      "recent": "تاریخ فایل ↓", "oldest": "تاریخ فایل ↑",
                                      "name": "نام تصویر", "size": "بیشترین حجم"}, 155)
        self.advanced = action("فیلترها", "ScanSearch", self.options, "فیلترهای دقیق")
        self.saved = action("مجموعه‌های هوشمند", "FolderTree", self.collections)
        self.save_filter = action("", "FolderPlus", self.save_collection, "ذخیرهٔ فیلترها به عنوان مجموعهٔ هوشمند")
        filters = row(layout, self.q, self.region, self.view, self.reviewed, self.advanced,
                      action("", "X", self.reset, "پاک کردن فیلترها", "quiet"),
                      self.saved, self.save_filter)
        filters.setStretch(0, 4)
        filters.setStretch(1, 2)
        filters.setStretch(2, 2)
        filters.setStretch(3, 2)
        self.queues, options = page(spacing=0)
        self.queues.setAccessibleName("صف‌های کل آرشیو")
        self.queue_btns = {}
        for kind, caption in (("duplicates", "همسان"), ("failed", "خطای خواندن"), ("missing", "بدون مختصات"),
                              ("cloudy", "ابری"), ("estimated", "احتمال ابر"), ("unknown", "ابر نامعلوم"),
                              ("hidden", "پنهان")):
            btn = QPushButton(caption)
            btn.setCheckable(True)
            btn.setFixedHeight(32)
            btn.setProperty("caption", caption)
            btn.clicked.connect(lambda checked, value=kind: self.choose_queue(value))
            self.queue_btns[kind] = btn
        row(options, label("کل آرشیو", "hint"), *self.queue_btns.values())
        layout.addWidget(self.queues)
        self.count = label("", "accent")
        self.title = flexible(label("", "hint"))
        self.prev = action("", "ChevronRight", lambda: self.step(-1), "قبلی • →", "quiet")
        self.next = action("", "ChevronLeft", lambda: self.step(1), "بعدی • ←", "quiet")
        self.reference = action("انتخاب مرجع", "SquareSplitHorizontal", self.compare,
                                "یک مرجع انتخاب کنید و سپس تصویر هم‌پوشان دیگری را برگزینید.")
        self.hash_btn = action("بررسی همسانی", "ScanSearch", self.hash_files)
        self.hash_btn.hide()
        bar = row(layout, self.prev, self.count, self.next, self.title,
                  self.hash_btn, self.reference, self.order)
        bar.setStretch(3, 1)
        bar.setStretch(6, 0)
        self.order.setFixedWidth(174)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        wall, slots = page(spacing=4)
        body.addWidget(wall, 1)
        self.stage = Stage(self)
        slots.addWidget(self.stage, 1)
        self.swipe = QSlider(Qt.Horizontal)
        self.swipe.setAccessibleName("مرز دو تصویر")
        self.swipe.setRange(0, 100)
        self.swipe.setValue(50)
        self.swipe.setLayoutDirection(Qt.LeftToRight)
        self.swipe.valueChanged.connect(self.stage.slide)
        self.stage.moved.connect(self.swipe.setValue)
        self.stage.ready.connect(self.swipe.setVisible)
        self.swipe.hide()
        slots.addWidget(self.swipe)
        self.grid = ContactSheet(self)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.context_menu)
        QShortcut("Delete", self.grid, activated=lambda: self.host.archive.remove(self, self.item),
                  context=Qt.WidgetShortcut)
        self.grid.selected.connect(self.select)
        self.grid.activated.connect(self.open_photo)
        self.grid.counted.connect(self.counted)
        self.grid.loaded.connect(self.show_thumb)
        slots.addWidget(self.grid, 1)
        self.inspector = Inspector(self)
        body.addWidget(self.inspector)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 1060
        self.brand.setVisible(not narrow)
        self.logo.setVisible(self.width() >= 860)
        self.detach_btn.setText("" if narrow else "نمای جدا")
        self.saved.setText("" if narrow else "مجموعه‌های هوشمند")
        self.inspector.setFixedWidth(264 if narrow else 298)
        self.inspector.photo.setVisible(self.height() > 670 and self.mode != self.TIME)

    def context_menu(self, pos):
        index = self.grid.at(pos)
        if 0 <= index < self.grid.count:
            self.grid.choose(index)
            self.file_menu(self.grid.viewport().mapToGlobal(pos))

    def file_menu(self, position=None):
        if not self.item:
            return
        menu = QMenu(self)
        item = self.item
        menu.addAction("نمای اصلی ۱:۱", lambda: self.open_photo(item)).setEnabled(readable(item))
        self.host.archive.add_actions(menu, self, item)
        button = self.inspector.file_actions
        menu.exec(position or button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def focus_search(self):
        if self.mode >= self.BOARD:
            self.switch(self.GALLERY)
        self.q.setFocus()
        self.q.selectAll()

    def step(self, delta):
        if self.mode == self.BOARD:
            index = self.board.list.currentRow() + delta
            if 0 <= index < self.board.list.count():
                self.board.list.setCurrentRow(index)
        else:
            self.grid.choose(self.grid.current + delta)
            self.grid.setFocus()

    def poll(self):
        status = self.host.scanner.snapshot()
        current = status["revision"], status["offline"], status["checking"]
        if self.last_snapshot is not None and current[:2] != self.last_snapshot[:2]:
            if current[1] != self.last_snapshot[1]:
                self.grid.thumbs.clear()
            self.grid.apply(self.params(), keep=True)
        if self.last_snapshot != current or self.state.get("hashing", {}).get("running"):
            self.request_state()
        self.last_snapshot = current

    def request_state(self):
        database, scanner = self.host.db, self.host.scanner

        def read(stop, send):
            with catalog.connection(database) as db:
                db.set_progress_handler(lambda: int(stop.is_set()), 3000)
                send((studio.state(db, scanner), districts.listing(db)))

        self.status_job.start(read, self.receive, lambda e: self.message(str(e)))

    def receive(self, result):
        self.state, regions = result
        self.grid.offline = {src["id"] for src in self.state["sources"] if src["offline"]}
        selected = self.region.currentData()
        self.region.clear()
        self.region.addItem("همهٔ مناطق", "")
        for area in regions:
            self.region.addItem(area["path"], area["key"])
            if selected and selected.split(":")[:2] == area["key"].split(":")[:2]:
                selected = area["key"]
        set_choice(self.region, selected)
        self.update_board()
        self.health.display(self.state)
        self.hash_btn.setText("توقف بررسی" if self.state["hashing"]["running"] else "بررسی همسانی")
        if self.collection:
            self.collection = next((c for c in self.state["collections"] if c["id"] == self.collection["id"]), None)
        counts = self.state["counts"]
        for view, btn in self.queue_btns.items():
            btn.setText(btn.property("caption") + "   " + fa(f"{counts[view]:,}"))
        for v in ("cloudy", "estimated"):
            self.view.setItemText(self.view.findData(v), quality.LABELS[v] + " ≥ " + fa(counts["threshold"]) + "٪")

    def update_board(self):
        entries = self.state.get("board", [])
        self.tabs[self.BOARD].setText("میز کار" + ("  " + fa(len(entries)) if entries else ""))
        if self.mode == self.BOARD:
            self.board.update_entries(entries)
            self.follow()
        self.inspector.pin.setText("روی میز" if self.on_board() else "افزودن به میز")

    def on_board(self):
        return self.item and any(e["id"] == self.item["id"] for e in self.state.get("board", []))

    def params(self):
        return dict(self.extra, q=self.q.text().strip(), view=self.view.currentData() or "all",
                    review=self.reviewed.currentData() or "", project=self.region.currentData() or "",
                    sort=self.order.currentData() or "newest")

    def restore(self, data):
        self.q.setText(data.get("q", ""))
        set_choice(self.view, data.get("view", "all"))
        set_choice(self.reviewed, data.get("review", ""))
        set_choice(self.region, data.get("project", ""))
        set_choice(self.order, data.get("sort", "timeline" if self.mode == self.TIME else "newest"))
        self.extra = {k: v for k, v in data.items() if k not in ("q", "view", "review", "project", "sort")}
        self.search()

    def reset(self):
        self.collection = None
        self.restore({})

    def search(self):
        self.debounce.stop()
        self.count.setText("جست‌وجو…")
        self.hash_btn.setVisible(self.view.currentData() == "duplicates")
        self.advanced.setText("فیلترها" + ("  " + fa(len(self.extra)) if self.extra else ""))
        for box in (self.view, self.region, self.reviewed, self.order):
            box.setToolTip(tooltip(box.currentText()))
        for v, btn in self.queue_btns.items():
            btn.setChecked(v == self.view.currentData())
        self.grid.apply(self.params())

    def options(self):
        dlg = SearchOptions(self)
        if dlg.exec():
            values = dlg.values()
            try:
                with catalog.connection(self.host.db) as db:
                    studio.filters(db, values)
            except ValueError as exc:
                warn(self, exc)
            else:
                self.extra = values
                self.search()
        dlg.deleteLater()

    def collections(self):
        menu = QMenu(self)
        menu.addAction("ذخیرهٔ فیلترهای فعلی", self.save_collection)
        if self.collection:
            menu.addAction("به‌روزرسانی مجموعهٔ انتخابی…", lambda: self.save_collection(True))
        menu.addSeparator()
        delete = menu.addMenu("حذف مجموعه…")
        for c in self.state.get("collections", []):
            title = c["name"].replace("&", "&&")
            delete.addAction(title).triggered.connect(lambda _, obj=c: self.remove_collection(obj))
            choice = menu.addAction(title)
            if self.collection and self.collection["id"] == c["id"]:
                choice.setIcon(icon("Check", self.theme.accent))
            choice.triggered.connect(lambda _, value=c: self.load_collection(value))
        menu.exec(self.saved.mapToGlobal(self.saved.rect().bottomLeft()))
        menu.deleteLater()

    def load_collection(self, collection):
        try:
            with catalog.connection(self.host.db) as db:
                studio.filters(db, collection["filters"])
        except ValueError as exc:
            # Never broaden to "all" or replace the active filters. Deletion
            # remains available from the collections menu.
            warn(self, exc)
            return
        self.collection = collection
        self.restore(collection["filters"])
        self.message("مجموعهٔ هوشمند  •  " + collection["name"])

    def save_collection(self, update=False):
        current = self.collection if update else None
        name, ok = QInputDialog.getText(self, "مجموعهٔ هوشمند", "نام مجموعه برای فیلترهای فعلی",
                                        text=current["name"] if current else "")
        if ok and self.modify(dict(action="save", name=name, filters=self.params(),
                                   id=current["id"] if current else None)):
            self.message("مجموعه ذخیره شد  •  " + name)

    def remove_collection(self, collection):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("حذف مجموعهٔ هوشمند")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("مجموعهٔ «" + collection["name"] + "» حذف شود؟ فایل‌ها و مناطق تغییری نمی‌کنند.")
        dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        dialog.setDefaultButton(QMessageBox.Cancel)
        if dialog.exec() == QMessageBox.Yes:
            if self.modify(dict(action="delete", id=collection["id"])) and self.collection == collection:
                self.reset()
        dialog.deleteLater()

    def modify(self, body):
        try:
            with catalog.connection(self.host.db) as db:
                db.execute("PRAGMA busy_timeout=750")
                if body["action"] in ("pin", "review"):
                    db.execute("BEGIN IMMEDIATE")
                    actual = db.execute("SELECT mtime,size,file_key FROM images WHERE id=?",
                                        (body["id"],)).fetchone()
                    if not actual or any(self.item[k] != actual[k] for k in actual.keys()):
                        raise ValueError("نسخهٔ تصویر تغییر کرده است. انتخاب را دوباره بررسی کنید.")
                studio.modify(db, self.host.scanner, body)
            self.request_state()
            return True
        except Exception as exc:
            warn(self, exc)
            return False

    def review(self):
        if not self.item:
            return
        reviewed = not self.item.get("reviewed")
        if self.modify(dict(action="review", id=self.item["id"], reviewed=reviewed)):
            self.message("بازبینی ثبت شد." if reviewed else "تصویر به صف بازبینی بازگشت.")
            self.grid.apply(self.params(), keep=True)

    def pin(self):
        if self.on_board():
            self.switch(self.BOARD)
            for i, entry in enumerate(self.board.entries):
                if entry["id"] == self.item["id"]:
                    self.board.list.setCurrentRow(i)
                    break
        elif self.item and self.modify(dict(action="pin", id=self.item["id"])):
            self.message("به میز کار افزوده شد  •  " + self.item["name"])

    def sources(self):
        self.host.manage_sources()
        self.request_state()

    def hash_files(self):
        running = self.state.get("hashing", {}).get("running", False)
        if self.modify(dict(action="stop" if running else "hash")):
            self.message("درخواست توقف ثبت شد." if running else "بررسی همسانی شروع شد. وضعیت در بخش سلامت دیده می‌شود.")

    def choose_queue(self, view):
        self.collection = None
        self.restore(dict(view=view, review=self.reviewed.currentData()))

    def queue(self, view):
        self.switch(self.REVIEW)
        self.collection = None
        self.restore(dict(view=view, review=""))

    def switch(self, mode):
        if self.mode == self.BOARD and not self.board.persist():
            self.tabs[self.BOARD].setChecked(True)
            self.tabs[mode].setChecked(self.mode == mode)
            return
        previous, self.mode = self.mode, mode
        self.update_mode()
        if mode == self.TIME:
            set_choice(self.order, "timeline")
        elif mode == self.REVIEW and previous != self.REVIEW:
            set_choice(self.reviewed, "pending")
        elif previous == self.REVIEW:
            set_choice(self.reviewed, "")
        if mode < self.BOARD:
            if mode != self.TIME:
                self.ref = None
                self.stage.view([])
            if self.grid.params != self.params():
                self.search()
            else:
                self.grid.request()
                self.select(self.grid.item(self.grid.current))
        else:
            self.stage.view([])
            self.request_state()
            self.update_board()
        self.follow()

    def update_mode(self):
        self.pages.setCurrentIndex(max(0, self.mode - 2))
        for n, tab in enumerate(self.tabs):
            tab.setChecked(self.mode == n)
            tab.setIcon(icon(tab.symbol, self.theme.on_accent if tab.isChecked() else self.theme.muted))
        self.queues.setVisible(self.mode == self.REVIEW)
        self.stage.setVisible(self.mode == self.TIME)
        self.grid.timeline(self.mode == self.TIME)
        self.inspector.photo.setVisible(self.height() > 670 and self.mode != self.TIME)
        self.reference.setVisible(self.mode == self.TIME)
        self.detach_btn.setEnabled(self.mode != self.HEALTH or bool(self.linked))
        self.message((
            "دوبار کلیک برای نمایش ۱:۱ • راست‌کلیک برای مسیر، گزارش و مدیریت تصویر",
            "از راست به چپ • تاریخ برداشت نامشخص در انتهای ترتیب زمانی • خاکستری در مقایسه یعنی دادهٔ مشترک نداریم.",
            "بازبینی به نسخهٔ فعلی فایل در همهٔ صف‌ها مربوط است. فایل‌ها تغییر نمی‌کنند.",
            "یادداشت‌ها با تعویض تصویر ذخیره می‌شوند. گزارش مستقل از اینترنت باز می‌شود.",
            "آمار همهٔ پوشه‌های فعال، مستقل از فیلترهای گالری",
        )[self.mode])

    def message(self, text):
        self.status.setText(text)
        self.status.setToolTip(tooltip(text))

    def counted(self, count):
        index = self.grid.current
        self.count.setText(fa(f"{index + 1:,} از {count:,}") if count else "بدون نتیجه")
        self.prev.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < count)

    def select(self, item):
        self.item = item
        self.counted(self.grid.count)
        self.inspector.show_item(item)
        self.show_thumb()
        self.inspector.pin.setText("روی میز" if self.on_board() else "افزودن به میز")
        if self.mode == self.TIME:
            self.show_time()
        else:
            caption = self.collection["name"] if self.collection else self.view.currentText()
            self.title.setText(caption)
        self.follow()

    def show_thumb(self):
        if self.item:
            self.inspector.photo_ready(self.grid.thumbs.get(key(self.item)))

    def compare(self):
        if self.ref:
            self.ref = None
        elif self.item:
            self.ref = self.item
        self.show_time()

    def show_time(self):
        self.reference.setText("لغو مرجع" if self.ref else "انتخاب مرجع")
        self.reference.setEnabled(bool(self.ref or reliable(self.item)))
        if not self.item:
            self.title.clear()
            self.stage.view([])
            return
        try:
            if self.item["root_id"] in self.grid.offline or self.ref and self.ref["root_id"] in self.grid.offline:
                raise ValueError("ارتباط با پوشه برقرار نیست. اطلاعات آرشیو حفظ شده است.")
            current = self.host.row(self.item["id"])
            if self.ref and self.ref["id"] != current["id"] and reliable(current):
                first = self.host.row(self.ref["id"])
                if not reliable(first) or key(first)[:4] != key(self.ref)[:4]:
                    raise ValueError("تصویر مرجع تغییر کرده است. دوباره انتخاب کنید.")
                self.title.setText("چپ  " + self.caption(first) + "    |    راست  " + self.caption(current))
                self.stage.view([first, current])
            else:
                self.title.setText("تصویر هم‌پوشان دیگری را انتخاب کنید." if self.ref and reliable(current) else self.caption(current))
                self.stage.view([current] if readable(current) else [], current["error"])
            self.title.setToolTip(tooltip(self.title.text()))
        except ValueError as exc:
            self.stage.view([], str(exc))

    @staticmethod
    def caption(item):
        return fa(item["acquired"] or "تاریخ نامشخص") + "   ·   " + item["name"]

    def open_photo(self, item=None):
        if self.mode == self.BOARD:
            item = self.board.active
            if not item or not item["available"]:
                return
        elif self.mode == self.HEALTH:
            return
        item = item or self.item
        if readable(item):
            try:
                self.host.photo(self.host.row(item["id"]), True)
            except ValueError as exc:
                warn(self, exc)

    def globe(self):
        from .native_globe import show_globe
        if self.item and self.inspector.globe.isEnabled():
            try:
                show_globe(self.host, self.host.row(self.item["id"]))
            except ValueError as exc:
                warn(self, exc)

    def detach(self):
        if self.linked:
            self.linked.close()
            return
        self.linked = LinkedView(self)
        self.linked.finished.connect(self.unlink)
        self.linked.show()
        self.follow()
        self.detach_btn.setChecked(True)

    def unlink(self, *_):
        self.linked = None
        self.detach_btn.setChecked(False)

    def follow(self):
        if self.linked:
            item = self.board.active if self.mode == self.BOARD else self.item
            if item and item.get("root_id") in self.grid.offline:
                item = None
            self.linked.follow(item if item and item.get("available", True) else None)

    def reject(self):
        if not self.board.exporting and self.board.persist():
            super().reject()
        elif self.board.exporting:
            self.message("گزارش در حال ساخت است. پس از ذخیره می‌توانید استودیو را ببندید.")

    def shutdown(self, *_):
        if self.linked:
            self.linked.close()
        self.watch.stop()
        self.debounce.stop()
        self.status_job.close()
        self.grid.shutdown()
        self.stage.job.close()
        self.board.shutdown()
