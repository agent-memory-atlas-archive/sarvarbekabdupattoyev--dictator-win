"""Messenger look for the whole app: two palettes (day / night), one style sheet, avatars and the chat wallpaper.

apply(app, night) sets the palette + style sheet; `current()` is the active Palette; `signals.changed` fires after a
switch so custom-painted widgets repaint. The choice is kept in QSettings("Dictator", "ui") → "night".
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QWidget

from . import icons

FONT_FAMILY = "Segoe UI"


@dataclass(frozen=True)
class Palette:
    night: bool
    accent: str            # links, active controls, primary buttons
    accent_hover: str
    accent_soft: str       # tinted backgrounds (hover on flat buttons)
    window: str            # side panel / header / input bar background
    page: str              # settings background behind cards
    card: str
    divider: str           # thin separators
    band: str              # thick section separators
    text: str
    muted: str
    hover: str
    selected: str          # selected chat row
    selected_text: str
    selected_muted: str
    bubble_in: str
    bubble_out: str
    bubble_in_text: str
    bubble_out_text: str
    time_in: str
    time_out: str
    check_out: str
    input_bg: str          # search field
    badge: str
    danger: str
    ok: str
    warn: str
    service_bg: str        # date pills on the wallpaper (rgba)
    wall: tuple[str, str, str, str]
    scroll: str


DAY = Palette(
    night=False, accent="#3390ec", accent_hover="#2b82d9", accent_soft="#e8f2fd",
    window="#ffffff", page="#f1f2f5", card="#ffffff", divider="#e7e8ea", band="#f1f2f5",
    text="#000000", muted="#707579", hover="#f4f4f5", selected="#3390ec", selected_text="#ffffff",
    selected_muted="#e3f0fd", bubble_in="#ffffff", bubble_out="#e3fee0", bubble_in_text="#000000",
    bubble_out_text="#000000", time_in="#a0acb6", time_out="#4fae4e", check_out="#4fae4e",
    input_bg="#f1f2f5", badge="#3390ec", danger="#e53935", ok="#4fae4e", warn="#e08a00",
    service_bg="rgba(0,0,0,0.22)", wall=("#cfe3b6", "#8fbf8a", "#e3e7a8", "#a9d29b"), scroll="rgba(0,0,0,0.25)",
)

NIGHT = Palette(
    night=True, accent="#6ab3f3", accent_hover="#7fc0f7", accent_soft="#1f3245",
    window="#17212b", page="#0e1621", card="#17212b", divider="#0f1923", band="#0e1621",
    text="#f5f5f5", muted="#708499", hover="#202b36", selected="#2b5278", selected_text="#ffffff",
    selected_muted="#a9c4de", bubble_in="#182533", bubble_out="#2b5278", bubble_in_text="#f5f5f5",
    bubble_out_text="#ffffff", time_in="#6d7f8f", time_out="#7da8d3", check_out="#6ab3f3",
    input_bg="#242f3d", badge="#3e6a95", danger="#ec5f5f", ok="#5fbf5f", warn="#f0a43c",
    service_bg="rgba(0,0,0,0.35)", wall=("#0e1621", "#13202d", "#0f1a26", "#152331"), scroll="rgba(255,255,255,0.22)",
)

# avatar gradients (top → bottom), one per page
AVATAR_COLORS = {
    "red": ("#ff885e", "#ff516a"), "orange": ("#ffcd6a", "#ffa85c"), "violet": ("#82b1ff", "#665fff"),
    "green": ("#a0de7e", "#54cb68"), "cyan": ("#53edd6", "#28c9b7"), "blue": ("#72d5fd", "#2a9ef1"),
    "pink": ("#e0a2f3", "#d669ed"),
}


class _Signals(QObject):
    changed = Signal(object)          # Palette


signals = _Signals()


class _Hook(QObject):
    """Lives as a child of its owner, so the connection to signals.changed goes when the owner is destroyed."""

    def __init__(self, owner: QObject, fn: Callable[[Palette], object]):
        super().__init__(owner)
        self.fn = fn

    def fire(self, palette: Palette) -> None:
        self.fn(palette)


def on_change(owner: QObject, fn: Callable[[Palette], object]) -> None:
    """Call fn(palette) on every theme switch for as long as `owner` lives. A lambda connected straight to
    signals.changed stays connected after its widget is deleted: every message bubble then leaks, and each
    switch calls into widgets that are gone."""
    signals.changed.connect(_Hook(owner, fn).fire)
_current: Palette = DAY


def current() -> Palette:
    return _current


def saved_night() -> bool:
    return QSettings("Dictator", "ui").value("night", False, type=bool)


def font(size: float = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(FONT_FAMILY)
    f.setPointSizeF(size)
    f.setWeight(weight)
    return f


def apply(app: QApplication, night: bool | None = None) -> Palette:
    global _current
    if night is None:
        night = saved_night()
    else:
        QSettings("Dictator", "ui").setValue("night", bool(night))
    _current = NIGHT if night else DAY
    c = _current
    app.setFont(font(10))
    pal = QPalette()
    for role, value in (
        (QPalette.ColorRole.Window, c.window), (QPalette.ColorRole.WindowText, c.text),
        (QPalette.ColorRole.Base, c.card), (QPalette.ColorRole.AlternateBase, c.hover),
        (QPalette.ColorRole.Text, c.text), (QPalette.ColorRole.Button, c.window),
        (QPalette.ColorRole.ButtonText, c.accent), (QPalette.ColorRole.Highlight, c.accent),
        (QPalette.ColorRole.HighlightedText, "#ffffff"), (QPalette.ColorRole.Link, c.accent),
        (QPalette.ColorRole.ToolTipBase, c.card), (QPalette.ColorRole.ToolTipText, c.text),
        (QPalette.ColorRole.PlaceholderText, c.muted),
    ):
        pal.setColor(role, QColor(value))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(c.muted))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(c.muted))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(c.muted))
    app.setPalette(pal)
    app.setStyleSheet(style_sheet(c))
    signals.changed.emit(c)
    return c


def style_sheet(c: Palette) -> str:
    knob = "#ffffff" if not c.night else "#17212b"
    toggle_off = icons.control_file("toggle_off", track=c.divider if not c.night else "#3a4757",
                                    knob=knob, ring=c.muted if not c.night else "#5b6b7c")
    toggle_on = icons.control_file("toggle_on", track=c.accent if not c.night else "#3d6a96", knob=knob, ring=c.accent)
    toggle_dis = icons.control_file("toggle_off", track=c.divider, knob=knob, ring=c.divider)
    radio_off = icons.control_file("radio_off", ring=c.muted)
    radio_on = icons.control_file("radio_on", ring=c.accent)
    box_off = icons.control_file("box_off", ring=c.muted)
    box_on = icons.control_file("box_on", ring=c.accent)
    chevron = icons.control_file("chevron", ring=c.muted)
    ring = "#1a5fb4" if not c.night else "#a9d6ff"     # keyboard focus ring (contrasts with accent fills too)
    return f"""
