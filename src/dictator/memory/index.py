"""memory-vectors.json: embeddings of memory items and turns (port of MemoryIndex.swift).

Vectors come from `harness.components["llm"].embed` (the proxy's OpenAI-compatible /embeddings with the user's
provider and key). Any failure turns semantic search off for 60 s and recall falls back to keywords.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..contracts import LLMUnavailable
from ..core.jsonstore import atomic_write_json, load_json

BATCH_SIZE = 32
MAX_PER_SEARCH = 128
WARM_LIMIT = 2000
COOLDOWN = 60.0
SAVE_DELAY = 2.0

DEFAULT_MODELS = {"openrouter": "nvidia/nemotron-3.5-embed-8b:free", "openai": "text-embedding-3-small",
                  "ollama": "nomic-embed-text"}


def prefixes(model: str) -> tuple[str, str]:
    name = model.lower()
    if "qwen3-embedding" in name:
        return ("Instruct: Given a question about the user, retrieve notes and past conversations that answer it\n"
                "Query: ", "")
    if "nomic-embed" in name:
        return ("search_query: ", "search_document: ")
    if "nemotron" in name or "e5-" in name or "/e5" in name:
        return ("query: ", "passage: ")
    return ("", "")


def default_model(provider: str) -> str | None:
    return DEFAULT_MODELS.get(provider)


def resolve_model(setting: str, provider: str) -> str | None:
    """config.embeddingModel: '' = provider default, 'off' = disabled. None = no embeddings."""
    setting = (setting or "").strip()
    if setting.lower() == "off":
        return None
    return setting or default_model(provider)


def key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).digest()[:12].hex()


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    left = math.sqrt(sum(x * x for x in a))
    right = math.sqrt(sum(y * y for y in b))
    return dot / (left * right) if left > 0 and right > 0 else 0.0


class MemoryIndex:
    def __init__(self, path: Path | None, *, llm: Callable[[], Any] = lambda: None, model: str | None = None,
                 log: Callable[[str], None] = lambda _m: None):
        self.path = path
        self._llm = llm
        self._log = log
        self._lock = threading.Lock()
        self._model = ""
        self._vectors: dict[str, list[float]] = {}
        self._last_failure: float | None = None
        self._failure_logged = False
        self._save_handle: asyncio.TimerHandle | None = None
        self._warm_tasks: set[asyncio.Task] = set()
        self.writes = 0
        if path is not None:
            raw = load_json(path, dict)
            if isinstance(raw, dict) and isinstance(raw.get("vectors"), dict):
                self._model = str(raw.get("model", ""))
                self._vectors = {k: v for k, v in raw["vectors"].items() if isinstance(v, list)}
        self.set_model(model)

    # --- configuration ---
    @property
    def model(self) -> str | None:
        return self._model or None

    def set_model(self, model: str | None) -> None:
        with self._lock:
            if model is None:
                self._enabled = False
            else:
                self._enabled = True
                if model != self._model:
                    self._model = model
                    self._vectors = {}
            self._last_failure = None

    @property
    def enabled(self) -> bool:
        return self._enabled and self._llm() is not None

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._vectors)

    @property
    def cooling_down(self) -> bool:
        with self._lock:
            return self._last_failure is not None and time.monotonic() - self._last_failure < COOLDOWN

    # --- vectors ---
    async def _vectors_for(self, texts: list[str], limit: int) -> dict[str, list[float]] | None:
        llm = self._llm()
        if not self._enabled or llm is None or self.cooling_down:
            return None
        found: dict[str, list[float]] = {}
        missing: list[str] = []
        with self._lock:
            for text in dict.fromkeys(texts):
                vector = self._vectors.get(key(text))
                if vector is not None:
                    found[text] = vector
                else:
                    missing.append(text)
        pending = missing[:limit]
        added = False
        for start in range(0, len(pending), BATCH_SIZE):
            chunk = pending[start:start + BATCH_SIZE]
            try:
                vectors = await llm.embed(chunk, model=self._model or None)
                if len(vectors) != len(chunk) or not all(vectors):
                    raise LLMUnavailable(f"embeddings returned {len(vectors)} of {len(chunk)} vectors")
            except Exception as e:  # LLMUnavailable, network, provider errors
                with self._lock:
                    self._last_failure = time.monotonic()
                    log = not self._failure_logged
                    self._failure_logged = True
                if log:
                    self._log(f"semantic search is off for now, using keywords: {e}")
                if added:
                    self._schedule_save()
                return found or None
            with self._lock:
                for text, vector in zip(chunk, vectors, strict=True):
                    vec = [float(x) for x in vector]
                    self._vectors[key(text)] = vec
                    found[text] = vec
                self._failure_logged = False
            added = True
        if added:
            self._schedule_save()
        return found

    async def similarities(self, query: str, texts: list[str]) -> list[float] | None:
        if not query.strip() or not self.enabled:
            return None
        qp, dp = prefixes(self._model)
        target = qp + query
        documents = [dp + t for t in texts]
        found = await self._vectors_for([target] + documents, MAX_PER_SEARCH)
        if not found or target not in found:
            return None
        vector = found[target]
        return [cosine(vector, found[d]) if d in found else 0.0 for d in documents]

    def warm(self, texts: list[str]) -> None:
        """Embed texts in the background (no-op without a running loop or embeddings)."""
        if not self.enabled or not texts:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        _qp, dp = prefixes(self._model)
        task = loop.create_task(self._vectors_for([dp + t for t in texts], WARM_LIMIT))
        self._warm_tasks.add(task)
        task.add_done_callback(self._warm_tasks.discard)

    async def wait_for_warm_up(self) -> None:
        if self._warm_tasks:
            await asyncio.gather(*list(self._warm_tasks), return_exceptions=True)

    def prune(self, keeping: list[str]) -> None:
        _qp, dp = prefixes(self._model)
        keys = {key(dp + t) for t in keeping}
        with self._lock:
            before = len(self._vectors)
            self._vectors = {k: v for k, v in self._vectors.items() if k in keys}
            changed = len(self._vectors) != before
        if changed:
            self._schedule_save()

    # --- persistence ---
    def _schedule_save(self) -> None:
        if self.path is None or self._save_handle is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.flush()
            return
        self._save_handle = loop.call_later(SAVE_DELAY, self.flush)

    def flush(self) -> None:
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
        if self.path is None:
            return
        with self._lock:
            snapshot = {"model": self._model, "vectors": dict(self._vectors)}
        atomic_write_json(self.path, snapshot, sort_keys=False)
        self.writes += 1
