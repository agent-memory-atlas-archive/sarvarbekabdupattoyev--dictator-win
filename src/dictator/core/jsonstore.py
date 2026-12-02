"""Crash-safe JSON state files (port of StateFile.swift).

- Writes are atomic: temp file in the same folder, fsync, os.replace.
- A corrupt file is renamed `<name>.unreadable-<ts><ext>` and loading starts empty, as upstream.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable


_locks: dict[Path, threading.RLock] = {}
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(path.resolve(), threading.RLock())


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, value: Any, *, sort_keys: bool = True) -> None:
    data = json.dumps(value, indent=2, sort_keys=sort_keys, ensure_ascii=False).encode("utf-8")
    atomic_write_bytes(path, data + b"\n")


def load_json[T](path: Path, default: Callable[[], T]) -> T | Any:
    """Load JSON, or `default()` when missing. Corrupt files are set aside, never deleted."""
    with _lock_for(path):
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return default()
        try:
            return json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            stamp = time.strftime("%Y%m%d-%H%M%S")
            aside = path.with_name(f"{path.stem}.unreadable-{stamp}{path.suffix}")
            try:
                os.replace(path, aside)
            except OSError:
                pass
            return default()


class JsonStore:
    """A small typed-ish wrapper: load once, mutate under a lock, save atomically."""

    def __init__(self, path: Path, default: Callable[[], Any] = dict):
        self.path = path
        self._default = default
        self._lock = _lock_for(path)
        self._value: Any = None

    @property
    def value(self) -> Any:
        with self._lock:
            if self._value is None:
                self._value = load_json(self.path, self._default)
            return self._value

    def update(self, fn: Callable[[Any], Any | None]) -> Any:
        """Apply fn to the current value (in place or by returning a new one) and save."""
        with self._lock:
            current = self.value
            result = fn(current)
            if result is not None:
                current = result
            self._value = current
            atomic_write_json(self.path, current)
            return current

    def replace(self, value: Any) -> None:
        with self._lock:
            self._value = value
            atomic_write_json(self.path, value)

    def reload(self) -> Any:
        with self._lock:
            self._value = None
            return self.value
