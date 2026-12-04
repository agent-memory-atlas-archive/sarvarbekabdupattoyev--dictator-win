"""Confirmations: one question, several desks, first answer wins (port of the Mac alert + bot race).

Order (upstream "approval order"): remembered answer (not in Lockdown for allows) -> every desk
that can show it, concurrently -> timeout = declined.
"""
from __future__ import annotations

import asyncio
import itertools
import time
from pathlib import Path

from ..contracts import ApprovalDesk, ConfirmRequest, ConfirmResult
from .jsonstore import JsonStore

_ids = itertools.count(1)


class RememberedAnswers:
    """remembered-answers.json: {key: {"answer": "approved"|"declined", "at": epoch}}."""

    def __init__(self, path: Path):
        self.store = JsonStore(path, dict)

    def get(self, key: str) -> str | None:
        entry = self.store.value.get(key)
        return entry.get("answer") if isinstance(entry, dict) else None

    def remember(self, key: str, answer: str) -> None:
        self.store.update(lambda d: d.__setitem__(key, {"answer": answer, "at": int(time.time())}))

    def forget(self, key: str) -> None:
        self.store.update(lambda d: d.pop(key, None) and None)

    def all(self) -> dict[str, dict]:
        return dict(self.store.value)


class ApprovalCenter:
    def __init__(self, remembered: RememberedAnswers, lockdown: callable = lambda: False,
                 bypass: callable = lambda: False, log: callable = lambda message: None):
        self.remembered = remembered
        self._lockdown = lockdown
        self._bypass = bypass
        self._log = log
        self.desks: list[ApprovalDesk] = []

    def _bypass_on(self, chat: str | None = None) -> bool:
        """Bypass for the chat that caused the request (its own setting, else the global one)."""
        try:
            try:
                on = self._bypass(chat)
            except TypeError:                    # a bypass callable without the chat argument (global only)
                on = self._bypass()
            return bool(on) and not self._lockdown()
        except Exception:  # noqa: BLE001 - when in doubt, ask
            return False

    def add_desk(self, desk: ApprovalDesk) -> None:
        self.desks.append(desk)

    def remove_desk(self, desk: ApprovalDesk) -> None:
        if desk in self.desks:
            self.desks.remove(desk)

    async def confirm(self, request: ConfirmRequest) -> ConfirmResult:
        request.id = request.id or f"c{next(_ids)}"
        key = request.remember_key()
        remembered = self.remembered.get(key) if request.allow_always else None
        if remembered == "declined" or (remembered == "approved" and not self._lockdown()):
            return ConfirmResult(answer=remembered, always=True, answered_by="remembered")  # type: ignore[arg-type]
        if self._bypass_on(request.chat):        # a remembered "never" still wins
            where = f" in chat {request.chat}" if request.chat else ""
            self._log(f"approved without asking ({request.kind}){where}: {request.title[:160]}")
            return ConfirmResult(answer="approved", answered_by="bypass")

        desks = [d for d in self.desks if request.remote_ok or getattr(d, "name", "") != "bot"
                 or getattr(d, "accepts", lambda _r: False)(request)]
        if not desks:
            return ConfirmResult(answer="declined", answered_by="no-desk")

        tasks = {asyncio.ensure_future(d.ask(request)): d for d in desks}
        result = ConfirmResult(answer="expired", answered_by="timeout")
        deadline = asyncio.get_running_loop().time() + request.lifetime
        pending = set(tasks)
        try:
            while pending:
                timeout = deadline - asyncio.get_running_loop().time()
                if timeout <= 0:
                    break
                done, pending = await asyncio.wait(pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.cancelled() or t.exception() is not None:
                        continue
                    answer = t.result()
                    if answer is not None:
                        result = answer
                        pending = set()
                        break
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
        for desk in desks:
            try:
                await desk.resolved(request, result)
            except Exception:
                pass
        if result.always and result.answer in ("approved", "declined") and request.allow_always:
            if not (result.answer == "approved" and self._lockdown()):
                self.remembered.remember(key, result.answer)
        return result

    async def approved(self, request: ConfirmRequest) -> bool:
        return (await self.confirm(request)).answer == "approved"
