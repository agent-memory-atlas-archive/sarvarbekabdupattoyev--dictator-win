"""The desktop approval desk: a topmost dialog with the exact values and an "Always" checkbox (contracts.ApprovalDesk).
It races the Telegram bot desk; whichever answers first wins, and `resolved()` closes this dialog."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from ..contracts import ConfirmRequest, ConfirmResult
from .bridge import Bridge
from .i18n import tr


class ApprovalDialog(QDialog):
    def __init__(self, request: ConfirmRequest):
        super().__init__(None, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(tr("approve.title"))
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        title = QLabel(f"<b>{_esc(request.title)}</b>")
        title.setWordWrap(True)
        lay.addWidget(title)
        if request.text:
            body = QPlainTextEdit(request.text)
            body.setReadOnly(True)
            body.setMaximumHeight(220)
            lay.addWidget(body)
        self.always = QCheckBox(tr("chk.always"))
        self.always.setVisible(request.allow_always)
        lay.addWidget(self.always)
        buttons = QDialogButtonBox()
        self.allow = buttons.addButton(tr("btn.allow"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.deny = buttons.addButton(tr("btn.deny"), QDialogButtonBox.ButtonRole.RejectRole)
        self.deny.setDefault(True)  # Enter never approves by accident
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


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

        return await self.bridge.ask_ui(show)

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        if result.answered_by == "ui":
            return

        def close() -> None:
            dlg = self._open.pop(request.id, None)
            if dlg is not None:
                dlg._resolved_elsewhere = True  # type: ignore[attr-defined]
                dlg.reject()

        self.bridge.ui(close)
