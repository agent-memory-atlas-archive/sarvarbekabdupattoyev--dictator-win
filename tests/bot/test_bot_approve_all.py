"""With "answer every approval from the phone" on, computer-only requests reach the bot desk too."""
from __future__ import annotations

import asyncio

from dictator.contracts import ConfirmRequest, ConfirmResult
from dictator.core.approvals import ApprovalCenter, RememberedAnswers


class _Desk:
    name = "bot"

    def __init__(self, everything: bool):
        self.everything = everything
        self.asked: list[str] = []

    def accepts(self, request: ConfirmRequest) -> bool:
        return self.everything and request.kind != "loosen"

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        self.asked.append(request.kind)
        return ConfirmResult(answer="approved", answered_by="bot")

    async def resolved(self, request, result) -> None:
        return None


def _center(tmp_path, desk) -> ApprovalCenter:
    center = ApprovalCenter(RememberedAnswers(tmp_path / "remembered.json"))
    center.add_desk(desk)
    return center


def test_computer_only_request_skips_the_bot_by_default(tmp_path):
    desk = _Desk(everything=False)
    result = asyncio.run(_center(tmp_path, desk).confirm(ConfirmRequest(kind="powershell", title="Run", lifetime=1)))
    assert desk.asked == [] and result.answer != "approved"


def test_approve_all_sends_it_to_the_bot(tmp_path):
    desk = _Desk(everything=True)
    result = asyncio.run(_center(tmp_path, desk).confirm(ConfirmRequest(kind="powershell", title="Run", lifetime=1)))
    assert desk.asked == ["powershell"] and result.answer == "approved"


def test_loosening_stays_on_the_computer(tmp_path):
    desk = _Desk(everything=True)
    asyncio.run(_center(tmp_path, desk).confirm(ConfirmRequest(kind="loosen", title="Loosen", lifetime=1)))
    assert desk.asked == []
