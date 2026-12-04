"""Settings of one conversation: its model and its bypass permissions (the desktop chats, the bot chat, API chats).

`chat-settings.json` = {"chats": {chat: {"model": id, "provider": provider id}}}. A chat's model is used only while
the configured provider is the one it was picked for, so switching the provider never sends a model id to a
provider that doesn't know it; an empty model means the default model (Model page).

Bypass per chat is "default" (follow the global switch), "on" or "off". It is a security setting, so it is kept in
the sealed snapshot (`seals/state-seal.json`, extra "chat-bypass") when the seal is installed: a hand edit of a
file can't turn it on for a chat, and a snapshot that fails its check loses every "on". Without a seal (tests,
tools that run without the proxy) it is kept in the same JSON file. Lockdown wins over both (core.harness).
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jsonstore import JsonStore

BYPASS_CHOICES = ("default", "on", "off")
SEAL_EXTRA = "chat-bypass"
ALL_CHATS = "*"                # on_change argument: every chat may look different now
MAX_MODEL_ID = 200


@dataclass(frozen=True)
class ChatPrefs:
    model: str = ""            # "" = the default model
    provider: str = ""         # the provider `model` belongs to
    bypass: str = "default"    # default | on | off


class ChatSettings:
    def __init__(self, path: Path, seal: Callable[[], Any] = lambda: None,
                 log: Callable[[str], None] = lambda message: None):
        self.store = JsonStore(path, lambda: {"chats": {}})
        self._seal = seal                  # -> core.seal.StateSeal | None
        self._log = log
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str], None]] = []

    # --- listeners (the UI repaints the chat's header) ---
    def on_change(self, fn: Callable[[str], None]) -> Callable[[], None]:
        self._listeners.append(fn)
        return lambda: self._listeners.remove(fn) if fn in self._listeners else None

    def notify_all(self) -> None:
        """A setting every chat follows changed (the global bypass switch, the default model)."""
        self._changed(ALL_CHATS)

    def _changed(self, chat: str) -> None:
        for fn in list(self._listeners):
            try:
                fn(chat)
            except Exception:  # noqa: BLE001 - a broken listener must not undo the change
                pass

    # --- model ---
    def _chats(self) -> dict[str, Any]:
        value = self.store.value
        chats = value.get("chats") if isinstance(value, dict) else None
        return chats if isinstance(chats, dict) else {}

    def _entry(self, chat: str) -> dict[str, Any]:
        entry = self._chats().get(chat)
        return entry if isinstance(entry, dict) else {}

    def get(self, chat: str) -> ChatPrefs:
        entry = self._entry(chat)
        model = entry.get("model") if isinstance(entry.get("model"), str) else ""
        provider = entry.get("provider") if isinstance(entry.get("provider"), str) else ""
        return ChatPrefs(model=model, provider=provider, bypass=self.bypass_choice(chat))

    def model_for(self, chat: str, provider: str) -> str:
        """The chat's own model for `provider`, or "" (use the default model)."""
        prefs = self.get(chat)
        return prefs.model if prefs.model and prefs.provider == provider else ""

    def chosen_models(self, provider: str) -> set[str]:
        """Every model a chat uses with `provider` (the proxy lets these through like the default model)."""
        out: set[str] = set()
        for entry in self._chats().values():
            if isinstance(entry, dict) and entry.get("provider") == provider and isinstance(entry.get("model"), str) \
                    and entry["model"]:
                out.add(entry["model"])
        return out

    def set_model(self, chat: str, model: str, provider: str) -> None:
        """Pick the chat's model ("" = back to the default model). Only the user does this (app or chat command)."""
        model = (model or "").strip()
        if len(model) > MAX_MODEL_ID or any(ch.isspace() for ch in model):
            raise ValueError("that isn't a model id")
        if not chat:
            raise ValueError("no chat")

        def update(data: dict[str, Any]) -> None:
            chats = data.setdefault("chats", {})
            if not isinstance(chats, dict):
                chats = data["chats"] = {}
            entry = chats.get(chat) if isinstance(chats.get(chat), dict) else {}
            if model:
                entry.update(model=model, provider=provider)
            else:
                entry.pop("model", None)
                entry.pop("provider", None)
            if entry:
                chats[chat] = entry
            else:
                chats.pop(chat, None)
        with self._lock:
            self.store.update(update)
        self._log(f"chat {chat}: model {model or 'default'}{' (' + provider + ')' if model else ''}")
        self._changed(chat)

    # --- bypass ---
    def _sealed_state(self) -> Any:
        try:
            return self._seal()
        except Exception:  # noqa: BLE001
            return None

    def _bypass_map(self) -> dict[str, str]:
        state = self._sealed_state()
        if state is not None:
            try:
                raw = state.extra(SEAL_EXTRA) or {}
            except Exception:  # noqa: BLE001 - an unreadable seal means "no chat has bypass on"
                return {}
            chats = raw.get("chats") if isinstance(raw, dict) else None
        else:
            value = self.store.value
            chats = value.get("bypass") if isinstance(value, dict) else None
        if not isinstance(chats, dict):
            return {}
        return {str(k): v for k, v in chats.items() if v in ("on", "off")}

    def bypass_choice(self, chat: str | None) -> str:
        if not chat:
            return "default"
        return self._bypass_map().get(chat, "default")

    def set_bypass(self, chat: str, choice: str) -> None:
        """default | on | off for one chat. Turning it on needs a working seal (when there is one)."""
        if choice not in BYPASS_CHOICES:
            raise ValueError("bypass must be default, on or off")
        if not chat:
            raise ValueError("no chat")
        with self._lock:
            current = self._bypass_map()
            if choice == "default":
                current.pop(chat, None)
            else:
                current[chat] = choice
            state = self._sealed_state()
            if state is not None:
                if choice == "on" and not state.can_verify:
                    from .seal import SealLocked
                    raise SealLocked()
                state.set_extra(SEAL_EXTRA, {"chats": current} if current else None)
            else:
                self.store.update(lambda data: data.__setitem__("bypass", current))
        self._log(f"chat {chat}: bypass {choice}")
        self._changed(chat)

    def forget(self, chat: str) -> None:
        """The chat was deleted: drop its settings."""
        had_model = chat in self._chats()
        if had_model:
            with self._lock:
                self.store.update(lambda data: (data.get("chats") or {}).pop(chat, None) and None)
        if chat in self._bypass_map():
            self.set_bypass(chat, "default")
        elif had_model:
            self._changed(chat)
