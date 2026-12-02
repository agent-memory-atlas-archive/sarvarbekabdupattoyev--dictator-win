"""Long-poll job queues served to the guest (/harness/widgets/next|result, /harness/guardian/next|result).

`VMJobQueue` implements `contracts.VMJobs`: the host queues a job, the guest's `harness_widgets.py` picks it
up with `GET next?wait=N` (204 when nothing came), runs it and `POST result {"id","ok","result"|"error"}`.
Job JSON sent to the guest: {"id", "action", "params"}.
"""
from __future__ import annotations

import asyncio
import itertools
import time
from collections import deque
from typing import Any

MAX_WAIT = 55.0
DEFAULT_WAIT = 25.0


class VMJobQueue:
    def __init__(self, name: str = "widgets"):
        self.name = name
        self._ids = itertools.count(1)
        self._queue: deque[dict[str, Any]] = deque()
        self._waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._ready: asyncio.Event | None = None
        self.last_poll = 0.0

    def _event(self) -> asyncio.Event:
        if self._ready is None:
            self._ready = asyncio.Event()
        return self._ready

    @property
    def polling(self) -> bool:
        """Has the guest asked for work in the last minute?"""
        return time.monotonic() - self.last_poll < 60

    async def run(self, action: str, args: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        job_id = f"{self.name[0]}{next(self._ids)}"
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[job_id] = future
        job = {"id": job_id, "action": action, "params": args}
        self._queue.append(job)
        self._event().set()
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            return {"ok": False, "error": f"the agent's computer didn't answer {action} in {int(timeout)}s"}
        finally:
            self._waiting.pop(job_id, None)
            try:
                self._queue.remove(job)
            except ValueError:
                pass

    async def next(self, wait: float = DEFAULT_WAIT) -> dict[str, Any] | None:
        self.last_poll = time.monotonic()
        wait = min(max(wait, 0.0), MAX_WAIT)
        deadline = time.monotonic() + wait
        while True:
            while self._queue:
                job = self._queue.popleft()
                if job["id"] in self._waiting:
                    return job
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            event = self._event()
            event.clear()
            try:
                await asyncio.wait_for(event.wait(), remaining)
            except TimeoutError:
                return None

    def complete(self, reply: dict[str, Any]) -> bool:
        job_id = reply.get("id")
        future = self._waiting.get(job_id) if isinstance(job_id, str) else None
        if future is None or future.done():
            return False
        out: dict[str, Any] = {"ok": reply.get("ok") is True}
        if out["ok"]:
            out["result"] = reply.get("result")
        else:
            out["error"] = str(reply.get("error") or "the job failed")
        future.set_result(out)
        return True

    def cancel_all(self) -> None:
        for future in self._waiting.values():
            if not future.done():
                future.set_result({"ok": False, "error": "the agent stopped"})
        self._queue.clear()
