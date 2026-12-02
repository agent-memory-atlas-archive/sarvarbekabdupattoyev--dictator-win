"""What the agent did in Telegram, for the UI (port of TelegramActivity.swift).

`telegram-activity.json` in the state folder: {"entries": [{date, action, chat, detail, chatKey, agent, source,
outcome, error}]}, oldest first, capped at 2000. Outcomes: done | declined | blocked | failed.
Details are short previews for the user's own eyes; no file contents or secrets.
"""

from __future__ import annotations

import datetime as dt
import threading
from pathlib import Path
from typing import Any

from ..core.jsonstore import JsonStore, atomic_write_json

FILE_NAME = "telegram-activity.json"
KEEP = 2000
SHOWN = 500
OUTCOMES = ("done", "declined", "blocked", "failed")


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def preview(params: dict[str, Any]) -> str:
    """A short human preview of an action's arguments (text, ids, file names — never base64 data)."""
    parts: list[str] = []
    for key in (
        "text",
        "caption",
        "query",
        "question",
        "title",
        "emoji",
        "name",
        "user",
        "users",
        "link",
        "message_id",
        "message_ids",
        "to_chat",
        "folder",
    ):
        value = params.get(key)
        if value in (None, "", []):
            continue
        if isinstance(value, list):
            value = ", ".join(map(str, value[:10])) + ("…" if len(value) > 10 else "")
        text = str(value).replace("\n", " ")
        parts.append(f"{key}: {text[:120]}{'…' if len(text) > 120 else ''}")
    return "; ".join(parts)[:300]


class ActivityLog:
    def __init__(self, path: Path):
        self.store = JsonStore(path, lambda: {"entries": []})
        self._lock = threading.Lock()
        self._listeners: list[Any] = []

    def on_change(self, fn: Any) -> None:
        self._listeners.append(fn)

    def add(
        self,
        action: str,
        *,
        chat: Any = None,
        detail: str = "",
        chat_key: str | None = None,
        agent: Any = None,
        source: str = "agent",
        outcome: str = "done",
        error: str | None = None,
    ) -> dict:
        entry: dict[str, Any] = {
            "date": _now(),
            "action": action,
            "source": source,
            "outcome": outcome if outcome in OUTCOMES else "failed",
        }
        if chat not in (None, ""):
            entry["chat"] = str(chat)
        if detail:
            entry["detail"] = detail
        if chat_key:
            entry["chatKey"] = chat_key
        if agent is not None:
            entry["agent"] = agent
        if error:
            entry["error"] = error[:300]

        def update(data: Any) -> Any:
            if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
                data = {"entries": []}
            data["entries"].append(entry)
            if len(data["entries"]) > KEEP:
                data["entries"] = data["entries"][-KEEP:]
            return data

        with self._lock:
            self.store.update(update)
        for fn in list(self._listeners):
            try:
                fn(entry)
            except Exception:
                pass
        return entry

    def read(self, limit: int = SHOWN) -> dict[str, Any]:
        """{"entries": newest first (≤ limit), "total": n}."""
        entries = self.store.value.get("entries", []) if isinstance(self.store.value, dict) else []
        return {"entries": list(reversed(entries))[:limit], "total": len(entries)}

    def days(self, limit: int = SHOWN) -> list[dict[str, Any]]:
        """Entries grouped by local day, newest first: [{"day": "YYYY-MM-DD", "entries": [...]}]."""
        out: list[dict[str, Any]] = []
        for entry in self.read(limit)["entries"]:
            try:
                day = dt.datetime.fromisoformat(entry["date"].replace("Z", "+00:00")).astimezone().date().isoformat()
            except (KeyError, ValueError):
                day = ""
            if out and out[-1]["day"] == day:
                out[-1]["entries"].append(entry)
            else:
                out.append({"day": day, "entries": [entry]})
        return out

    def clear(self) -> None:
        with self._lock:
            self.store.replace({"entries": []})

    def export(self, destination: Path) -> int:
        entries = self.store.value.get("entries", [])
        atomic_write_json(destination, {"entries": entries})
        return len(entries)
