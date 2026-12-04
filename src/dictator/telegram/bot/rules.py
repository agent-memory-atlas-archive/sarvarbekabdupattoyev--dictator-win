"""Pure rules: owner, pairing, who is heard, refusal throttle, backoff, state machine (TelegramBotRules.swift).

Study 04 §4-§6. Nothing here does I/O; times are passed in as epoch seconds.
"""
from __future__ import annotations

import hmac
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import media

# ---------------------------------------------------------------------------
# Owner
# ---------------------------------------------------------------------------


@dataclass
class Owner:
    user_id: int
    chat_id: int
    name: str
    username: str | None = None
    paired: str = ""            # ISO-8601

    def json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"userId": self.user_id, "chatId": self.chat_id, "name": self.name,
                               "paired": self.paired}
        if self.username:
            out["username"] = self.username
        return out

    @classmethod
    def from_json(cls, data: Any) -> Owner | None:
        if not isinstance(data, dict) or not isinstance(data.get("userId"), int) or not isinstance(
                data.get("chatId"), int):
            return None
        return cls(data["userId"], data["chatId"], str(data.get("name") or data["userId"]),
                   data.get("username") if isinstance(data.get("username"), str) else None,
                   str(data.get("paired") or ""))

    @property
    def title(self) -> str:
        return f"{self.name} (@{self.username})" if self.username else self.name


@dataclass
class User:
    id: int
    is_bot: bool = False
    first_name: str = ""
    last_name: str = ""
    username: str | None = None
    language_code: str | None = None

    @classmethod
    def from_json(cls, data: Any) -> User | None:
        if not isinstance(data, dict) or not isinstance(data.get("id"), int) or isinstance(data.get("id"), bool):
            return None
        return cls(data["id"], data.get("is_bot") is True, str(data.get("first_name") or ""),
                   str(data.get("last_name") or ""),
                   data.get("username") if isinstance(data.get("username"), str) else None,
                   data.get("language_code") if isinstance(data.get("language_code"), str) else None)

    @property
    def display_name(self) -> str:
        full = " ".join(p for p in (self.first_name, self.last_name) if p)
        return full or (f"@{self.username}" if self.username else str(self.id))


# ---------------------------------------------------------------------------
# Pairing (§5)
# ---------------------------------------------------------------------------

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
PAIRING_LIFETIME = 600.0
ATTEMPTS_PER_SENDER = 5
ATTEMPTS_PER_CODE = 20
PAIRING_WINDOW = 600.0


@dataclass
class Code:
    value: str
    expires: float
    failures: int = 0

    @property
    def display(self) -> str:
        half = len(self.value) // 2
        return f"{self.value[:half]}-{self.value[half:]}"


class Pairing:
    """Outcomes: paired | wrong | malformed | expired | noCode | limited."""

    def __init__(self) -> None:
        self.code: Code | None = None
        self.burned = False
        self._failures: dict[int, list[float]] = {}

    def active(self, now: float) -> Code | None:
        return self.code if self.code is not None and now < self.code.expires else None

    def begin(self, now: float, random: Callable[[int], int] = secrets.randbelow) -> Code:
        value = "".join(ALPHABET[random(len(ALPHABET))] for _ in range(CODE_LENGTH))
        self.code = Code(value, now + PAIRING_LIFETIME)
        self.burned = False
        return self.code

    def cancel(self) -> None:
        self.code = None
        self.burned = False

    @staticmethod
    def normalize(text: str) -> str:
        return "".join(c for c in text.upper() if c.isalnum())

    @staticmethod
    def well_formed(normalized: str) -> bool:
        return len(normalized) == CODE_LENGTH and all(c in ALPHABET for c in normalized)

    def attempt(self, text: str, sender: int, now: float) -> str:
        self._failures = {k: r for k, v in self._failures.items()
                          if (r := [d for d in v if now - d < PAIRING_WINDOW])}
        if len(self._failures.get(sender, [])) >= ATTEMPTS_PER_SENDER:
            return "limited"
        current = self.code
        if current is None:
            return "noCode"
        if now >= current.expires:
            self.code = None
            return "expired"
        given = self.normalize(text)
        if not self.well_formed(given):
            return "malformed"
        if hmac.compare_digest(given.encode(), current.value.encode()):
            self.code = None
            self._failures.pop(sender, None)
            return "paired"
        self._failures.setdefault(sender, []).append(now)
        current.failures += 1
        if current.failures >= ATTEMPTS_PER_CODE:
            self.code = None
            self.burned = True
        return "wrong"


# ---------------------------------------------------------------------------
# Who is heard (§6)
# ---------------------------------------------------------------------------

