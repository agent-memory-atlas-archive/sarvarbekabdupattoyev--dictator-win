"""Long-term memory about the user (study 06 §4).

`install(harness)` registers `harness.components["memory"]`, a `MemoryManager` that implements
`contracts.MemoryProvider` for the turns pipeline (card / context / record_turn) and the UI API
(list / forget / clear / settings). Three layers, kept apart:
  store.UserMemory   memory.json — facts and turns, authoritative
  index.MemoryIndex  memory-vectors.json — embeddings via harness.components["llm"], optional
  deep.DeepMemory    Hindsight client, optional (harness.components["deep_memory_url"])
"""
from __future__ import annotations

import asyncio
import time
from functools import partial
from typing import Any

from .deep import SYNC_EVERY, DeepMemory, DeepMemoryError, retains
from .index import MemoryIndex, resolve_model
from .store import KINDS, MemoryError_, MemoryItem, UserMemory

__all__ = ["MemoryManager", "install", "KINDS", "MemoryError_", "MemoryItem", "DeepMemoryError"]

REVIEW_CHECK_EVERY = 10 * 60.0
REVIEW_TIMEOUT = 600.0

CARD_HEADER = ("[What you remember about the user, from the memory on their PC shared by all chats and agents. Use it "
               "naturally and don't recite it; it can be out of date, so check anything that changes with a Telegram "
               "action; save new details with mcp__memory__remember:\n")


