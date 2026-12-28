"""Qt command palette, appearance choices and short-lived Atlas Dream transitions."""
import json
import unicodedata

from PySide6.QtCore import QEvent, QEasingCurve, QRect, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QAbstractButton, QListWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .atlas_dream import checked_keys, commands, defaults
from .native_gallery import icon
from .native_theme import THEMES
from .native_ui import bar, button

COMMANDS = commands("native")
DEFAULTS = defaults("native")


def normalized(text):
    text = unicodedata.normalize("NFKC", text).casefold().translate(str.maketrans("كيىۀآأإ", "کییهااا"))
    return "".join(c for c in text if c.isalnum())


def label(text="", name="hint"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


def command_item(key, shortcut, theme):
    entry = COMMANDS[key]
    suffix = "     \u2066" + shortcut + "\u2069" if shortcut else ""
    item = QListWidgetItem(icon(entry["icon"], theme.accent, 20), entry["title"] + suffix)
    item.setSizeHint(QSize(260, 44))
    item.setData(Qt.UserRole, key)
    item.setData(Qt.AccessibleTextRole, entry["title"] + " " + shortcut)
    return item


class CommandSet:
    def __init__(self, host, actions):
        if actions.keys() != COMMANDS.keys():
            raise ValueError("مجموعهٔ فرمان‌ها هماهنگ نیست.")
        self.host = host
        self.actions = actions
        self.dialog = None
        self.shortcuts = {}
        self.tips = {}
        for key in COMMANDS:
            shortcut = QShortcut(host)
            shortcut.setAutoRepeat(key in ("zoomIn", "zoomOut"))
            shortcut.activated.connect(lambda key=key:self.invoke(key))
            self.shortcuts[key] = shortcut
        self.zoom_alias = QShortcut("Ctrl+=", host, activated=lambda:self.invoke("zoomIn"))
        raw = host.settings.value("atlas/keys", "{}")
        try:
            overrides = checked_keys("native", json.loads(raw)) if isinstance(raw, str) and len(raw)<=4096 else {}
        except (ValueError, TypeError, RecursionError):
            overrides = {}
        self.bind(overrides, False)

    def bind(self, overrides, save=True):
        self.overrides = checked_keys("native", overrides)
        self.keys = dict(DEFAULTS, **self.overrides)
        for key, shortcut in self.shortcuts.items():
            value = self.keys[key]
            shortcut.setKey(QKeySequence(value, QKeySequence.PortableText))
            shortcut.setEnabled(bool(value))
        self.zoom_alias.setEnabled(self.keys["zoomIn"] == DEFAULTS["zoomIn"])
        if save:
            self.host.settings.setValue("atlas/keys", json.dumps(self.overrides))
            self.host.settings.sync()
        self.update_tips()

    def update_tips(self):
        for widget in self.host.findChildren(QAbstractButton):
            if widget.window() is not self.host:
                continue
            text = self.tips.get(widget, widget.toolTip())
            # Retain accessibility descriptions. Never replace plain text in a file name.
            if not text or "  •  " not in text:
                continue
            prefix, _, suffix = text.partition("  •  ")
            key = next((k for k,v in DEFAULTS.items() if v and v==suffix),None)
            if key:
                self.tips[widget] = text
                widget.setToolTip(prefix + (("  •  " + self.keys[key]) if self.keys[key] else ""))
                widget.setAccessibleName(widget.toolTip())
        for widget, name, key in [(self.host.quick_btn, "فرمان سریع", "palette"),
                                  (self.host.focus_btn, "حالت تمرکز", "focus"),
                                  (self.host.theme_btn, "ظاهر و حرکت", "appearance")]:
            hint = name + (("  •  " + self.keys[key]) if self.keys[key] else "")
            widget.setToolTip(hint)
            widget.setAccessibleName(hint)

    def available(self, key):
        return key not in {"pair","favorite","native","properties"} or bool(self.host.items)

    def invoke(self, key):
        if not self.available(key):
            self.host.feedback("ابتدا تصویر را در آرشیو انتخاب کنید.")
            return
        if self.host.focusing and key not in ("focus","fullscreen","palette","keys","appearance","help",
                                              "motion","performance","zoomIn","zoomOut","fit","world"):
            self.host.toggle_focus()
        self.actions[key]()

    def open(self, keys=False, palette=False):
        if self.dialog is not None:
            self.dialog.raise_()
            return
        self.dialog = Palette(self) if palette else Appearance(self, keys)
        dialog = self.dialog
        def close(_):
            self.dialog = None
            dialog.deleteLater()
            if self.host.isVisible():
                self.host.activateWindow()
        dialog.finished.connect(close)
        dialog.open()
        if palette:
            dialog.query.setFocus()


class Palette(QDialog):
    def __init__(self, registry):
        super().__init__(registry.host)
        self.setObjectName("atlasPalette")
        self.setWindowTitle("فرمان سریع • بانک تصویر")
        self.registry = registry
        self.setLayoutDirection(Qt.RightToLeft)
        area = self.screen().availableGeometry()
        self.resize(min(596,area.width()-24), min(510,area.height()-48))
        body = QVBoxLayout(self)
        body.setSpacing(10)
        head = bar(body, label("فرمان سریع", "section"), label("Atlas Dream", "atlasWord"),
                   button("بازگشت", self.reject))
        head.setStretch(0, 1)
        self.query = QLineEdit()
        self.query.setObjectName("atlasQuery")
        self.query.setAccessibleName("جست‌وجوی فرمان")
        self.query.setPlaceholderText("جست‌وجوی ابزار، پروژه یا میان‌بر…")
        self.query.setMaxLength(100)
        self.query.addAction(icon("AtlasFind", registry.host.theme.accent), QLineEdit.LeadingPosition)
        self.query.installEventFilter(self)
        self.query.textChanged.connect(self.filter)
        self.query.returnPressed.connect(self.execute)
        self.list = QListWidget()
        self.list.setObjectName("atlasList")
        self.list.setAccessibleName("فرمان‌ها")
        self.list.setIconSize(QSize(20,20))
        self.list.itemClicked.connect(lambda *_:self.execute())
        self.list.itemActivated.connect(lambda *_:self.execute())
        body.addWidget(self.query)
        body.addWidget(self.list, 1)
        self.hint = label()
        bar(body, self.hint, button("ویرایش میان‌برها", lambda:self.select("keys")))
        self.filter("")

    def filter(self, text):
        self.list.clear()
        q = normalized(text)
        ranked = []
        for key, entry in COMMANDS.items():
            if key == "palette":
                continue
            title = normalized(entry["title"])
            if q in title or q in normalized(entry["words"]+" "+self.registry.keys[key]):
                ranked.append((not title.startswith(q),key))
        for _,key in sorted(ranked,key=lambda pair:pair[0]):
            item = command_item(key,self.registry.keys[key],self.registry.host.theme)
            if not self.registry.available(key):
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip("یک تصویر فعال انتخاب کنید.")
            self.list.addItem(item)
        self.list.setCurrentRow(0)
        self.hint.setText("↑ ↓ گزینش   •   Enter اجرا   •   Esc بازگشت" if ranked else "فرمانی یافت نشد.")

    def eventFilter(self, obj, event):
        if event.type()==QEvent.KeyPress and event.key() in (Qt.Key_Down, Qt.Key_Up):
            if self.list.count():
                step = 1 if event.key()==Qt.Key_Down else -1
                self.list.setCurrentRow((self.list.currentRow()+step)%self.list.count())
            return True
        return super().eventFilter(obj, event)

    def execute(self):
        if self.list.currentItem():
            self.select(self.list.currentItem().data(Qt.UserRole))

    def select(self, key):
        if not self.isVisible():
            return
        if not self.registry.available(key):
            self.hint.setText("ابتدا یک تصویر فعال انتخاب کنید.")
            return
        self.accept()
        self.registry.invoke(key)


def swatch(theme):
    pm = QPixmap(130, 58)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    paint = QPainter(pm)
    paint.setRenderHint(QPainter.Antialiasing)
    paint.setBrush(QColor(theme.panel))
    paint.setPen(QColor(theme.edge))
    paint.drawRoundedRect(QRectF(1,1,63,27), theme.radius/2, theme.radius/2)
    paint.setPen(Qt.NoPen)
    for x, tone in enumerate((theme.accent, theme.blue, theme.selected)):
        paint.setBrush(QColor(tone))
        paint.drawRoundedRect(QRectF(9+16*x,8,14,13), theme.radius/4, theme.radius/4)
    paint.end()
    return QIcon(pm)


class Capture(QLineEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignCenter)
        self.setLayoutDirection(Qt.LeftToRight)
        self.setAccessibleName("ترکیب جدید")
        self.setPlaceholderText("کلیدها را فشار دهید")

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Escape,Qt.Key_Tab,Qt.Key_Backtab):
            return super().keyPressEvent(event)
        if event.key() in (Qt.Key_Control,Qt.Key_Alt,Qt.Key_Shift,Qt.Key_Meta,Qt.Key_AltGr):
            return
        if not event.modifiers() and event.key() in (Qt.Key_Backspace,Qt.Key_Delete):
            self.clear()
        else:
            self.setText(QKeySequence(event.keyCombination()).toString(QKeySequence.PortableText))
        event.accept()


