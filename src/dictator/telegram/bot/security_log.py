"""telegram-bot-security.log: JSON lines about ignored strangers (study 04 §19).

Never message content beyond a 300-char text preview; media are named by kind only.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .rules import REFUSAL_CAPACITY, REFUSAL_INTERVAL, User

FILE_NAME = "telegram-bot-security.log"
ACTION = "bot_ignored"
PREVIEW_LIMIT = 300
MAX_BYTES = 512 * 1024
PER_WINDOW = 5

_MEDIA_LABELS = (("photo", "a photo"), ("video", "a video"), ("document", "a file"), ("voice", "a voice message"),
                 ("audio", "audio"), ("sticker", "a sticker"), ("animation", "a GIF"),
                 ("video_note", "a video message"), ("contact", "a contact"), ("location", "a location"),
                 ("poll", "a poll"))


@dataclass
class Suspicious:
    sender: str
    kind: str
    preview: str | None

    @staticmethod
    def describe(user: User) -> str:
        name = " ".join(p for p in (user.first_name, user.last_name) if p).strip()
        shown = " ".join(p for p in (name or None, f"@{user.username}" if user.username else None) if p)
        return f"{shown} · id {user.id}" if shown else f"id {user.id}"

    @staticmethod
    def preview_of(message: dict[str, Any]) -> str | None:
        raw = message.get("text") if isinstance(message.get("text"), str) else message.get("caption")
        text = raw.strip() if isinstance(raw, str) else ""
        if text:
            flat = text.replace("\n", " ")
            return flat[:PREVIEW_LIMIT] + "…" if len(flat) > PREVIEW_LIMIT else flat
        for key, label in _MEDIA_LABELS:
            if message.get(key) is not None:
                return label
        return None

    @classmethod
    def from_message(cls, message: Any, kind: str) -> Suspicious | None:
        if not isinstance(message, dict):
            return None
        user = User.from_json(message.get("from"))
        if user is None:
            return None
        return cls(cls.describe(user), kind, cls.preview_of(message))


class Throttle:
    def __init__(self) -> None:
        self._seen: dict[int, tuple[float, int]] = {}

    def verdict(self, user: int, now: float) -> str:
        """record | recordLast | skip."""
        current = self._seen.get(user)
        if current is not None and now - current[0] < REFUSAL_INTERVAL:
            count = current[1] + 1
            self._seen[user] = (current[0], count)
            if count < PER_WINDOW:
                return "record"
            return "recordLast" if count == PER_WINDOW else "skip"
        if len(self._seen) >= REFUSAL_CAPACITY:
            self._seen = {k: v for k, v in self._seen.items() if now - v[0] < REFUSAL_INTERVAL}
        self._seen[user] = (now, 1)
        return "record"


def line(entry: Suspicious, date: float, last: bool) -> bytes:
    detail = entry.kind
    if entry.preview:
        detail += ": " + entry.preview
    if last:
        detail += f" (more from them in the next {int(REFUSAL_INTERVAL // 60)} minutes isn't logged)"
    stamp = _dt.datetime.fromtimestamp(date, _dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    obj = {"action": ACTION, "chat": entry.sender, "date": stamp, "detail": detail, "outcome": "blocked",
           "source": "bot"}
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


_lock = threading.Lock()


def append(path: Path, entry: Suspicious, date: float, last: bool = False) -> None:
    data = line(entry, date, last)
    with _lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size + len(data) > MAX_BYTES:
                keep = path.read_bytes()[-(MAX_BYTES // 2):]
                nl = keep.find(b"\n")
                keep = keep[nl + 1:] if nl >= 0 else keep
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(keep)
                os.replace(tmp, path)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "ab") as f:
                f.write(data)
        except OSError:
            pass


class SecurityLog:
    def __init__(self, path: Path):
        self.path = path
        self.throttle = Throttle()

    def record(self, message: Any, user_id: int, kind: str, now: float) -> bool:
        entry = Suspicious.from_message(message, kind)
        if entry is None:
            return False
        verdict = self.throttle.verdict(user_id, now)
        if verdict == "skip":
            return False
        append(self.path, entry, now, last=verdict == "recordLast")
        return True

    def tail(self, n: int = 200) -> list[dict[str, Any]]:
        try:
            lines = self.path.read_text("utf-8").splitlines()[-n:]
        except OSError:
            return []
        out = []
        for raw in lines:
            try:
                out.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return out
