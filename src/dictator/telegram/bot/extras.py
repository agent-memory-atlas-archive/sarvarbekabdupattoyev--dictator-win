"""Group ephemeral commands (/ask /tldr /draft) and inline mode (study 04 §16-§17).

Both answer into one existing message (an ephemeral placeholder or an inline message): the answer is clipped to one
message and the full text goes to the owner's bot chat when it doesn't fit. Inline answers are published only as
final text, and only when no private tool ran; otherwise they are diverted to the bot chat.
"""
from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ...contracts import BOT_INLINE_CHAT
from . import bridge, fmt, rules
from .api import APIError
from .fmt import LIMIT, Formatted

if TYPE_CHECKING:
    from .runner import TelegramBotRunner

KEEP_ANSWERS = 64
ANSWER_LIFETIME = 3600.0
INLINE_FRESH = (-60.0, 600.0)
EDIT_INTERVAL = 1.2


SINGLE_USE_PREFIX = "-26827"
SINGLE_USE_LENGTH = 18


def single_use_chat() -> str:
    return SINGLE_USE_PREFIX + "".join(str(secrets.randbelow(10))
                                       for _ in range(SINGLE_USE_LENGTH - len(SINGLE_USE_PREFIX)))


def italic(text: str) -> Formatted:
    b = fmt.Builder()
    b.append(text)
    b.mark("italic", 0)
    return b.formatted


