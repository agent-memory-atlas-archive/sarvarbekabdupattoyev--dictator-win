"""Tamper-evident security settings (port of StateSeal.swift and PairingSeal.swift, study 02 §3.3-3.4).

StateSeal
    Security-relevant settings live in ordinary JSON files (config.json, telegram-permissions.json, ...),
    which anything running as the user can edit. Each guarded part is also kept in a *sealed snapshot*
    `seals/state-seal.json` = {"version":1, "files":{name: object}, "extras":{...}, "mac": HMAC-SHA256}.
    The HMAC key is the DPAPI secret `seal-key` (32 random bytes, base64). On load the file state is
    compared with the last trusted value (memory, else the snapshot):

    * equal                    -> trusted;
    * the edit only tightens   -> kept and re-sealed;
    * the edit loosens         -> the file is copied aside (`<stem>.rejected-<ms>.json`), rewritten to
                                  `edited.meet(base)`, re-sealed, journalled and reported (`on_rejected`).

    If the key can't be read (DPAPI failure, profile not loaded) the strictest merge applies and writes to
    guarded files are refused (`refuse_while_locked`). A snapshot that fails its HMAC, or that vanished
    after the marker `seals/sealed` was written, counts as "no sealed state": the strictest settings apply
    until the user changes them in Dictator. First run seals the launch state as it is.

    Threat model (Windows): DPAPI binds the key to the user, not to Dictator, so a program running as the
    same user can still forge a seal. The seal stops naive edits of the JSON files (and anything that can
    write files but not call DPAPI), not same-user malware. See docs/ARCHITECTURE.md "Security model".

PairingSeal
    `config.json` has `paired` and `pairingSeal` = base64(HMAC-SHA256(key, "dictator.telegram-paired.v1")),
    key = 32 random bytes in the DPAPI secret `telegram-pairing-key` (kept apart from `seal-key` so
    unpairing can rotate it without touching the settings seal). Paired only if the HMAC verifies; key
    missing -> unpaired; secret unreadable -> unverified.

Usage (other areas):
    seals = harness.components["seal"]                 # Seals
    seals.state.register(TelegramPermissionsState, path, reader)
    state, verified = seals.state.resolve(edited, path, rewrite=write_fn)   # after reading the file
    seals.state.did_write(state, path)                  # after the app itself wrote it
    seals.check_config()                                # re-check config.json guards
    seals.save_config(lockdown=True)                    # app-side config change (re-seals)
    seals.pairing_state() / seals.mark_paired() / seals.unpair()
"""
# ruff: noqa: BLE001, S110, S112 - a broken store, desk or hook must never take the proxy down
from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol, Self, TypeVar

from .jsonstore import atomic_write_bytes

SEAL_KEY = "seal-key"
PAIRING_KEY = "telegram-pairing-key"
SNAPSHOT_NAME = "state-seal.json"
MARKER_NAME = "sealed"

S = TypeVar("S", bound="SealableState")


class SealLocked(Exception):
    """The seal key can't be read; guarded settings may not be changed right now."""

    def __init__(self) -> None:
        super().__init__("Dictator can't read its protected key right now (Windows DPAPI); "
                         "security settings can't be changed until it can.")


# ---------------------------------------------------------------------------
# Sealable states
# ---------------------------------------------------------------------------

class SealableState(Protocol):
    seal_name: ClassVar[str]

    def seal_object(self) -> dict[str, Any]: ...

    @classmethod
    def from_seal_object(cls, obj: dict[str, Any]) -> Self | None: ...

    def meet(self, other: Self) -> Self:
        """The most restrictive combination of both."""
        ...

    def strictest(self) -> Self: ...


STRICTNESS = {"deny": 0, "confirm": 1, "allow": 2}


def stricter(left: str, right: str) -> str:
    """deny < confirm < allow; unknown rules count as deny (HarnessToolHandler.stricter)."""
    chosen = left if STRICTNESS.get(left, 0) <= STRICTNESS.get(right, 0) else right
    return chosen if chosen in STRICTNESS else "deny"


