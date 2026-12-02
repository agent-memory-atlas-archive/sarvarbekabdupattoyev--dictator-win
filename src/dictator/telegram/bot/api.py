"""Raw async Bot API client (port of TelegramBotAPI.swift, study 04 §3).

JSON POST to `<base>/bot<token>/<method>`, multipart uploads, file downloads, exact error mapping. No `parse_mode` is
ever sent: formatting always goes as `entities`, with a single plain-text retry when Telegram rejects them.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from .fmt import Formatted

DEFAULT_BASE = "https://api.telegram.org"
POLL_TIMEOUT = 25
ALLOWED_UPDATES = ["message", "callback_query", "inline_query", "chosen_inline_result", "guest_message"]

_TOKEN_RE = re.compile(r"^\d{5,16}:[A-Za-z0-9_-]{30,64}$")
_REDACT_RE = re.compile(r"[0-9]{5,16}:[A-Za-z0-9_-]{30,64}")


def normalize_token(raw: str) -> str:
    return raw.strip()


def is_plausible(token: str) -> bool:
    return bool(_TOKEN_RE.match(token))


def redact(text: str) -> str:
    return _REDACT_RE.sub("[bot token]", text)


class APIError(Exception):
    """kind: unauthorized | refused | conflict | rate_limited | server | network | malformed | cancelled | too_big."""

    TRANSIENT = frozenset({"conflict", "rate_limited", "server", "network", "malformed"})

    def __init__(self, kind: str, code: int = 0, description: str = "", retry_after: float | None = None):
        self.kind = kind
        self.code = code
        self.description = redact(description)
        self._retry_after = retry_after
        super().__init__(self.describe())

    def describe(self) -> str:
        if self.kind == "unauthorized":
            return "Telegram didn't accept the bot token"
        if self.kind == "rate_limited":
            return f"Telegram asked to wait {self._retry_after:g} s"
        if self.kind == "server":
            return f"Telegram had a server error ({self.code})"
        if self.kind == "conflict":
            return f"another program reads this bot's updates: {self.description}"
        if self.kind == "too_big":
            return "the file is too big"
        if self.kind == "malformed":
            return "Telegram sent an unreadable answer" + (f": {self.description}" if self.description else "")
        if self.kind == "cancelled":
            return "cancelled"
        if self.kind == "network":
            return f"network error: {self.description}"
        return f"Telegram refused ({self.code}): {self.description}"

    @property
    def transient(self) -> bool:
        return self.kind in self.TRANSIENT

    @property
    def retry_after(self) -> float | None:
        return self._retry_after if self.kind == "rate_limited" else None

    @property
    def is_rejected_formatting(self) -> bool:
        d = self.description.lower()
        return self.kind == "refused" and self.code == 400 and any(
            k in d for k in ("entit", "can't parse", "rich message", "markdown"))

    @property
    def is_not_modified(self) -> bool:
        return self.kind == "refused" and self.code == 400 and "message is not modified" in self.description.lower()

    @classmethod
    def from_response(cls, status: int, body: bytes) -> Any:
        """Return `result` on success, raise APIError otherwise (study 04 §3, exact order)."""
        try:
            data = json.loads(body.decode("utf-8")) if body else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = None
        if not isinstance(data, dict):
            data = None
        if status == 200 and data is not None and data.get("ok") is True:
            if "result" not in data:
                raise cls("malformed", status, "no result")
            return data["result"]
        code = data.get("error_code") if data and isinstance(data.get("error_code"), int) else status
        description = data.get("description") if data and isinstance(data.get("description"), str) else f"HTTP {status}"
        low = description.lower()
        if code == 413 or (code == 400 and "file is too big" in low):
            raise cls("too_big", code, description)
        if code == 404 and "method not found" in low:
            raise cls("refused", 404, description)
        if code in (401, 404):
            raise cls("unauthorized", code, description)
        if code == 409:
            raise cls("conflict", 409, description)
        if code == 429:
            params = data.get("parameters") if data else None
            retry = params.get("retry_after") if isinstance(params, dict) else None
            raise cls("rate_limited", 429, description, retry_after=float(retry) if isinstance(retry, (int, float))
                      else 5.0)
        if code >= 500:
            raise cls("server", code, description)
        if data is None and status == 200:
            raise cls("malformed", status, "not JSON")
        raise cls("refused", code, description)


def safe_file_path(path: str) -> bool:
    if not path or len(path) > 256 or path.startswith("/"):
        return False
    if any(seg == ".." for seg in path.split("/")):
        return False
    return all(0x21 <= ord(c) <= 0x7E and c not in "?#\\" for c in path)


# --- multipart (§13) -------------------------------------------------------

_MIME_RE = re.compile(r"^[A-Za-z0-9!#$&^_.+\-/]{1,100}$")


def _field_name(value: str) -> str:
    return "".join("_" if (c in '"\\' or ord(c) < 0x20 or ord(c) == 0x7F or c in "  ") else c
                   for c in value)


def safe_mime(mime: str) -> str:
    return mime if _MIME_RE.match(mime) and mime.count("/") == 1 else "application/octet-stream"


def multipart(fields: dict[str, Any], file_field: str, filename: str, mime: str, data: bytes,
              boundary: str | None = None) -> tuple[bytes, str]:
    boundary = boundary or f"dictator-{uuid.uuid4()}"
    out = bytearray()
    for name, value in fields.items():
        if value is None:
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{_field_name(name)}\"\r\n\r\n"
                f"{value}\r\n").encode()
    out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{_field_name(file_field)}\"; "
            f"filename=\"{_field_name(filename)}\"\r\nContent-Type: {safe_mime(mime)}\r\n\r\n").encode()
    out += data
    out += f"\r\n--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


# --- webhook summary (§3) --------------------------------------------------

@dataclass
class WebhookInfo:
    host: str | None
    pending: int
    allowed_updates: list[str] | None = None
    last_error: str | None = None

    @classmethod
    def parse(cls, result: dict[str, Any]) -> WebhookInfo | None:
        if not isinstance(result.get("url"), str):
            return None
        url = result["url"]
        host: str | None
        if not url:
            host = None
        else:
            try:
                host = urlsplit(url).hostname or "an unreadable address"
            except ValueError:
                host = "an unreadable address"
        allowed = result.get("allowed_updates")
        return cls(host, int(result.get("pending_update_count") or 0),
                   list(allowed) if isinstance(allowed, list) else None, result.get("last_error_message") or None)

    def summary(self, wanted: list[str] | None = None) -> str:
        wanted = wanted or ALLOWED_UPDATES
        parts = [f"a webhook is set to {self.host}, so polling gets no updates" if self.host
                 else "no webhook, updates come by polling", f"{self.pending} waiting"]
        if self.allowed_updates is not None:
            missing = [u for u in wanted if u not in self.allowed_updates]
            parts.append(f"Telegram doesn't send {', '.join(missing)} yet" if missing
                         else "Telegram sends every update type Dictator asks for")
        if self.last_error:
            parts.append(f"last delivery error: {redact(self.last_error)}")
        return "; ".join(parts)

    @property
    def is_serverless(self) -> bool:
        h = (self.host or "").lower()
        return h in ("cloud.telegram.org", "tgcloud.ai") or h.endswith(".tgcloud.ai")


# --- client ----------------------------------------------------------------

class BotAPI:
    def __init__(self, token: str, *, base: str = DEFAULT_BASE, client: httpx.AsyncClient | None = None):
        self.token = token
        self.base = base.rstrip("/")
        self._own = client is None
        self.client = client or httpx.AsyncClient(
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=4), follow_redirects=False)

    async def aclose(self) -> None:
        if self._own:
            await self.client.aclose()

    def _url(self, method: str) -> str:
        return f"{self.base}/bot{self.token}/{method}"

    async def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 20.0) -> Any:
        if not is_plausible(self.token):
            raise APIError("unauthorized", 401, "implausible token")
        body = json.dumps({k: v for k, v in (params or {}).items() if v is not None}, ensure_ascii=False)
        try:
            r = await self.client.post(self._url(method), content=body.encode("utf-8"),
                                       headers={"Content-Type": "application/json"}, timeout=timeout)
        except asyncio.CancelledError:
            raise
        except httpx.HTTPError as e:
            raise APIError("network", 0, redact(f"{type(e).__name__}: {e}")) from None
        return APIError.from_response(r.status_code, r.content)

    async def upload(self, method: str, fields: dict[str, Any], file_field: str, filename: str, mime: str,
                     data: bytes, *, timeout: float = 300.0) -> Any:
        if not is_plausible(self.token):
            raise APIError("unauthorized", 401, "implausible token")
        body, ctype = multipart(fields, file_field, filename, mime, data)
        try:
            r = await self.client.post(self._url(method), content=body, headers={"Content-Type": ctype},
                                       timeout=timeout)
        except httpx.HTTPError as e:
            raise APIError("network", 0, redact(f"{type(e).__name__}: {e}")) from None
        return APIError.from_response(r.status_code, r.content)

    async def get_file(self, file_id: str) -> tuple[str, int | None]:
        result = await self.call("getFile", {"file_id": file_id}, timeout=30)
        path = result.get("file_path") if isinstance(result, dict) else None
        if not isinstance(path, str):
            raise APIError("malformed", 200, "no file_path")
        size = result.get("file_size")
        return path, size if isinstance(size, int) else None

    async def download(self, path: str, limit: int, *, timeout: float = 120.0) -> bytes:
        if not is_plausible(self.token):
            raise APIError("unauthorized", 401, "implausible token")
        if not safe_file_path(path):
            raise APIError("malformed", 0, "unsafe file path")
        url = f"{self.base}/file/bot{self.token}/{quote(path, safe='/')}"
        try:
            async with self.client.stream("GET", url, timeout=timeout) as r:
                if r.status_code != 200:
                    if r.status_code >= 500:
                        raise APIError("server", r.status_code, f"HTTP {r.status_code}")
                    raise APIError("refused", r.status_code, f"HTTP {r.status_code}")
                out = bytearray()
                async for chunk in r.aiter_bytes():
                    out += chunk
                    if len(out) > limit:
                        raise APIError("too_big", 413, "file is too big")
                return bytes(out)
        except httpx.HTTPError as e:
            raise APIError("network", 0, redact(f"{type(e).__name__}: {e}")) from None

    # --- wrappers ---
    async def get_me(self) -> dict[str, Any]:
        me = await self.call("getMe")
        if not isinstance(me, dict) or me.get("is_bot") is not True or not isinstance(me.get("id"), int):
            raise APIError("malformed", 200, "getMe is not a bot")
        return me

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        result = await self.call("getUpdates", {"offset": offset, "timeout": timeout,
                                                "allowed_updates": ALLOWED_UPDATES}, timeout=timeout + 15)
        if not isinstance(result, list):
            raise APIError("malformed", 200, "updates are not a list")
        return [u for u in result if isinstance(u, dict)]

    async def _with_plain_fallback(self, method: str, params: dict[str, Any], formatted: Formatted,
                                   timeout: float = 20.0) -> Any:
        params = {**params, "text": formatted.text, "link_preview_options": {"is_disabled": True}}
        if formatted.entities:
            params["entities"] = formatted.entities_json()
        try:
            return await self.call(method, params, timeout=timeout)
        except APIError as e:
            if not (e.is_rejected_formatting and formatted.entities):
                raise
        params.pop("entities", None)
        return await self.call(method, params, timeout=timeout)

    async def send_message(self, chat: int, formatted: Formatted, **extra: Any) -> int:
        result = await self._with_plain_fallback("sendMessage", {"chat_id": chat, **extra}, formatted)
        return int(result["message_id"]) if isinstance(result, dict) and "message_id" in result else 0

    async def edit_message_text(self, chat: int, message: int, formatted: Formatted, **extra: Any) -> None:
        try:
            await self._with_plain_fallback("editMessageText", {"chat_id": chat, "message_id": message, **extra},
                                            formatted)
        except APIError as e:
            if not e.is_not_modified:
                raise

    async def edit_inline_text(self, inline_id: str, formatted: Formatted, **extra: Any) -> None:
        try:
            await self._with_plain_fallback("editMessageText", {"inline_message_id": inline_id, **extra}, formatted)
        except APIError as e:
            if not e.is_not_modified:
                raise

    async def edit_reply_markup(self, chat: int, message: int, markup: dict[str, Any]) -> None:
        try:
            await self.call("editMessageReplyMarkup", {"chat_id": chat, "message_id": message,
                                                       "reply_markup": markup})
        except APIError as e:
            if not e.is_not_modified:
                raise

    async def delete_message(self, chat: int, message: int) -> None:
        await self.call("deleteMessage", {"chat_id": chat, "message_id": message})

    async def send_chat_action(self, chat: int, action: str = "typing") -> None:
        await self.call("sendChatAction", {"chat_id": chat, "action": action}, timeout=10)

    async def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        await self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text}, timeout=10)

    async def send_message_draft(self, chat: int, draft: int, formatted: Formatted) -> None:
        params: dict[str, Any] = {"chat_id": chat, "draft_id": draft, "text": formatted.text}
        if formatted.entities:
            params["entities"] = formatted.entities_json()
        await self.call("sendMessageDraft", params, timeout=10)

    async def send_rich_message_draft(self, chat: int, draft: int, blocks: list[dict[str, Any]]) -> None:
        await self.call("sendRichMessageDraft", {"chat_id": chat, "draft_id": draft,
                                                 "rich_message": {"blocks": blocks}}, timeout=10)

    async def send_rich_message(self, chat: int, markdown: str) -> int:
        result = await self.call("sendRichMessage", {"chat_id": chat, "rich_message": {"markdown": markdown}},
                                 timeout=30)
        return int(result.get("message_id", 0)) if isinstance(result, dict) else 0

    async def get_webhook_info(self) -> WebhookInfo:
        result = await self.call("getWebhookInfo")
        info = WebhookInfo.parse(result) if isinstance(result, dict) else None
        if info is None:
            raise APIError("malformed", 200, "webhook info has no url")
        return info

    async def delete_webhook(self, drop_pending: bool = False) -> None:
        await self.call("deleteWebhook", {"drop_pending_updates": drop_pending})

    async def set_my_commands(self, commands: list[dict[str, Any]], scope: dict[str, Any],
                              language: str | None = None) -> None:
        await self.call("setMyCommands", {"commands": commands, "scope": scope, "language_code": language})

    async def answer_inline_query(self, query_id: str, results: list[dict[str, Any]]) -> None:
        await self.call("answerInlineQuery", {"inline_query_id": query_id, "results": results, "cache_time": 0,
                                              "is_personal": True}, timeout=10)
