"""Dictation HUD (study 05 §1.4, §5.5): a topmost, click-through, non-activating, not-in-taskbar dot-matrix plate
at the top (or bottom) centre of the work area of the screen under the mouse pointer, plus the live-text pill.

Create it on the Qt main thread (the app owns QApplication). Every public method is thread-safe: calls from the
session / audio threads are queued onto the Qt thread through a signal.
"""
from __future__ import annotations

import math
import sys
import time
from typing import Any

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .indicator import NOTICE_DURATION, IndicatorModel
from .text import visible_tail

COLUMNS, ROWS = 43, 9
SPACING = 3.2                     # px (upstream 2.6 pt; a little larger reads better at 100 % scaling)
PLATE_PAD_X, PLATE_PAD_Y = 14, 7
TOP_OFFSET, BOTTOM_OFFSET = 6, 24
PILL_HEIGHT, PILL_PAD, PILL_MAX_WIDTH, PILL_GAP = 30, 14, 460, 2
FRAME_INTERVAL_MS = 16
NOISE_FLOOR, MIN_SPAN = -60.0, 16.0
ACCENT = QColor(92, 153, 250)
ERROR = QColor(255, 92, 92)
BACKGROUND = QColor(22, 22, 26, 235)
BORDER = QPen(QColor(255, 255, 255, 38), 1)


def _apply_overlay_styles(widget: QWidget) -> None:
    """WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW on top of what Qt set (it adds WS_EX_LAYERED for
    WindowTransparentForInput); re-assert HWND_TOPMOST because other topmost windows may cover us."""
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = int(widget.winId())
    GWL_EXSTYLE = -20
    get = user32.GetWindowLongPtrW
    get.restype = ctypes.c_ssize_t
    get.argtypes = [ctypes.c_void_p, ctypes.c_int]
    set_ = user32.SetWindowLongPtrW
    set_.restype = ctypes.c_ssize_t
    set_.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    style = get(hwnd, GWL_EXSTYLE)
    set_(hwnd, GWL_EXSTYLE, style | 0x08000000 | 0x00000020 | 0x00000080)
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)


class _Overlay(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._styled = False

    def reveal(self) -> None:
        if not self.isVisible():
            self.show()
            if not self._styled:
                _apply_overlay_styles(self)
                self._styled = True
            else:
                _apply_overlay_styles(self)


class _Plate(_Overlay):
    def __init__(self, hud: DictationHUD):
        super().__init__()
        self.hud = hud
        width = int(COLUMNS * SPACING + 2 * PLATE_PAD_X)
        height = int(ROWS * SPACING + 2 * PLATE_PAD_Y)
        self.setFixedSize(width, height)

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.fillPath(path, BACKGROUND)
        p.strokePath(path, BORDER)
        hud = self.hud
        phase = hud.model.phase
        t = time.monotonic()
        color = ERROR if phase == "failed" else ACCENT
        p.setPen(Qt.PenStyle.NoPen)
        x0, y0 = PLATE_PAD_X + SPACING / 2, PLATE_PAD_Y + SPACING / 2
        mid = (ROWS - 1) / 2
        radius = SPACING * 0.32
        for col in range(COLUMNS):
            if phase == "recording":
                level = hud.history[col] if col < len(hud.history) else 0.0
                reach = level * (mid + 0.6)
            elif phase == "transcribing":
                look = hud.processing_look
                if look == "pulse":
                    reach = (0.5 + 0.5 * math.sin(t * 6)) * (mid + 0.4)
                elif look == "sweep":
                    head = (t * 40) % (COLUMNS + 10) - 5
                    reach = max(0.0, 1 - abs(col - head) / 5) * (mid + 0.6)
                else:                   # flow: a travelling double helix
                    reach = None
            elif phase == "completed":
                reach = mid + 0.6
            else:                       # failed
                reach = (0.5 + 0.5 * math.sin(t * 18)) * (mid + 0.6)
            for row in range(ROWS):
                if reach is None:
                    a = math.sin(col * 0.33 - t * 7.0) * mid
                    b = math.sin(col * 0.33 - t * 7.0 + math.pi) * mid
                    dist = min(abs(row - mid - a), abs(row - mid - b))
                    brightness = max(0.0, 1 - dist / 1.2)
                else:
                    dist = abs(row - mid)
                    brightness = 1.0 if dist <= reach else max(0.0, 1 - (dist - reach))
                alpha = int(40 + 215 * brightness)
                c = QColor(color)
                c.setAlpha(alpha if brightness > 0 else 40)
                p.setBrush(c)
                p.drawEllipse(QRectF(x0 + col * SPACING - radius, y0 + row * SPACING - radius, 2 * radius, 2 * radius))
        p.end()


class _Pill(_Overlay):
    def __init__(self) -> None:
        super().__init__()
        self.text = ""
        self.font_ = QFont("Segoe UI Variable Text", 10)
        self.font_.setPointSizeF(10.2)
        self.font_.setWeight(QFont.Weight.Medium)
        self.setFixedHeight(PILL_HEIGHT)

    def set_text(self, text: str) -> None:
        self.text = text
        metrics = QFontMetrics(self.font_)
        width = min(PILL_MAX_WIDTH, metrics.horizontalAdvance(text) + 2 * PILL_PAD + 8)
        self.setFixedWidth(max(width, 2 * PILL_PAD + 20))
        self.update()

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.fillPath(path, BACKGROUND)
        p.strokePath(path, BORDER)
        p.setFont(self.font_)
        p.setPen(QColor(255, 255, 255, 240))
        metrics = QFontMetrics(self.font_)
        text = metrics.elidedText(self.text, Qt.TextElideMode.ElideLeft, self.width() - 2 * PILL_PAD)
        p.drawText(QRect(PILL_PAD, 0, self.width() - 2 * PILL_PAD, self.height()),
                   int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter), text)
        p.end()


