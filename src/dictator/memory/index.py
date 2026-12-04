"""memory-vectors.bin: embeddings of memory items and turns (port of MemoryIndex.swift).

Vectors come from `harness.components["llm"].embed` (the proxy's OpenAI-compatible /embeddings with the user's
provider and key). Any failure turns semantic search off for 60 s and recall falls back to keywords.

Kept small and off the harness loop:
- Only documents (notes and conversation turns) are stored. Query vectors live in a small in-memory LRU and are
  never saved, so the file doesn't grow with every message.
- Vectors are kept unit-length as float32 (`array('f')`), so a cosine is one dot product (`math.sumprod`, ~30 ms
  for 1900 x 1536); a large comparison runs in slices of a few ms with the loop getting a turn in between.
- The file is binary: b"DMV1", a little-endian uint32 header length, a JSON header {"model", "dims", "keys"}, then
  len(keys) x dims little-endian float32. It is written from a snapshot on a worker thread (the loop only copies the
  dict). The old memory-vectors.json ({"model", "vectors": {key: [floats]}}) is read once, merged, and removed only
  after the new file was written.
- Vectors of notes and turns are dropped when the notes and turns are (UserMemory calls drop()), not only at startup.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import struct
import sys
import threading
import time
from array import array
from collections import Counter, OrderedDict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Callable

from ..contracts import LLMUnavailable
from ..core.jsonstore import atomic_write_bytes, load_json

BATCH_SIZE = 32
MAX_PER_SEARCH = 128
WARM_LIMIT = 2000
COOLDOWN = 60.0
SAVE_DELAY = 2.0
QUERY_CACHE = 64             # recent query vectors, RAM only
SLICE_WORK = 250_000         # multiply-adds per slice of a comparison (~2-3 ms) before the loop gets a turn
MAGIC = b"DMV1"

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


def unit(values: Sequence[float]) -> array:
    """`values` scaled to length 1, as float32 (all zeros when it has no length or isn't finite)."""
    raw = [float(x) for x in values]
    norm = math.sqrt(math.sumprod(raw, raw)) if raw else 0.0
    if not norm or not math.isfinite(norm):
        return array("f", bytes(4 * len(raw)))
    inv = 1.0 / norm
    return array("f", [x * inv for x in raw])


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not len(a):
        return 0.0
    left = math.sqrt(math.sumprod(a, a))
    right = math.sqrt(math.sumprod(b, b))
    return math.sumprod(a, b) / (left * right) if left > 0 and right > 0 else 0.0


def scores(query: list[float], vectors: Sequence[Sequence[float] | None]) -> list[float]:
    """Dot products of a unit query with unit document vectors (0 for a missing one or another size)."""
    n = len(query)
    return [math.sumprod(query, v) if v is not None and len(v) == n else 0.0 for v in vectors]


async def scores_in_slices(query: list[float], vectors: list[Sequence[float] | None]) -> list[float]:
    """`scores`, a slice of about SLICE_WORK multiply-adds at a time with a turn for the loop in between, so a big
    memory never holds the harness loop for long. (Not a worker thread: pure-Python work there holds the GIL for
    15-30 ms stretches on Windows, which stalls the loop just the same.)"""
    step = max(1, SLICE_WORK // max(1, len(query)))
    if len(vectors) <= step:
        return scores(query, vectors)
    out: list[float] = []
    for start in range(0, len(vectors), step):
        if start:
            await asyncio.sleep(0)
        out += scores(query, vectors[start:start + step])
    return out


def encode(model: str, items: list[tuple[str, array]]) -> bytes:
    """The vector file for these (key, vector) pairs; vectors of another size than most are left out."""
    dims = Counter(len(v) for _k, v in items).most_common(1)[0][0] if items else 0
    keep = [(k, v) for k, v in items if dims and len(v) == dims]
    header = json.dumps({"model": model, "dims": dims, "keys": [k for k, _v in keep]},
                        separators=(",", ":")).encode("utf-8")
    if sys.byteorder == "little":
        body = b"".join(v.tobytes() for _k, v in keep)
    else:
        flat = array("f")
        for _k, v in keep:
            flat.extend(v)
        flat.byteswap()
        body = flat.tobytes()
    return MAGIC + struct.pack("<I", len(header)) + header + body


def decode(data: bytes) -> tuple[str, dict[str, array]]:
    """(model, key -> vector) from a vector file; ValueError when it isn't one or is cut short."""
    if data[:4] != MAGIC or len(data) < 8:
        raise ValueError("not a vector file")
    (size,) = struct.unpack_from("<I", data, 4)
    if 8 + size > len(data):
        raise ValueError("the header is cut short")
    header = json.loads(data[8:8 + size].decode("utf-8"))
    model, dims, keys = header.get("model"), header.get("dims"), header.get("keys")
    if not isinstance(model, str) or not isinstance(dims, int) or dims < 0 or not isinstance(keys, list):
        raise ValueError("a broken header")
    body = memoryview(data)[8 + size:]
    if len(body) != len(keys) * dims * 4:
        raise ValueError(f"{len(body)} bytes of vectors where {len(keys) * dims * 4} were expected")
    if not dims:
        return model, {}
    flat = array("f")
    flat.frombytes(body)
    if sys.byteorder != "little":
        flat.byteswap()
    return model, {str(k): flat[i * dims:(i + 1) * dims] for i, k in enumerate(keys)}


class MemoryIndex:
    def __init__(self, path: Path | None, *, llm: Callable[[], Any] = lambda: None, model: str | None = None,
                 log: Callable[[str], None] = lambda _m: None):
        # memory-vectors.bin, and the memory-vectors.json of earlier versions next to it
        self.path = path.with_suffix(".bin") if path is not None else None
        self.legacy = path.with_suffix(".json") if path is not None else None
        self._llm = llm
        self._log = log
        self._lock = threading.Lock()
        self._model = ""
        self._dims = 0
        self._vectors: dict[str, array] = {}                       # key(prefixed document) -> unit vector
        self._queries: OrderedDict[str, array] = OrderedDict()      # key(prefixed query) -> unit vector, LRU
        self._last_failure: float | None = None
        self._failure_logged = False
        self._save_handle: asyncio.TimerHandle | None = None
        self._saving: set[asyncio.Future] = set()
        self._write_lock = threading.Lock()
        self._generation = 0          # snapshots taken
        self._written = 0             # the newest snapshot on disk
        self._migrate = False         # the old JSON file is still there: remove it once the new file is written
        self._warm_tasks: set[asyncio.Task] = set()
        self.writes = 0
        if self.path is not None:
            self._load()
        self.set_model(model)
        if self._migrate:
            try:
                self._schedule_save()
            except OSError as e:          # the old file stays until a write succeeds
                self._log(f"semantic search: couldn't write {self.path.name if self.path else ''} yet: {e}")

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
                    self._queries.clear()
                    self._dims = 0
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
    def _keep_locked(self, model: str, text: str, vector: array, document: bool, query: bool,
                     notes: list[str]) -> bool:
        """Store a fresh vector; True when a document vector was added (False when the model changed meanwhile, so
        the vector belongs to no one)."""
        if model != self._model:
            return False
        if self._dims and len(vector) != self._dims:
            # the model now answers in another size: the stored vectors can't be compared with new ones
            if self._vectors:
                notes.append(f"semantic search: the embeddings changed size ({self._dims} -> {len(vector)}), "
                             "starting the index over")
            self._vectors = {}
            self._queries.clear()
        self._dims = len(vector)
        k = key(text)
        if query:
            self._queries[k] = vector
            self._queries.move_to_end(k)
            while len(self._queries) > QUERY_CACHE:
                self._queries.popitem(last=False)
        if document:
            self._vectors[k] = vector
        return document

    async def _vectors_for(self, texts: list[str], limit: int, query: str | None = None) -> dict[str, array] | None:
        """Vectors for these documents (and the query, kept in RAM only), embedding up to `limit` missing ones."""
        llm = self._llm()
        if not self._enabled or llm is None or self.cooling_down:
            return None
        model = self._model
        documents = set(texts)
        found: dict[str, array] = {}
        missing: list[str] = []
        with self._lock:
            if query is not None:
                vector = self._queries.get(key(query))
                if vector is not None:
                    self._queries.move_to_end(key(query))
                    found[query] = vector
                elif (vector := self._vectors.get(key(query))) is not None:   # the same text as a document
                    found[query] = vector
                else:
                    missing.append(query)
            for text in dict.fromkeys(texts):
                vector = self._vectors.get(key(text))
                if vector is not None:
                    found[text] = vector
                elif text != query:
                    missing.append(text)
        pending = missing[:limit]
        added = False
        for start in range(0, len(pending), BATCH_SIZE):
            chunk = pending[start:start + BATCH_SIZE]
            try:
                raw = await llm.embed(chunk, model=model or None)
                if len(raw) != len(chunk) or not all(raw):
                    raise LLMUnavailable(f"embeddings returned {len(raw)} of {len(chunk)} vectors")
                vectors = [unit(v) for v in raw]
            except Exception as e:  # LLMUnavailable, network, provider errors, malformed vectors
                with self._lock:
                    self._last_failure = time.monotonic()
                    log = not self._failure_logged
                    self._failure_logged = True
                if log:
                    self._log(f"semantic search is off for now, using keywords: {e}")
                if added:
                    self._schedule_save()
                return found or None
            notes: list[str] = []
            with self._lock:
                for text, vector in zip(chunk, vectors, strict=True):
                    added |= self._keep_locked(model, text, vector, text in documents, text == query, notes)
                    found[text] = vector
                self._failure_logged = False
            for note in notes:
                self._log(note)
        if added:
            self._schedule_save()
        return found

    async def similarities(self, query: str, texts: list[str]) -> list[float] | None:
        if not query.strip() or not self.enabled:
            return None
        qp, dp = prefixes(self._model)
        target = qp + query
        documents = [dp + t for t in texts]
        found = await self._vectors_for(documents, MAX_PER_SEARCH, query=target)
        if not found or target not in found:
            return None
        return await scores_in_slices(found[target].tolist(), [found.get(d) for d in documents])

    def cached(self, texts: list[str]) -> dict[str, array]:
        """Vectors already known for these documents (no request is made); text -> unit vector."""
        if not self._model:
            return {}
        _qp, dp = prefixes(self._model)
        with self._lock:
            return {t: v for t in texts if (v := self._vectors.get(key(dp + t))) is not None}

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
        """Keep only the vectors of these documents."""
        _qp, dp = prefixes(self._model)
        keys = {key(dp + t) for t in keeping}
        with self._lock:
            before = len(self._vectors)
            self._vectors = {k: v for k, v in self._vectors.items() if k in keys}
            changed = len(self._vectors) != before
        if changed:
            self._schedule_save()

    def drop(self, texts: Iterable[str]) -> int:
        """Forget the vectors of these documents (notes and turns that are gone); how many there were."""
        _qp, dp = prefixes(self._model)
        with self._lock:
            removed = sum(1 for t in texts if self._vectors.pop(key(dp + t), None) is not None)
        if removed:
            self._schedule_save()
        return removed

    # --- persistence ---
    def _load(self) -> None:
        assert self.path is not None and self.legacy is not None
        current = self._read_current()
        old = self._read_legacy()
        if old is not None and current is not None and old[0] != current[0]:
            # two models: the file written last wins (the other one's vectors can't be compared with it)
            newer_old = _mtime(self.legacy) > _mtime(self.path)
            chosen = old if newer_old else current
        elif old is not None and current is not None:
            chosen = (current[0], {**old[1], **current[1]})      # same model: keys are content hashes, so merge
        else:
            chosen = current or old
        if chosen is not None:
            self._model, self._vectors = chosen
            self._dims = Counter(len(v) for v in self._vectors.values()).most_common(1)[0][0] if self._vectors else 0
            self._vectors = {k: v for k, v in self._vectors.items() if len(v) == self._dims}

    def _read_current(self) -> tuple[str, dict[str, array]] | None:
        assert self.path is not None
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as e:
            self._log(f"semantic search: couldn't read {self.path.name}: {e}")
            return None
        try:
            return decode(data)
        except (ValueError, struct.error) as e:
            aside = self.path.with_name(f"{self.path.stem}.unreadable-{time.strftime('%Y%m%d-%H%M%S')}"
                                        f"{self.path.suffix}")
            try:
                os.replace(self.path, aside)
            except OSError:
                pass
            self._log(f"semantic search: {self.path.name} was unreadable ({e}); set it aside as {aside.name}")
            return None

    def _read_legacy(self) -> tuple[str, dict[str, array]] | None:
        """memory-vectors.json of earlier versions (pretty JSON, raw vectors, query vectors mixed in)."""
        assert self.legacy is not None
        if not self.legacy.exists():
            return None
        self._migrate = True
        raw = load_json(self.legacy, dict)
        if not isinstance(raw, dict) or not isinstance(raw.get("vectors"), dict):
            return None
        vectors: dict[str, array] = {}
        for k, v in raw["vectors"].items():
            if isinstance(v, list) and v:
                try:
                    vectors[str(k)] = unit(v)
                except (TypeError, ValueError):
                    continue
        return str(raw.get("model", "")), vectors

    def _schedule_save(self) -> None:
        if self.path is None or self._save_handle is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.flush()
            return
        self._save_handle = loop.call_later(SAVE_DELAY, self._save_in_background)

    def _snapshot(self) -> tuple[str, list[tuple[str, array]], int]:
        with self._lock:
            self._generation += 1
            return self._model, list(self._vectors.items()), self._generation

    def _save_in_background(self) -> None:
        """On the loop: copy the dict, then encode and write on a worker thread."""
        self._save_handle = None
        task = asyncio.ensure_future(asyncio.to_thread(self._write, *self._snapshot()))
        self._saving.add(task)
        task.add_done_callback(self._saved)

    def _saved(self, task: asyncio.Future) -> None:
        self._saving.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self._log(f"semantic search: couldn't save the vectors: {error}")
        elif task.result():
            self._log_migrated()

    def _write(self, model: str, items: list[tuple[str, array]], generation: int) -> bool:
        """Write one snapshot unless a newer one is already on disk; True when this removed the old JSON file."""
        assert self.path is not None and self.legacy is not None
        with self._write_lock:
            if generation <= self._written:
                return False
            atomic_write_bytes(self.path, encode(model, items))
            self._written = generation
            self.writes += 1
            if not self._migrate:
                return False
            self._migrate = False
            try:
                self.legacy.unlink(missing_ok=True)
            except OSError:
                return False
            return True

    def _log_migrated(self) -> None:
        self._log(f"semantic search: moved {self.count} vectors to the compact {self.path.name if self.path else ''}")

    def flush(self) -> None:
        """Write now, on this thread (shutdown, and callers without a loop)."""
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
        if self.path is None:
            return
        if self._write(*self._snapshot()):
            self._log_migrated()

    async def saved(self) -> None:
        """Wait for writes running on worker threads."""
        while self._saving:
            await asyncio.gather(*list(self._saving), return_exceptions=True)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