* {{ outline: none; }}
/* keyboard focus: buttons and switches take focus from Tab only (a mouse click doesn't), and the rings below match
   [focusVisible="true"], which app/focus.py sets only while the keyboard drives focus - the desktop :focus-visible.
   A dialog's default button or a menu handing focus back after a click shows no ring. */
QPushButton, QCheckBox, QRadioButton {{ qproperty-focusPolicy: TabFocus; }}
QWidget {{ color: {c.text}; font-family: "{FONT_FAMILY}"; font-size: 10pt; }}
QMainWindow, QDialog, QMessageBox {{ background: {c.window}; }}
QToolTip {{ background: {c.card}; color: {c.text}; border: 1px solid {c.divider}; padding: 5px 8px;
            border-radius: 6px; }}

/* panels */
#SidePanel, #TopBar, #InputBar, #Drawer {{ background: {c.window}; }}
#SidePanel {{ border-right: 1px solid {c.divider}; }}
#TopBar {{ border-bottom: 1px solid {c.divider}; }}
#InputBar {{ border-top: 1px solid {c.divider}; }}
#SettingsPage {{ background: {c.page}; }}
#SettingsCard, #Card {{ background: {c.card}; border-radius: 12px; }}
#Card {{ margin-top: 6px; margin-bottom: 6px; }}
#TopTitle {{ font-size: 11pt; font-weight: 600; }}
#TopSubtitle {{ color: {c.muted}; font-size: 9.5pt; }}
#TopSubtitle[active="true"] {{ color: {c.accent}; }}
#Muted {{ color: {c.muted}; }}
#BigTitle {{ font-size: 15pt; font-weight: 600; }}
#Caption {{ color: {c.accent}; font-weight: 600; font-size: 10pt; }}

