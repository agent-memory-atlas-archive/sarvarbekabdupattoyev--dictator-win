"""Thread bridge: the harness runs on its asyncio thread, Qt on the main thread.

- `Bridge` re-emits harness events (status, journal lines) as Qt signals (queued to the UI thread).
- `run_async(coro, on_done)` runs a coroutine on the harness loop and calls `on_done(result_or_exc)` on the UI thread.
- `UiCall` lets async code ask the UI thread a question and await the answer (approval dialogs).
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from ..core.harness import Harness, Status
from ..core.journal import Journal


class Bridge(QObject):
    status_changed = Signal(object)        # Status
    journal_line = Signal(str)
    _call = Signal(object)                 # callable to run on the UI thread

    def __init__(self, harness: Harness):
        super().__init__()
        self.h = harness
        self._call.connect(self._run_call)
        harness.on_status(lambda st: self.status_changed.emit(_copy(st)))
        Journal.subscribe(self.journal_line.emit)

    @Slot(object)
    def _run_call(self, fn: Callable[[], None]) -> None:
        fn()

    def ui(self, fn: Callable[[], None]) -> None:
        """Run fn on the UI thread (safe from any thread)."""
        self._call.emit(fn)

    def run_async(self, coro: Coroutine[Any, Any, Any], on_done: Callable[[Any], None] | None = None) -> None:
        """Never raises into the Qt slot that called it: with the harness loop down (starting up, quitting) the
        coroutine is dropped and on_done gets the error instead."""
        try:
            fut = self.h.submit(coro)
        except RuntimeError as e:
            coro.close()
            self.h.log("ui", f"background call skipped: {e}")
            if on_done is not None:
                self.ui(lambda error=e: on_done(error))
            return
        if on_done is not None:
            def done(f) -> None:
                try:
                    result = f.result()
                except BaseException as e:  # noqa: BLE001 - delivered to the UI as a value
                    result = e
                self.ui(lambda: on_done(result))
            fut.add_done_callback(done)

    async def ask_ui(self, fn: Callable[[Callable[[Any], None]], None]) -> Any:
        """From the harness loop: run fn(reply) on the UI thread; await the value passed to reply()."""
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()

        def reply(value: Any) -> None:
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(value))

        self.ui(lambda: fn(reply))
        return await fut


def _copy(st: Status) -> Status:
    return Status(phase=st.phase, detail=st.detail, progress=st.progress, agent_version=st.agent_version,
                  extra=dict(st.extra))
