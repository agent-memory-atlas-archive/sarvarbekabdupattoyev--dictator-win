"""Service `secrets` (port of SecretTools.swift; timeout 240).

The agent asks for a secret by environment-variable name. The value never travels through a chat: the request shows
up in the app (`harness.components["secret_requests"]`, a `SecretRequests`), the user types it there (or declines),
and the guest gets it only as `~/.harness/secrets.env` (the `env` field of tool replies, written by harness_mcp.py).
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..automation.text import tr
from ..contracts import ToolContext, ToolResult
from .kit import Service, ToolFailure, caller_chat, text_arg, tool

NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
HOST_ONLY = frozenset({"TGCLOUD_TOKEN"})   # upstream SecretVault.macOnly: used by Dictator, never sent to the agent
WAIT = 170.0


def valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name))


def shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


@dataclass
class SecretRequest:
    name: str
    reason: str
    chat: str | None
    asked: float = field(default_factory=time.time)
    event: asyncio.Event = field(default_factory=asyncio.Event)
    answer: str = ""                # "stored" | "declined"

    def json(self) -> dict[str, Any]:
        return {"name": self.name, "reason": self.reason, "chat": self.chat, "asked": self.asked}


class SecretRequests:
    """Pending requests for the UI: list them, then `provide(name, value)` or `decline(name)`."""

    def __init__(self, harness: Any):
        self.h = harness
        self.pending: dict[str, SecretRequest] = {}
        self.listeners: list[Callable[[SecretRequest], None]] = []

    # --- secret values (DPAPI store, names prefixed env:) ---
    def names(self) -> list[str]:
        return sorted(self.h.secrets.env_names())

    def has(self, name: str) -> bool:
        return name in self.names()

    def env_file(self) -> str:
        values = self.h.secrets.env_values()
        lines = [f"export {n}={shell_quote(v)}" for n, v in sorted(values.items()) if n not in HOST_ONLY
                 and valid_name(n)]
        self.h.journal.set_secrets(list(values.values()))
        return "\n".join(lines) + ("\n" if lines else "")

    def provide(self, name: str, value: str) -> None:
        name = name.strip().upper()
        if not valid_name(name):
            raise ValueError("name must look like an environment variable, e.g. GITHUB_TOKEN")
        if not value:
            raise ValueError("the value is empty")
        self.h.secrets.set("env:" + name, value)
        self.h.log("secrets", f"{name} stored")
        request = self.pending.pop(name, None)
        if request is not None:
            request.answer = "stored"
            request.event.set()

    def decline(self, name: str) -> None:
        request = self.pending.pop(name.strip().upper(), None)
        if request is not None:
            request.answer = "declined"
            request.event.set()

    def remove(self, name: str) -> bool:
        return self.h.secrets.delete("env:" + name)

    # --- asking ---
    async def request(self, name: str, reason: str, chat: str | None, wait: float | None = None) -> str:
        """'stored' (now available), 'declined', or 'waiting' (still pending after `wait` seconds, default 170)."""
        wait = WAIT if wait is None else wait
        if self.has(name):
            return "stored"
        request = self.pending.get(name)
        if request is None:
            request = SecretRequest(name=name, reason=reason, chat=chat)
            self.pending[name] = request
            shown = False
            for listener in list(self.listeners):
                try:
                    listener(request)
                    shown = True
                except Exception as e:
                    self.h.log("secrets", f"listener failed: {e}")
            if not shown and chat:  # no app window listening: tell the user where to enter it
                await self._post(chat, name, reason)
        try:
            await asyncio.wait_for(request.event.wait(), wait)
        except TimeoutError:
            return "waiting"
        return request.answer or "waiting"

    async def _post(self, chat: str, name: str, reason: str) -> None:
        from ..contracts import AssistantMessage
        await self.h.deliver(AssistantMessage(chat=chat, text=tr("secret.requested", name, reason, harness=self.h)))


class SecretsService(Service):
    name = "secrets"
    timeout = 240
    instructions = ("Secrets the user stores in Dictator for you, delivered as environment variables in "
                    "~/.harness/secrets.env.")
    unavailable = "secrets are not available in this mode"
    TOOLS = [
        tool("request_secret", "Ask the user for a secret (API key, token, password) by environment variable name. "
             "The user types the value in Dictator on their PC; you never see it. Once set, it is in "
             "~/.harness/secrets.env: run `source ~/.harness/secrets.env` and use $NAME. Never print, echo or log the "
             "value. Never ask the user to paste secrets in the chat.",
             {"name": {"type": "string", "description": "Environment variable name, A-Z 0-9 _, e.g. "
                       "OPENWEATHER_API_KEY."},
              "reason": {"type": "string", "description": "One sentence shown to the user: what it is for and where "
                         "to get it."}}, ["name", "reason"]),
        tool("list_secrets", "Names of the secrets the user has stored for you (values are never shown). They are "
             "exported by ~/.harness/secrets.env."),
        tool("remove_secret", "Delete a stored secret when the user asks to forget or revoke it. It disappears from "
             "Dictator and from ~/.harness/secrets.env right away.",
             {"name": {"type": "string", "description": "Environment variable name from list_secrets."}}, ["name"]),
    ]

    def __init__(self, harness: Any, requests: SecretRequests):
        super().__init__(harness)
        self.requests = requests

    async def t_list_secrets(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return ToolResult(True, {"names": self.requests.names(), "file": "~/.harness/secrets.env"},
                          env=self.requests.env_file())

    async def t_remove_secret(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        name = text_arg(args, "name").upper()
        if name not in self.requests.names():
            raise ToolFailure(f"no stored secret {name}; see list_secrets")
        self.requests.remove(name)
        self.log(f"agent removed {name}")
        return ToolResult(True, {"name": name, "removed": True}, env=self.requests.env_file())

    async def t_request_secret(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        name = text_arg(args, "name").upper()
        if not valid_name(name):
            raise ToolFailure("name must look like an environment variable, e.g. GITHUB_TOKEN")
        reason = text_arg(args, "reason")[:300]
        self.log(f"agent asked for {name}")
        answer = await self.requests.request(name, reason, caller_chat(self.h, ctx))
        if answer == "stored":
            self.log(f"{name} delivered to the agent's environment")
            usage = ("It stays in Dictator and never reaches the agent; Dictator uses it on your behalf."
                     if name in HOST_ONLY else f"source ~/.harness/secrets.env, then use ${name}. Never print it.")
            return ToolResult(True, {"name": name, "available": True, "usage": usage}, env=self.requests.env_file())
        if answer == "declined":
            return {"name": name, "available": False, "message": f"The user declined to add {name}."}
        return {"name": name, "available": False, "message": f"The user hasn't added {name} yet. It is waiting in "
                "Dictator → Secrets. Tell the user, and call request_secret again after they confirm."}
