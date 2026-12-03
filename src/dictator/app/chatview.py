"""Chat widgets in a messenger style: wallpaper, message bubbles with tails, date chips, a typing bubble,
the composer bar with an attachment strip, and a floating "scroll to bottom" button."""
from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QKeyEvent, QPainter, QPainterPath, QPaintEvent, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme
from .i18n import tr

BUBBLE_MAX = 560
GROUP_SECONDS = 300


def _discard(w: QWidget | None) -> None:
    if w is not None:
        w.hide()
        w.setParent(None)
        w.deleteLater()


def _clock(at: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(at)) if at else ""


def _day_label(at: float) -> str:
    day = dt.date.fromtimestamp(at)
    today = dt.date.today()
    if day == today:
        return tr("chat.today")
    if day == today - dt.timedelta(days=1):
        return tr("chat.yesterday")
    return day.strftime("%d.%m.%Y")


def tool_button(name: str, tip: str = "", size: int = 24, box: int = 40) -> QToolButton:
    b = QToolButton()
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setIconSize(QSize(size, size))
    b.setFixedSize(box, box)
    b.setToolTip(tip)
    b.setProperty("glyph", name)
    b.setIcon(icons.icon(name, theme.current().muted, size))
    return b


def recolor(button: QToolButton, color: str | None = None) -> None:
    name = button.property("glyph")
    if name:
        button.setIcon(icons.icon(name, color or theme.current().muted, button.iconSize().width()))


class Wallpaper(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        theme.signals.changed.connect(lambda _c: self.update())

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        theme.paint_wallpaper(p, QRectF(self.rect()))
        p.end()


class Pill(QLabel):
    """A centred translucent chip on the wallpaper (dates, service notes)."""

    def __init__(self, text: str):
        super().__init__(text)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.restyle()
        theme.signals.changed.connect(lambda _c: self.restyle())

    def restyle(self) -> None:
        self.setStyleSheet(f"background: {theme.current().service_bg}; color: white; border-radius: 11px;"
                           "padding: 3px 10px; font-size: 9.5pt; font-weight: 600;")


class Bubble(QWidget):
    """One message: text (Markdown) plus the time (and read checks for own messages) in the corner."""

    def __init__(self, text: str, outgoing: bool, at: float | None, tail: bool = True):
        super().__init__()
        self.outgoing, self.tail, self.at = outgoing, tail, at
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 7, 12, 6)
        lay.setSpacing(0)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.MarkdownText)
        self.label.setWordWrap(True)
        self.label.setOpenExternalLinks(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.label.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        lay.addWidget(self.label)
        self.meta = QLabel()
        self.meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.meta)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.set_text(text)
        self.restyle()
        theme.signals.changed.connect(lambda _c: self.restyle())

    def set_text(self, text: str) -> None:
        self.raw = text
        self.label.setText(text or " ")
        self.fit()

    def fit(self, max_width: int | None = None) -> None:
        """Shrink-wrap: as wide as the longest line (and the time), at most max_width."""
        if max_width is not None:
            self.max_width = max_width
        limit = getattr(self, "max_width", BUBBLE_MAX) - 24
        doc = QTextDocument()
        doc.setDefaultFont(self.label.font())
        doc.setDocumentMargin(0)
        doc.setMarkdown(self.raw or " ")
        doc.setTextWidth(limit)
        meta = QFontMetrics(self.meta.font()).horizontalAdvance("00:00 ✓✓") + 8
        width = min(limit, max(int(doc.idealWidth()) + 4, meta))
        self.label.setFixedWidth(width)
        self.label.setMinimumHeight(self.label.heightForWidth(width))

    def set_tail(self, tail: bool) -> None:
        self.tail = tail
        self.update()

    def restyle(self) -> None:
        c = theme.current()
        fg = c.bubble_out_text if self.outgoing else c.bubble_in_text
        self.label.setStyleSheet(f"color: {fg}; background: transparent;")
        self.label.setFont(theme.font(10.5))
        self.meta.setFont(theme.font(8.5))
        tc = c.time_out if self.outgoing else c.time_in
        checks = ""
        if self.outgoing:
            checks = " ✓✓"
        self.meta.setText(f"<span style='color:{tc}; font-size:8.5pt'>{_clock(self.at)}{checks}</span>")
        self.fit()
        self.update()

    def _menu(self, pos) -> None:
        c = theme.current()
        menu = QMenu(self)
        copy = menu.addAction(icons.icon("copy", c.muted, 20), tr("chat.copy"))
        selected = self.label.selectedText()
        if menu.exec(self.mapToGlobal(pos)) is copy:
            QApplication.clipboard().setText(selected or self.raw)

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        c = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = theme.bubble_path(rect, self.outgoing, self.tail)
        if not c.night:
            shadow = QPainterPath(path)
            shadow.translate(0, 1)
            p.fillPath(shadow, QColor(0, 0, 0, 22))
        p.fillPath(path, QColor(c.bubble_out if self.outgoing else c.bubble_in))
        p.end()


