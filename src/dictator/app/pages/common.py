"""Small helpers shared by the area settings pages."""
from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Callable, Coroutine
from typing import Any

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMessageBox, QScrollArea, QVBoxLayout, QWidget

from ..bridge import Bridge
from ..i18n import tr
from ..window import page_title

ERROR_STYLE = "color: #e03131;"
OK_STYLE = "color: #2f9e44;"


def muted() -> str:
    """Secondary text colour: the window text blended towards the background (works in light and dark themes)."""
    pal = QApplication.palette()
    fg, bg = pal.color(QPalette.ColorRole.WindowText), pal.color(QPalette.ColorRole.Window)

    def mix(a: int, b: int) -> int:
        return round(a * 0.62 + b * 0.38)
    return f"rgb({mix(fg.red(), bg.red())}, {mix(fg.green(), bg.green())}, {mix(fg.blue(), bg.blue())})"


def muted_style() -> str:
    return f"color: {muted()};"


def alive(obj: Any) -> bool:
    """False once Qt deleted the widget (callbacks from other threads may arrive late)."""
    try:
        return obj is not None and shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return False


def run(bridge: Bridge, owner: QWidget, coro: Coroutine[Any, Any, Any],
        on_done: Callable[[Any], None] | None = None) -> None:
    """bridge.run_async, but: nothing reaches a deleted widget, and a stopped harness loop becomes an error value."""
    try:
        bridge.h.loop  # noqa: B018 - raises when the harness loop isn't running
    except RuntimeError as e:
        coro.close()
        if on_done is not None:
            on_done(e)
        return

    def done(result: Any) -> None:
        if on_done is not None and alive(owner):
            on_done(result)

    bridge.run_async(coro, done if on_done is not None else None)


def run_blocking(bridge: Bridge, owner: QWidget, fn: Callable[..., Any], *args: Any,
                 on_done: Callable[[Any], None] | None = None) -> None:
    """Run a blocking call in a worker thread (via the harness loop) and deliver the result on the UI thread."""
    run(bridge, owner, asyncio.to_thread(fn, *args), on_done)


async def on_loop(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run a quick sync call on the harness loop (for APIs that schedule loop work, e.g. debounced saves)."""
    return fn(*args, **kwargs)


def hint(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    lbl.setOpenExternalLinks(True)
    lbl.setStyleSheet(muted_style())
    return lbl


def note_label() -> QLabel:
    lbl = QLabel()
    lbl.setWordWrap(True)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setVisible(False)
    return lbl


def show_note(lbl: QLabel, text: str, ok: bool | None = None) -> None:
    lbl.setText(text)
    lbl.setVisible(bool(text))
    lbl.setStyleSheet(OK_STYLE if ok is True else ERROR_STYLE if ok is False else "")


def section(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet("font-size: 15px; font-weight: 600; margin-top: 14px;")
    return lbl


def error_text(e: BaseException) -> str:
    if isinstance(e, RuntimeError) and "loop is not running" in str(e):
        return tr("ui.loop_not_running")
    return str(e) or e.__class__.__name__


def confirm(parent: QWidget, text: str) -> bool:
    return QMessageBox.question(parent, tr("app.name"), text) == QMessageBox.StandardButton.Yes


def scrolled(inner: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(inner)
    return area


def unavailable(title: str) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(page_title(title))
    lay.addWidget(QLabel(tr("area.unavailable")))
    lay.addStretch()
    return w


def local_time(value: Any) -> str:
    """ISO-8601 (or epoch seconds) → local "YYYY-MM-DD HH:MM"."""
    try:
        if isinstance(value, (int, float)):
            when = dt.datetime.fromtimestamp(value)
        else:
            when = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if when.tzinfo is not None:
                when = when.astimezone()
        return when.strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return str(value or "")