STALE_AFTER = 600.0
EPHEMERAL_STALE = 60.0
FORWARD_KEYS = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name", "forward_date",
                "forward_signature", "is_automatic_forward")
GROUP_KINDS = ("ask", "tldr", "draft")


@dataclass
class GroupCommand:
    kind: str
    argument: str
    chat: int
    title: str
    thread: int | None
    ephemeral: int
    user: int


@dataclass
class Inbound:
    """kind: ignore | stranger | pair | owner | ownerMedia | ownerStop | ownerHello | ownerNotice | ownerCommand."""
    kind: str
    reason: str = ""                  # ignore reason / notice name
    text: str = ""                    # owner text / pairing code
    user: User | None = None
    user_id: int = 0
    chat: int = 0
    incoming: media.Incoming | None = None
    command: GroupCommand | None = None


def is_automated(message: dict[str, Any]) -> bool:
    if message.get("sender_business_bot") is not None:
        return True
    if "is_from_offline" in message and message["is_from_offline"] is not None:
        return message["is_from_offline"] is not False
    return False


def command(text: str) -> tuple[str, str] | None:
    if not text.startswith("/"):
        return None
    parts = [p for p in re.split(r"[ \n]", text, maxsplit=1)]
    head = parts[0]
    if not head:
        return None
    name = head.split("@", 1)[0].lower()
    return name, parts[1].strip() if len(parts) > 1 else ""


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def classify(update: dict[str, Any], owner: Owner | None, now: float) -> Inbound:
    message = update.get("message")
    if not isinstance(message, dict):
        kinds = sorted(k for k in update if k != "update_id")
        return Inbound("ignore", reason=kinds[0] if kinds else "empty")
    chat = message.get("chat")
    chat_id = _int(chat.get("id")) if isinstance(chat, dict) else None
    if not isinstance(chat, dict) or chat_id is None:
        return Inbound("ignore", reason="no chat")
    if chat.get("type") != "private":
        return _classify_group(message, chat, chat_id, owner, now)
    sender = User.from_json(message.get("from"))
    if sender is None or sender.is_bot or sender.id != chat_id or message.get("sender_chat") is not None:
        return Inbound("ignore", reason="not a person's own private chat")
    if is_automated(message):
        return Inbound("ignore", reason="a business bot's or away message")
    is_owner = owner is not None and owner.user_id == sender.id and owner.chat_id == chat_id
    forwarded = any(message.get(k) is not None for k in FORWARD_KEYS)
    via_bot = message.get("via_bot") is not None
    if not is_owner and (forwarded or via_bot):
        return Inbound("ignore", reason="forwarded message from a stranger" if forwarded
                       else "via-bot message from a stranger")
    raw_text = message.get("text")
    text = raw_text.strip() if isinstance(raw_text, str) else None
    cmd = command(text) if text else None
    if not is_owner:
        if owner is None and cmd and cmd[0] in ("/pair", "/start") and cmd[1]:
            return Inbound("pair", text=cmd[1], user=sender, user_id=sender.id, chat=chat_id)
        return Inbound("stranger", user=sender, user_id=sender.id, chat=chat_id)
    if forwarded:
        return Inbound("ownerNotice", reason="forwarded")
    if via_bot:
        return Inbound("ownerNotice", reason="via_bot")
    sent = message.get("date")
    if isinstance(sent, (int, float)) and now - sent > STALE_AFTER:
        return Inbound("ownerNotice", reason="stale")
    if raw_text is None:
        caption = message.get("caption")
        inc = media.parse(message, caption.strip() if isinstance(caption, str) else "")
        if inc is not None:
            return Inbound("ownerMedia", incoming=inc, user=sender, user_id=sender.id, chat=chat_id)
    if not text:
        return Inbound("ownerNotice", reason="unsupported")
    name = cmd[0] if cmd else None
    if name == "/stop":
        return Inbound("ownerStop")
    if name in ("/start", "/help"):
        return Inbound("ownerHello")
    if name == "/pair":
        return Inbound("ownerNotice", reason="already_paired")
    return Inbound("owner", text=text, user=sender, user_id=sender.id, chat=chat_id)


