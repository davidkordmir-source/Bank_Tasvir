"""Atlas Dream palettes shared with the local browser. Only interface surfaces are styled."""

from dataclasses import dataclass

from PySide6.QtGui import QColor, QPalette

from .atlas_dream import DESIGN


@dataclass(frozen=True)
class Theme:
    key: str
    title: str
    caption: str
    surface: str
    panel: str
    glass: str
    ink: str
    muted: str
    line: str
    accent: str
    on_accent: str
    selected: str
    card: str
    hover: str
    blue: str
    edge: str
    gradient: str
    radius: int
    inset: int
    ratio: float
    shelf: int
    weight: int


def theme(key, data):
    rgb, alpha = data["glass"].rsplit(",", 1)
    return Theme(key, **dict(data, glass=f"{rgb},{round(255*float(alpha[:-1]))})"))


THEMES = {key:theme(key, data) for key,data in DESIGN["themes"].items()}


def apply(app, c, economy=False):
    glass = c.panel if economy else c.glass
    radius = c.radius
    edge = c.edge
    lighting = (c.panel if economy else
                f"qlineargradient(x1:1,y1:0,x2:0,y2:1,stop:0 {c.gradient},stop:0.6 {glass},stop:1 {glass})")
    button = min(12, max(5, radius-6))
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
       background:{glass};border:1px solid {edge};border-radius:{radius}px}}
    QWidget#deck {{background:transparent}}
    QWidget#atlasBrand,QWidget#atlasActions,QWidget#switch,QWidget#navigation {{
       background:{lighting};border:1px solid {edge};border-radius:{radius}px}}
    QWidget#atlasBrand {{border-right:3px solid {c.accent}}}
    QWidget#atlasFilm {{background:{glass};border-radius:{radius}px;border:1px solid {edge}}}
    QWidget#ribbon {{background:{glass};border-top:1px solid {c.line}}}
    QWidget#atlasFocusExit {{background:{c.panel};border:1px solid {c.accent};border-radius:12px}}
    QLabel#atlasWord {{font-size:11px;font-weight:bold;color:{c.blue};letter-spacing:1px}}
    QWidget#atlasActions QLabel#live {{font-size:12px}}
    QDialog#atlasPalette,QDialog#atlasSettings {{background:{c.surface}}}
    QListWidget#atlasList {{background:{c.panel};border:1px solid {c.line};border-radius:{radius}px;padding:5px}}
    QListWidget#atlasList::item {{border-radius:{button}px;padding:9px 10px;color:{c.ink}}}
    QListWidget#atlasList::item:selected {{background:{c.selected};color:{c.accent}}}
    QListWidget#atlasList::item:disabled {{color:{c.muted}}}
    QLineEdit#atlasQuery {{background:{c.panel};font-size:16px;border-radius:{button}px;padding:10px 12px}}
    QTabWidget#atlasPages::pane {{border:0}}
    QTabWidget#atlasPages QTabBar::tab {{background:{c.card};color:{c.muted};padding:8px 12px}}
    QTabWidget#atlasPages QTabBar::tab:selected {{color:{c.accent};background:{c.selected};border-bottom:2px solid {c.accent}}}
    QDialog#atlasSettings QPushButton {{min-height:25px}}
    QDialog#atlasSettings QPushButton#atlasTheme {{text-align:right;padding:8px 15px;border-radius:{button}px}}
    QDialog#atlasSettings QPushButton#atlasTheme:checked {{border:2px solid {c.accent};background:{c.selected}}}
    QLabel#atlasError {{color:{'#8F2B1D' if c.key=='ice' else '#FFBEA5'}}}
    QPushButton#atlasQuick {{background:{c.selected};border:1px solid {edge};border-radius:{button}px;color:{c.accent}}}
    QPushButton#atlasQuick:focus,QPushButton#atlasQuick:hover {{border-color:{c.accent}}}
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
      border:1px solid {c.line};border-radius:{button}px;background:{c.card};padding:3px 7px}}
    QPushButton#quiet,QToolButton {{border:1px solid transparent;background:transparent;border-radius:{button}px;color:{c.muted}}}
    QPushButton#tool {{text-align:left;padding:3px 12px}}
    QToolButton {{font-size:12px}}
    QPushButton:checked,QPushButton#quiet:checked,QToolButton:checked {{color:{c.ink};background:{c.selected}}}
    QPushButton#primary,QPushButton#mode:checked,QPushButton#logo {{
       background:{c.accent};color:{c.on_accent};border-color:{c.accent};font-weight:bold}}
    QPushButton#mode {{border-radius:{button}px;border:1px solid transparent;background:transparent;color:{c.muted};font-size:13px;padding:2px 7px}}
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