def is_looser_limit(limit: int, current: int) -> bool:
    """UsageCounter.isLooser: 0 = unlimited."""
    if limit == 0:
        return current != 0
    return current != 0 and limit > current


def tighter_limit(left: int, right: int) -> int:
    return right if is_looser_limit(left, right) else left


@dataclass
class ConfigGuards:
    """The sealed subset of config.json (ConfigGuards upstream)."""
    seal_name: ClassVar[str] = "config"
    strictest_daily_limit: ClassVar[int] = 100

    lockdown: bool = False
    lockdownRestore: dict[str, bool] | None = None
    internet: bool = True
    autoApprove: bool = True
    dailyRequestLimit: int = 0
    providerConfigured: bool = False
    bypassPermissions: bool = False

    FIELDS: ClassVar[tuple[str, ...]] = ("lockdown", "lockdownRestore", "internet", "autoApprove",
                                         "dailyRequestLimit", "providerConfigured", "bypassPermissions")

    @classmethod
    def from_config(cls, config: Any) -> ConfigGuards:
        restore = getattr(config, "lockdownRestore", None)
        return cls(lockdown=bool(config.lockdown),
                   lockdownRestore=_restore(restore) if isinstance(restore, dict) else None,
                   internet=bool(config.internet), autoApprove=bool(config.autoApprove),
                   dailyRequestLimit=int(config.dailyRequestLimit),
                   providerConfigured=bool(config.providerConfigured),
                   bypassPermissions=bool(getattr(config, "bypassPermissions", False)))

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.FIELDS}

    def seal_object(self) -> dict[str, Any]:
        obj: dict[str, Any] = {"lockdown": self.lockdown, "internet": self.internet, "autoApprove": self.autoApprove,
                               "dailyRequestLimit": self.dailyRequestLimit,
                               "providerConfigured": self.providerConfigured,
                               "bypassPermissions": self.bypassPermissions}
        if self.lockdownRestore is not None:
            obj["lockdownRestore"] = _restore(self.lockdownRestore)
        return obj

    @classmethod
    def from_seal_object(cls, obj: dict[str, Any]) -> ConfigGuards | None:
        try:
            lockdown, internet, auto = obj["lockdown"], obj["internet"], obj["autoApprove"]
            limit = obj["dailyRequestLimit"]
        except (KeyError, TypeError):
            return None
        if not all(isinstance(v, bool) for v in (lockdown, internet, auto)) or isinstance(limit, bool) \
                or not isinstance(limit, (int, float)):
            return None
        restore = obj.get("lockdownRestore")
        return cls(lockdown=lockdown, internet=internet, autoApprove=auto, dailyRequestLimit=int(limit),
                   providerConfigured=obj.get("providerConfigured") is True,
                   bypassPermissions=obj.get("bypassPermissions") is True,
                   lockdownRestore=_restore(restore) if isinstance(restore, dict) else None)

    def _restore_values(self) -> dict[str, bool]:
        if self.lockdown:
            return _restore(self.lockdownRestore or {})
        return {"internet": self.internet, "autoApprove": self.autoApprove}

    def meet(self, other: ConfigGuards) -> ConfigGuards:
        result = dataclasses.replace(self)
        result.lockdown = self.lockdown or other.lockdown
        result.internet = self.internet and other.internet and not result.lockdown
        result.autoApprove = self.autoApprove and other.autoApprove and not result.lockdown
        result.dailyRequestLimit = tighter_limit(self.dailyRequestLimit, other.dailyRequestLimit)
        result.providerConfigured = self.providerConfigured or other.providerConfigured
        # on only if both sides say on, and never under Lockdown (turning it on is the loosening)
        result.bypassPermissions = self.bypassPermissions and other.bypassPermissions and not result.lockdown
        if result.lockdown:
            mine, theirs = self._restore_values(), other._restore_values()
            result.lockdownRestore = {"internet": mine["internet"] and theirs["internet"],
                                      "autoApprove": mine["autoApprove"] and theirs["autoApprove"]}
        else:
            result.lockdownRestore = None
        return result

    def strictest(self) -> ConfigGuards:
        return ConfigGuards(lockdown=True, internet=False, autoApprove=False,
                            lockdownRestore={"internet": False, "autoApprove": False},
                            dailyRequestLimit=tighter_limit(self.dailyRequestLimit, self.strictest_daily_limit),
                            providerConfigured=True)


