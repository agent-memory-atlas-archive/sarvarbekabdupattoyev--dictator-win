"""Exact-time reminders: timers.json (port of ChatTimers.swift, study 06 §5.2).

Nothing runs when a timer rings: the stored message is posted to the chat on time to the second.
"""
from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import AutomationError, ListStore, Runner, iso, now, parse_iso

MAX_SECONDS = 86_400
MAX_PENDING = 50
RETRY_EVERY = 5.0
RETRY_FOR = 10 * 60.0
TURN_GRACE = 30.0


@dataclass
class ChatTimer:
    id: int
    chat: str
    message: str
    due: str
    created: str

    @property
    def due_at(self) -> dt.datetime:
        return parse_iso(self.due) or now()

    def json(self) -> dict[str, Any]:
        left = max(0, int((self.due_at - now()).total_seconds()))
        return {"id": self.id, "message": self.message, "due": self.due, "seconds_left": left}


class ChatTimers:
    def __init__(self, path: Path | None, runner: Runner):
        self.store = ListStore(path, ChatTimer)
        self.runner = runner
        self._handles: dict[int, asyncio.TimerHandle] = {}
        self._ringing: set[int] = set()
        self.turn_started: dict[str, dt.datetime] = {}   # chat -> when the user's current message arrived

    def pending(self, chat: str | None = None) -> list[ChatTimer]:
        return [t for t in self.store.items if chat is None or t.chat == chat]

    def note_user_message(self, chat: str, at: dt.datetime | None = None) -> None:
        """Optional: the turns pipeline may tell when a user message arrived, so timers count from it."""
        self.turn_started[chat] = at or now()

    def set(self, chat: str | None, seconds: int | None, message: str) -> ChatTimer:
        if not chat:
            raise AutomationError("there is no chat to post the timer to")
        if seconds is None or not 1 <= seconds <= MAX_SECONDS:
            raise AutomationError(f"seconds must be 1 to {MAX_SECONDS}")
        text = (message or "").strip()
        if not text:
            raise AutomationError("message is required")
        start = now()
        began = self.turn_started.get(chat)
        if began is not None and 0 <= (start - began).total_seconds() <= TURN_GRACE:
            start = began
        with self.store.lock:
            if len(self.store.items) >= MAX_PENDING:
                raise AutomationError(f"there are already {MAX_PENDING} timers; cancel one first")
            timer = ChatTimer(id=self.store.next_id(), chat=chat, message=text[:4000],
                              due=iso(start + dt.timedelta(seconds=seconds)) or "", created=iso(now()) or "")
            self.store.items.append(timer)
            self.store.save()
        self._arm(timer)
        self.runner.log("timers", f"#{timer.id} set for {seconds}s in {chat}")
        return timer

    def cancel(self, timer_id: int, chat: str | None = None) -> bool:
        timer = self.store.find(timer_id)
        if timer is None or (chat is not None and timer.chat != chat):
            return False
        self.store.remove(timer_id)
        handle = self._handles.pop(timer_id, None)
        if handle:
            handle.cancel()
        return True

    # --- ringing ---
    def _arm(self, timer: ChatTimer) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # start() arms everything once the loop runs
        old = self._handles.pop(timer.id, None)
        if old:
            old.cancel()
        delay = max(0.0, (timer.due_at - now()).total_seconds())
        self._handles[timer.id] = loop.call_later(delay, lambda: asyncio.ensure_future(self._ring(timer.id)))

    def start(self) -> None:
        for timer in list(self.store.items):
            self._arm(timer)

    def stop(self) -> None:
        for handle in self._handles.values():
            handle.cancel()
        self._handles.clear()

    def tick(self) -> None:
        """Safety net in case a handle was lost (sleep/resume): ring anything overdue."""
        for timer in list(self.store.items):
            if timer.due_at <= now() and timer.id not in self._ringing and timer.id not in self._handles:
                asyncio.ensure_future(self._ring(timer.id))

    async def _ring(self, timer_id: int) -> None:
        self._handles.pop(timer_id, None)
        timer = self.store.find(timer_id)
        if timer is None or timer_id in self._ringing:
            return
        self._ringing.add(timer_id)
        try:
            delivered = await self.runner.post_with_retry(timer.chat, timer.message,
                                                          attempts=int(RETRY_FOR / RETRY_EVERY), delay=RETRY_EVERY)
            if not delivered:
                self.runner.log("timers", f"#{timer_id} couldn't be delivered for 10 minutes; dropped")
            self.store.remove(timer_id)
        finally:
            self._ringing.discard(timer_id)