def _classify_group(message: dict[str, Any], chat: dict[str, Any], chat_id: int, owner: Owner | None,
                    now: float) -> Inbound:
    kind = chat.get("type") if isinstance(chat.get("type"), str) else "unknown"
    ephemeral = _int(message.get("ephemeral_message_id"))
    if kind not in ("group", "supergroup") or not ephemeral:
        return Inbound("ignore", reason=f"{kind} chat")
    sender = User.from_json(message.get("from"))
    if sender is None or sender.is_bot or message.get("sender_chat") is not None or is_automated(message):
        return Inbound("ignore", reason="an ephemeral message that isn't from a person")
    if owner is None or owner.user_id != sender.id:
        return Inbound("stranger", user=sender, user_id=sender.id, chat=chat_id)
    thread = _int(message.get("message_thread_id")) if chat.get("is_forum") is True else None
    sent = message.get("date")
    if isinstance(sent, (int, float)) and now - sent > EPHEMERAL_STALE:
        return Inbound("ignore", reason="a group command that arrived too late to answer")
    if any(message.get(k) is not None for k in FORWARD_KEYS) or message.get("via_bot") is not None:
        return Inbound("ignore", reason="a forwarded or via-bot group message")
    text = message.get("text").strip() if isinstance(message.get("text"), str) else ""
    if not text:
        return Inbound("ignore", reason="an ephemeral message without text")
    kind_name, argument = "ask", text
    cmd = command(text)
    if cmd:
        if cmd[0][1:] not in GROUP_KINDS:
            return Inbound("ignore", reason="an unknown group command")
        kind_name, argument = cmd[0][1:], cmd[1]
    title = chat.get("title") if isinstance(chat.get("title"), str) else ""
    return Inbound("ownerCommand", command=GroupCommand(kind_name, argument, chat_id, title, thread, ephemeral,
                                                         sender.id), user=sender, user_id=sender.id, chat=chat_id)


def agent_chat(chat_id: int) -> int:
    """Group/user id -> Telegram for macOS's encoded peer id (§16). Not for prompts on Windows: Telethon reads this
    number as a user id, so the group commands name the chat by its Bot API id instead (extras._prompt)."""
    if chat_id > 0:
        ns, ident = 0, chat_id
    elif chat_id < -10**12:
        ns, ident = 2, -chat_id - 10**12
    else:
        ns, ident = 1, -chat_id
    return ((ident >> 32) << 35) | (ns << 32) | (ident & 0xFFFFFFFF)


# ---------------------------------------------------------------------------
# Refusal journal throttle (§6)
# ---------------------------------------------------------------------------

REFUSAL_INTERVAL = 600.0
REFUSAL_CAPACITY = 500


class Refusals:
    def __init__(self) -> None:
        self._last: dict[Any, float] = {}

    def should_log(self, key: Any, now: float) -> bool:
        prev = self._last.get(key)
        if prev is not None and now - prev < REFUSAL_INTERVAL:
            return False
        if len(self._last) >= REFUSAL_CAPACITY:
            self._last = {k: v for k, v in self._last.items() if now - v < REFUSAL_INTERVAL}
            if len(self._last) >= REFUSAL_CAPACITY:
                return False
        self._last[key] = now
        return True


# ---------------------------------------------------------------------------
# Backoff and state machine (§4)
# ---------------------------------------------------------------------------

@dataclass
class Backoff:
    base: float = 1.0
    cap: float = 60.0

    def delay(self, attempt: int, retry_after: float | None = None) -> float:
        exponent = max(0, min(attempt, 30) - 1)
        computed = min(self.cap, self.base * 2 ** exponent)
        return max(computed, min(retry_after or 0, 3600))


@dataclass
class Machine:
    """States: off | validating | polling | backoff | failed."""
    state: str = "off"
    until: float = 0.0          # backoff deadline
    reason: str = ""            # failed reason
    attempt: int = 0
    validated: bool = False
    last_error: str | None = None
    backoff: Backoff = field(default_factory=Backoff)

    @property
    def is_running(self) -> bool:
        return self.state in ("validating", "polling", "backoff")

    def handle(self, event: str, now: float = 0.0, *, reason: str = "", error: Any = None) -> bool:
        s = self.state
        if event == "stop":
            self.state, self.attempt, self.validated, self.last_error = "off", 0, False, None
        elif event == "start" and s in ("off", "failed"):
            self.state, self.attempt, self.validated, self.last_error = "validating", 0, False, None
        elif event == "validated" and s == "validating":
            self.state, self.attempt, self.validated, self.last_error = "polling", 0, True, None
        elif event == "polled" and s == "polling":
            self.attempt, self.last_error = 0, None
        elif event == "rejected" and s in ("validating", "polling"):
            self.state, self.reason, self.last_error = "failed", reason, reason
        elif event == "transient" and s in ("validating", "polling"):
            self.attempt += 1
            self.last_error = str(error) if error is not None else reason
            retry = getattr(error, "retry_after", None)
            self.until = now + self.backoff.delay(self.attempt, retry)
            self.state = "backoff"
        elif event == "elapsed" and s == "backoff":
            self.state = "polling" if self.validated else "validating"
        else:
            return False
        return True