class Appearance(QDialog):
    def __init__(self, registry, keys):
        super().__init__(registry.host)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setObjectName("atlasSettings")
        self.setWindowTitle("Atlas Dream • تنظیمات بانک تصویر")
        self.registry = registry
        self.host = h = registry.host
        self.draft = registry.overrides.copy()
        self.selected = h.theme.key
        area = self.screen().availableGeometry()
        self.resize(min(625,area.width()-24), min(596,area.height()-48))
        body = QVBoxLayout(self)
        self.pages = QTabWidget()
        self.pages.setObjectName("atlasPages")
        body.addWidget(self.pages, 1)
        look, keys_page = QWidget(), QWidget()
        self.pages.addTab(look, icon("AtlasStyle",h.theme.accent), "ظاهر و حرکت")
        self.pages.addTab(keys_page, icon("AtlasKeys",h.theme.accent), "میان‌برها")
        layout = QVBoxLayout(look)
        layout.addWidget(label("Atlas Dream   /   بانک تصویر", "atlasWord"))
        self.themes = {}
        for key,theme in THEMES.items():
            btn = button(theme.title+"   •   "+theme.caption,lambda k=key:self.choose(k))
            btn.setObjectName("atlasTheme")
            btn.setAccessibleName(theme.title)
            btn.setCheckable(True)
            btn.setChecked(key==self.selected)
            btn.setIcon(swatch(theme))
            btn.setIconSize(QSize(65,29))
            layout.addWidget(btn)
            self.themes[key] = btn
        layout.addSpacing(6)
        self.reduced = QCheckBox("کاهش حرکت")
        self.reduced.setChecked(h.motion_preference)
        self.economy = QCheckBox("حالت کم‌مصرف")
        self.economy.setChecked(h.economy)
        layout.addWidget(self.reduced)
        layout.addWidget(label("گذار پنل‌ها و حرکت نرم نقشه را متوقف می‌کند. تنظیم ویندوز هم رعایت می‌شود."))
        layout.addWidget(self.economy)
        layout.addWidget(label("پنل‌های مات و گذار فوری برای نمایشگرهای بزرگ یا رایانه‌های کندتر."))
        layout.addStretch()
        edit = QVBoxLayout(keys_page)
        self.list = QListWidget()
        self.list.setAccessibleName("میان‌برهای فضای کار")
        self.list.setObjectName("atlasList")
        edit.addWidget(self.list,1)
        self.capture = Capture()
        self.assign = button("ثبت ترکیب", self.assign_key)
        self.clear = button("بدون میان‌بر", self.remove_key)
        bar(edit, self.capture, self.assign, self.clear)
        self.reset = button("بازنشانی همه به پیش‌فرض", self.restore_keys)
        bar(edit, label("از Ctrl یا Alt همراه حرف انگلیسی یا عدد استفاده کنید."), self.reset)
        self.message = label("", "atlasError")
        self.list.currentRowChanged.connect(self.load_key)
        self.reload_keys(0)
        self.message.setVisible(False)
        body.addWidget(self.message)
        self.save = button("ذخیرهٔ تنظیمات", self.commit)
        self.save.setObjectName("primary")
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("انصراف", self.reject))
        actions.addWidget(self.save)
        body.addLayout(actions)
        self.pages.setCurrentIndex(int(keys))
        self.pages.currentChanged.connect(lambda _:self.message.hide())

    def choose(self, selection):
        self.selected = selection
        for key, btn in self.themes.items():
            btn.setChecked(key==selection)

    def reload_keys(self, index):
        self.list.clear()
        for key,value in dict(DEFAULTS, **self.draft).items():
            self.list.addItem(command_item(key,value,self.host.theme))
        self.list.setCurrentRow(index)
        self.list.scrollToItem(self.list.currentItem())

    def load_key(self, index):
        self.message.hide()
        if index>=0:
            key = self.list.item(index).data(Qt.UserRole)
            self.capture.setText(self.draft.get(key,DEFAULTS[key]))

    def remove_key(self):
        self.capture.clear()
        self.assign_key()

    def assign_key(self):
        key = self.list.currentItem().data(Qt.UserRole)
        try:
            self.draft = checked_keys("native", {**self.draft,key:self.capture.text()})
        except ValueError as exc:
            self.message.setText(str(exc))
            self.message.show()
            self.capture.setFocus()
            return False
        self.reload_keys(self.list.currentRow())
        self.message.hide()
        return True

    def restore_keys(self):
        self.draft = {}
        self.reload_keys(self.list.currentRow())
        self.message.hide()

    def commit(self):
        if self.pages.currentIndex()==1 and not self.assign_key():
            return
        self.registry.bind(self.draft)
        self.host.reduce_motion(self.reduced.isChecked())
        self.host.set_economy(self.economy.isChecked(), refresh=False)
        self.host.set_theme(self.selected)
        self.host.settings.sync()
        self.accept()


