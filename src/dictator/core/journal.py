"""The activity journal (port of Journal.swift).

One line per event: `<ISO8601 UTC> <category> <message>`; rotated at 5 MiB to journal.previous.log.
Secrets must never be written here: callers pass values through `redact()` first.
"""
from __future__ import annotations

import datetime as _dt
import re
import threading
from pathlib import Path
from typing import Callable, Iterable

ROTATE_BYTES = 5 * 1024 * 1024

_listeners: list[Callable[[str], None]] = []


class Journal:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._secrets: list[str] = []

    def set_secrets(self, values: Iterable[str]) -> None:
        """Values that must be masked if they ever appear in a line (6+ chars, like the proxy)."""
        self._secrets = sorted({v for v in values if v and len(v) >= 6}, key=len, reverse=True)

    def redact(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, "[secret]")
        return text

    def write(self, category: str, message: str) -> str:
        stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        clean = self.redact(re.sub(r"[\r\n]+", " ⏎ ", message))
        line = f"{stamp} {category} {clean}"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if self.path.exists() and self.path.stat().st_size > ROTATE_BYTES:
                    prev = self.path.with_name("journal.previous.log")
                    prev.unlink(missing_ok=True)
                    self.path.rename(prev)
            except OSError:
                pass
            with self.path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        for listener in list(_listeners):
            try:
                listener(line)
            except Exception:
                pass
        return line

    def tail(self, lines: int = 200) -> list[str]:
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as f:
                return f.read().splitlines()[-lines:]
        except FileNotFoundError:
            return []

    @staticmethod
    def subscribe(listener: Callable[[str], None]) -> Callable[[], None]:
        _listeners.append(listener)
        return lambda: _listeners.remove(listener) if listener in _listeners else None
