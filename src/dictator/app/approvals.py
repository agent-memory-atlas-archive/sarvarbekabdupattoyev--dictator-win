"""The desktop approval desk: a topmost dialog with the exact values and an "Always" checkbox (contracts.ApprovalDesk).
It races the Telegram bot desk; whichever answers first wins, and `resolved()` closes this dialog."""
from __future__ import annotations

import asyncio

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
)

from ..contracts import ConfirmRequest, ConfirmResult
from . import icons, theme
from .bridge import Bridge
from .i18n import tr


class ApprovalDialog(QDialog):
    """A messenger-style box: bold title, the request in a quiet panel, a switch, flat buttons on the right."""

    def __init__(self, request: ConfirmRequest):
        super().__init__(None, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        c = theme.current()
        self.setWindowTitle(tr("approve.title"))
        self.setMinimumWidth(500)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 16, 14)
        lay.setSpacing(12)
        head = QHBoxLayout()
        glyph = QLabel()
        glyph.setPixmap(icons.pixmap("key", c.accent, 26, self.devicePixelRatioF() or 1.0))
        head.addWidget(glyph, 0, Qt.AlignmentFlag.AlignTop)
        head.addSpacing(6)
        title = QLabel(f"<b>{_esc(request.title)}</b>")
        title.setWordWrap(True)
        title.setStyleSheet("font-size: 12pt;")
        head.addWidget(title, 1)
        lay.addLayout(head)
        if request.text:
            body = QPlainTextEdit(request.text)
            body.setReadOnly(True)
            body.setMaximumHeight(220)
            body.setStyleSheet(f"QPlainTextEdit {{ background: {c.page}; border: none; border-radius: 10px; "
                               "padding: 8px; font-family: Consolas, monospace; font-size: 9.5pt; }")
            lay.addWidget(body)
        self.always = QCheckBox(tr("chk.always"))
        self.always.setVisible(request.allow_always)
        lay.addWidget(self.always)
        buttons = QDialogButtonBox()
        self.allow = buttons.addButton(tr("btn.allow"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.deny = buttons.addButton(tr("btn.deny"), QDialogButtonBox.ButtonRole.RejectRole)
        theme.mark(self.deny, danger=True)
        self.deny.setDefault(True)  # Enter never approves by accident
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        theme.dark_title_bar(self, c.night)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class UiDesk:
    name = "ui"

    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self._open: dict[str, ApprovalDialog] = {}

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        def show(reply) -> None:
            dlg = ApprovalDialog(request)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._open[request.id] = dlg

            def finished(code: int) -> None:
                self._open.pop(request.id, None)
                if getattr(dlg, "_resolved_elsewhere", False):
                    return
                answer = "approved" if code == QDialog.DialogCode.Accepted else "declined"
                reply(ConfirmResult(answer=answer, always=dlg.always.isChecked(), answered_by="ui"))

            dlg.finished.connect(finished)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()

        try:
            return await self.bridge.ask_ui(show)
        except asyncio.CancelledError:
            # the turn stopped or the caller gave up: core never calls resolved(), so close the dialog here; an
            # Allow click on a dialog nobody waits for would do nothing. Queued after show(), so it finds it.
            self.bridge.ui(lambda: self._close(request.id))
            raise

    def _close(self, request_id: str) -> None:
        dlg = self._open.pop(request_id, None)
        if dlg is not None:
            dlg._resolved_elsewhere = True  # type: ignore[attr-defined]
            dlg.reject()

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        if result.answered_by == "ui":
            return
        self.bridge.ui(lambda: self._close(request.id))
