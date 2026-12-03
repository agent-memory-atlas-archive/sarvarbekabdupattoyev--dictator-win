"""Chat history kept by Dictator (on macOS Telegram kept it in ai-assistant/history.json).

Used to show the desktop chat window and to seed a new Hermes session with the conversation so far
(`[This chat so far, as the user sees it …]`, last turns up to 24 KB, as upstream).
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from ..core.jsonstore import JsonStore

MAX_MESSAGES = 400
SEED_BYTES = 24 * 1024


def _safe(chat: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "_", chat)[:64] or "chat"


class ChatHistory:
    def __init__(self, folder: Path):
        self.folder = folder

    def _store(self, chat: str) -> JsonStore:
        return JsonStore(self.folder / f"{_safe(chat)}.json", list)

    def messages(self, chat: str) -> list[dict]:
        v = self._store(chat).value
        return v if isinstance(v, list) else []

    def append(self, chat: str, role: str, text: str, **extra) -> dict:
        entry = {"role": role, "text": text, "at": time.time(), **extra}

        def add(items: list) -> list:
            items.append(entry)
            return items[-MAX_MESSAGES:]

        self._store(chat).update(add)
        return entry

    def clear(self, chat: str) -> None:
        self._store(chat).replace([])

    def chats(self, prefix: str = "local-") -> list[tuple[str, float]]:
        """Chats with a saved history whose id starts with `prefix`, newest activity first: [(chat, epoch)]."""
        out: list[tuple[str, float]] = []
        if not self.folder.is_dir():
            return out
        for f in self.folder.glob(f"{_safe(prefix)}*.json"):
            if f.name.endswith(".tmp"):
                continue
            items = self.messages(f.stem)
            if items:
                out.append((f.stem, float(items[-1].get("at") or f.stat().st_mtime)))
        return sorted(out, key=lambda x: x[1], reverse=True)

    def delete(self, chat: str) -> None:
        """Forget a chat entirely (its file goes too)."""
        path = self.folder / f"{_safe(chat)}.json"
        try:
            path.unlink(missing_ok=True)
        except OSError:
            self.clear(chat)

    def seed(self, chat: str, exclude_last_user: bool = True) -> str:
        """The recent conversation as plain text, newest last, at most SEED_BYTES."""
        items = self.messages(chat)
        if exclude_last_user and items and items[-1].get("role") == "user":
            items = items[:-1]
        lines: list[str] = []
        size = 0
        for m in reversed(items):
            who = "User" if m.get("role") == "user" else "You"
            line = f"{who}: {m.get('text', '')}"
            size += len(line.encode("utf-8")) + 1
            if size > SEED_BYTES:
                break
            lines.append(line)
        return "\n".join(reversed(lines))
