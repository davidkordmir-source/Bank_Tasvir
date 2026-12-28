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
        "گرافیت و فیروزه‌ای",
        "#091627",
        "rgba(10,25,42,247)",
        "#F0F6FF",
        "#A4B8CF",
        "#2B435B",
        "#54EAC6",
        "#042A2B",
        "#123F47",
        "#13283F",
        "#203D56",
        12,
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
        12,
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
    QWidget#floatBox,QWidget#panel,QLabel#render,QWidget#mapTools {{
       background:{c.glass};border:1px solid {c.line};border-radius:{c.radius}px}}
    QWidget#deck {{background:{c.surface};border-bottom:1px solid {c.line}}}
    QWidget#ribbon {{background:{c.surface};border-top:1px solid {c.line}}}
    QWidget#switch {{background:{c.card};border-radius:11px}}
    QWidget#navigation {{background:{c.glass}; border:1px solid {c.line};border-radius:15px}}
    QLabel#render {{padding:2px 9px;font-size:12px;color:{c.muted};border-radius:7px}}
    QLabel#credit,QLabel#reading {{color:{c.muted};font-size:12px;border:0;background:transparent}}
    QLabel#live {{font-size:13px;font-weight:bold;color:{c.accent}}}
    QLabel#live[alert="true"] {{color:{'#FFBD73' if c.on_accent!='#FFFFFF' else '#974810'}}}
    QLabel#subtitle {{font-size:12px;color:{c.muted}}}
    QLabel#section {{font-size:17px;font-weight:bold;color:{c.ink}}}
    QLabel#separator {{background:{c.line}}}
    QWidget#inspector {{background:{c.card};border-radius:{c.radius}px}}
    QLabel#brand {{font-size:20px;font-weight:bold}}
    QLabel#heading {{font-weight:bold;font-size:15px}}
    QLabel#hint {{font-size:13px;color:{c.muted}}}
    QLabel#accent,QLabel#status {{color:{c.accent};font-weight:bold}}
    QPushButton,QLineEdit,QComboBox,QSpinBox,QPlainTextEdit {{
      border:1px solid {c.line};border-radius:8px;background:{c.card};padding:3px 7px}}
    QPushButton#quiet,QToolButton {{border:1px solid transparent;background:transparent;border-radius:8px;color:{c.muted}}}
    QPushButton#tool {{text-align:left;padding:3px 12px}}
    QToolButton {{font-size:12px}}
    QPushButton:checked,QPushButton#quiet:checked,QToolButton:checked {{color:{c.ink};background:{c.selected}}}
    QPushButton#primary,QPushButton#mode:checked,QPushButton#logo {{
       background:{c.accent};color:{c.on_accent};border-color:{c.accent};font-weight:bold}}
    QPushButton#mode {{border:1px solid transparent;background:transparent;color:{c.muted};font-size:13px;padding:2px 10px}}
    QPushButton:hover,QPushButton#quiet:hover,QPushButton#mode:hover,QToolButton:hover,QComboBox:hover {{
       background:{c.hover};color:{c.ink}}}
    QPushButton#primary:hover,QPushButton#logo:hover {{background:{c.accent};color:{c.on_accent};border-color:{c.ink}}}
    QPushButton#mode:checked {{background:{c.accent};color:{c.on_accent}}}
    QToolButton:checked,QPushButton#quiet:checked {{color:{c.accent};background:{c.selected};font-weight:bold}}
    QToolButton:pressed,QPushButton:pressed {{background:{c.selected}}}
    QPushButton#primary:focus,QPushButton#mode:focus,QPushButton#logo:focus {{border:2px solid {c.ink}}}
    QSlider::groove:horizontal {{height:5px;border-radius:2px;background:{c.line}}}
    QSlider::handle:horizontal {{width:13px;margin:-4px 0;background:{c.accent};border-radius:6px}}
    QCheckBox {{spacing:8px}}
    QPushButton:disabled,QComboBox:disabled {{color:{c.muted};background:{c.surface};border-color:{c.card}}}
    QPushButton:focus,QPushButton#quiet:focus,QToolButton:focus,QComboBox:focus,QSpinBox:focus,
    QLineEdit:focus,QPlainTextEdit:focus {{border:1px solid {c.accent}}}
    Picker::drop-down {{border:0;width:22px}}
    QTableWidget,QListWidget,QScrollArea {{background:transparent;border:none;outline:none}}
    QTableWidget {{selection-background-color:transparent}}
    QListWidget::item:selected {{background:{c.selected}}}
    QListWidget#resolutionSources::item:selected,QListWidget#orthoSources::item:selected {{color:{c.ink};background:{c.selected};border-radius:5px}}
    QDialog#resolution QCheckBox::indicator,QDialog#orthophoto QCheckBox::indicator {{border:1px solid {c.muted};border-radius:3px;width:14px;height:14px}}
    QDialog#resolution QCheckBox::indicator:checked,QDialog#orthophoto QCheckBox::indicator:checked {{background:{c.selected};border-color:{c.accent}}}
    QDialog#resolution QCheckBox:focus,QDialog#orthophoto QCheckBox:focus {{color:{c.accent}}}
    QScrollBar:vertical,QScrollBar:horizontal {{background:transparent;border:0;width:8px;height:8px}}
    QScrollBar::handle {{background:{c.line};border-radius:3px;min-width:32px;min-height:32px}}
    QScrollBar::handle:hover {{background:{c.accent}}}
    QScrollBar::add-line,QScrollBar::sub-line {{width:0;height:0}}
    QScrollBar::add-page,QScrollBar::sub-page {{background:none}}
    QToolTip,QMenu {{background:{c.surface};color:{c.ink};border:1px solid {c.line};padding:5px}}
    QMenu::item {{padding:7px 20px}}
    QMenu::item:selected {{background:{c.selected}}}
    """)