def _restore(value: dict[str, Any]) -> dict[str, bool]:
    return {"internet": value.get("internet") is True, "autoApprove": value.get("autoApprove") is True}


@dataclass
class TelegramPermissionsState:
    """telegram-permissions.json, same schema and merge rules as upstream (for dictator.telegram)."""
    seal_name: ClassVar[str] = "telegram-permissions"

    enabled: bool = True
    fullAccess: bool = False
    actions: dict[str, str] = field(default_factory=dict)
    blockedChats: list[str] = field(default_factory=list)
    maxMessages: int = 30

    def seal_object(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "fullAccess": self.fullAccess, "actions": dict(self.actions),
                "blockedChats": list(self.blockedChats), "maxMessages": self.maxMessages}

    @classmethod
    def from_seal_object(cls, obj: dict[str, Any]) -> TelegramPermissionsState:
        actions = obj.get("actions") if isinstance(obj.get("actions"), dict) else {}
        blocked = obj.get("blockedChats") if isinstance(obj.get("blockedChats"), list) else []
        max_messages = obj.get("maxMessages")
        return cls(enabled=obj.get("enabled", True) is not False, fullAccess=obj.get("fullAccess") is True,
                   actions={str(k): str(v) for k, v in actions.items()},
                   blockedChats=[str(c) for c in blocked],
                   maxMessages=max_messages if isinstance(max_messages, int) and not isinstance(max_messages, bool)
                   else 30)

    def meet(self, other: TelegramPermissionsState) -> TelegramPermissionsState:
        blocked = {c.lower() for c in self.blockedChats}
        return TelegramPermissionsState(
            enabled=self.enabled and other.enabled, fullAccess=self.fullAccess and other.fullAccess,
            actions={a: stricter(self.actions.get(a, "deny"), other.actions.get(a, "deny"))
                     for a in set(self.actions) | set(other.actions)},
            blockedChats=self.blockedChats + [c for c in other.blockedChats if c.lower() not in blocked],
            maxMessages=min(self.maxMessages, other.maxMessages))

    def strictest(self) -> TelegramPermissionsState:
        return TelegramPermissionsState(enabled=self.enabled, fullAccess=False,
                                        actions={a: stricter(r, "confirm") for a, r in self.actions.items()},
                                        blockedChats=list(self.blockedChats), maxMessages=min(self.maxMessages, 30))


@dataclass
class ScriptRulesState:
    """`{enabled, scripts{name: deny|confirm|allow}}` (MacPermissions upstream; Windows scripts for winctl)."""
    seal_name: ClassVar[str] = "mac-permissions"

    enabled: bool = True
    scripts: dict[str, str] = field(default_factory=dict)

    def seal_object(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "scripts": dict(self.scripts)}

    @classmethod
    def from_seal_object(cls, obj: dict[str, Any]) -> ScriptRulesState:
        scripts = obj.get("scripts") if isinstance(obj.get("scripts"), dict) else {}
        return cls(enabled=obj.get("enabled", True) is not False, scripts={str(k): str(v) for k, v in scripts.items()})

    def meet(self, other: ScriptRulesState) -> ScriptRulesState:
        return ScriptRulesState(enabled=self.enabled and other.enabled,
                                scripts={s: stricter(self.scripts.get(s, "deny"), other.scripts.get(s, "deny"))
                                         for s in set(self.scripts) | set(other.scripts)})

    def strictest(self) -> ScriptRulesState:
        return ScriptRulesState(enabled=self.enabled, scripts={s: stricter(r, "confirm") for s, r in self.scripts.items()})


# ---------------------------------------------------------------------------
# StateSeal
# ---------------------------------------------------------------------------

