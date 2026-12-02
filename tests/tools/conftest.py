"""Fakes for automation and tool tests: TurnService, LLMClient, VMJobs, an approval desk and a Telegram executor.
(Same fakes as tests/automation/conftest.py.)"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from dictator.contracts import AssistantMessage, ConfirmRequest, ConfirmResult
from dictator.core.harness import Harness
from dictator.core.paths import Paths


class FakeTurns:
    """`reply(key_or_chat, text)` decides the answer; raise inside it to fail the turn."""

    def __init__(self) -> None:
        self.detached: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        self.reply: Callable[[str, str], str] = lambda key, text: "ok"
        self.tools: list[str] = []
        self.cancelled: list[str] = []
        self.delay = 0.0

    async def run_detached(self, session_key: str, text: str, *, model: str = "hermes-agent",
                           chat: str | None = None) -> str:
        self.detached.append({"key": session_key, "text": text, "chat": chat})
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.reply(session_key, text)

    async def message(self, chat: str, text: str, *, files=None, audio=None, own=None, agent=None, plan=False,
                      temporary=False):
        self.messages.append({"chat": chat, "text": text, "own": own, "agent": agent})
        yield {"turn": "t1"}
        if self.delay:
            await asyncio.sleep(self.delay)
        for name in self.tools:
            yield {"progress": {"type": "tool", "tool": name, "status": "running"}}
        try:
            reply = self.reply(chat, text)
        except Exception as e:
            yield {"error": str(e)}
            return
        if reply == "NO_REPLY":
            yield {"reply": "", "silent": True}
        else:
            yield {"reply": reply}

    async def cancel(self, chat: str, agent: str | None = None) -> bool:
        self.cancelled.append(chat)
        return True


class FakeLLM:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answer: Callable[[list[dict[str, Any]]], str] = lambda m: '{"verdict": "met", "reason": "done"}'

    async def complete(self, messages, *, lane="fast", max_tokens=1024, temperature=None, response_format=None):
        self.calls.append({"messages": messages, "lane": lane})
        return self.answer(messages)

    async def embed(self, texts, *, model=None):
        from dictator.contracts import LLMUnavailable
        raise LLMUnavailable("no embeddings")


class FakeVMJobs:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []
        self.result: dict[str, Any] = {"ok": True, "output": "installed"}

    async def run(self, action: str, args: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        self.jobs.append((action, args))
        return self.result


class Desk:
    name = "ui"

    def __init__(self) -> None:
        self.answer = "approved"
        self.asked: list[ConfirmRequest] = []

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        self.asked.append(request)
        return ConfirmResult(answer=self.answer, answered_by="ui")  # type: ignore[arg-type]

    async def resolved(self, request, result) -> None:
        return None


class FakeTelegram:
    def __init__(self) -> None:
        self.connected = True
        self.messages: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def available_actions(self) -> set[str]:
        return {"read_messages"}

    async def call(self, action: str, params: dict[str, Any], *, account: str | None = None) -> Any:
        self.calls.append((action, params))
        return {"title": "Design Team", "messages": list(self.messages)}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    h = Harness(Paths(tmp_path).ensure())
    h.status.phase = "ready"
    h.turns = FakeTurns()  # type: ignore[assignment]
    h.components["llm"] = FakeLLM()
    h.components["vm_jobs"] = FakeVMJobs()
    h.telegram = FakeTelegram()  # type: ignore[assignment]
    h.desk = Desk()  # type: ignore[attr-defined]
    h.approvals.add_desk(h.desk)  # type: ignore[attr-defined]
    h.delivered = []  # type: ignore[attr-defined]

    async def collect(message: AssistantMessage) -> bool:
        h.delivered.append(message)  # type: ignore[attr-defined]
        return True
    h.deliverers.append(collect)
    return h


@pytest.fixture
def hub(harness):
    import dictator.automation as automation
    return automation.AutomationHub(harness)


async def settle(*waiters, rounds: int = 5) -> None:
    """Let background tasks finish."""
    for _ in range(rounds):
        await asyncio.sleep(0)
        for w in waiters:
            await w()


@pytest.fixture
def stack(harness):
    """memory + automation + tools installed on the fake harness; returns the services by name."""
    import dictator.automation
    import dictator.memory
    import dictator.tools
    dictator.memory.install(harness)
    dictator.automation.install(harness)
    return dictator.tools.install(harness)


def ctx(chat: str | None = "local-1", **kw):
    from dictator.contracts import ToolContext
    return ToolContext(chat=chat, session_key=kw.pop("session_key", f"telegram-chat-{chat}"), **kw)


@pytest.fixture
def make_ctx():
    return ctx
