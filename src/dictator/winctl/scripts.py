"""Fixed Windows scripts (port of MacScripts.swift).

Rule kept from upstream: the code of every script is a constant in Dictator; the agent only supplies parameter
values, which are validated here and handed to the backend as plain values (never interpolated into code).
Timeout 60 s, output trimmed and capped at 8000 characters, error text capped at 400.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from ..contracts import ConfirmRequest, ConfirmResult
from . import l10n
from .policy import WindowsPermissions

TIMEOUT = 60.0
OUTPUT_LIMIT = 8000
ERROR_LIMIT = 400
URL_LIMIT = 2048
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ScriptError(Exception):
    """Model-readable failure (same texts as upstream MacScriptError)."""


@dataclass(frozen=True)
class Param:
    name: str
    description: str
    kind: str                       # "text" | "integer" | "https_url" | "datetime"
    required: bool = True
    max_length: int = 0
    minimum: int = 0
    maximum: int = 0

    @property
    def schema(self) -> dict[str, Any]:
        if self.kind == "text":
            return {"type": "string", "maxLength": self.max_length, "description": self.description}
        if self.kind == "integer":
            return {"type": "integer", "minimum": self.minimum, "maximum": self.maximum,
                    "description": self.description}
        return {"type": "string", "description": self.description}

    def value(self, params: dict[str, Any], now: dt.datetime | None = None) -> Any:
        raw = params.get(self.name)
        if raw is None or raw == "":
            if self.required:
                raise ScriptError(f"{self.name} is required")
            return ""
        if self.kind == "text":
            if not isinstance(raw, str):
                raise ScriptError(f"{self.name} must be text")
            if len(raw) > self.max_length:
                raise ScriptError(f"{self.name} is longer than {self.max_length} characters")
            return raw
        if self.kind == "integer":
            number: int | None = None
            if isinstance(raw, bool):
                number = None
            elif isinstance(raw, int):
                number = raw
            elif isinstance(raw, float) and raw.is_integer():
                number = int(raw)
            elif isinstance(raw, str) and re.fullmatch(r"[+-]?\d{1,6}", raw.strip()):
                number = int(raw.strip())
            if number is None or not (self.minimum <= number <= self.maximum):
                raise ScriptError(f"{self.name} must be a whole number from {self.minimum} to {self.maximum}")
            return number
        if self.kind == "https_url":
            return validate_https_url(raw, self.name)
        if self.kind == "datetime":
            return parse_local_datetime(raw, self.name, now=now)
        raise ScriptError(f"{self.name}: unsupported parameter")


def validate_https_url(raw: Any, name: str = "url") -> str:
    bad = ScriptError(f"{name} must be an https:// link")
    if not isinstance(raw, str) or len(raw) > URL_LIMIT or _CONTROL.search(raw) or " " in raw:
        raise bad
    try:
        parts = urlsplit(raw)
    except ValueError:
        raise bad from None
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise bad
    return raw


def parse_local_datetime(raw: Any, name: str, now: dt.datetime | None = None) -> dt.datetime:
    """'YYYY-MM-DD HH:MM' or 'HH:MM' (today, local time); must be in the future and within a year."""
    now = now or dt.datetime.now()
    err = ScriptError(f"{name} must be a local time like 2026-12-31 09:30 or 09:30, in the next 12 months")
    if not isinstance(raw, str) or len(raw) > 40:
        raise err
    text = raw.strip().replace("T", " ")
    when: dt.datetime | None = None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            when = dt.datetime.strptime(text, fmt)
            break
        except ValueError:
            pass
    if when is None:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise err
        when = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
    if when <= now or when > now + dt.timedelta(days=366):
        raise err
    return when


@dataclass(frozen=True)
class Script:
    name: str
    description: str               # for the model (English, says "Windows")
    params: tuple[Param, ...]
    default_rule: str

    @property
    def title(self) -> str:
        return l10n.tr(f"script.{self.name}")

    @property
    def localized_description(self) -> str:
        return l10n.tr(f"desc.{self.name}")

    @property
    def tool(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": {p.name: p.schema for p in self.params},
                            "required": [p.name for p in self.params if p.required]},
        }

    def arguments(self, params: dict[str, Any], now: dt.datetime | None = None) -> dict[str, Any]:
        return {p.name: p.value(params, now=now) for p in self.params}

    def confirmation_text(self, values: dict[str, Any]) -> str:
        lines = [self.localized_description]
        for p in self.params:
            v = values.get(p.name)
            if v not in (None, ""):
                lines.append(f"{p.name}: {v.strftime('%Y-%m-%d %H:%M') if isinstance(v, dt.datetime) else v}")
        return "\n".join(lines)


SCRIPTS: tuple[Script, ...] = (
    Script("show_notification", "Show a Windows notification (toast) to the user.", (
        Param("title", "Short title.", "text", max_length=80),
        Param("text", "Notification text.", "text", max_length=300),
    ), "allow"),
    Script("set_volume", "Set the PC's output volume.", (
        Param("level", "Volume from 0 to 100.", "integer", minimum=0, maximum=100),
    ), "allow"),
    Script("add_reminder",
           "Add a reminder for the user on this Windows PC. With classic Outlook installed it becomes an Outlook task "
           "(with a reminder at remind_at if given); otherwise Windows shows a notification at remind_at, which is then "
           "required.", (
               Param("title", "What to remember.", "text", max_length=200),
               Param("notes", "Optional details.", "text", required=False, max_length=1000),
               Param("remind_at", "When to remind, local time: 'YYYY-MM-DD HH:MM' or 'HH:MM' for today.",
                     "datetime", required=False),
           ), "confirm"),
    Script("create_note", "Create a Markdown note on the Windows PC, in the user's Documents\\Dictator Notes folder.", (
        Param("title", "Note title.", "text", max_length=200),
        Param("text", "Note text.", "text", max_length=8000),
    ), "confirm"),
    Script("today_events", "List today's events from the Outlook calendar on the user's Windows PC (time and title).", (), "confirm"),
    Script("open_link", "Open an https link in the user's default browser.", (
        Param("url", "An https:// link.", "https_url"),
    ), "confirm"),
)

BY_NAME = {s.name: s for s in SCRIPTS}


class ScriptBackend(Protocol):
    async def run(self, name: str, values: dict[str, Any]) -> str:
        """Run one fixed script with validated values. Raise ScriptError (or any exception) on failure."""
        ...


Confirm = Callable[[ConfirmRequest], Awaitable[ConfirmResult]]


@dataclass
class ScriptBroker:
    """Port of MacScriptBroker.perform: unknown -> params -> enabled -> rule -> validate -> confirm -> run."""
    permissions: Callable[[], WindowsPermissions | None]
    backend: ScriptBackend
    confirm: Confirm
    log: Callable[[str], None] = lambda message: None
    timeout: float = TIMEOUT
    now: Callable[[], dt.datetime] = field(default=dt.datetime.now)

    async def perform(self, name: str, params: Any, *, chat: str | None = None) -> str:
        script = BY_NAME.get(name)
        if script is None:
            raise ScriptError(f"unknown Windows script {name}")
        if params is None:
            params = {}
        if isinstance(params, (str, bytes)):
            try:
                params = json.loads(params or "{}")
            except ValueError:
                params = None
        if not isinstance(params, dict):
            raise ScriptError("parameters must be a json object")
        perms = self.permissions()
        if perms is None or not perms.enabled:
            raise ScriptError("Windows scripts are turned off in Dictator")
        rule = perms.rule(name)
        if rule == "deny":
            raise ScriptError(f"the user does not allow {name} in Dictator")
        values = script.arguments(params, now=self.now())
        if rule == "confirm":
            self.log(f"{name}: asking the user")
            result = await self.confirm(ConfirmRequest(
                kind="script", title=script.title, text=script.confirmation_text(values),
                key=f"script\x1f{script.name}", remote_ok=True, chat=chat))
            if result.answer != "approved":
                raise ScriptError("The user declined this request.")
        self.log(f"{name} running")
        try:
            output = await asyncio.wait_for(self.backend.run(name, values), self.timeout)
        except TimeoutError:
            raise ScriptError(f"the script failed: timed out after {int(self.timeout)}s") from None
        except ScriptError as e:
            raise ScriptError(f"the script failed: {str(e)[:ERROR_LIMIT]}") from None
        except Exception as e:  # noqa: BLE001 - COM/WinRT errors vary; keep them readable
            raise ScriptError(f"the script failed: {(str(e) or type(e).__name__)[:ERROR_LIMIT]}") from None
        return (output or "").strip()[:OUTPUT_LIMIT]

    async def call(self, name: str, params: Any, *, chat: str | None = None) -> tuple[bool, str]:
        """(ok, text) with journaling, like MacScriptBroker.call."""
        try:
            text = await self.perform(name, params, chat=chat)
        except ScriptError as e:
            self.log(f"{name} ← {e}")
            return False, str(e)
        self.log(f"{name} ← ok")
        return True, text
