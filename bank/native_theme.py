"""Two native palettes. Only large floating surfaces use translucency."""

from dataclasses import dataclass

from PySide6.QtGui import QColor, QPalette


@dataclass(frozen=True)
class Theme:
    title: str
    surface: str
    glass: str
    ink: str
    muted: str
    line: str
    accent: str
    on_accent: str
    selected: str
    card: str
    hover: str
    radius: int


THEMES = {
    "graphite": Theme(
        "گرافیت و لیمویی",
        "#171A1C",
        "#171A1C",
        "#F4F4EE",
        "#ADB2AD",
        "#53585A",
        "#DCF684",
        "#182012",
        "#2F3929",
        "#24282A",
        "#363C3D",
        6,
    ),
    "ice": Theme(
        "شیشهٔ روشن و کبالت",
        "#F8FCFF",
        "rgba(248,252,255,239)",
        "#162940",
        "#536783",
        "#C6D5E7",
        "#2857DD",
        "#FFFFFF",
        "#E1EBFF",
        "#EDF3FB",
        "#D3E4F9",
        17,
    ),
}


def apply(app, c):
    palette = app.palette()
    for role, color in [
        (QPalette.Window, c.surface),
        (QPalette.Base, c.card),
        (QPalette.Button, c.card),
        (QPalette.Text, c.ink),
        (QPalette.ButtonText, c.ink),
        (QPalette.WindowText, c.ink),
        (QPalette.PlaceholderText, c.muted),
        (QPalette.Highlight, c.accent),
        (QPalette.HighlightedText, c.on_accent),
    ]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(f"""
    QWidget {{color:{c.ink};selection-background-color:{c.accent};selection-color:{c.on_accent}}}
    QWidget#floatBox,QWidget#panel,QLabel#credit,QLabel#render,QWidget#mapTools {{
       background:{c.glass};border:1px solid {c.line};border-radius:{c.radius}px}}
    QLabel#credit,QLabel#render {{padding:2px 9px;font-size:11px;color:{c.muted};border-radius:{min(c.radius, 12)}px}}
    QWidget#inspector {{background:{c.card};border-radius:{c.radius}px}}
    QLabel#brand {{font-size:19px;font-weight:bold}}
    QLabel#heading {{font-weight:bold;font-size:15px}}
    QLabel#hint {{font-size:12px;color:{c.muted}}}
    QLabel#accent,QLabel#status {{color:{c.accent};font-weight:bold}}
    QPushButton,QLineEdit,QComboBox,QSpinBox,QPlainTextEdit {{
      border:1px solid {c.line};border-radius:{min(c.radius, 12)}px;background:{c.card};padding:3px 7px}}
    QPushButton#quiet,QToolButton {{border:1px solid transparent;background:transparent;border-radius:{min(c.radius, 12)}px;color:{c.muted}}}
    QPushButton#tool {{text-align:left;padding:3px 12px}}
    QToolButton {{font-size:11px}}
    QPushButton:checked,QPushButton#quiet:checked,QToolButton:checked {{color:{c.ink};background:{c.selected}}}
    QPushButton#primary,QPushButton#mode:checked,QPushButton#logo {{
       background:{c.accent};color:{c.on_accent};border-color:{c.accent};font-weight:bold}}
    QPushButton#mode {{border:1px solid transparent;background:transparent;color:{c.muted};font-size:13px;padding:2px 10px}}
    QPushButton:hover,QPushButton#quiet:hover,QPushButton#mode:hover,QToolButton:hover,QComboBox:hover {{
       background:{c.hover};color:{c.ink}}}
    QPushButton#primary:hover,QPushButton#logo:hover {{border-color:{c.ink}}}
    QPushButton:disabled,QComboBox:disabled {{color:{c.muted};background:{c.surface};border-color:{c.card}}}
    QPushButton:focus,QPushButton#quiet:focus,QToolButton:focus,QComboBox:focus,QSpinBox:focus,
    QLineEdit:focus,QPlainTextEdit:focus {{border:1px solid {c.accent}}}
    Picker::drop-down {{border:0;width:22px}}
    QTableWidget,QListWidget,QScrollArea {{background:transparent;border:none;outline:none}}
    QTableWidget::item:selected {{background:transparent}}
    QListWidget::item:selected {{background:{c.selected}}}
    QScrollBar:vertical,QScrollBar:horizontal {{background:transparent;border:0;width:8px;height:8px}}
    QScrollBar::handle {{background:{c.line};border-radius:4px;min-width:32px;min-height:32px}}
    QScrollBar::handle:hover {{background:{c.accent}}}
    QScrollBar::add-line,QScrollBar::sub-line {{width:0;height:0}}
    QScrollBar::add-page,QScrollBar::sub-page {{background:none}}
    QToolTip,QMenu {{background:{c.surface};color:{c.ink};border:1px solid {c.line};padding:5px}}
    QMenu::item {{padding:7px 20px}}
    QMenu::item:selected {{background:{c.selected}}}
    """)
