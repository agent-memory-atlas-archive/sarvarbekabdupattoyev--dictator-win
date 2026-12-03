"""✅ / ✖️ confirmations in the owner DM (port of TelegramBotConfirm.swift, study 04 §14).

`BotDesk` is the `ApprovalDesk` named "bot" that `core.approvals.ApprovalCenter` races against the app's own dialog:
the first answer wins. Only `contracts.REMOTE_KINDS` are answerable here (all but COMPUTER_ONLY_KINDS when the owner allows it), never "Always". A card's buttons stay up
to the request's lifetime (at most 12 h); asking again with the same request id re-attaches to the posted card
(a tap made in between is returned) and never posts twice.

`NoticeDesk` ("bot-notice") never answers: while a bot turn runs it tells the owner, once per title per turn, that a
computer-only question is waiting on the computer.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ...contracts import BOT_CHAT, COMPUTER_ONLY_KINDS, REMOTE_KINDS, ConfirmRequest, ConfirmResult
from . import fmt
from .api import APIError, BotAPI
from .fmt import Formatted

if TYPE_CHECKING:
    from .runner import TelegramBotRunner

MAX_LIFETIME = 12 * 3600.0
KEEP_AFTER = 600.0
TITLE_LIMIT = 200
TEXT_LIMIT = 3000
FOLD = 600
ACTION_LIMIT = 40
_DATA_RE = re.compile(r"^([yn]):([0-9a-f]{32})$")

# outcome -> i18n key; "elsewhere" outcomes are final
OUTCOMES = {"approvedHere": "approved_here", "declinedHere": "declined_here", "approvedMac": "approved_elsewhere",
            "declinedMac": "declined_elsewhere", "expired": "expired"}
FINAL = {"approvedMac", "declinedMac"}


def parse_callback(data: Any) -> tuple[bool, str] | None:
    if not isinstance(data, str):
        return None
    m = _DATA_RE.match(data)
    return (m.group(1) == "y", m.group(2)) if m else None


@dataclass
class Question:
    token: str
    request_id: str
    title: str
    body: Formatted                # card without the footer line
    footer: str
    expires: float
    owner_chat: int
    api: BotAPI                    # the token it was posted with (edits go through it even after a new token)
    message_id: int = 0
    posted: bool = False
    answering: bool = False
    answer: str | None = None      # approved | declined (tap made here)
    outcome: str | None = None
    post_task: asyncio.Task | None = None
    future: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())

    def card(self, last_line: str) -> Formatted:
        b = fmt.Builder()
        b.append(self.body)
        b.append("\n\n" + last_line)
        return b.formatted


class BotDesk:
    name = "bot"

    def __init__(self, runner: TelegramBotRunner):
        self.runner = runner
        self.questions: dict[str, Question] = {}      # token -> question
        self.by_request: dict[str, str] = {}          # request id -> token

    def accepts(self, request: ConfirmRequest) -> bool:
        """Also take computer-only requests when the owner turned on approvals from the phone."""
        return bool(getattr(self.runner, "approve_all", False)) and request.kind not in COMPUTER_ONLY_KINDS

    # --- ApprovalDesk ---
    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        self._prune()
        token = self.by_request.get(request.id) if request.id else None
        q = self.questions.get(token) if token else None
        if q is None:
            q = self._post(request)
            if q is None:
                return None
        elif q.answer is not None:
            return ConfirmResult(answer=q.answer, answered_by="bot")  # type: ignore[arg-type]
        # The card is posted by its own task: cancelling this ask never leaves a half-posted question behind.
        if q.post_task is not None and not await asyncio.shield(q.post_task):
            return None
        answer = await asyncio.shield(q.future)
        if answer is None:
            return None
        return ConfirmResult(answer=answer, answered_by="bot")

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        token = self.by_request.get(request.id)
        q = self.questions.get(token) if token else None
        if q is None:
            return
        if result.answered_by == "bot" and q.answer is not None:
            outcome = "approvedHere" if q.answer == "approved" else "declinedHere"
        elif result.answer == "expired" or result.answered_by in ("timeout", "no-desk"):
            outcome = "expired"
        else:
            outcome = "approvedMac" if result.answer == "approved" else "declinedMac"
        if not q.future.done():
            q.future.set_result(None)
        await self._show_outcome(q, outcome)

    # --- posting ---
    def can_ask(self, request: ConfirmRequest) -> bool:
        r = self.runner
        everything = self.accepts(request)
        return ((request.kind in REMOTE_KINDS or everything) and r.is_running and r.owner is not None
                and (r.turn_running or request.chat == BOT_CHAT or everything) and not r.lockdown())

    def _post(self, request: ConfirmRequest) -> Question | None:
        r = self.runner
        if not self.can_ask(request) or r.api is None or r.owner is None:
            return None
        tr = r.tr
        title = request.title[:TITLE_LIMIT]
        text = request.text[:TEXT_LIMIT]
        body = fmt.Builder()
        body.append("🔐 ")
        body.append(fmt.bold_quote(title, text, fold=FOLD).formatted)
        token = secrets.token_hex(16)
        lifetime = max(0.0, min(request.lifetime, MAX_LIFETIME))
        q = Question(token=token, request_id=request.id, title=title, body=body.formatted,
                     footer=tr("confirm_footer"), expires=time.time() + lifetime, owner_chat=r.owner.chat_id,
                     api=r.api)
        self.questions[token] = q
        if request.id:
            self.by_request[request.id] = token
        action = getattr(request, "action", "") or tr("allow")
        markup = {"inline_keyboard": [[
            {"text": "✅ " + action[:ACTION_LIMIT], "callback_data": f"y:{token}", "style": "success"},
            {"text": tr("cancel"), "callback_data": f"n:{token}", "style": "danger"},
        ]]}
        q.post_task = asyncio.ensure_future(self._send_card(q, markup))
        return q

    async def _send_card(self, q: Question, markup: dict[str, Any]) -> bool:
        try:
            q.message_id = await q.api.send_message(q.owner_chat, q.card(q.footer), reply_markup=markup)
            q.posted = True
        except APIError as e:
            self._forget(q)
            if not q.future.done():
                q.future.set_result(None)
            self.runner.log(f"couldn't post a confirmation to the bot chat: {e}")
            return False
        if q.outcome is not None:  # settled while posting
            await self._edit(q, q.outcome)
        return True

    # --- callbacks ---
    async def handle_callback(self, callback: dict[str, Any]) -> bool:
        """Owner pressed a ✅/✖️ button. Returns False when the data isn't a confirmation button."""
        parsed = parse_callback(callback.get("data"))
        message = callback.get("message") if isinstance(callback.get("message"), dict) else {}
        r = self.runner
        cid = callback.get("id")
        if parsed is None:
            return False
        approve, token = parsed
        q = self.questions.get(token)
        chat = (message.get("chat") or {}).get("id") if isinstance(message.get("chat"), dict) else None
        valid = (q is not None and r.owner is not None and chat == r.owner.chat_id and q.posted and not q.answering
                 and q.answer is None and q.outcome is None and message.get("message_id") == q.message_id
                 and time.time() < q.expires)
        if not valid:
            await r.safe(r.api.answer_callback(cid, r.tr("not_waiting")) if r.api else None)
            return True
        assert q is not None
        q.answering = True
        if q.future.done():  # the computer already won
            q.answering = False
            await r.safe(r.api.answer_callback(cid, r.tr("not_waiting")) if r.api else None)
            return True
        q.answer = "approved" if approve else "declined"
        q.future.set_result(q.answer)
        q.answering = False
        await r.safe(r.api.answer_callback(cid) if r.api else None)
        await self._show_outcome(q, "approvedHere" if approve else "declinedHere")
        return True

    # --- outcomes ---
    async def _show_outcome(self, q: Question, outcome: str) -> None:
        if q.outcome in FINAL or q.outcome == outcome:
            return
        q.outcome = outcome
        if q.posted:
            await self._edit(q, outcome)

    async def _edit(self, q: Question, outcome: str) -> None:
        try:
            await q.api.edit_message_text(q.owner_chat, q.message_id, q.card(self.runner.tr(OUTCOMES[outcome])),
                                          reply_markup={"inline_keyboard": []})
        except APIError as e:
            self.runner.log(f"couldn't update a confirmation in the bot chat: {e}")

    def _forget(self, q: Question) -> None:
        self.questions.pop(q.token, None)
        if self.by_request.get(q.request_id) == q.token:
            self.by_request.pop(q.request_id, None)

    def _prune(self) -> None:
        now = time.time()
        for q in list(self.questions.values()):
            if now > q.expires + KEEP_AFTER:
                self._forget(q)

    async def revoke(self) -> None:
        """Unpair / new token: unanswered questions return None at once, posted cards show ⌛ via the old token."""
        questions = list(self.questions.values())
        self.questions.clear()
        self.by_request.clear()
        for q in questions:
            if not q.future.done():
                q.future.set_result(None)
            if q.outcome is None:
                q.outcome = "expired"  # a card still being posted gets the ⌛ edit right after it lands
                if q.posted:
                    await self._edit(q, "expired")


class NoticeDesk:
    """Never answers; tells the owner about computer-only questions while a bot turn runs."""

    name = "bot-notice"

    def __init__(self, runner: TelegramBotRunner):
        self.runner = runner

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        r = self.runner
        remote = (request.remote_ok and request.kind in REMOTE_KINDS) or (
            bool(getattr(r, "approve_all", False)) and request.kind not in COMPUTER_ONLY_KINDS)
        if not remote:
            await r.note_confirmation(request.title)
        return None

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        return None
