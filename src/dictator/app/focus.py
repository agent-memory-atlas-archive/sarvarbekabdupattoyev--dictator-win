"""Focus rings for the keyboard only: the desktop equivalent of CSS :focus-visible.

Qt's `:focus` matches however a widget got focus: a click, a dialog's default button, a page switch, a menu or
drawer handing focus back to the button that opened it. So rings showed up after mouse use. Here the widget that
has focus gets the dynamic property `focusVisible` while the keyboard drives focus (Tab, Shift+Tab, the arrows).
The first mouse press clears it. The style sheet draws rings for `[focusVisible="true"]` only.

To stay cheap there is no application-wide event filter, which would run Python on every event of every widget.
The filter sits on the top-level windows, which see input events only, and just one widget is repolished per
focus change.
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QComboBox, QWidget

PROPERTY = "focusVisible"
NAV_KEYS = frozenset(k.value for k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Left, Qt.Key.Key_Right,
                                       Qt.Key.Key_Up, Qt.Key.Key_Down))
POINTER = frozenset((QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.TouchBegin,
                     QEvent.Type.TabletPress))
_CLICK = Qt.FocusPolicy.ClickFocus.value


def ringable(widget: QWidget) -> bool:
    """Widgets that the mouse doesn't focus but the keyboard does (buttons, switches, rows), combo boxes you can't
    type into, and widgets that ask for it (property focusRing, e.g. the memory graph, which paints its own).
    Text fields keep their own `:focus` underline, because you type into them."""
    if widget.property("focusRing"):
        return True
    if isinstance(widget, QComboBox):
        return not widget.isEditable()
    return not widget.focusPolicy().value & _CLICK


def set_visible(widget: QWidget, on: bool) -> None:
    if bool(widget.property(PROPERTY)) == on:
        return
    widget.setProperty(PROPERTY, on)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


class FocusVisible(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        self.keyboard = False
        self.shown: QWidget | None = None
        app.focusChanged.connect(self._focus_changed)
        app.focusWindowChanged.connect(self.watch)
        for window in app.topLevelWindows():
            self.watch(window)

    def watch(self, window: QWindow | None) -> None:
        if window is not None:
            window.installEventFilter(self)       # installing it again only moves it to the front

    def eventFilter(self, _obj, e) -> bool:  # noqa: N802
        t = e.type()
        if t == QEvent.Type.KeyPress:
            if e.key() in NAV_KEYS and not e.modifiers() & (Qt.KeyboardModifier.AltModifier
                                                             | Qt.KeyboardModifier.ControlModifier):
                self.keyboard = True
                self.mark(QApplication.focusWidget())   # a key that moves focus marks the next widget as well
        elif t in POINTER and self.keyboard:
            self.keyboard = False
            self.mark(None)
        return False

    def _focus_changed(self, _old: QWidget | None, new: QWidget | None) -> None:
        self.mark(new if self.keyboard else None)

    def mark(self, widget: QWidget | None) -> None:
        if widget is not None and not ringable(widget):
            widget = None
        prev = self.shown
        if prev is widget:
            return
        self.shown = widget
        if prev is not None and shiboken6.isValid(prev):
            set_visible(prev, False)
        if widget is not None:
            set_visible(widget, True)


_installed: FocusVisible | None = None


def install(app: QApplication) -> FocusVisible:
    """Start tracking (once per application)."""
    global _installed
    if _installed is None or not shiboken6.isValid(_installed):
        _installed = FocusVisible(app)
    return _installed