/* search field */
#Search {{ background: {c.input_bg}; border: 2px solid transparent; border-radius: 19px; padding: 6px 10px;
           font-size: 10.5pt; min-height: 22px; }}
#Search:focus {{ border-color: {c.accent}; background: {c.window}; }}

/* text inputs: underline fields */
QLineEdit, QSpinBox, QComboBox {{ background: transparent; border: none; border-bottom: 1px solid {c.divider};
    padding: 6px 2px; selection-background-color: {c.accent}; min-height: 20px; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:editable:focus, QComboBox[focusVisible="true"] {{
    border-bottom: 2px solid {c.accent}; padding-bottom: 5px; }}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: {c.muted}; }}
QPlainTextEdit, QTextEdit, QTextBrowser {{ background: {c.card}; border: 1px solid {c.divider}; border-radius: 10px;
    padding: 6px; selection-background-color: {c.accent}; }}
#Composer {{ background: transparent; border: none; padding: 9px 2px; font-size: 10.5pt; }}
QComboBox {{ padding-right: 22px; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {c.card}; border: 1px solid {c.divider}; border-radius: 8px;
    selection-background-color: {c.hover}; selection-color: {c.text}; padding: 4px; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}

/* buttons: flat accent text; primary = filled */
QPushButton {{ background: transparent; color: {c.accent}; border: none; border-radius: 8px; padding: 8px 16px;
    font-weight: 600; min-height: 18px; }}
QPushButton:hover {{ background: {c.accent_soft}; }}
QPushButton:pressed {{ background: {c.divider}; }}
QPushButton:disabled {{ color: {c.muted}; }}
QPushButton[primary="true"] {{ background: {c.accent}; color: #ffffff; }}
QPushButton[primary="true"]:hover {{ background: {c.accent_hover}; }}
QPushButton[primary="true"]:disabled {{ background: {c.divider}; color: {c.muted}; }}
QPushButton[danger="true"] {{ color: {c.danger}; }}
QPushButton[danger="true"]:hover {{ background: {"#fdecec" if not c.night else "#3a2328"}; }}
QToolButton {{ background: transparent; border: none; border-radius: 20px; padding: 6px; }}
QToolButton:hover {{ background: {c.hover}; }}
QToolButton:pressed {{ background: {c.divider}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QPushButton[focusVisible="true"] {{ border: 2px solid {ring}; padding: 6px 14px; }}
QToolButton[focusVisible="true"] {{ border: 2px solid {ring}; }}
QCheckBox[focusVisible="true"], QRadioButton[focusVisible="true"] {{ color: {c.accent}; }}
#CheckLabel[focused="true"] {{ color: {c.accent}; }}
QTabBar[focusVisible="true"]::tab:focus {{ color: {c.text}; background: {c.hover}; border-top-left-radius: 8px;
    border-top-right-radius: 8px; }}

/* toggles, radios */
QCheckBox {{ spacing: 12px; padding: 4px 0; }}
QCheckBox::indicator {{ width: 36px; height: 20px; image: url("{toggle_off}"); }}
QCheckBox::indicator:checked {{ image: url("{toggle_on}"); }}
QCheckBox::indicator:disabled {{ image: url("{toggle_dis}"); }}
QRadioButton {{ spacing: 12px; padding: 5px 0; }}
QRadioButton::indicator {{ width: 22px; height: 22px; image: url("{radio_off}"); }}
QRadioButton::indicator:checked {{ image: url("{radio_on}"); }}
QTreeView::indicator, QListView::indicator {{ width: 20px; height: 20px; image: url("{box_off}"); }}
QTreeView::indicator:checked, QListView::indicator:checked {{ image: url("{box_on}"); }}

/* section cards: white rounded blocks on the grey settings page, accent caption inside */
QGroupBox {{ background: {c.card}; border: none; border-radius: 12px; margin-top: 6px; margin-bottom: 6px;
    padding: 40px 14px 12px 14px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: padding; subcontrol-position: top left; left: 18px; top: 14px;
    color: {c.accent}; padding: 0; }}
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QRadioButton {{ font-weight: normal; }}
#SettingsPage QScrollArea > QWidget > QWidget {{ background: transparent; }}
#SettingsPage #qt_scrollarea_viewport {{ background: transparent; }}
#SettingsPage QTabWidget > QStackedWidget > QWidget {{ background: transparent; }}
#SettingsPage QTreeWidget, #SettingsPage QListWidget {{ border-radius: 10px; }}

/* tabs: text with an accent underline */
QTabWidget::pane {{ border: none; border-top: 1px solid {c.divider}; top: -1px; background: transparent; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {c.muted}; padding: 10px 16px; border: none;
    border-bottom: 3px solid transparent; font-weight: 600; }}
QTabBar::tab:hover {{ color: {c.text}; background: {c.hover}; border-top-left-radius: 8px;
    border-top-right-radius: 8px; }}
QTabBar::tab:selected {{ color: {c.accent}; border-bottom: 3px solid {c.accent}; }}

/* lists, trees */
QListWidget, QTreeWidget, QTreeView, QListView, QTableView {{ background: {c.card}; border: none;
    alternate-background-color: {c.hover}; selection-background-color: {c.accent_soft}; selection-color: {c.text}; }}
QTreeView::item, QListView::item {{ padding: 6px 4px; border: none; }}
QTreeView::item:hover, QListView::item:hover {{ background: {c.hover}; }}
QTreeView::item:selected, QListView::item:selected {{ background: {c.accent_soft}; color: {c.text}; }}
QHeaderView::section {{ background: {c.card}; color: {c.muted}; border: none; border-bottom: 1px solid {c.divider};
    padding: 6px 4px; font-weight: 600; }}
#ChatList {{ background: {c.window}; }}
#ChatList::item, #ChatList::item:hover, #ChatList::item:selected {{ background: transparent; border: none; }}

/* menus */
QMenu {{ background: {c.card}; border: 1px solid {c.divider}; border-radius: 10px; padding: 6px 0; }}
QMenu::item {{ padding: 8px 28px 8px 14px; background: transparent; }}
QMenu::item:selected {{ background: {c.hover}; }}
QMenu::icon {{ padding-left: 12px; }}
QMenu::separator {{ height: 1px; background: {c.divider}; margin: 5px 0; }}

/* scroll bars: thin, rounded */
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle {{ background: {c.scroll}; border-radius: 3px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {c.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: {c.divider}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QDialogButtonBox QPushButton {{ min-width: 64px; }}
"""


# --------------------------------------------------------------------------------------------------------------------
# painting helpers


def paint_avatar(p: QPainter, rect: QRectF, color: str, glyph: str = "", letter: str = "") -> None:
    top, bottom = AVATAR_COLORS.get(color, AVATAR_COLORS["blue"])
    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0, QColor(top))
    grad.setColorAt(1, QColor(bottom))
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    p.drawEllipse(rect)
    if glyph:
        s = rect.width() * 0.5
        icons.paint(p, glyph, "#ffffff", QRectF(rect.center().x() - s / 2, rect.center().y() - s / 2, s, s))
    elif letter:
        p.setPen(QColor("#ffffff"))
        p.setFont(font(rect.height() * 0.3, QFont.Weight.DemiBold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, letter[:2].upper())
    p.restore()


def paint_wallpaper(p: QPainter, rect: QRectF) -> None:
    """A soft four-point colour field (plus a faint dot grid), like the gradient chat backgrounds of messengers."""
    c = current()
    a, b, d, e = (QColor(x) for x in c.wall)
    p.save()
    p.fillRect(rect, a)
    w, h = rect.width(), rect.height()
    for color, (fx, fy), radius in ((b, (0.85, 0.15), 0.75), (d, (0.1, 0.9), 0.7), (e, (0.95, 0.95), 0.6),
                                    (a, (0.15, 0.1), 0.6)):
        g = QRadialGradient(QPointF(rect.left() + w * fx, rect.top() + h * fy), max(w, h) * radius)
        g.setColorAt(0, color)
        transparent = QColor(color)
        transparent.setAlpha(0)
        g.setColorAt(1, transparent)
        p.fillRect(rect, QBrush(g))
    dot = QColor(255, 255, 255, 34) if c.night else QColor(0, 0, 0, 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(dot)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    step = 28
    y = rect.top() + 14
    row = 0
    while y < rect.bottom():
        x = rect.left() + 14 + (step / 2 if row % 2 else 0)
        while x < rect.right():
            p.drawEllipse(QPointF(x, y), 1.2, 1.2)
            x += step
        y += step
        row += 1
    p.restore()


def bubble_path(rect: QRectF, outgoing: bool, tail: bool, radius: float = 15.0) -> QPainterPath:
    """A rounded bubble; with `tail`, the bottom corner on the sender's side becomes a small curled tail."""
    path = QPainterPath()
    r = radius
    small = 6.0
    x0, y0, x1, y1 = rect.left(), rect.top(), rect.right(), rect.bottom()
    if not tail:
        path.addRoundedRect(rect, r, r)
        return path
    if outgoing:
        path.moveTo(x0 + r, y0)
        path.lineTo(x1 - r, y0)
        path.quadTo(x1, y0, x1, y0 + r)
        path.lineTo(x1, y1 - 8)
        path.quadTo(x1 + 1, y1 - 1, x1 + 8, y1)       # tail curls out to the right
        path.lineTo(x1 - small, y1)
        path.lineTo(x0 + r, y1)
        path.quadTo(x0, y1, x0, y1 - r)
        path.lineTo(x0, y0 + r)
        path.quadTo(x0, y0, x0 + r, y0)
    else:
        path.moveTo(x1 - r, y0)
        path.lineTo(x0 + r, y0)
        path.quadTo(x0, y0, x0, y0 + r)
        path.lineTo(x0, y1 - 8)
        path.quadTo(x0 - 1, y1 - 1, x0 - 8, y1)       # tail curls out to the left
        path.lineTo(x0 + small, y1)
        path.lineTo(x1 - r, y1)
        path.quadTo(x1, y1, x1, y1 - r)
        path.lineTo(x1, y0 + r)
        path.quadTo(x1, y0, x1 - r, y0)
    path.closeSubpath()
    return path


def mark(button: QWidget, **props: bool) -> QWidget:
    """Set style properties (primary / danger) on a button and re-polish it."""
    for k, v in props.items():
        button.setProperty(k, v)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def reduced_motion() -> bool:
    """True when Windows "Animation effects" is off (Settings → Accessibility → Visual effects): slide-ins and
    animated scrolling then jump straight to their end state."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        value = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0):   # SPI_GETCLIENTAREAANIMATION
            return not value.value
    except Exception:  # noqa: BLE001 - assume animations are fine
        pass
    return False


def dark_title_bar(widget: QWidget, night: bool) -> None:
    """Windows 10/11: match the native title bar to the theme (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        value = ctypes.c_int(1 if night else 0)
        hwnd = int(widget.winId())
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:  # noqa: BLE001 - cosmetic only
        pass