class TypingBubble(QWidget):
    """Three pulsing dots in an incoming bubble while the reply hasn't started."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(64, 36)
        self.phase = 0
        self.timer = QTimer(self, interval=120)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def _tick(self) -> None:
        self.phase = (self.phase + 1) % 12
        self.update()

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        c = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillPath(theme.bubble_path(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), False, True),
                   QColor(c.bubble_in))
        for i in range(3):
            lit = (self.phase // 3) % 3 == i
            color = QColor(c.accent if lit else c.time_in)
            p.setBrush(color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(19 + i * 10, 15, 6.5, 6.5))
        p.end()


class EmptyCard(QLabel):
    def __init__(self) -> None:
        super().__init__()
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedWidth(280)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        self.restyle()
        theme.signals.changed.connect(lambda _c: self.restyle())

    def restyle(self) -> None:
        self.setText(f"<div style='font-size:11pt; font-weight:600'>{tr('chat.empty.title')}</div>"
                     f"<div style='margin-top:6px'>{tr('chat.empty.text')}</div>")
        self.setStyleSheet(f"background: {theme.current().service_bg}; color: white; border-radius: 16px;"
                           "padding: 18px 20px;")


class _Row(QWidget):
    """Aligns a bubble left or right and keeps the room for its tail."""

    def __init__(self, child: QWidget, outgoing: bool, center: bool = False):
        super().__init__()
        self.child = child
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if center:
            lay.addStretch()
            lay.addWidget(child)
            lay.addStretch()
        elif outgoing:
            lay.addStretch()
            lay.addWidget(child)
            lay.addSpacing(8)
        else:
            lay.addSpacing(8)
            lay.addWidget(child)
            lay.addStretch()


class MessageView(QWidget):
    """Wallpaper + scrolling column of messages, centred at most 720 px wide, with a scroll-to-bottom button."""

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.wall = Wallpaper()
        outer.addWidget(self.wall)
        wl = QVBoxLayout(self.wall)
        wl.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.scroll.viewport().setAutoFillBackground(False)
        wl.addWidget(self.scroll)
        holder = QWidget()
        holder.setAutoFillBackground(False)
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(12, 0, 12, 0)
        hl.addStretch()
        self.column = QWidget()
        self.column.setMaximumWidth(760)
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        hl.addWidget(self.column, 100)
        hl.addStretch()
        self.lay = QVBoxLayout(self.column)
        self.lay.setContentsMargins(0, 10, 0, 12)
        self.lay.setSpacing(0)
        self.lay.addStretch()
        self.scroll.setWidget(holder)
        self.rows: list[tuple[str, QWidget, Bubble | None]] = []    # (role, row, bubble)
        self.last_at: float | None = None
        self.live: Bubble | None = None
        self.live_row: QWidget | None = None
        self.empty: QWidget | None = None
        self.down = tool_button("down", tr("chat.down"), 26, 44)
        self.down.setParent(self.wall)
        self.down.hide()
        self.down.clicked.connect(lambda: self.scroll_to_bottom(animated=True))
        self._restyle_down()
        theme.signals.changed.connect(lambda _c: self._restyle_down())
        bar = self.scroll.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(self._range_changed)
        self._stick = True
        self._anim: QPropertyAnimation | None = None

    # building ------------------------------------------------------------------------------------------------
    def clear(self) -> None:
        while self.lay.count() > 1:
            _discard(self.lay.takeAt(1).widget())
        self.rows, self.last_at, self.live, self.live_row, self.empty = [], None, None, None, None

    def set_messages(self, messages: list[dict]) -> None:
        self.clear()
        for m in messages:
            self.add(m, scroll=False)
        if not messages:
            self._show_empty()
        self._stick = True
        QTimer.singleShot(0, self.scroll_to_bottom)

    def _show_empty(self) -> None:
        if self.empty is None:
            self.empty = _Row(EmptyCard(), False, center=True)
            self.lay.addSpacing(0)
            self.lay.addWidget(self.empty)
            self.lay.addStretch()

    def _drop_empty(self) -> None:
        if self.empty is not None:
            # remove the card and the trailing stretch added with it
            for i in reversed(range(1, self.lay.count())):
                _discard(self.lay.takeAt(i).widget())
            self.empty = None

    def add(self, message: dict, scroll: bool = True) -> Bubble:
        self._drop_empty()
        role = "out" if message.get("role") == "user" else "in"
        at = message.get("at") or time.time()
        if self.last_at is None or dt.date.fromtimestamp(self.last_at) != dt.date.fromtimestamp(at):
            self.lay.addSpacing(8)
            chip = _Row(Pill(_day_label(at)), False, center=True)
            self.lay.addWidget(chip)
            self.lay.addSpacing(8)
            self.rows.append(("chip", chip, None))
        same = bool(self.rows) and self.rows[-1][0] == role and self.last_at is not None \
            and at - self.last_at < GROUP_SECONDS
        if same and self.rows[-1][2] is not None:
            self.rows[-1][2].set_tail(False)
        self.lay.addSpacing(3 if same else 9)
        bubble = Bubble(str(message.get("text", "")), role == "out", at)
        row = _Row(bubble, role == "out")
        self.lay.addWidget(row)
        self.rows.append((role, row, bubble))
        self.last_at = at
        self._fit(bubble)
        if scroll:
            self._stick = self._stick or role == "out"
        return bubble

    def set_live(self, text: str | None) -> None:
        """None removes the streaming bubble; "" shows the typing dots; text shows a growing reply."""
        if text is None:
            if self.live_row is not None:
                self.lay.removeWidget(self.live_row)
                _discard(self.live_row)
            self.live, self.live_row = None, None
            return
        self._drop_empty()
        if not text:
            if self.live_row is None or self.live is not None:
                self.set_live(None)
                self.live_row = _Row(TypingBubble(), False)
                self.lay.addWidget(self.live_row)
            return
        if self.live is None:
            self.set_live(None)
            self.live = Bubble(text, False, time.time())
            self.live_row = _Row(self.live, False)
            self.lay.addWidget(self.live_row)
            self._fit(self.live)
        else:
            self.live.set_text(text)

    # geometry ------------------------------------------------------------------------------------------------
    def _fit(self, bubble: Bubble) -> None:
        # from the viewport, not the column: the column is held as wide as its widest bubble, so after the window
        # got narrower it still reported the old width and the bubbles were cut off at the right edge
        room = self.scroll.viewport().width() - 24                     # holder margins 12 + 12
        width = min(self.column.maximumWidth(), room) if room > 0 else (self.width() or 700)
        bubble.fit(min(BUBBLE_MAX, max(220, int(width * 0.78))))

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        for _role, _row, bubble in self.rows:
            if bubble is not None:
                self._fit(bubble)
        if self.live is not None:
            self._fit(self.live)
        self.down.move(self.wall.width() - self.down.width() - 18, self.wall.height() - self.down.height() - 14)

    def _restyle_down(self) -> None:
        c = theme.current()
        self.down.setStyleSheet(f"QToolButton {{ background: {c.window}; border-radius: 22px; }}"
                                f"QToolButton:hover {{ background: {c.hover}; }}")
        recolor(self.down)

    def at_bottom(self) -> bool:
        bar = self.scroll.verticalScrollBar()
        return bar.value() >= bar.maximum() - 40

    def _scrolled(self, _v: int) -> None:
        self._stick = self.at_bottom()
        self.down.setVisible(not self._stick)
        self.down.raise_()

    def _range_changed(self, _lo: int, _hi: int) -> None:
        if self._stick:
            self.scroll_to_bottom()

    def scroll_to_bottom(self, animated: bool = False) -> None:
        bar = self.scroll.verticalScrollBar()
        self._stick = True
        if animated and not theme.reduced_motion():
            self._anim = QPropertyAnimation(bar, b"value", self)
            self._anim.setDuration(220)
            self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._anim.setEndValue(bar.maximum())
            self._anim.start()
        else:
            bar.setValue(bar.maximum())


class Composer(QPlainTextEdit):
    """Grows from one line to eight; Enter sends, Shift+Enter breaks the line; pasted/dropped files attach."""

    send = Signal()
    files = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Composer")
        self.setPlaceholderText(tr("chat.placeholder"))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().contentsChanged.connect(self._grow)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._grow()

    def _grow(self) -> None:
        fm = QFontMetrics(self.font())
        lines = int(self.document().size().height())
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if lines > 8
                                        else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(max(1, min(8, lines)) * fm.lineSpacing() + 30)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.send.emit()
            return
        super().keyPressEvent(e)

    def insertFromMimeData(self, source) -> None:  # noqa: N802
        if source.hasUrls() and all(u.isLocalFile() for u in source.urls()):
            self.files.emit([u.toLocalFile() for u in source.urls()])
            return
        super().insertFromMimeData(source)


class AttachStrip(QWidget):
    """The bar above the composer listing files waiting to be sent."""

    cleared = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("InputBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 8, 2)
        self.glyph = QLabel()
        lay.addWidget(self.glyph)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = QLabel()
        self.title.setObjectName("Caption")
        self.names = QLabel()
        self.names.setObjectName("Muted")
        col.addWidget(self.title)
        col.addWidget(self.names)
        lay.addLayout(col, 1)
        self.close = tool_button("close", tr("btn.remove"), 20, 34)
        self.close.clicked.connect(self.cleared.emit)
        lay.addWidget(self.close)
        self.hide()
        theme.signals.changed.connect(lambda _c: self._icons())
        self._icons()

    def _icons(self) -> None:
        self.glyph.setPixmap(icons.pixmap("file", theme.current().accent, 26, self.devicePixelRatioF() or 1.0))
        recolor(self.close)

    def show_files(self, names: list[str]) -> None:
        if not names:
            self.hide()
            return
        self.title.setText(tr("chat.files", n=len(names)))
        fm = QFontMetrics(self.names.font())
        self.names.setText(fm.elidedText(", ".join(names), Qt.TextElideMode.ElideRight, max(200, self.width() - 120)))
        self.show()


class InputBar(QWidget):
    """[attach] [composer……] [send/stop] — the bottom bar of the chat."""

    def __init__(self, on_send: Callable[[], None], on_attach: Callable[[], None]):
        super().__init__()
        self.setObjectName("InputBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 8, 2)
        lay.setSpacing(2)
        self.attach = tool_button("attach", tr("btn.attach"), 25, 44)
        self.attach.clicked.connect(on_attach)
        self.input = Composer()
        self.send_btn = tool_button("send", tr("btn.send"), 26, 44)
        self.send_btn.clicked.connect(on_send)
        self.input.send.connect(on_send)
        lay.addWidget(self.attach, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.input, 1, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignBottom)
        self.busy = False
        self.input.textChanged.connect(self.refresh)
        theme.signals.changed.connect(lambda _c: self.refresh())
        self.refresh()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.refresh()

    def refresh(self) -> None:
        c = theme.current()
        recolor(self.attach)
        if self.busy:
            self.send_btn.setProperty("glyph", "stop")
            self.send_btn.setToolTip(tr("btn.stop"))
            recolor(self.send_btn, c.danger)
        else:
            self.send_btn.setProperty("glyph", "send")
            self.send_btn.setToolTip(tr("btn.send"))
            recolor(self.send_btn, c.accent if self.input.toPlainText().strip() else c.muted)