def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _decode(data: bytes | None) -> dict[str, Any] | None:
    if data is None:
        return None
    try:
        value = json.loads(data)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


Snapshot = tuple[Literal["known", "missing", "unavailable"], dict[str, dict[str, Any]]]


class StateSeal:
    def __init__(self, directory: Path, secrets: Any, journal: Any = None, *, key_name: str = SEAL_KEY):
        self.directory = Path(directory)
        self.secrets = secrets
        self.journal = journal
        self.key_name = key_name
        self.on_rejected: Callable[[str, str | None], None] = lambda _file, _aside: None
        self._lock = threading.RLock()
        self._files: dict[str, Path] = {}
        self._types: dict[str, type] = {}
        self._raw: dict[str, Callable[[], dict[str, Any]]] = {}
        self._sealed: dict[str, dict[str, Any]] | None = None
        self._extras: dict[str, dict[str, Any]] = {}
        self._pending_extras = False
        self._trusted: dict[str, bytes] = {}
        self._pending: set[str] = set()
        self._last_rejected: dict[str, bytes] = {}
        self._launch: dict[str, dict[str, Any]] = {}
        self._key: bytes | None = None

    # --- paths ---
    @property
    def snapshot_path(self) -> Path:
        return self.directory / SNAPSHOT_NAME

    @property
    def marker_path(self) -> Path:
        return self.directory / MARKER_NAME

    @property
    def was_sealed_before(self) -> bool:
        return self.marker_path.exists()

    def _log(self, message: str) -> None:
        if self.journal is not None:
            self.journal.write("seal", message)

    # --- registration ---
    def register(self, cls: type, path: Path, reader: Callable[[], Any]) -> None:
        name = cls.seal_name
        with self._lock:
            self._files[name] = Path(path).resolve()
            self._types[name] = cls
            self._raw[name] = lambda: reader().seal_object()

    def guards(self, path: Path) -> bool:
        with self._lock:
            return Path(path).resolve() in self._files.values()

    # --- key ---
    def _read_key(self, create: bool) -> tuple[Literal["key", "missing", "unavailable"], bytes | None]:
        if self._key is not None:
            return "key", self._key
        try:
            text = self.secrets.get(self.key_name)
        except Exception:
            return "unavailable", None
        if text is None:
            if not create:
                return "missing", None
            key = os.urandom(32)
            try:
                self.secrets.set(self.key_name, base64.b64encode(key).decode())
            except Exception:
                return "unavailable", None
            self._key = key
            return "key", key
        try:
            key = base64.b64decode(text, validate=True)
        except ValueError:
            return "unavailable", None
        if len(key) != 32:
            return "unavailable", None
        self._key = key
        return "key", key

    @staticmethod
    def _mac(key: bytes, body: dict[str, Any]) -> str:
        return hmac.new(key, canonical(body), hashlib.sha256).hexdigest()

    # --- snapshot ---
    def _read_snapshot(self) -> Snapshot:
        if self._sealed is not None:
            return "known", self._sealed
        try:
            raw = self.snapshot_path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError:
            return "unavailable", {}
        status, key = self._read_key(create=False)
        if status == "unavailable":
            return "unavailable", {}
        if raw is None:
            return "missing", {}
        obj = _decode(raw)
        files = obj.get("files") if obj else None
        if key is None or not isinstance(files, dict) or not isinstance(obj.get("mac"), str):
            self._log("the sealed settings couldn't be read; the strictest settings apply")
            self._sealed = {}
            return "known", {}
        body = {k: obj[k] for k in ("version", "files", "extras") if k in obj}
        if not hmac.compare_digest(self._mac(key, body), obj["mac"]):
            self._log("the sealed settings were changed outside Dictator; the strictest settings apply")
            self.on_rejected(SNAPSHOT_NAME, None)
            self._sealed = {}
            return "known", {}
        self._sealed = {k: v for k, v in files.items() if isinstance(v, dict)}
        extras = obj.get("extras")
        if isinstance(extras, dict):
            self._extras = {k: v for k, v in extras.items() if isinstance(v, dict)}
        return "known", self._sealed

    def _write_snapshot(self, states: dict[str, dict[str, Any]]) -> bool:
        _status, key = self._read_key(create=True)
        if key is None:
            return False
        body = {"version": 1, "files": states, "extras": self._extras}
        data = dict(body, mac=self._mac(key, body))
        try:
            atomic_write_bytes(self.snapshot_path, json.dumps(data, sort_keys=True, indent=1).encode("utf-8"))
            if not self.was_sealed_before:
                atomic_write_bytes(self.marker_path, b"1")
        except OSError:
            return False
        self._sealed = states
        self._pending_extras = False
        return True

    def _seal(self, name: str, obj: dict[str, Any]) -> bool:
        status, states = self._read_snapshot()
        if status != "known":
            self._pending.add(name)
            return False
        if name in states and canonical(states[name]) == canonical(obj):
            self._pending.discard(name)
            return True
        nxt = dict(states)
        nxt[name] = obj
        if not self._write_snapshot(nxt):
            self._log(f"couldn't seal {name}; it is sealed at the next chance")
            self._pending.add(name)
            return False
        self._pending.discard(name)
        return True

    def _first_seal(self) -> None:
        if self.was_sealed_before:
            self._log("the sealed settings are gone; the strictest settings apply until the user changes them in "
                      "Dictator")
            self.on_rejected(SNAPSHOT_NAME, None)
            if not self._write_snapshot({}):
                self._sealed = {}
            return
        if not self._write_snapshot(dict(self._launch)):
            self._log("couldn't seal the settings yet")
            return
        for name, obj in self._launch.items():
            self._trusted[name] = canonical(obj)
        self._log(f"sealed {', '.join(sorted(self._launch))} as they were")

    def migrate(self) -> None:
        """Call once at launch, after every state is registered."""
        with self._lock:
            for name, read in self._raw.items():
                if name not in self._launch:
                    try:
                        self._launch[name] = read()
                    except Exception:
                        continue
            status, _ = self._read_snapshot()
            if status == "known":
                for name in list(self._pending):
                    obj = _decode(self._trusted.get(name))
                    if obj is not None:
                        self._seal(name, obj)
            elif status == "missing":
                self._first_seal()
            else:
                self._log("the protected key can't be read yet; the strictest settings apply until it can")

    # --- extras ---
    def extra(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            self._read_snapshot()
            return self._extras.get(key)

    def set_extra(self, key: str, value: dict[str, Any] | None) -> None:
        with self._lock:
            if value is None:
                self._extras.pop(key, None)
            else:
                self._extras[key] = value
            status, states = self._read_snapshot()
            if status != "known" or not self._write_snapshot(states):
                self._pending_extras = True

    # --- verification ---
    @property
    def can_verify(self) -> bool:
        with self._lock:
            return self._read_snapshot()[0] == "known"

    def refuse_while_locked(self, path: Path) -> None:
        if self.guards(path) and not self.can_verify:
            raise SealLocked()

    def did_write(self, state: Any, path: Path | None = None) -> None:
        """The app wrote `state` itself: trust it and re-seal."""
        name = state.seal_name
        obj = state.seal_object()
        with self._lock:
            if path is not None and self._files.get(name) != Path(path).resolve():
                return
            self._trusted[name] = canonical(obj)
            self._last_rejected.pop(name, None)
            self._seal(name, obj)

    def resolve(self, edited: S, path: Path, rewrite: Callable[[S], None] | None = None) -> tuple[S, bool]:
        """Return (state to use, verified). `rewrite` writes the resolved state back to the file."""
        name = edited.seal_name
        cls = type(edited)
        data = canonical(edited.seal_object())
        with self._lock:
            if self._files.get(name) != Path(path).resolve():
                return edited, True
            status, states = self._read_snapshot()
            if status == "missing":
                if not self._launch:
                    for key, read in self._raw.items():
                        try:
                            self._launch[key] = read()
                        except Exception:
                            pass
                self._first_seal()
                status, states = self._read_snapshot()
            memory_obj = _decode(self._trusted.get(name))
            memory = cls.from_seal_object(memory_obj) if memory_obj is not None else None
            if status != "known":
                if self._trusted.get(name) == data:
                    return edited, False
                return edited.meet(memory if memory is not None else edited.strictest()), False
            if self._pending_extras:
                self._write_snapshot(states)
            if self._trusted.get(name) == data:
                if name in self._pending:
                    obj = _decode(data)
                    if obj is not None:
                        self._seal(name, obj)
                return edited, True
            last = cls.from_seal_object(states[name]) if name in states else None
            if memory is None and last is not None and canonical(last.seal_object()) == data:
                self._trusted[name] = data
                return edited, True
            base = memory if memory is not None else last if last is not None else edited.strictest()
            resolved = edited.meet(base)
            resolved_obj = resolved.seal_object()
            if canonical(resolved_obj) == data:
                self._trusted[name] = data
                self._seal(name, resolved_obj)
                self._log(f"{Path(path).name} was changed outside Dictator; the change only tightens, so it is kept")
                return edited, True
            if self._last_rejected.get(name) == data and memory is not None:
                return memory, True
            aside = self._keep_aside(Path(path))
            if rewrite is not None:
                try:
                    rewrite(resolved)
                except Exception as e:
                    self._log(f"couldn't rewrite {Path(path).name}: {e}")
            self._trusted[name] = canonical(resolved_obj)
            self._seal(name, resolved_obj)
            self._last_rejected[name] = data
            reason = ("it has no sealed state, so the strictest settings apply" if last is None and memory is None
                      else "the part that gives the agent more is ignored")
            kept = f" (the edited file is kept as {aside})" if aside else ""
            self._log(f"{Path(path).name} was changed outside Dictator; {reason}{kept}")
            self.on_rejected(Path(path).name, aside)
            return resolved, True

    @staticmethod
    def _keep_aside(path: Path) -> str | None:
        if not path.exists():
            return None
        aside = path.with_name(f"{path.stem}.rejected-{int(time.time() * 1000)}.json")
        try:
            shutil.copyfile(path, aside)
        except OSError:
            return None
        return aside.name


# ---------------------------------------------------------------------------
# PairingSeal
# ---------------------------------------------------------------------------

PAIRING_LABEL = b"dictator.telegram-paired.v1"
PairingState = Literal["paired", "unpaired", "unverified"]


def pairing_seal(key: bytes) -> str:
    return base64.b64encode(hmac.new(key, PAIRING_LABEL, hashlib.sha256).digest()).decode()


def pairing_verify(seal: str, key: bytes | None) -> bool:
    if key is None or not seal:
        return False
    try:
        given = base64.b64decode(seal, validate=True)
    except ValueError:
        return False
    return hmac.compare_digest(given, hmac.new(key, PAIRING_LABEL, hashlib.sha256).digest())


class SealKey:
    """A 32-byte key in one DPAPI secret (SealKey upstream)."""

    def __init__(self, secrets: Any, name: str):
        self.secrets = secrets
        self.name = name
        self._lock = threading.Lock()
        self._cached: bytes | None = None

    def read(self) -> tuple[Literal["key", "missing", "unavailable"], bytes | None]:
        with self._lock:
            return self._read()

    def _read(self) -> tuple[Literal["key", "missing", "unavailable"], bytes | None]:
        if self._cached is not None:
            return "key", self._cached
        try:
            text = self.secrets.get(self.name)
        except Exception:
            return "unavailable", None
        if text is None:
            return "missing", None
        try:
            data = base64.b64decode(text, validate=True)
        except ValueError:
            return "unavailable", None
        if len(data) != 32:
            return "unavailable", None
        self._cached = data
        return "key", data

    def create(self) -> tuple[Literal["key", "missing", "unavailable"], bytes | None]:
        with self._lock:
            current = self._read()
            if current[0] != "missing":
                return current
            fresh = os.urandom(32)
            try:
                self.secrets.set(self.name, base64.b64encode(fresh).decode())
            except Exception:
                return "unavailable", None
            self._cached = fresh
            return "key", fresh

    def rotate(self) -> bool:
        with self._lock:
            fresh = os.urandom(32)
            try:
                self.secrets.set(self.name, base64.b64encode(fresh).decode())
            except Exception:
                self._cached = None
                return False
            self._cached = fresh
            return True

    def forget(self) -> bool:
        with self._lock:
            self._cached = None
            try:
                return bool(self.secrets.delete(self.name))
            except Exception:
                return False


# ---------------------------------------------------------------------------
# The component registered as harness.components["seal"]
# ---------------------------------------------------------------------------

class Seals:
    def __init__(self, harness: Any):
        self.harness = harness
        self.state = StateSeal(harness.paths.seals, harness.secrets, harness.journal)
        self.pairing_keys = SealKey(harness.secrets, PAIRING_KEY)
        self.pairing_renewal = False          # UI: ask to pair again once (pre-seal installs)
        self.state.register(ConfigGuards, harness.paths.config,
                            lambda: ConfigGuards.from_config(harness.config_store.load()))
        self._config_mtime: float | None = None

    def migrate(self) -> None:
        self.state.migrate()
        self.check_config(force=True)

    # --- config.json guards ---
    def check_config(self, force: bool = False) -> bool:
        """Re-read config.json if it changed on disk and apply the seal. Returns True if verified."""
        path = self.harness.paths.config
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        if not force and mtime == self._config_mtime:
            return True
        store = self.harness.config_store
        config = store.load()
        edited = ConfigGuards.from_config(config)

        def rewrite(resolved: ConfigGuards) -> None:
            store.set(**resolved.changes())

        resolved, verified = self.state.resolve(edited, path, rewrite)
        if resolved != edited and verified is False:
            # Key unreadable: use the strictest merge in memory only. Held, not just set on the object: a later
            # save of an unrelated setting writes config.json's own values for these fields, never these.
            store.hold(**resolved.changes())
        try:
            self._config_mtime = path.stat().st_mtime
        except OSError:
            self._config_mtime = None
        return verified

    def save_config(self, **changes: Any) -> Any:
        """App-side config change: writes config.json and re-seals the guarded part."""
        store = self.harness.config_store
        if any(k in ConfigGuards.FIELDS for k in changes):
            self.state.refuse_while_locked(self.harness.paths.config)
            if getattr(store, "held", False):
                # the key is readable again: drop the strictest values held in memory and check the file anew
                self.check_config(force=True)
        config = store.set(**changes)
        if not getattr(store, "held", False):
            # (key still unreadable: memory holds the strictest values and the file its own; seal neither)
            self.state.did_write(ConfigGuards.from_config(config), self.harness.paths.config)
        try:
            self._config_mtime = self.harness.paths.config.stat().st_mtime
        except OSError:
            pass
        return config

    # --- pairing ---
    def pairing_state(self, config: Any = None) -> PairingState:
        config = config or self.harness.config
        if not config.paired:
            return "unpaired"
        if not config.pairingSeal:
            if not self.pairing_renewal:
                self.pairing_renewal = True
                self.harness.journal.write("pairing", "Telegram was connected before pairing was sealed; it asks to "
                                                      "connect again once instead of trusting the old flag")
            return "unpaired"
        status, key = self.pairing_keys.read()
        if status == "key":
            return "paired" if pairing_verify(config.pairingSeal, key) else "unpaired"
        return "unpaired" if status == "missing" else "unverified"

    def is_paired(self) -> bool:
        return self.pairing_state() == "paired"

    def mark_paired(self) -> bool:
        """Seal pairing in config.json. False when the protected key can't be used (answer 503)."""
        _status, key = self.pairing_keys.create()
        if key is None:
            self.harness.journal.write("pairing", "couldn't create the pairing key")
            return False
        self.harness.config_store.set(paired=True, pairingSeal=pairing_seal(key))
        self.pairing_renewal = False
        return True

    def unpair(self) -> None:
        self.harness.config_store.set(paired=False, pairingSeal="")
        for _ in range(3):
            if self.pairing_keys.rotate():
                return
        self.pairing_keys.forget()