class DictationHUD(QObject):
    """The HUD facade. Thread-safe: `indicator()`, `level()`, `live_text()`, `notice()`, `reset()`."""
    _call = Signal(str, object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.model = IndicatorModel()
        self.position = "top"           # top | bottom | hidden
        self.processing_look = "flow"
        self.history: list[float] = [0.0] * COLUMNS
        self._room = NOISE_FLOOR
        self._peak = NOISE_FLOOR + MIN_SPAN
        self._live = ""
        self._notice = ""
        self._notice_until = 0.0
        self.plate = _Plate(self)
        self.pill = _Pill()
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_INTERVAL_MS)
        self._timer.timeout.connect(self._frame)
        self._call.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)

    # --- thread-safe API ---
    def indicator(self, indicator_event: tuple) -> None:
        self._call.emit("event", indicator_event)

    def level(self, dbfs: float) -> None:
        self._call.emit("level", dbfs)

    def live_text(self, text: str) -> None:
        self._call.emit("live", text)

    def notice(self, text: str) -> None:
        self._call.emit("notice", text)

    def reset(self) -> None:
        self._call.emit("event", ("reset",))

    def configure(self, position: str, processing_look: str = "flow") -> None:
        self._call.emit("configure", (position, processing_look))

    # --- Qt thread ---
    @Slot(str, object)
    def _dispatch(self, kind: str, value: Any) -> None:
        now = time.monotonic()
        if kind == "event":
            if value[0] == "started":
                self._live = ""
                self.history = [0.0] * COLUMNS
            if value[0] in ("discarded", "cancelled", "reset"):
                self._live = ""
            self.model.handle(value, now)
        elif kind == "level":
            self._push_level(float(value))
        elif kind == "live":
            self._live = str(value)
        elif kind == "notice":
            self._notice = str(value)
            self._notice_until = now + NOTICE_DURATION
        elif kind == "configure":
            self.position, self.processing_look = value
            if self.position == "hidden":
                self.model.handle(("reset",), now)
        self._sync(now)

    def _push_level(self, dbfs: float) -> None:
        # Auto-level (DotScopeAutoLevel, simplified): the room level falls quickly and rises slowly.
        if dbfs < self._room:
            self._room += (dbfs - self._room) * 0.3
        else:
            self._room += (dbfs - self._room) * 0.01
        self._peak = max(self._room + MIN_SPAN, self._peak * 0.995 + dbfs * 0.005, dbfs)
        span = max(MIN_SPAN, self._peak - self._room)
        level = min(1.0, max(0.0, (dbfs - self._room - 3) / span))
        self.history = self.history[1:] + [level]

    def _frame(self) -> None:
        now = time.monotonic()
        changed = self.model.tick(now)
        if self._notice and now >= self._notice_until:
            self._notice = ""
            changed = True
        if changed:
            self._sync(now)
        if self.plate.isVisible():
            self.plate.update()

    def _sync(self, now: float) -> None:
        if self.position == "hidden":
            self.plate.hide()
            self.pill.hide()
            self._timer.stop()
            return
        show_plate = self.model.visible
        pill_text = self._notice or (visible_tail(self._live) if show_plate and self._live else "")
        if pill_text:
            self.pill.set_text(pill_text)
        self._place(show_plate, bool(pill_text))
        if show_plate:
            self.plate.reveal()
            self.plate.update()
        else:
            self.plate.hide()
        if pill_text:
            self.pill.reveal()
        else:
            self.pill.hide()
        if show_plate or pill_text:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _place(self, plate: bool, pill: bool) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        cx = area.center().x()
        pw, ph = self.plate.width(), self.plate.height()
        if self.position == "bottom":
            plate_top = area.bottom() - BOTTOM_OFFSET - ph
            pill_top = plate_top - PILL_GAP - PILL_HEIGHT if plate else area.bottom() - BOTTOM_OFFSET - PILL_HEIGHT
        else:
            plate_top = area.top() + TOP_OFFSET
            pill_top = plate_top + ph + PILL_GAP if plate else area.top() + TOP_OFFSET
        self.plate.move(QPoint(cx - pw // 2, plate_top))
        if pill:
            self.pill.move(QPoint(cx - self.pill.width() // 2, pill_top))

    def close(self) -> None:
        self._timer.stop()
        self.plate.close()
        self.pill.close()
