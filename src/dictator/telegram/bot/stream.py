"""A streamed answer in the owner DM (port of TelegramBotStream.swift, study 04 §8 and §11).

The first message goes out once there are >= 40 characters or 0.6 s after the first letter; edits at most every
1.2 s and only when the text changed; an overflowing message is sealed at a split point and the answer continues in
a new one. Until text arrives a "Thinking" draft (rich -> plain -> real message) shows the agent's steps. The final
answer replaces what streamed. Every method holds one lock, so the tick task and the turn events never interleave.
"""
from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from . import fmt
from .api import APIError, BotAPI
from .fmt import LIMIT, Formatted

FIRST_DELAY = 0.6
FIRST_LENGTH = 40
EDIT_INTERVAL = 1.2
TICK = 0.3
RETRIES = 2
LONGEST_WAIT = 30.0
DRAFT_REFRESH = 20.0


@dataclass
class Posted:
    id: int
    source: str | None
    shown: Formatted


class ReplyStream:
    def __init__(self, api: BotAPI, chat: int, *, log: Callable[[str], None] = lambda m: None,
                 now: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep, limit: int = LIMIT,
                 thinking: bool = False, rich: bool = False, allowed: Callable[[], bool] = lambda: True,
                 texts: dict[str, str] | None = None):
        self.api = api
        self.chat = chat
        self.log = log
        self.now = now
        self.sleep = sleep
        self.limit = limit
        self.allowed = allowed
        self.thinking = thinking
        self.rich = rich
        t = texts or {}
        self.title = t.get("thinking", "Thinking…")
        self.draft_title = t.get("thinking_draft", "Thinking")
        self.empty_reply = t.get("no_reply", "(no reply)")
        self.draft_id = random.randint(1, 2**31 - 1)
        self.drafts = "rich"          # rich | plain | off
        self.steps: list[str] = []
        self._draft_steps: list[str] | None = None
        self._last_draft: float | None = None
        self.phase = "streaming"      # streaming | halted | done
        self.messages: list[Posted] = []
        self.sealed = 0
        self.pending = ""
        self._first_text: float | None = None
        self._last_write: float | None = None
        self._hold_until: float | None = None
        self.lock = asyncio.Lock()

    @property
    def live(self) -> Posted | None:
        return self.messages[-1] if self.sealed < len(self.messages) else None

    # --- input ---
    async def append(self, delta: str) -> None:
        async with self.lock:
            if self.phase == "done" or not delta:
                return
            self.pending += delta
            if self._first_text is None and delta.strip():
                self._first_text = self.now()
            await self._pump()

    async def note(self, step: str) -> None:
        async with self.lock:
            line = step.replace("\n", " ").strip()
            if self.phase != "streaming" or not line or (self.steps and self.steps[-1] == line):
                return
            self.steps.append(line[:120])
            del self.steps[:-fmt.SHOWN_STEPS]
            await self._pump()

    async def pump(self) -> None:
        async with self.lock:
            await self._pump()

    @property
    def _is_thinking(self) -> bool:
        return self.thinking and (not self.messages or (len(self.messages) == 1 and self.messages[0].source is None))

    async def _pump(self) -> None:
        if self.phase != "streaming":
            return
        moment = self.now()
        if self._hold_until is not None and moment < self._hold_until:
            return
        body = self.pending.lstrip()
        text = body.strip()
        early = (all(m.source is None for m in self.messages) and fmt.char_count(text) < FIRST_LENGTH
                 and (self._first_text is None or moment - self._first_text < FIRST_DELAY))
        if self._is_thinking and (not text or early):
            await self._think(moment)
            return
        if self._last_write is not None and moment - self._last_write < EDIT_INTERVAL:
            return
        piece = fmt.markdown_cut(body, self.limit)
        if piece is not None:
            live = self.live
            writes = live is None or live.source != piece[0]
            if writes and not await self._show_md(piece[0]):
                return
            self.sealed = len(self.messages)
            self.pending = piece[1]
            if not writes:
                await self._pump()
            return
        live = self.live
        if not text or (live is not None and text == live.source) or early:
            return
        await self._show_md(text)

    async def _think(self, moment: float) -> None:
        if self.drafts != "off":
            if self._last_draft is not None and moment - self._last_draft < (
                    DRAFT_REFRESH if self._draft_steps == self.steps else EDIT_INTERVAL):
                return
            if not self.allowed():
                self.phase = "done"
                return
            self._last_draft = moment
            while self.drafts != "off":
                try:
                    if self.drafts == "rich":
                        await self.api.send_rich_message_draft(self.chat, self.draft_id,
                                                               fmt.thinking_blocks(self.steps, self.draft_title))
                    else:
                        await self.api.send_message_draft(self.chat, self.draft_id,
                                                          fmt.thinking_message(self.steps, self.draft_title))
                    self._draft_steps = list(self.steps)
                    return
                except APIError as e:
                    if e.retry_after is not None:
                        self._last_draft = moment + e.retry_after
                        return
                    if e.kind in ("network", "server", "conflict", "cancelled"):
                        return
                    nxt = "plain" if self.drafts == "rich" else "off"
                    self.log(f"couldn't show the thinking {'rich draft' if self.drafts == 'rich' else 'draft'}; "
                             f"it shows as {'a plain draft' if nxt == 'plain' else 'a message'} instead: {e}")
                    self.drafts = nxt
        if self._last_write is not None and moment - self._last_write < EDIT_INTERVAL:
            return
        content = fmt.thinking_message(self.steps, self.title)
        live = self.live
        if live is not None and live.shown == content:
            return
        await self._show(content, None)

    # --- output ---
    async def finish(self, reply: str) -> None:
        async with self.lock:
            if (self.rich and self.phase != "done" and fmt.wants_rich(reply, self.limit)
                    and (markdown := fmt.rich_markdown(reply)) is not None and await self._send_rich(markdown)):
                return
            parts = self.parts(reply, self.limit)
            await self._settle(parts or [Formatted(self.empty_reply)])

    async def stop(self, note: str) -> None:
        async with self.lock:
            text = self.pending.strip()
            kept = [m.shown for m in self.messages[:self.sealed] if m.source is not None]
            ending = fmt.Builder()
            if text:
                ending.append(fmt.render(text))
                ending.append("\n\n")
            ending.append(note)
            await self._settle(kept + ending.formatted.split(self.limit))

    def drop(self) -> None:
        self.phase = "done"

    @staticmethod
    def parts(reply: str, limit: int = LIMIT) -> list[Formatted]:
        return fmt.render(reply.strip()).split(limit)

    async def _send_rich(self, markdown: str) -> bool:
        if not self.allowed():
            return False
        if self._hold_until is not None and self._hold_until > self.now():
            await self.sleep(min(self._hold_until - self.now(), LONGEST_WAIT))
            self._hold_until = None
        try:
            await self._retrying(lambda: self.api.send_rich_message(self.chat, markdown))
        except APIError as e:
            self.log(f"couldn't send the answer as a rich message; it goes as plain messages: {e}")
            return False
        self.phase = "done"
        for stale in self.messages:
            if not self.allowed():
                return True
            try:
                await self._retrying(lambda s=stale: self.api.delete_message(self.chat, s.id))
            except APIError as e:
                self.log(f"couldn't remove a streamed message the rich answer replaced: {e}")
        return True

    async def _show_md(self, text: str) -> bool:
        return await self._show(fmt.render(text), text)

    async def _show(self, content: Formatted, source: str | None) -> bool:
        if not self.allowed():
            self.phase = "done"
            return False
        moment = self.now()
        self._last_write = moment
        shown = content
        if fmt.u16(content.text) > self.limit:
            split = content.split(self.limit)
            shown = split[0] if split else content
        live = self.live
        try:
            if live is not None:
                await self.api.edit_message_text(self.chat, live.id, shown)
                live.source, live.shown = source, shown
            else:
                mid = await self.api.send_message(self.chat, shown)
                self.messages.append(Posted(mid, source, shown))
            return True
        except APIError as e:
            if e.retry_after is not None:
                self._hold_until = moment + e.retry_after
            elif e.kind in ("refused", "unauthorized"):
                self.phase = "halted"
            tail = "; the rest comes with the final answer" if self.phase == "halted" else ""
            self.log(f"couldn't update the streamed answer{tail}: {e}")
            return False

    async def _settle(self, parts: list[Formatted]) -> None:
        if self.phase == "done":
            return
        self.phase = "done"
        if not self.allowed():
            return
        if self._hold_until is not None and self._hold_until > self.now():
            await self.sleep(min(self._hold_until - self.now(), LONGEST_WAIT))
        shared = min(len(parts), len(self.messages))
        index = 0
        while index < shared:
            if self.messages[index].shown != parts[index]:
                if not self.allowed():
                    return
                try:
                    await self._retrying(lambda i=index: self.api.edit_message_text(
                        self.chat, self.messages[i].id, parts[i]))
                except APIError:
                    break
                self.messages[index].shown = parts[index]
            index += 1
        start = index + 1 if index < shared else index
        for stale in self.messages[min(len(self.messages), start):]:
            if not self.allowed():
                return
            try:
                await self._retrying(lambda s=stale: self.api.delete_message(self.chat, s.id))
            except APIError as e:
                self.log(f"couldn't remove a streamed message the final answer replaced: {e}")
        for part in parts[index:]:
            if not self.allowed():
                return
            try:
                await self._retrying(lambda p=part: self.api.send_message(self.chat, p))
            except APIError as e:
                self.log(f"couldn't send a message: {e}")
                return

    async def _retrying(self, call: Callable[[], Awaitable[Any]]) -> Any:
        attempt = 0
        while True:
            try:
                return await call()
            except APIError as e:
                if e.retry_after is not None and attempt < RETRIES:
                    attempt += 1
                    await self.sleep(min(e.retry_after, LONGEST_WAIT))
                    continue
                raise
