"""telegram-permissions.json and the policy decision (port of TelegramPermissions.swift + the rules Telegram for macOS's
dispatcher enforced, study 03 §3.12).

File: `{version: 2, enabled, fullAccess, actions: {name: allow|confirm|deny}, blockedChats: [..], maxMessages: 30}`.
`fullAccess` loads only from version ≥ 2. Order deny < confirm < allow: loosening needs the user's consent (the caller
asks), tightening never asks.

Sealing: when `harness.components["seal"]` (core.seal.Seals) exists, this class is registered with its StateSeal under
the name "telegram-permissions"; an edit made outside Dictator that loosens is ignored. The class implements the
SealableState protocol itself (seal_object, from_seal_object, meet, strictest), so this module never imports core.seal.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, ClassVar, Literal

from ..core.jsonstore import atomic_write_json, load_json
from .catalog import CATALOG
from .catalog_spec import EVAL_READ_ACTIONS, FULL_ACCESS_ASKS, LOCKDOWN_BUILDING, LOCKDOWN_INTERACTIVE, WRITE_ARGS

VERSION = 2
RULES = ("allow", "confirm", "deny")
_ORDER = {"deny": 0, "confirm": 1, "allow": 2}
FILE_NAME = "telegram-permissions.json"
SERVICE_NOTIFICATIONS = 777000
EVAL_PREFIX = "-77777"


def stricter(a: str, b: str) -> str:
    return a if _ORDER.get(a, 0) <= _ORDER.get(b, 0) else b


def is_eval_chat(chat: str | None) -> bool:
    return bool(chat) and chat.startswith(EVAL_PREFIX) and len(chat) >= 22


@dataclass
class TelegramPermissions:
    seal_name: ClassVar[str] = "telegram-permissions"

    enabled: bool = True
    fullAccess: bool = False
    actions: dict[str, str] = field(default_factory=lambda: dict(CATALOG.default_rules))
    blockedChats: list[str] = field(default_factory=list)
    maxMessages: int = 30

    # --- file ---
    @classmethod
    def from_json(cls, obj: Any) -> TelegramPermissions:
        p = cls()
        if not isinstance(obj, dict):
            return p
        p.enabled = obj.get("enabled", True) is not False
        version = obj.get("version", 1)
        p.fullAccess = obj.get("fullAccess") is True and isinstance(version, int) and version >= VERSION
        for action, rule in (obj.get("actions") or {}).items() if isinstance(obj.get("actions"), dict) else ():
            if isinstance(rule, str) and rule in RULES:
                p.actions[str(action)] = rule
        blocked = obj.get("blockedChats")
        p.blockedChats = [str(c) for c in blocked] if isinstance(blocked, list) else []
        mm = obj.get("maxMessages")
        p.maxMessages = mm if isinstance(mm, int) and not isinstance(mm, bool) and 1 <= mm <= 100 else 30
        return p

    def to_json(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "enabled": self.enabled,
            "fullAccess": self.fullAccess,
            "actions": dict(sorted(self.actions.items())),
            "blockedChats": list(self.blockedChats),
            "maxMessages": self.maxMessages,
        }

    def version_hash(self) -> str:
        data = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return hashlib.sha256(data).hexdigest()[:16]

    # --- SealableState protocol (core.seal) ---
    def seal_object(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "fullAccess": self.fullAccess,
            "actions": dict(self.actions),
            "blockedChats": list(self.blockedChats),
            "maxMessages": self.maxMessages,
        }

    @classmethod
    def from_seal_object(cls, obj: dict[str, Any]) -> TelegramPermissions:
        return cls.from_json({**obj, "version": VERSION})

    def meet(self, other: TelegramPermissions) -> TelegramPermissions:
        blocked = {c.lower() for c in self.blockedChats}
        return TelegramPermissions(
            enabled=self.enabled and other.enabled,
            fullAccess=self.fullAccess and other.fullAccess,
            actions={
                a: stricter(self.actions.get(a, "deny"), other.actions.get(a, "deny"))
                for a in set(self.actions) | set(other.actions)
            },
            blockedChats=self.blockedChats + [c for c in other.blockedChats if c.lower() not in blocked],
            maxMessages=min(self.maxMessages, other.maxMessages),
        )

    def strictest(self) -> TelegramPermissions:
        return TelegramPermissions(
            enabled=self.enabled,
            fullAccess=False,
            actions={a: stricter(r, "confirm") for a, r in self.actions.items()},
            blockedChats=list(self.blockedChats),
            maxMessages=min(self.maxMessages, 30),
        )

    # --- edits (CLI/chat verbs) ---
    def loosens(self, other: TelegramPermissions) -> bool:
        """True if `other` gives the agent more than self."""
        if other.enabled and not self.enabled:
            return True
        if other.fullAccess and not self.fullAccess:
            return True
        if other.maxMessages > self.maxMessages:
            return True
        mine = {c.lower() for c in self.blockedChats}
        if mine - {c.lower() for c in other.blockedChats}:
            return True
        return any(
            _ORDER.get(other.actions.get(a, "deny"), 0) > _ORDER.get(self.actions.get(a, "deny"), 0)
            for a in set(self.actions) | set(other.actions)
        )

    def applied(self, args: list[str]) -> TelegramPermissions:
        """A copy with one CLI verb applied: set|block|unblock|full-access|enable|disable|max-messages|reset."""
        p = dataclasses.replace(self, actions=dict(self.actions), blockedChats=list(self.blockedChats))
        verb = args[0] if args else ""
        if verb == "set":
            if len(args) != 3 or args[1] not in CATALOG or args[2] not in RULES:
                raise ValueError("usage: permissions set <action> <allow|confirm|deny>")
            p.actions[args[1]] = args[2]
        elif verb in ("block", "unblock"):
            if len(args) != 2:
                raise ValueError(f"usage: permissions {verb} <chat id or @username>")
            chat = args[1].strip().lower()
            p.blockedChats = [c for c in p.blockedChats if c.lower() != chat]
            if verb == "block":
                p.blockedChats.append(chat)
        elif verb == "full-access":
            if len(args) != 2 or args[1] not in ("on", "off"):
                raise ValueError("usage: permissions full-access on|off")
            p.fullAccess = args[1] == "on"
        elif verb == "enable":
            p.enabled = True
        elif verb == "disable":
            p.enabled = False
        elif verb == "max-messages":
            try:
                value = int(args[1]) if len(args) == 2 else 0
            except ValueError:
                value = 0
            if not 1 <= value <= 100:
                raise ValueError("usage: permissions max-messages <1-100>")
            p.maxMessages = value
        elif verb == "reset":
            p = TelegramPermissions()
        else:
            raise ValueError("usage: permissions show|set|full-access|block|unblock|enable|disable|max-messages|reset")
        return p

    def rule(self, action: str) -> str:
        return self.actions.get(action) or CATALOG.default_rules.get(action, "deny")

    def is_blocked(self, *names: Any) -> bool:
        blocked = {c.strip().lower().lstrip("@") for c in self.blockedChats}
        return any(str(n).strip().lower().lstrip("@") in blocked for n in names if n not in (None, ""))


# ---------------------------------------------------------------------------------------------------------------------
# The decision

Verdict = Literal["allow", "ask", "deny"]


@dataclass
class Decision:
    verdict: Verdict
    reason: str = ""  # model-readable text when denied; why it asks otherwise
    rule: str = ""  # the configured rule


@dataclass
class CallInfo:
    action: str
    chat: str | None = None  # assistant chat that made the call (session's chat)
    source: str = "chat"  # chat | hook | watch | schedule | task | host
    plan: bool = False  # plan turn: writes refused
    lockdown: bool = False
    bulk: int = 1  # how many items a write touches (mass action guard)
    params: dict | None = None  # the call's arguments (WRITE_ARGS turn some reads into writes)


BULK_ASK = 5  # a write that touches more than this many items always asks


def decide(p: TelegramPermissions, info: CallInfo) -> Decision:
    """Allow / ask / deny for one action before its target is known (target checks: `check_target`)."""
    tool = CATALOG.get(info.action)
    if tool is None:
        return Decision("deny", f"unknown Telegram action {info.action}")
    if not p.enabled:
        return Decision("deny", "The user turned off Telegram actions for the agent (Dictator › Telegram).")
    writes = tool.writes
    base_rule = tool.rule
    if info.params and any(info.params.get(k) not in (None, "") for k in WRITE_ARGS.get(info.action, ())):
        writes, base_rule = True, "confirm"
    if info.lockdown and (
        base_rule != "allow" or info.action in LOCKDOWN_INTERACTIVE or info.action in LOCKDOWN_BUILDING
    ):
        return Decision(
            "deny",
            f"Lockdown Mode is on in Dictator: telegram/{info.action} is turned off. "
            "Tell the user it needs Lockdown Mode off.",
        )
    if is_eval_chat(info.chat) and info.action not in EVAL_READ_ACTIONS and info.action != "batch":
        return Decision("deny", f"Evaluation chats are read-only: {info.action} is not allowed here.")
    if info.plan and writes:
        return Decision(
            "deny",
            f"This is a planning turn: {info.action} changes things, so it is not run now. Put it in the plan instead.",
        )
    rule = p.rule(info.action)
    if base_rule != tool.rule:
        rule = stricter(rule, base_rule)
    if rule == "deny":
        return Decision(
            "deny",
            f"The user set {info.action} to Never in Dictator › Telegram permissions. "
            "Tell them; don't try another way.",
            rule,
        )
    automated = info.source not in ("chat", "host")
    if writes and info.bulk > BULK_ASK:
        return Decision("ask", f"touches {info.bulk} items", rule)
    if rule == "allow" and not (automated and writes and base_rule != "allow"):
        return Decision("allow", rule=rule)
    if p.fullAccess and rule == "confirm":
        if info.action in FULL_ACCESS_ASKS:
            return Decision("ask", "still asks under Full Access", rule)
        if automated and writes:
            return Decision("ask", "written by a hook or an automation", rule)
        return Decision("allow", "Full Access", rule)
    return Decision("ask", "rule is Ask", rule)


def check_target(p: TelegramPermissions, *, peer_id: int | None, names: list[Any], secret: bool = False) -> str | None:
    """Hard rules on the resolved chat: model-readable refusal, or None."""
    if secret:
        return "Secret chats are never available to the agent."
    if peer_id == SERVICE_NOTIFICATIONS:
        return "Telegram's service notifications (777000) are never available to the agent: they carry login codes."
    if p.is_blocked(peer_id, *names):
        return "The user blocked this chat for the agent in Dictator › Telegram permissions. Don't try another way."
    return None


# ---------------------------------------------------------------------------------------------------------------------
# Store


class PermissionStore:
    """Loads and saves telegram-permissions.json under the seal (when the seal component is there)."""

    def __init__(self, path: Path, seal: Any = None, log: Callable[[str], None] | None = None):
        self.path = path
        self._lock = threading.RLock()
        self._log = log or (lambda _m: None)
        self._seal_state = getattr(seal, "state", seal) if seal is not None else None
        self._cache: tuple[float, TelegramPermissions] | None = None
        if self._seal_state is not None:
            try:
                self._seal_state.register(TelegramPermissions, path, self._read_unsealed)
            except Exception as e:  # an older seal: run unsealed rather than not at all
                self._log(f"seal register failed: {e!r}")
                self._seal_state = None

    def _read_unsealed(self) -> TelegramPermissions:
        return TelegramPermissions.from_json(load_json(self.path, dict))

    def _write(self, p: TelegramPermissions) -> None:
        atomic_write_json(self.path, p.to_json())

    def load(self) -> TelegramPermissions:
        with self._lock:
            try:
                mtime = self.path.stat().st_mtime
            except FileNotFoundError:
                mtime = -1.0
            if self._cache and self._cache[0] == mtime:
                return self._cache[1]
            p = self._read_unsealed()
            if self._seal_state is not None:
                try:
                    p, _verified = self._seal_state.resolve(p, self.path, rewrite=self._write)
                except Exception as e:
                    self._log(f"seal resolve failed, strictest settings apply: {e!r}")
                    p = p.strictest()
            try:
                mtime = self.path.stat().st_mtime
            except FileNotFoundError:
                mtime = -1.0
            self._cache = (mtime, p)
            return p

    def save(self, p: TelegramPermissions) -> None:
        with self._lock:
            if self._seal_state is not None:
                self._seal_state.refuse_while_locked(self.path)
            self._write(p)
            if self._seal_state is not None:
                try:
                    self._seal_state.did_write(p, self.path)
                except Exception as e:
                    self._log(f"seal did_write failed: {e!r}")
            self._cache = None

    def change(self, fn: Callable[[TelegramPermissions], TelegramPermissions]) -> TelegramPermissions:
        with self._lock:
            new = fn(self.load())
            self.save(new)
            return new
