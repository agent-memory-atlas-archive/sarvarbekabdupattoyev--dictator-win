from __future__ import annotations

import pytest

from dictator.contracts import ConfirmRequest, ConfirmResult
from dictator.winctl import l10n


class FakeConfirm:
    """Records every approval request and answers from a queue (default: approved)."""

    def __init__(self, *answers: str, always: bool = False):
        self.answers = list(answers)
        self.always = always
        self.requests: list[ConfirmRequest] = []

    async def __call__(self, request: ConfirmRequest) -> ConfirmResult:
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else "approved"
        return ConfirmResult(answer=answer, always=self.always, answered_by="ui")  # type: ignore[arg-type]


@pytest.fixture
def confirm():
    return FakeConfirm()


@pytest.fixture(autouse=True)
def english():
    l10n.set_language_source(lambda: "en")
    yield
    l10n.set_language_source(lambda: "")
