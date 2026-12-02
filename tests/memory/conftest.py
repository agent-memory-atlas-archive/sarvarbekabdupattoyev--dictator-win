"""Fakes for the memory tests: a Harness on a temp folder, an LLM with deterministic bag-of-words embeddings and a
TurnService whose detached runs answer from a script."""
from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from typing import Any

import pytest

from dictator.contracts import AssistantMessage, LLMUnavailable
from dictator.core.harness import Harness
from dictator.core.paths import Paths


def bow(text: str, dims: int = 64) -> list[float]:
    vec = [0.0] * dims
    for word in "".join(c if c.isalnum() else " " for c in text.lower()).split():
        if len(word) > 2:
            vec[int(hashlib.md5(word[:5].encode()).hexdigest(), 16) % dims] += 1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


class FakeLLM:
    def __init__(self) -> None:
        self.embed_calls: list[list[str]] = []
        self.fail_embeddings = False
        self.answer: Callable[[list[dict[str, Any]]], str] = lambda m: "[]"

    async def complete(self, messages: list[dict[str, Any]], *, lane: str = "fast", max_tokens: int = 1024,
                       temperature: float | None = None, response_format: dict[str, Any] | None = None) -> str:
        return self.answer(messages)

    async def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        self.embed_calls.append(list(texts))
        if self.fail_embeddings:
            raise LLMUnavailable("no embeddings here")
        return [bow(t) for t in texts]


class FakeTurns:
    def __init__(self) -> None:
        self.detached: list[tuple[str, str, str | None]] = []
        self.reply: Callable[[str, str], str] = lambda key, text: ""

    async def run_detached(self, session_key: str, text: str, *, model: str = "hermes-agent",
                           chat: str | None = None) -> str:
        self.detached.append((session_key, text, chat))
        return self.reply(session_key, text)


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    h = Harness(Paths(tmp_path).ensure())
    h.status.phase = "ready"
    h.turns = FakeTurns()  # type: ignore[assignment]
    h.components["llm"] = FakeLLM()
    h.delivered = []  # type: ignore[attr-defined]

    async def collect(message: AssistantMessage) -> bool:
        h.delivered.append(message)  # type: ignore[attr-defined]
        return True
    h.deliverers.append(collect)
    return h
