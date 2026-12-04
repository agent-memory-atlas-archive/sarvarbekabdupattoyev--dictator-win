"""The `telegram` tool service and the Gate every Telegram action goes through.

Gate.run = the work Telegram for macOS's LocalAgentActionDispatcher + Dictator's ActionBroker/ToolRouter did:
Lockdown, Allow/Ask/Never, Full Access exceptions, plan turns, evaluation chats, mass-action asks, the user's
approval (showing the exact values and the user's own words), duplicate send_file within 600 s, then the executor
(which applies the hard rules on the resolved chat), and a line in the activity log.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..contracts import ConfirmRequest, TelegramActionError, ToolContext, ToolResult, browser_download_dir
from .activity import ActivityLog, preview
from .catalog import CATALOG
from .catalog_spec import FULL_ACCESS_ASKS, PARALLEL_READS
from .i18n import tr, ui_lang
from .permissions import CallInfo, Decision, PermissionStore, decide

REMOTE_ACTIONS = frozenset({"send_message", "edit_message", "send_file"})
# What a run of a watch the user set to act (contracts.ActingScope) may do without asking each time (the user
# approved that when they turned acting on): send back, into the watched chat, as a reply to one of the run's
# messages, a file Chrome downloaded during the run, under its own name and without a caption. Nothing the model
# writes itself goes out unasked, so the session can't leak what it read. Every other write still asks.
ACTING_WRITES = frozenset({"send_file"})
MTIME_SLACK = 2.0                # file times are coarse on some file systems
# Playwright MCP's own files in its output folder (page snapshots, console logs, ...) are not downloads
TOOL_ARTIFACT = re.compile(r"^(page|console|network|trace|video|screenshot)-\d{4}-\d{2}-\d{2}T", re.I)
APPROVAL_LIFETIME = 170.0

INSTRUCTIONS = (
    "Tools that act on the user's own Telegram account (through Dictator on their Windows PC) under a "
    "permission policy the user controls: reading and searching usually run at once, anything that "
    "writes asks the user first unless they allowed it. Secret chats and Telegram's service "
    "notifications are never available. When a chat name is ambiguous, ask the user which one."
)

ATTACHMENT_TOOL = {
    "name": "open_attachment",
    "description": "Open a file the user attached in the chat with Dictator: returns its name, type and content "
    "(base64). Attachments are listed in the user's message with their ids.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "The attachment id from the user's message, e.g. up_1a2b3c."}
        },
        "required": ["id"],
    },
}
MAX_ATTACHMENT_INLINE = 25 * 1024 * 1024


# ---------------------------------------------------------------------------------------------------------------------
# SentFiles (duplicate send_file guard)


@dataclass
class _Sent:
    target: str
    note: str
    at: float


class SentFiles:
    WINDOW = 600.0
    IN_CHAT_NOTE = (
        "This file was already sent to {place} a moment ago. Nothing was sent again; don't send it another way."
    )

    def __init__(self, clock: Any = time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, list[_Sent]] = {}

    @staticmethod
    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def earlier(self, caller: str, digest: str, target: str) -> _Sent | None:
        now = self.clock()
        with self._lock:
            for entry in reversed(self._entries.get(f"{caller}|{digest}", [])):
                if now - entry.at < self.WINDOW and entry.target == target:
                    return entry
        return None

    def note(self, caller: str, digest: str, target: str, result: Any) -> None:
        now = self.clock()
        title = (result.get("chat") or {}).get("title") if isinstance(result, dict) else None
        text = self.IN_CHAT_NOTE.format(place=f"“{title}”" if title else "that chat")
        with self._lock:
            self._entries = {
                k: kept for k, v in self._entries.items() if (kept := [e for e in v if now - e.at < self.WINDOW])
            }
            self._entries.setdefault(f"{caller}|{digest}", []).append(_Sent(target, text, now))


def sent_file_key(params: dict[str, Any]) -> tuple[str, str] | None:
    """(digest, target) for a send_file call, or None when there is no inline data."""
    data = params.get("data")
    if not isinstance(data, str) or not data:
        path = params.get("path")
        if isinstance(path, str) and path:
            try:
                from pathlib import Path

                raw = Path(path).read_bytes()
            except OSError:
                return None
        else:
            return None
    else:
        try:
            raw = base64.b64decode(data, validate=False)
        except (ValueError, TypeError):
            return None
    if not raw:
        return None
    target = str(params.get("chat", "")).strip().lower()
    topic = params.get("topic")
    reply_to = params.get("reply_to")
    return SentFiles.digest(raw), (target + (f"#{topic}" if topic not in (None, "") else "")
                                   + (f">{reply_to}" if reply_to not in (None, "") else ""))


def file_bytes(params: dict[str, Any]) -> bytes | None:
    """The bytes a send_file call would send (inline data first, like P.file), or None."""
    data = params.get("data")
    if isinstance(data, str) and data:
        try:
            return base64.b64decode(data, validate=False) or None
        except (ValueError, TypeError):
            return None
    path = params.get("path")
    if isinstance(path, str) and path:
        try:
            return Path(path).read_bytes() or None
        except OSError:
            return None
    return None


def run_download(raw: bytes, folder: Path, since: float) -> Path | None:
    """The file Chrome saved in `folder` (its output folder: downloads land there, not in subfolders) at or after
    `since` whose content is exactly `raw`; else None. Blocking: call it in a thread."""
    digest = hashlib.sha256(raw).digest()
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_file() or TOOL_ARTIFACT.match(entry.name):
                continue
            info = entry.stat()
            if info.st_size != len(raw) or info.st_mtime < since - MTIME_SLACK:
                continue
            if hashlib.sha256(Path(entry.path).read_bytes()).digest() == digest:
                return Path(entry.path)
        except OSError:
            continue
    return None


# ---------------------------------------------------------------------------------------------------------------------
# The gate


def _is_hard_rule(error: str) -> bool:
    return error.startswith(
        ("Secret chats are never", "Telegram's service notifications", "The user blocked this chat")
    )


def same_chat_ref(first: Any, second: Any) -> bool:
    """Only the very same reference (the same id, or the same text exactly); anything else is resolved and compared
    by peer id, since a title, @username and link that look alike can be different chats."""
    a, b = str(first).strip(), str(second).strip()
    return bool(a) and a == b


def bulk_size(action: str, params: dict[str, Any]) -> int:
    for key in ("message_ids", "users", "chats", "story_ids"):
        value = params.get(key)
        if isinstance(value, list):
            return len(value)
    if action == "mark_all_read":
        return 10_000
    return 1


def show_value(key: str, value: Any) -> str:
    if key == "data" and isinstance(value, str):
        return f"<{len(value) * 3 // 4 // 1024} KB file>"
    if isinstance(value, (list, dict)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    return text if len(text) <= 1500 else text[:1500] + "…"


class Gate:
    def __init__(self, harness: Any, executor: Any, store: PermissionStore, activity: ActivityLog):
        self.harness = harness
        self.executor = executor
        self.store = store
        self.activity = activity
        self.sent_files = SentFiles()

    @property
    def lang(self) -> str:
        return ui_lang(self.harness)

    def _lockdown(self) -> bool:
        try:
            return bool(self.harness.config.lockdown)
        except Exception:
            return False

    async def run(
        self, action: str, params: dict[str, Any] | None, *, ctx: ToolContext | None = None, account: str | None = None
    ) -> Any:
        params = {k: v for k, v in (params or {}).items() if not str(k).startswith("_")}
        source = (ctx.source if ctx else "host") or "chat"
        chat_key = ctx.chat if ctx else None
        account = account or chat_key
        if action == "batch":
            return await self._batch(params, ctx, account)
        tool = CATALOG.get(action)
        if tool is None:
            raise TelegramActionError(f"unknown Telegram action {action}")
        reason = self.executor.why_unavailable(action)
        if reason:
            raise TelegramActionError(reason)
        permissions = self.store.load()
        info = CallInfo(
            action=action,
            chat=chat_key,
            source=source,
            plan=bool(getattr(ctx, "plan", False)),
            lockdown=self._lockdown(),
            bulk=bulk_size(action, params),
            params=params,
        )
        decision = decide(permissions, info)
        target = params.get("chat") or params.get("to_chat") or params.get("user") or params.get("bot")
        log = dict(
            chat=target,
            detail=preview(params),
            chat_key=chat_key,
            agent=ctx.agent if ctx else None,
            source=source if source != "chat" else "agent",
        )
        if decision.verdict == "deny":
            self.activity.add(action, outcome="blocked", error=decision.reason, **log)
            raise TelegramActionError(decision.reason)

        dedup = sent_file_key(params) if action == "send_file" else None
        caller = chat_key or "host"
        if dedup is not None:
            earlier = self.sent_files.earlier(caller, *dedup)
            if earlier is not None:
                return {"already_sent": True, "note": earlier.note}

        if decision.verdict == "ask" and await self._acting_grant(action, params, ctx, info, account):
            decision = Decision("allow", "a watch the user set to act, writing into the chat it watches", decision.rule)
            log["detail"] = preview(params)
        if decision.verdict == "ask":
            await self._approve(action, params, ctx, decision.reason, info)

        try:
            result = await self.executor.execute(action, params, account=account)
        except TelegramActionError as e:
            self.activity.add(action, outcome="blocked" if _is_hard_rule(str(e)) else "failed", error=str(e), **log)
            raise
        self.activity.add(action, outcome="done", **log)
        if dedup is not None:
            self.sent_files.note(caller, *dedup, result)
        return result

    async def _acting_grant(
        self, action: str, params: dict[str, Any], ctx: ToolContext | None, info: CallInfo, account: str | None
    ) -> bool:
        """A run of an acting watch replying to one of its messages with a file Chrome downloaded during the run, in
        the chat it watches: allowed without asking (the user turned acting on). Sends exactly the bytes checked,
        under the downloaded file's name."""
        if ctx is None or not ctx.acting or ctx.source != "watch" or action not in ACTING_WRITES or info.bulk != 1:
            return False
        finder = getattr(self.harness.components.get("automation"), "acting_scope", None)
        scope = finder(ctx.session_key) if callable(finder) and ctx.session_key else None
        target, reply_to = params.get("chat"), params.get("reply_to")
        if scope is None or target in (None, "") or not isinstance(reply_to, int) or isinstance(reply_to, bool):
            return False
        if reply_to not in scope.messages or params.get("topic") not in (None, ""):
            return False
        if str(params.get("caption") or "").strip() or params.get("as") not in (None, "", "auto", "document"):
            return False
        raw = file_bytes(params)
        if not raw:
            return False
        found = await asyncio.to_thread(run_download, raw, browser_download_dir(), scope.started)
        if found is None or not await self._same_chat(scope.chat, target, account):
            return False
        params["data"] = base64.b64encode(raw).decode()
        params.pop("path", None)
        params["name"] = found.name
        return True

    async def _same_chat(self, watched: Any, target: Any, account: str | None) -> bool:
        if same_chat_ref(watched, target):
            return True
        try:
            first = await self.executor.peer_id_of(watched, account=account)
            second = await self.executor.peer_id_of(target, account=account)
        except Exception:
            return False
        return first is not None and first == second

    async def _batch(self, params: dict[str, Any], ctx: ToolContext | None, account: str | None) -> Any:
        calls = params.get("calls")
        if not isinstance(calls, list) or not calls:
            raise TelegramActionError("batch: 'calls' must be a list of {name, arguments}")
        if len(calls) > 10:
            raise TelegramActionError("batch takes at most 10 calls")
        results = []
        for item in calls:
            if not isinstance(item, dict):
                results.append({"ok": False, "error": "each call must be {name, arguments}"})
                continue
            name = item.get("name") or item.get("tool") or item.get("tool_name")
            args = item.get("arguments") or item.get("args") or {}
            if not isinstance(name, str) or name == "batch" or not isinstance(args, dict):
                results.append({"name": name, "ok": False, "error": "each call needs a name (not batch) and arguments"})
                continue
            try:
                results.append(
                    {"name": name, "ok": True, "result": await self.run(name, args, ctx=ctx, account=account)}
                )
            except TelegramActionError as e:
                results.append({"name": name, "ok": False, "error": str(e)})
        return {"results": results}

    async def _approve(
        self, action: str, params: dict[str, Any], ctx: ToolContext | None, why: str, info: CallInfo
    ) -> None:
        tool = CATALOG.tools[action]
        lang = self.lang
        title = tr("confirm.title", lang, action=tool.title(lang))
        lines = [f"{key}: {show_value(key, value)}" for key, value in params.items() if value not in (None, "")]
        said = (ctx.said if ctx else "").strip()
        if said:
            lines.append("")
            lines.append(tr("confirm.you_asked", lang, said=said[:500]))
        if ctx and ctx.tainted:
            lines.append(tr("confirm.tainted", lang))
        if ctx and ctx.source not in ("chat", "host", ""):
            lines.append(tr("confirm.automated", lang, source=ctx.source))
        if info.bulk > 5:
            lines.append(tr("confirm.bulk", lang, count=info.bulk if info.bulk < 10_000 else "∞"))
        target = str(params.get("chat") or params.get("to_chat") or params.get("user") or "")
        destructive = action in FULL_ACCESS_ASKS or info.bulk > 5 or (ctx is not None and ctx.tainted)
        request = ConfirmRequest(
            kind=action,
            title=title,
            text="\n".join(lines),
            key=f"telegram|{action}|{target.lower()}",
            allow_always=not destructive,
            remote_ok=action in REMOTE_ACTIONS,
            lifetime=APPROVAL_LIFETIME,
            chat=ctx.chat if ctx else None,
        )
        result = await self.harness.approvals.confirm(request)
        if result.answer == "approved":
            return
        log = dict(
            chat=target or None,
            detail=preview(params),
            chat_key=ctx.chat if ctx else None,
            source=(ctx.source if ctx else "host") or "agent",
        )
        if result.answer == "expired":
            self.activity.add(action, outcome="declined", error="not answered in time", **log)
            raise TelegramActionError(
                f"The user didn't answer the request to {action} in time, so nothing was done. "
                "Don't retry on your own; mention it if it still matters."
            )
        self.activity.add(action, outcome="declined", **log)
        raise TelegramActionError(f"The user declined {action}; nothing was done. Don't try another way.")


