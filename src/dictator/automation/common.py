"""Shared helpers for automations, timers, loops, goals, tasks, agents, groups, hooks and missions.

All stores are JSON files in the state folder with ISO-8601 dates and atomic writes (core.jsonstore), like
upstream's StateFile. Agent turns run through `harness.turns` (contracts.TurnService) and results reach the user
through `harness.deliver(contracts.AssistantMessage(...))`.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import secrets as _secrets
import string
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, TypeVar

from ..contracts import AssistantMessage
from ..core.jsonstore import atomic_write_json, load_json

SILENT = "NOTHING"          # automations' silent answer
NO_REPLY = "NO_REPLY"       # SilentReplyFilter.token

T = TypeVar("T")


class AutomationError(Exception):
    """A model-readable failure (upstream HarnessFailure)."""


# ---------------------------------------------------------------- time

def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:  # a local time without zone: take the PC's zone
        parsed = parsed.astimezone()
    return parsed.astimezone(dt.UTC)


def epoch(value: dt.datetime) -> int:
    return int(value.timestamp())


# ---------------------------------------------------------------- text

def is_silent(reply: str) -> bool:
    cleaned = reply.strip().strip(string.punctuation + " \n\t").upper()
    return cleaned in ("", SILENT, NO_REPLY) or reply.strip() == NO_REPLY


def nonce() -> str:
    return _secrets.token_hex(6)


def inline(text: str, limit: int) -> str:
    flat = "".join(" " if (ord(c) < 32 or c in "  \x7f") else c for c in text)
    return flat.strip()[:limit]


def untrusted(lines: str, tag_nonce: str) -> str:
    return f"<untrusted_messages_{tag_nonce}>\n{lines}\n</untrusted_messages_{tag_nonce}>"


def short(text: str, limit: int = 80) -> str:
    line = text.split("\n", 1)[0]
    return line if len(line) <= limit else line[: limit - 1] + "…"


def duration(seconds: float) -> str:
    value = int(max(0, seconds))
    if value < 60:
        return f"{value} s"
    if value < 3600:
        return f"{value // 60} min"
    hours, minutes = value // 3600, (value % 3600) // 60
    return f"{hours} h" if minutes == 0 else f"{hours} h {minutes} min"


# ---------------------------------------------------------------- arguments

def arg_int(args: dict[str, Any], name: str) -> int | None:
    value = args.get(name)
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def arg_str(args: dict[str, Any], name: str) -> str | None:
    value = args.get(name)
    return value if isinstance(value, str) else None


def arg_bool(args: dict[str, Any], name: str) -> bool | None:
    value = args.get(name)
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return None


# ---------------------------------------------------------------- storage

def from_dict[T](cls: type[T], data: dict[str, Any]) -> T:
    known = {f.name for f in fields(cls)}  # type: ignore[arg-type]
    return cls(**{k: v for k, v in data.items() if k in known})


class ListStore:
    """A JSON list of dataclass records with an id counter kept beside the file (upstream IdCounter)."""

    def __init__(self, path: Path | None, cls: type, *, key: str = "id"):
        self.path = path
        self.cls = cls
        self.lock = threading.RLock()
        self.items: list[Any] = []
        self._counter = path.with_name(path.stem + ".ids.json") if path else None
        if path is not None:
            raw = load_json(path, list)
            for entry in raw if isinstance(raw, list) else []:
                if isinstance(entry, dict):
                    try:
                        self.items.append(from_dict(cls, entry))
                    except TypeError:
                        continue

    def save(self) -> None:
        if self.path is not None:
            with self.lock:
                atomic_write_json(self.path, [asdict(i) for i in self.items], sort_keys=True)

    def next_id(self) -> int:
        """Never reuse an id, even of a removed item."""
        with self.lock:
            last = 0
            if self._counter is not None:
                raw = load_json(self._counter, dict)
                last = raw.get("last", 0) if isinstance(raw, dict) else 0
            last = max([last] + [getattr(i, "id", 0) for i in self.items]) + 1
            if self._counter is not None:
                atomic_write_json(self._counter, {"last": last})
            return last

    def find(self, item_id: int) -> Any | None:
        with self.lock:
            return next((i for i in self.items if i.id == item_id), None)

    def remove(self, item_id: int) -> Any | None:
        with self.lock:
            item = self.find(item_id)
            if item is not None:
                self.items.remove(item)
                self.save()
            return item


# ---------------------------------------------------------------- running turns

class Runner:
    """How this package runs agent turns and posts results; one per harness (tests pass fakes via the harness)."""

    def __init__(self, harness: Any):
        self.h = harness

    def log(self, category: str, message: str) -> None:
        self.h.log(category, message)

    @property
    def ready(self) -> bool:
        return self.h.turns is not None and self.h.status.phase == "ready"

    async def detached(self, session_key: str, text: str, *, chat: str | None = None,
                       timeout: float | None = None, model: str = "hermes-agent") -> str:
        """One turn in its own session (automations, tasks, agents, missions); raises on failure."""
        turns = self.h.turns
        if turns is None:
            raise AutomationError("the agent isn't running")
        coro = turns.run_detached(session_key, text, model=model, chat=chat)
        return await (asyncio.wait_for(coro, timeout) if timeout else coro)

    async def in_chat(self, chat: str, text: str, *, agent: str | None = None, own: str | None = None,
                      timeout: float | None = None) -> tuple[str, list[str]]:
        """One turn in the chat's own conversation (loops, goals, wakes). Returns (reply, tools used)."""
        turns = self.h.turns
        if turns is None:
            raise AutomationError("the agent isn't running")
        reply = ""
        tools: list[str] = []
        error = ""

        async def consume() -> None:
            nonlocal reply, error
            async for line in turns.message(chat, text, agent=agent, own=own):
                progress = line.get("progress")
                if isinstance(progress, dict) and progress.get("type") == "tool" and progress.get("tool"):
                    if progress["tool"] not in tools:
                        tools.append(str(progress["tool"]))
                if "reply" in line:
                    reply = NO_REPLY if line.get("silent") else str(line.get("reply") or "")
                elif "error" in line:
                    error = str(line["error"])
                elif line.get("stopped"):
                    error = "stopped"

        await (asyncio.wait_for(consume(), timeout) if timeout else consume())
        if error:
            raise AutomationError(error)
        return reply, tools

    async def post(self, chat: str, text: str, *, agent: str | None = None, agent_name: str | None = None) -> bool:
        if not chat or not text.strip():
            return False
        return await self.h.deliver(AssistantMessage(chat=chat, text=text, agent=agent, agent_name=agent_name))

    async def post_with_retry(self, chat: str, text: str, *, attempts: int = 12, delay: float = 5.0,
                              **kw: Any) -> bool:
        for attempt in range(attempts):
            if await self.post(chat, text, **kw):
                return True
            if attempt + 1 < attempts:
                await asyncio.sleep(delay)
        return False

    async def complete(self, system: str, user: str, *, lane: str = "fast", max_tokens: int = 400,
                       timeout: float = 30.0) -> str:
        llm = self.h.components.get("llm")
        if llm is None:
            raise AutomationError("the model is not available")
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return await asyncio.wait_for(llm.complete(messages, lane=lane, max_tokens=max_tokens), timeout)


def retryable(error: BaseException) -> bool:
    """Restart-type failures worth trying again (agent not ready, network), not model refusals."""
    text = str(error).lower()
    return isinstance(error, (TimeoutError, ConnectionError)) or any(
        w in text for w in ("not running", "not reachable", "isn't running", "lost this conversation", "restart"))


def monotonic() -> float:
    return time.monotonic()


Ticker = Callable[[], Any]