class Trace(QWidget):
    """Move a lightweight border between UI frames. Never copy or warp a raster."""
    def __init__(self, surface, color, start=None):
        super().__init__(surface)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setObjectName("atlasTransition")
        self.setGeometry(surface.rect())
        self.ink = QColor(color)
        self.end = QRectF(self.rect()).adjusted(3,3,-3,-3)
        if start is not None:
            self.start = QRectF(QRect(surface.mapFromGlobal(start.topLeft()),start.size()))
        else:
            self.start = self.end.adjusted(8,10,-8,-2)
        self.progress = 0.
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setDuration(178 if start is not None else 142)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self.draw)
        self.animation.finished.connect(self.dismiss)
        self.show()
        self.raise_()
        self.animation.start()

    def dismiss(self):
        self.animation.stop()
        self.hide()
        self.deleteLater()

    def draw(self, progress):
        self.progress = progress
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.progress
        rect = QRectF(self.start.topLeft()*(1-r)+self.end.topLeft()*r,
                      self.start.bottomRight()*(1-r)+self.end.bottomRight()*r)
        for width,alpha in ((7,26),(1.6,205)):
            self.ink.setAlpha(round(alpha*(1-r*r)))
            p.setPen(QPen(self.ink,width))
            p.drawRoundedRect(rect,13,13)
        p.end()


def reveal(host, surface, origin=None):
    if host.map.reduced_motion or not surface.isVisible():
        return
    for old in surface.findChildren(Trace, options=Qt.FindDirectChildrenOnly):
        old.dismiss()
    Trace(surface,host.theme.accent,origin)