def clipped(text: str, limit: int = LIMIT) -> tuple[Formatted, bool]:
    """Render; if it doesn't fit one message, cut the markdown at limit-2 and add " …"."""
    rendered = fmt.render(text.strip())
    if fmt.u16(rendered.text) <= limit:
        return rendered, False
    piece = fmt.markdown_cut(text.strip(), limit - 2 - 60)
    head = fmt.render((piece[0] if piece else text[:limit // 2]) + " …")
    parts = head.split(limit)
    return (parts[0] if parts else head), True


@dataclass
class KeptAnswer:
    text: str
    chat: int
    title: str
    thread: int | None
    ephemeral: int
    owner_user: int
    created: float
    sent: bool = False
    saved: bool = False
    sending: bool = False


async def _collect(runner: TelegramBotRunner, chat: str, text: str, on_text: Any = None,
                   **kwargs: Any) -> tuple[bridge.Outcome, set[str]]:
    turns = runner.harness.turns
    tools: set[str] = set()
    if turns is None:
        return bridge.Outcome("error", runner.tr("unavailable")), tools
    lines: list[dict[str, Any]] = []
    so_far = ""
    runner.side_chats.add(chat)
    try:
        async with asyncio.timeout(900):
            async for line in turns.message(chat, text, temporary=True, **kwargs):
                if not isinstance(line, dict):
                    continue
                lines.append(line)
                if isinstance(line.get("delta"), str):
                    so_far += line["delta"]
                    if on_text:
                        await on_text(so_far)
                elif "progress" in line:
                    _step, tool = bridge.activity(line["progress"])
                    if tool:
                        tools.add(tool)
    except TimeoutError:
        return bridge.Outcome("late"), tools
    except Exception as e:  # noqa: BLE001
        return bridge.Outcome("error", str(e)), tools
    finally:
        runner.side_chats.discard(chat)
    return bridge.outcome(lines), tools


# ---------------------------------------------------------------------------
# Group ephemeral commands
# ---------------------------------------------------------------------------

def _prompt(cmd: rules.GroupCommand) -> str:
    # The Bot API id (-100… supergroups, -… basic groups) is the form the agent's Telegram tools resolve (Telethon's
    # marked peer id). Upstream's agentChat() encoding is for Telegram for macOS and reads as a user id here.
    peer = cmd.chat
    where = (f"[The user asked from the Telegram group with chat id {peer} using an ephemeral bot command; only the "
             f"user sees this answer. You may read that chat's recent messages with the Telegram tools.]")
    if cmd.kind == "tldr":
        ask = "Summarize the recent messages of that chat: who said what, decisions, open questions. Be brief."
        return f"{where}\n\n{ask}" + (f"\n\nFocus: {cmd.argument}" if cmd.argument else "")
    if cmd.kind == "draft":
        ask = ("Draft a reply the user could send in that chat, in the chat's language. Answer with the draft text "
               "only.")
        return f"{where}\n\n{ask}" + (f"\n\nWhat to say: {cmd.argument}" if cmd.argument else "")
    return f"{where}\n\n{cmd.argument}"


async def run_group_command(runner: TelegramBotRunner, cmd: rules.GroupCommand, owner: rules.Owner,
                            generation: int) -> None:
    api = runner.api
    if api is None or not runner._current(owner, generation):
        return
    params: dict[str, Any] = {"chat_id": cmd.chat, "reply_parameters": {"ephemeral_message_id": cmd.ephemeral},
                              "ephemeral_message_parameters": {"receiver_user_id": owner.user_id}}
    if cmd.thread is not None:
        params["message_thread_id"] = cmd.thread
    placeholder = italic(runner.tr("thinking"))
    try:
        result = await api.call("sendMessage", {**params, "text": placeholder.text,
                                                "entities": placeholder.entities_json()}, timeout=10)
    except APIError as e:
        runner.log(f"couldn't answer a group command: {e}")
        return
    eid = result.get("ephemeral_message_id") if isinstance(result, dict) else None
    if not isinstance(eid, int):
        runner.log("the group command placeholder has no ephemeral id; the command doesn't run")
        return
    # The placeholder went out in the poll batch; the answer runs in the background so polling never waits on it.
    runner._spawn(_answer_group(runner, cmd, owner, generation, eid))


async def _answer_group(runner: TelegramBotRunner, cmd: rules.GroupCommand, owner: rules.Owner, generation: int,
                        eid: int) -> None:
    api = runner.api
    if api is None:
        return
    target = {"chat_id": cmd.chat, "receiver_user_id": owner.user_id, "ephemeral_message_id": eid}
    last = [time.monotonic()]

    async def edit(content: Formatted, markup: dict[str, Any] | None = None) -> bool:
        try:
            p: dict[str, Any] = {**target, "text": content.text, "link_preview_options": {"is_disabled": True}}
            if content.entities:
                p["entities"] = content.entities_json()
            if markup is not None:
                p["reply_markup"] = markup
            try:
                await api.call("editEphemeralMessageText", p)
            except APIError as e:
                if e.is_rejected_formatting and content.entities:
                    p.pop("entities", None)
                    await api.call("editEphemeralMessageText", p)
                elif not e.is_not_modified:
                    raise
            return True
        except APIError as e:
            runner.log(f"couldn't update the group answer: {e}")
            return False

    async def on_text(text: str) -> None:
        if time.monotonic() - last[0] >= EDIT_INTERVAL and text.strip() and runner._current(owner, generation):
            last[0] = time.monotonic()
            await edit(clipped(text)[0])

    outcome, _tools = await _collect(runner, single_use_chat(), _prompt(cmd), on_text)
    if not runner._current(owner, generation):
        return
    if outcome.kind != "reply":
        note = runner.tr("stopped") if outcome.kind == "stopped" else runner.tr("late") if outcome.kind == "late" \
            else "⚠️ " + (outcome.text or "error")
        await edit(Formatted(note))
        return
    answer = outcome.text.strip() or runner.tr("no_reply")
    content, over = clipped(answer)
    if over:
        b = fmt.Builder()
        b.append(content)
        b.append(runner.tr("full_in_dm"))
        content = b.formatted
        await runner.send_owner("", fmt.render(answer))
    token = _keep(runner, KeptAnswer(answer, cmd.chat, cmd.title, cmd.thread, eid, owner.user_id, time.time()))
    await edit(content, _answer_markup(runner, token))


def _answers(runner: TelegramBotRunner) -> dict[str, KeptAnswer]:
    store = getattr(runner, "_kept_answers", None)
    if store is None:
        store = {}
        runner._kept_answers = store  # type: ignore[attr-defined]
    return store


def _keep(runner: TelegramBotRunner, answer: KeptAnswer) -> str:
    store = _answers(runner)
    now = time.time()
    for k in [k for k, v in store.items() if now - v.created > ANSWER_LIFETIME]:
        store.pop(k)
    while len(store) >= KEEP_ANSWERS:
        store.pop(next(iter(store)))
    token = secrets.token_hex(8)
    store[token] = answer
    return token


def _answer_markup(runner: TelegramBotRunner, token: str, *, sent: str | None = None,
                   saved: str | None = None) -> dict[str, Any]:
    row = []
    if runner.harness.telegram is not None:
        row.append({"text": sent or "📤 Send to chat", "callback_data": "a:-" if sent else f"a:s:{token}"})
    row.append({"text": saved or runner.tr("save_button"), "callback_data": "a:-" if saved else f"a:k:{token}"})
    return {"inline_keyboard": [row]}


async def group_callback(runner: TelegramBotRunner, callback: dict[str, Any]) -> bool:
    data = callback.get("data")
    if not isinstance(data, str) or not data.startswith("a:"):
        return False
    api = runner.api
    cid = callback.get("id")
    if api is None:
        return True
    if data == "a:-":
        await runner.safe(api.answer_callback(cid))
        return True
    parts = data.split(":")
    store = _answers(runner)
    if len(parts) != 3 or parts[1] not in ("s", "k") or parts[2] not in store:
        await runner.safe(api.answer_callback(cid, runner.tr("answer_gone")))
        return True
    token, kept = parts[2], store[parts[2]]
    if time.time() - kept.created > ANSWER_LIFETIME:
        store.pop(token, None)
        await runner.safe(api.answer_callback(cid, runner.tr("answer_gone")))
        return True
    if parts[1] == "k":
        kept.saved = True
        await runner.send_owner("", fmt.render(runner.tr("saved_from", title=kept.title, answer=kept.text)))
        await runner.safe(api.answer_callback(cid, runner.tr("saved_toast")))
        await _refresh_markup(runner, token, kept)
        return True
    if kept.sending:
        await runner.safe(api.answer_callback(cid, "Already sending."))
        return True
    kept.sending = True
    await runner.safe(api.answer_callback(cid, "Sending. If Dictator asks, confirm in the bot chat or on the "
                                               "computer."))
    # The send may wait up to 170 s for the owner's approval, and that ✅ arrives through this very poll loop: run it
    # in the background so polling goes on.
    runner._spawn(_send_kept(runner, token, kept))
    return True


async def _send_kept(runner: TelegramBotRunner, token: str, kept: KeptAnswer) -> None:
    try:
        args: dict[str, Any] = {"chat": str(kept.chat), "text": kept.text}
        if kept.thread is not None:
            args["topic"] = kept.thread
        await runner.harness.telegram.call("send_message", args)  # type: ignore[union-attr]
        kept.sent = True
    except Exception as e:  # noqa: BLE001
        await runner.send_owner(f"The answer wasn't sent to the group: {e}")
    finally:
        kept.sending = False
    await _refresh_markup(runner, token, kept)


async def _refresh_markup(runner: TelegramBotRunner, token: str, kept: KeptAnswer) -> None:
    api = runner.api
    if api is None:
        return
    target = {"chat_id": kept.chat, "receiver_user_id": kept.owner_user, "ephemeral_message_id": kept.ephemeral}
    markup = _answer_markup(runner, token, sent="✓ Sent" if kept.sent else None,
                            saved=runner.tr("saved_button") if kept.saved else None)
    await runner.safe(api.call("editEphemeralMessageReplyMarkup", {**target, "reply_markup": markup}, timeout=10))


# ---------------------------------------------------------------------------
# Inline mode
# ---------------------------------------------------------------------------

def _issued(runner: TelegramBotRunner) -> dict[str, str]:
    store = getattr(runner, "_inline_issued", None)
    if store is None:
        store = {}
        runner._inline_issued = store  # type: ignore[attr-defined]
    return store


async def answer_inline(runner: TelegramBotRunner, query: dict[str, Any], now: float) -> None:
    api = runner.api
    if api is None:
        return
    text = query.get("query") if isinstance(query.get("query"), str) else ""
    results: list[dict[str, Any]] = []
    if text.strip():
        token = secrets.token_hex(16)
        rid = f"{int(now)}-{token}"
        store = _issued(runner)
        while len(store) >= 256:
            store.pop(next(iter(store)))
        store[rid] = text
        placeholder = italic(runner.tr("thinking"))
        username = (runner.bot or {}).get("username") or "bot"
        results.append({
            "type": "article", "id": rid, "title": runner.tr("ask_title"), "description": text[:200],
            "input_message_content": {"message_text": placeholder.text, "entities": placeholder.entities_json(),
                                      "link_preview_options": {"is_disabled": True}},
            "reply_markup": {"inline_keyboard": [[{"text": f"⏳ @{username}", "url": f"https://t.me/{username}"}]]},
        })
    try:
        await api.answer_inline_query(str(query.get("id")), results)
    except APIError as e:
        runner.log(f"couldn't answer an inline request: {e}")


async def run_chosen(runner: TelegramBotRunner, chosen: dict[str, Any], now: float, owner: rules.Owner,
                     generation: int) -> None:
    api = runner.api
    rid = chosen.get("result_id")
    inline_id = chosen.get("inline_message_id")
    if api is None or not isinstance(rid, str) or not isinstance(inline_id, str):
        return
    head = rid.split("-", 1)[0]
    query = _issued(runner).pop(rid, None)
    if query is None or not head.isdigit() or not INLINE_FRESH[0] <= now - int(head) <= INLINE_FRESH[1]:
        runner.log("ignored a chosen inline result this bot didn't issue recently")
        return
    prompt = ("[Asked inline. Your answer is published as the user's own message in a chat with other people, so it "
              "must not contain anything private about the user. Answer briefly.]\n\n" + query)
    outcome, tools = await _collect(runner, BOT_INLINE_CHAT, prompt)
    if not runner._current(owner, generation):
        return
    private = any(t not in bridge.PUBLIC_TOOLS for t in tools)
    if outcome.kind != "reply":
        await runner.safe(api.edit_inline_text(inline_id, Formatted(runner.tr("inline_failed"))))
        detail = outcome.text or runner.tr("late" if outcome.kind == "late" else "stopped")
        await runner.send_owner(f"{runner.tr('inline_failed')}\n\n{detail}")
        return
    answer = outcome.text.strip() or runner.tr("no_reply")
    if private:
        await runner.safe(api.edit_inline_text(inline_id, Formatted(runner.tr("inline_private"))))
        await runner.send_owner("", fmt.render(runner.tr("inline_private_dm") + "\n\n" + answer))
        return
    content, over = clipped(answer)
    if over:
        b = fmt.Builder()
        b.append(content)
        b.append(runner.tr("full_in_dm"))
        content = b.formatted
        await runner.send_owner("", fmt.render(answer))
    await runner.safe(api.edit_inline_text(inline_id, content))