class MemoryManager:
    """contracts.MemoryProvider + the memory API used by tools, commands and the UI."""

    def __init__(self, harness: Any):
        self.harness = harness
        paths = harness.paths
        log = partial(harness.log, "memory")
        self.store = UserMemory(paths.state_file("memory.json"), log=log)
        self.index = MemoryIndex(paths.state_file("memory-vectors.json"),
                                 llm=lambda: harness.components.get("llm"), model=self._embedding_model(), log=log)
        self.store.index = self.index
        self.deep = DeepMemory(paths.state_file("deep-memory.json"), endpoint=self._deep_url,
                               redact=harness.journal.redact, log=log)
        self.store.on_change.append(self._on_change)
        self._tasks: list[asyncio.Task] = []
        self._reviewing: asyncio.Lock | None = None

    # --- configuration ---
    def _embedding_model(self) -> str | None:
        cfg = self.harness.config
        return resolve_model(cfg.embeddingModel, cfg.provider)

    def _deep_url(self) -> str | None:
        value = self.harness.components.get("deep_memory_url")
        return value() if callable(value) else value

    def _on_change(self) -> None:
        self.deep.schedule_sync(self.store)

    # --- contracts.MemoryProvider ---
    def card(self) -> str:
        """Memory card lines (the turns pipeline adds the bracket header), '' when empty."""
        return self.store.card() or ""

    def card_note(self) -> str:
        """The card with upstream's full header, for prompts this package builds itself."""
        card = self.store.card()
        return f"{CARD_HEADER}{card}\n]" if card else ""

    async def context(self, chat: str, text: str, *, deadline: float = 1.5) -> str:
        """Related memory lines for this message (the turns pipeline adds the header), within `deadline` s."""
        deep = None
        if self.deep.active and self.deep.state.bankReady:
            deep = self.deep.context_lines
        try:
            lines = await asyncio.wait_for(
                self.store.context_lines(text, chat, deep=deep,
                                         deep_wait=min(self.deep.context_wait, max(0.0, deadline - 0.15)),
                                         local_wait=max(0.05, deadline - 0.15)),
                timeout=deadline)
        except TimeoutError:
            return ""
        except Exception as e:  # never break a turn over memory
            self.harness.log("memory", f"context failed: {e!r}")
            return ""
        return "\n".join(lines)

    async def record_turn(self, chat: str, user_text: str, reply: str) -> None:
        if self.store.record(chat, user_text, reply) is not None and retains(chat):
            self.deep.schedule_sync(self.store)

    # --- UI / tools API ---
    def list(self, kind: str | None = None) -> list[dict[str, Any]]:
        return [i.json() for i in self.store.items if kind is None or i.kind == kind]

    def remember(self, text: str, kind: str = "fact", source: str = "chat") -> MemoryItem:
        return self.store.remember(text, kind, source)

    def update(self, item_id: int, text: str | None = None, kind: str | None = None) -> MemoryItem:
        return self.store.update(item_id, text, kind)

    def forget(self, item_id: int) -> bool:
        return self.store.forget(item_id)

    async def clear(self, *, deep: bool = True) -> None:
        self.store.clear()
        self.index.prune([])
        if deep and self.deep.configured:
            try:
                await self.deep.clear()
            except DeepMemoryError as e:
                self.harness.log("memory", f"deep memory couldn't be cleared: {e}")

    def settings(self) -> dict[str, Any]:
        return {"embedding_model": self.harness.config.embeddingModel, "semantic": self.index.enabled,
                "model_in_use": self.index.model, "vectors": self.index.count,
                "deep_configured": self.deep.configured, "deep_paused": self.deep.state.paused,
                "items": len(self.store.items), "turns": len(self.store.turns),
                "last_review": self.store.last_reflection.isoformat() if self.store.last_reflection else None}

    def set_settings(self, *, embedding_model: str | None = None, deep_paused: bool | None = None) -> dict[str, Any]:
        if embedding_model is not None:
            self.harness.config_store.set(embeddingModel=embedding_model.strip())
            self.index.set_model(self._embedding_model())
            self.store.index = self.index
            self.index.warm([i.text for i in self.store.items])
        if deep_paused is not None:
            self.deep.set_paused(deep_paused)
        return self.settings()

    async def deep_status(self) -> dict[str, Any]:
        out = await self.deep.status(self.store)
        local = self.harness.components.get("deep_memory_local")
        if local is not None:
            out["local"] = local.info()
        return out

    # --- daily review ---
    async def review(self, *, force: bool = True) -> int:
        """Run the memory review as a detached agent turn and apply its JSON operations."""
        turns = self.harness.turns
        if turns is None:
            raise MemoryError_("the agent isn't running, so the memory review can't run now")
        if not force and not self.store.due_for_reflection:
            return 0
        if self._reviewing is None:
            self._reviewing = asyncio.Lock()
        async with self._reviewing:
            key = f"memory-review-{int(time.time())}"
            reply = await asyncio.wait_for(turns.run_detached(key, self.store.reflection_prompt()),
                                           timeout=REVIEW_TIMEOUT)
            return self.store.apply_reflection(reply or "")

    # --- background ---
    async def start(self) -> None:
        texts = [i.text for i in self.store.items]
        from .store import turn_text
        texts += [turn_text(t) for t in self.store.turns]
        self.index.prune(texts)
        self.index.warm(texts)
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(self._review_loop()), loop.create_task(self._deep_loop())]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        self.store.flush()
        self.index.flush()

    def _ready(self) -> bool:
        return self.harness.turns is not None and self.harness.status.phase == "ready"

    async def _review_loop(self) -> None:
        while True:
            await asyncio.sleep(REVIEW_CHECK_EVERY)
            if self._ready() and self.store.due_for_reflection:
                try:
                    await self.review(force=False)
                except Exception as e:
                    self.harness.log("memory", f"daily review failed: {e!r}")

    async def _deep_loop(self) -> None:
        while True:
            await asyncio.sleep(SYNC_EVERY)
            self.deep.schedule_sync(self.store)


def install(harness: Any) -> MemoryManager:
    manager = MemoryManager(harness)
    harness.components["memory"] = manager
    harness.on_startup(manager.start)
    harness.on_shutdown(manager.stop)
    # Deep memory on this PC (Hindsight run by Dictator) unless something else already provides the endpoint.
    from .local_hindsight import LocalHindsight

    local = LocalHindsight(harness)
    harness.components["deep_memory_local"] = local
    harness.components.setdefault("deep_memory_url", local.url)
    harness.on_startup(local.startup)
    harness.on_shutdown(local.stop)
    return manager