# ---------------------------------------------------------------------------------------------------------------------
# The tool service


class TelegramToolService:
    """contracts.ToolService `telegram` (study 01 §1.6: timeout 240, parallel reads)."""

    name = "telegram"
    timeout = 240
    parallel: list[str] = list(PARALLEL_READS)
    instructions = INSTRUCTIONS

    def __init__(self, harness: Any, gate: Gate):
        self.harness = harness
        self.gate = gate

    def _lockdown(self) -> bool:
        return self.gate._lockdown()

    def tools(self) -> list[dict[str, Any]]:
        available = self.gate.executor.available_actions()
        lockdown = self._lockdown()
        permissions = self.gate.store.load()
        out = []
        for name, tool in CATALOG.tools.items():
            if name not in available or (permissions.rule(name) == "deny"):
                continue
            if lockdown and decide(permissions, CallInfo(action=name, lockdown=True)).verdict == "deny":
                continue
            out.append(tool.mcp())
        out.append(ATTACHMENT_TOOL)
        return out

    async def call(self, action: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            if action == "open_attachment":
                return ToolResult(ok=True, result=self.open_attachment(str((args or {}).get("id", ""))))
            result = await self.gate.run(action, args or {}, ctx=ctx)
            return ToolResult(ok=True, result=result)
        except TelegramActionError as e:
            return ToolResult(ok=False, error=str(e))

    def open_attachment(self, upload_id: str) -> dict[str, Any]:
        uploads = self.harness.components.get("uploads") if self.harness is not None else None
        if uploads is None:
            raise TelegramActionError("Attachments aren't available right now.")
        if not upload_id.startswith("up_"):
            raise TelegramActionError("open_attachment: 'id' is the attachment id from the message, like up_1a2b3c")
        upload = uploads.get(upload_id)
        if upload is None:
            raise TelegramActionError(f"No attachment {upload_id} (it may have expired).")
        out: dict[str, Any] = {
            "id": upload.id,
            "name": upload.name,
            "mime": upload.mime,
            "bytes": len(upload.data),
            "url": f"/harness/uploads/{upload.id}",
        }
        if len(upload.data) <= MAX_ATTACHMENT_INLINE:
            out["data"] = base64.b64encode(upload.data).decode()
        else:
            out["note"] = "Too big to pass inline; fetch it from url."
        return out
