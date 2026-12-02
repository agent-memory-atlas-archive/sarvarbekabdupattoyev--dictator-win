"""sessions.json: chat -> Hermes session id (port of AgentSessions).

Session keys follow upstream: `telegram-chat-<chat>` for chats, `<agent.chatKey>` for custom agents, and
`background-task-…`, `mission-…`, `hook-…`, `agent-…` for detached runs. A change of the tool catalog
("generation") resets every session, as upstream.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from ..core.jsonstore import JsonStore


def chat_session_key(chat: str, agent: str | None = None) -> str:
    return f"agent-{agent}-chat-{chat}" if agent else f"telegram-chat-{chat}"


class AgentSessions:
    def __init__(self, path: Path):
        self.store = JsonStore(path, lambda: {"generation": "", "sessions": {}})

    def _data(self) -> dict:
        v = self.store.value
        if not isinstance(v, dict) or "sessions" not in v:
            v = {"generation": "", "sessions": {}}
            self.store.replace(v)
        return v

    def get(self, key: str) -> str | None:
        return self._data()["sessions"].get(key)

    def new_id(self) -> str:
        return f"dictator-{uuid.uuid4()}"

    def set(self, key: str, session_id: str) -> None:
        self.store.update(lambda d: d["sessions"].__setitem__(key, session_id))

    def drop(self, key: str) -> str | None:
        old = self.get(key)
        self.store.update(lambda d: d["sessions"].pop(key, None) and None)
        return old

    def ensure_generation(self, generation: str) -> bool:
        """Reset every session when the tool catalog changed. Returns True if it reset."""
        if self._data().get("generation") == generation:
            return False
        self.store.replace({"generation": generation, "sessions": {}})
        return True

    def clear(self) -> None:
        self.store.replace({"generation": self._data().get("generation", ""), "sessions": {}})
