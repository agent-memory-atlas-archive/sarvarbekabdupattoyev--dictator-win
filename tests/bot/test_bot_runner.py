"""Study 04 §23 runner cases 14-24, media 55-59, confirmations 60-64, against the fake Bot API server."""
import asyncio
import base64
import json
import time

from dictator.contracts import BOT_CHAT, AssistantMessage, ConfirmRequest, Transcript

from .conftest import OWNER_ID, TOKEN, TOKEN2, paired_runner, private_message, wait_until


# 14
async def test_nothing_without_token_and_switch(make_runner, harness, fake_api):
    runner = await make_runner()
    await runner.start()
    await runner.enable(True)
    await asyncio.sleep(0.1)
    assert fake_api.calls == [] and runner.machine.state == "off"
    await runner.enable(False)
    await runner.set_token(TOKEN)
    await asyncio.sleep(0.1)
    assert fake_api.calls == []
    settings = runner.settings.path.read_text("utf-8")
    assert TOKEN not in settings and TOKEN.split(":")[1] not in harness.paths.journal.read_text("utf-8")


# 15
async def test_get_me_retried_then_polling(make_runner, harness, fake_api):
    fake_api.script("getMe", (502, {"ok": False, "error_code": 502, "description": "Bad Gateway"}))
    harness.secrets.set("telegram-bot-token", TOKEN)
    runner = await make_runner()
    await runner.enable(True)
    await wait_until(lambda: "getUpdates" in fake_api.methods())
    assert fake_api.methods().count("getMe") == 2 and runner.status()["bot"] == "dict_bot"


async def test_refused_token_stops_until_new_token(make_runner, harness, fake_api):
    bad = "111111:" + "A" * 35
    harness.secrets.set("telegram-bot-token", bad)
    runner = await make_runner()
    await runner.enable(True)
    await wait_until(lambda: runner.machine.state == "failed")
    await asyncio.sleep(0.3)
    assert fake_api.methods() == ["getMe"]
    await runner.set_token(TOKEN2)
    await wait_until(lambda: "getUpdates" in fake_api.methods(TOKEN2))
    assert "getUpdates" not in fake_api.methods(bad)


# 16
async def test_offset_and_persistence(make_runner, harness, fake_api):
    harness.secrets.set("telegram-bot-token", TOKEN)
    runner = await make_runner()
    await runner.enable(True)
    await wait_until(lambda: "getUpdates" in fake_api.methods())
    first = fake_api.sent("getUpdates")[0]
    assert "offset" not in first
    fake_api.push({"update_id": 10, "edited_message": {}}, {"update_id": 11, "channel_post": {}})
    await wait_until(lambda: runner.settings.value.get("offset") == 12)
    await wait_until(lambda: any(p.get("offset") == 12 for p in fake_api.sent("getUpdates")))
    assert json.loads(runner.settings.path.read_text("utf-8"))["offset"] == 12
    await runner.shutdown()
    fake_api.calls.clear()
    again = await make_runner()
    await again.start()
    await wait_until(lambda: "getUpdates" in fake_api.methods())
    assert fake_api.sent("getUpdates")[0]["offset"] == 12


# 17
async def test_exactly_one_poller_through_flips(make_runner, harness, fake_api):
    harness.secrets.set("telegram-bot-token", TOKEN)
    runner = await make_runner()
    for i in range(6):
        await runner.enable(True)
        await asyncio.sleep(0.05)
        if i % 2:
            await runner.set_token(TOKEN2 if i % 4 == 1 else TOKEN)
        await runner.enable(False)
    await runner.enable(True)
    await wait_until(lambda: fake_api.active_polls == 1)
    await asyncio.sleep(0.3)
    assert runner.stats["max_parallel_polls"] == 1
    await runner.enable(False)
    await asyncio.sleep(0.1)
    assert not runner._inflight  # the parked poll was cancelled


# 18
async def test_transient_errors_back_off_and_recover(make_runner, harness, fake_api):
    harness.secrets.set("telegram-bot-token", TOKEN)
    fake_api.script("getUpdates", (502, {"ok": False, "error_code": 502, "description": "x"}),
                    (409, {"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates "
                                                                          "request"}))
    runner = await make_runner()
    await runner.enable(True)
    await wait_until(lambda: fake_api.methods().count("getUpdates") >= 3)
    assert fake_api.methods().count("getMe") == 1
    assert runner.status()["conflict"] is not None
    assert "getWebhookInfo" in fake_api.methods()
    await runner.set_token(TOKEN2)
    assert runner.status()["conflict"] is None


# 19
async def test_strangers_get_nothing(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    group = private_message("x", user=9)
    group["message"]["chat"] = {"id": -100, "type": "supergroup"}
    group["message"]["ephemeral_message_id"] = 3
    fake_api.push(private_message("hello there", user=7), group, private_message("/pair ABCDEFGH", user=8))
    await wait_until(lambda: runner.settings.value.get("offset", 0) >= 4)
    await asyncio.sleep(0.1)
    assert not [m for m in fake_api.methods() if m not in ("getUpdates", "getWebhookInfo", "setMyCommands")]
    entries = runner.security_entries()
    assert [e["detail"].split(":")[0] for e in entries] == ["Message from someone else",
                                                           "Group command from someone else",
                                                           "Message from someone else"]
    assert "id 7" in entries[0]["chat"] and entries[0]["detail"].endswith("hello there")


# 20
async def test_pairing_flow(make_runner, harness, fake_api):
    harness.secrets.set("telegram-bot-token", TOKEN)
    runner = await make_runner()
    await runner.enable(True)
    await wait_until(lambda: runner.machine.state == "polling")
    fake_api.push(private_message("/pair ABCDEFGH"))
    await wait_until(lambda: runner.settings.value.get("offset"))
    assert runner.owner is None and fake_api.texts() == []
    code = runner.start_pairing()
    wrong = "ZZZZ-ZZZZ" if code != "ZZZZ-ZZZZ" else "YYYY-YYYY"
    fake_api.push(private_message(f"/pair {wrong}"))
    await wait_until(lambda: runner.pairing.code is not None and runner.pairing.code.failures == 1)
    assert fake_api.texts() == []
    fake_api.push(private_message(f"/start {code.lower()}"))
    await wait_until(lambda: runner.owner is not None)
    assert runner.owner.user_id == OWNER_ID
    await wait_until(lambda: len(fake_api.texts()) == 1)
    assert fake_api.texts()[0].startswith("Paired.")
    assert runner.desk in harness.approvals.desks
    fake_api.push(private_message("/pair"))
    await wait_until(lambda: len(fake_api.texts()) == 2)
    assert fake_api.texts()[1] == "This bot is already paired with you."
    await runner.unpair()
    assert runner.owner is None and harness.secrets.get("telegram-bot-owner") is None
    assert runner.desk not in harness.approvals.desks


async def test_uzbek_is_the_default_language(make_runner, harness, fake_api):
    harness.config_store.set(language="")
    runner = await paired_runner(make_runner, harness, fake_api)
    fake_api.push(private_message("/help"))
    await wait_until(lambda: fake_api.texts())
    assert fake_api.texts()[0].startswith("Dictator tinglayapti")
    assert runner.status()["owner"] == "Ann (@ann)"


# 21
async def test_owner_turn_streams_and_splits(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    turns = harness.turns
    turns.gate = asyncio.Event()
    turns.script = [{"delta": "Hello"}, {"progress": {"type": "tool", "tool": "web_search", "label": "Searching the "
                                                      "web", "emoji": "🔍"}}, "gate",
                    {"reply": "a" * 3990 + "\n\nsecond part"}]
    fake_api.push(private_message("do it"))
    await wait_until(lambda: runner.turn_running)
    assert runner.status()["busy"]
    await wait_until(lambda: "sendChatAction" in fake_api.methods())
    await harness.approvals.confirm(ConfirmRequest(kind="script", title="Run a script", lifetime=0.2))
    await harness.approvals.confirm(ConfirmRequest(kind="script", title="Run a script", lifetime=0.2))
    notes = [t for t in fake_api.texts() if t.startswith("⏸")]
    assert notes == [("⏸ Dictator is asking on your computer: “Run a script”. Confirm or decline it there; nothing is "
                     "approved from Telegram.")]
    turns.gate.set()
    await wait_until(lambda: not runner.turn_running)
    assert turns.calls[0]["chat"] == BOT_CHAT and turns.calls[0]["text"] == "do it"
    finals = [p["text"] for p in fake_api.sent("sendMessage") + fake_api.sent("editMessageText")]
    assert "a" * 3990 in finals and "second part" in finals
    assert all("parse_mode" not in p for p in fake_api.sent())


# 22
async def test_unpaired_meanwhile_drops_reply_and_queue(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    turns = harness.turns
    turns.gate = asyncio.Event()
    turns.script = ["gate", {"delta": "late delta " * 10}, {"reply": "never"}]
    fake_api.push(private_message("first"), private_message("second"))
    await wait_until(lambda: len(turns.calls) == 1)
    await runner.unpair()
    turns.gate.set()
    await asyncio.sleep(0.3)
    assert len(turns.calls) == 1
    assert not any("never" in t or "late delta" in t for t in fake_api.texts())


async def test_failure_is_single_warning(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    harness.turns.script = [{"error": "boom"}]
    fake_api.push(private_message("x"))
    await wait_until(lambda: any("boom" in t for t in fake_api.texts() +
                                 [p["text"] for p in fake_api.sent("editMessageText")]))
    shown = fake_api.texts() + [p["text"] for p in fake_api.sent("editMessageText")]
    assert [t for t in shown if "boom" in t] == ["⚠️ boom"]


# 23
async def test_stop_and_unpair_stop_running_turn_once(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    turns = harness.turns
    turns.gate = asyncio.Event()
    turns.script = [{"delta": "partial answer " * 4}, "gate", {"reply": "full"}]
    fake_api.push(private_message("long job"))
    await wait_until(lambda: runner.turn_running)
    fake_api.push(private_message("/stop"))
    await wait_until(lambda: not runner.turn_running)
    assert turns.cancels.count(BOT_CHAT) == 1
    shown = fake_api.texts() + [p["text"] for p in fake_api.sent("editMessageText")]
    assert any(t.endswith("\n\n⏹ Stopped.") and t.startswith("partial answer") for t in shown)
    # unpair while running: stopped exactly once
    turns.stopped.clear()
    turns.cancels.clear()
    fake_api.push(private_message("again"))
    await wait_until(lambda: runner.turn_running)
    await runner.unpair()
    await wait_until(lambda: not runner.turn_running)
    assert turns.cancels.count(BOT_CHAT) == 1


async def test_unpair_before_ask_never_asks_agent(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_get_file(params):
        started.set()
        await release.wait()

    fake_api.files["v"] = ("voice/a.ogg", b"OggS")
    fake_api.script("getFile", slow_get_file)
    fake_api.push(private_message(None, voice={"file_id": "v", "duration": 1}))
    await asyncio.wait_for(started.wait(), 5)
    await runner.unpair()
    release.set()
    await asyncio.sleep(0.3)
    assert harness.turns.calls == []


# 24
async def test_deliver_only_when_running_and_paired(make_runner, harness, fake_api):
    harness.secrets.set("telegram-bot-token", TOKEN)
    runner = await make_runner()
    assert not await harness.deliver(AssistantMessage(chat=BOT_CHAT, text="hi"))
    await runner.unpair()
    runner = await paired_runner(make_runner, harness, fake_api)
    assert not await harness.deliver(AssistantMessage(chat="local-1", text="not mine"))
    png = base64.b64encode(b"\x89PNG" + b"0" * 10).decode()
    assert await harness.deliver(AssistantMessage(chat=BOT_CHAT, text="**done**",
                                                  file={"name": "a.png", "mime": "image/png", "data": png}))
    photo = fake_api.sent("sendPhoto")[0]
    assert photo["chat_id"] == str(OWNER_ID) and photo["caption"] == "**done**"
    assert photo["photo"]["filename"] == "a.png"
    assert await harness.deliver(AssistantMessage(chat=BOT_CHAT, text="**plain** text"))
    last = fake_api.sent()[-1]
    assert last["text"] == "plain text" and last["entities"][0]["type"] == "bold"


# 59
async def test_photo_refused_resent_as_document(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    fake_api.script("sendPhoto", (400, {"ok": False, "error_code": 400,
                                        "description": "Bad Request: PHOTO_INVALID_DIMENSIONS"}))
    png = base64.b64encode(b"x" * 20).decode()
    await runner.deliver(AssistantMessage(chat=BOT_CHAT, text="cap", file={"name": "a.png", "mime": "image/png",
                                                                           "data": png}))
    doc = fake_api.sent("sendDocument")[0]
    assert doc["document"]["filename"] == "a.png" and doc["caption"] == "cap"


# 55
async def test_photo_in_downloads_largest_only(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    fake_api.files["big"] = ("photos/big.jpg", b"JPEGDATA")
    fake_api.push(private_message(None, caption="look", photo=[{"file_id": "small", "width": 10, "height": 10},
                                                                {"file_id": "big", "width": 800, "height": 600}]))
    await wait_until(lambda: harness.turns.calls)
    assert [p["file_id"] for p in fake_api.sent("getFile")] == ["big"]
    call = harness.turns.calls[0]
    assert call["text"] == "look" and call["own"] == "look"
    assert call["files"] == [{"name": "photo.jpg", "mime_type": "image/jpeg",
                              "data": base64.b64encode(b"JPEGDATA").decode()}]


# 56
async def test_voice_goes_to_transcriber_or_audio(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    fake_api.files["v"] = ("voice/a.ogg", b"OggS-audio")
    fake_api.push(private_message(None, voice={"file_id": "v", "duration": 2}))
    await wait_until(lambda: harness.turns.calls)
    assert harness.turns.calls[0]["audio"] == b"OggS-audio"

    class Ear:
        name = "test"

        def __init__(self):
            self.got = None

        async def transcribe(self, wav, languages=None):
            self.got = (wav, languages)
            return Transcript("salom dunyo", "uz")

    ear = Ear()
    harness.transcribers.append(ear)
    fake_api.push(private_message(None, voice={"file_id": "v", "duration": 2}))
    await wait_until(lambda: len(harness.turns.calls) == 2)
    assert harness.turns.calls[1]["text"] == "salom dunyo" and "audio" not in harness.turns.calls[1]
    assert ear.got[0] == b"OggS-audio"


# 57
async def test_album_across_polls_is_one_turn(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    for i in (1, 2, 3):
        fake_api.files[f"p{i}"] = (f"photos/{i}.jpg", b"img%d" % i)
    part = lambda i, cap="": private_message(None, caption=cap, media_group_id="g",
                                             photo=[{"file_id": f"p{i}", "width": 1, "height": 1}])
    fake_api.push(part(1, "trip"))
    await asyncio.sleep(0.2)
    fake_api.push(part(2), {"update_id": 900, "guest_message": {"broken": True}})
    await asyncio.sleep(0.1)
    fake_api.push(part(3))
    await wait_until(lambda: harness.turns.calls, timeout=5)
    await asyncio.sleep(0.3)
    assert len(harness.turns.calls) == 1 and len(harness.turns.calls[0]["files"]) == 3
    fake_api.push(part(1), private_message("after"))
    await wait_until(lambda: len(harness.turns.calls) == 3)
    assert len(harness.turns.calls[1]["files"]) == 1 and harness.turns.calls[2]["text"] == "after"


# 58
async def test_size_limits(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    fake_api.push(private_message(None, caption="please", document={"file_id": "huge", "file_name": "big.zip",
                                                                     "file_size": 25 * 1024 * 1024}))
    await wait_until(lambda: any("big.zip" in t for t in fake_api.texts()))
    assert fake_api.sent("getFile") == [] and harness.turns.calls == []
    assert fake_api.texts()[-1] == ("⚠️ “big.zip” (25.0 MB) is over the 20 MB a bot can download. Send it to Dictator "
                                    "on the computer instead.")
    fake_api.files["ok"] = ("docs/ok.txt", b"fine")
    album_doc = lambda fid, name, size=None: private_message(
        None, media_group_id="g2", caption="see" if fid == "ok" else "",
        document={"file_id": fid, "file_name": name, **({"file_size": size} if size else {})})
    fake_api.push(album_doc("mid", "mid.bin", 21 * 1024 * 1024), album_doc("ok", "ok.txt"))
    await wait_until(lambda: harness.turns.calls)
    call = harness.turns.calls[0]
    assert [f["name"] for f in call["files"]] == ["ok.txt"]
    assert "“mid.bin”. The user was told.]" in call["text"]


# 60-62 confirmations
async def _confirm(harness, **kw):
    req = ConfirmRequest(kind=kw.pop("kind", "send_message"), title=kw.pop("title", "Send “hi” to Bob"),
                         text=kw.pop("text", "hi"), remote_ok=True, chat=BOT_CHAT, lifetime=kw.pop("lifetime", 5),
                         **kw)
    return req, asyncio.ensure_future(harness.approvals.confirm(req))


def _press(data, message_id, user=OWNER_ID, chat=OWNER_ID):
    return {"callback_query": {"id": "cb1", "data": data, "from": {"id": user, "is_bot": False, "first_name": "X"},
                               "message": {"message_id": message_id, "chat": {"id": chat}}}}


async def test_confirm_button_flow(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    _req, task = await _confirm(harness)
    await wait_until(lambda: fake_api.sent())
    mid = fake_api.next_id - 1
    card = fake_api.sent()[0]
    row = card["reply_markup"]["inline_keyboard"][0]
    assert [b["text"] for b in row] == ["✅ Allow", "✖️ Cancel"]
    token = row[0]["callback_data"][2:]
    assert len(row[0]["callback_data"].encode()) == 34 and row[1]["callback_data"] == f"n:{token}"
    assert card["text"].startswith("🔐 Send “hi” to Bob\nhi\n\nAnswer here or on the computer")
    fake_api.push(_press(f"y:{token}", mid))
    result = await asyncio.wait_for(task, 5)
    assert result.answer == "approved" and result.answered_by == "bot" and not result.always
    await wait_until(lambda: fake_api.sent("editMessageText"))
    edit = fake_api.sent("editMessageText")[-1]
    assert edit["text"].endswith("✅ Approved here.") and edit["reply_markup"] == {"inline_keyboard": []}
    assert fake_api.sent("answerCallbackQuery")[0].get("text") is None
    fake_api.push(_press(f"y:{token}", mid))
    await wait_until(lambda: len(fake_api.sent("answerCallbackQuery")) == 2)
    assert fake_api.sent("answerCallbackQuery")[1]["text"] == "This request isn't waiting any more."
    assert token not in harness.paths.journal.read_text("utf-8")
    assert runner.desk.questions


async def test_confirm_strangers_and_wrong_presses(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    _req, task = await _confirm(harness)
    await wait_until(lambda: fake_api.sent())
    mid = fake_api.next_id - 1
    token = fake_api.sent()[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][2:]
    fake_api.push(_press(f"y:{token}", mid, user=7, chat=7))
    await asyncio.sleep(0.3)
    assert fake_api.sent("answerCallbackQuery") == [] and not task.done()
    fake_api.push(_press(f"y:{token}", 999), _press(f"y:{'0' * 32}", mid), _press(f"y:{token}", mid, chat=5))
    await wait_until(lambda: len(fake_api.sent("answerCallbackQuery")) == 3)
    assert {p["text"] for p in fake_api.sent("answerCallbackQuery")} == {"This request isn't waiting any more."}
    assert not task.done()
    task.cancel()


async def test_unpair_closes_questions(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    _req, task = await _confirm(harness)
    await wait_until(lambda: fake_api.sent())
    fake_api.sent()[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][2:]
    started = time.monotonic()
    await runner.set_token(TOKEN2)
    result = await asyncio.wait_for(task, 3)
    assert result.answer == "expired" and time.monotonic() - started < 2
    edits = [(t, p) for t, m, p in fake_api.calls if m == "editMessageText"]
    assert edits and edits[-1][0] == TOKEN and edits[-1][1]["text"].endswith("⌛ No answer in time; nothing was done.")
    assert harness.approvals.desks == []


# 63
async def test_other_desk_first_and_kinds(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)

    class Window:
        name = "ui"

        async def ask(self, request):
            await asyncio.sleep(0.3)
            from dictator.contracts import ConfirmResult

            return ConfirmResult("declined", answered_by="ui")

        async def resolved(self, request, result):
            pass

    harness.approvals.add_desk(Window())
    _req, task = await _confirm(harness)
    result = await asyncio.wait_for(task, 5)
    assert result.answered_by == "ui"
    await wait_until(lambda: fake_api.sent("editMessageText"))
    assert fake_api.sent("editMessageText")[-1]["text"].endswith("✖️ Declined on the computer.")
    token = fake_api.sent()[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][2:]
    fake_api.push(_press(f"y:{token}", 101))
    await wait_until(lambda: fake_api.sent("answerCallbackQuery"))
    assert fake_api.sent("answerCallbackQuery")[0]["text"] == "This request isn't waiting any more."
    # computer-only kind and no turn: the bot never posts a card
    assert not runner.desk.can_ask(ConfirmRequest(kind="delete_messages", title="x", remote_ok=True, chat=BOT_CHAT))
    assert not runner.desk.can_ask(ConfirmRequest(kind="send_message", title="x", remote_ok=True, chat="local-1"))
    assert runner.desk.can_ask(ConfirmRequest(kind="gmail-send", title="x", remote_ok=True, chat=BOT_CHAT))
    harness.config_store.set(lockdown=True)
    assert not runner.desk.can_ask(ConfirmRequest(kind="gmail-send", title="x", remote_ok=True, chat=BOT_CHAT))


async def test_expiry_and_resume(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    req = ConfirmRequest(kind="send_file", title="Send a file", remote_ok=True, chat=BOT_CHAT, lifetime=0.3,
                         id="req-1")
    result = await harness.approvals.confirm(req)
    assert result.answer == "expired"
    await wait_until(lambda: fake_api.sent("editMessageText"))
    assert fake_api.sent("editMessageText")[-1]["text"].endswith("⌛ No answer in time; nothing was done.")
    # resume: same id re-attaches to the posted card instead of posting twice
    req2 = ConfirmRequest(kind="send_file", title="Send a file", remote_ok=True, chat=BOT_CHAT, lifetime=600,
                          id="req-2")
    task = asyncio.ensure_future(runner.desk.ask(req2))
    await wait_until(lambda: len(fake_api.sent()) == 2)
    task.cancel()
    token = fake_api.sent()[1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][2:]
    fake_api.push(_press(f"n:{token}", fake_api.next_id - 1))
    await wait_until(lambda: fake_api.sent("answerCallbackQuery"))
    again = await asyncio.wait_for(runner.desk.ask(req2), 2)
    assert again.answer == "declined" and len(fake_api.sent()) == 2


async def test_group_ephemeral_command(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    harness.turns.script = [{"reply": "**Summary**: all good"}]
    u = private_message("/tldr")
    u["message"]["chat"] = {"id": -1001234567890, "type": "supergroup", "title": "Team"}
    u["message"]["ephemeral_message_id"] = 77
    fake_api.push(u)
    await wait_until(lambda: fake_api.sent("editEphemeralMessageText"))
    placeholder = fake_api.sent()[0]
    assert placeholder["reply_parameters"] == {"ephemeral_message_id": 77}
    assert placeholder["ephemeral_message_parameters"] == {"receiver_user_id": OWNER_ID}
    call = harness.turns.calls[0]
    assert call["chat"].startswith("-26827") and len(call["chat"]) == 18 and call["temporary"] is True
    # the Bot API id, which the agent's Telegram tools resolve to this supergroup (not the macOS-encoded peer id)
    assert "chat id -1001234567890 " in call["text"] and "Team" not in call["text"]
    assert str((2 << 32) | 1234567890) not in call["text"]
    final = fake_api.sent("editEphemeralMessageText")[-1]
    assert final["text"] == "Summary: all good"
    save = next(b for b in final["reply_markup"]["inline_keyboard"][0] if b["callback_data"].startswith("a:k:"))
    fake_api.push({"callback_query": {"id": "c", "data": save["callback_data"],
                                      "from": {"id": OWNER_ID, "is_bot": False, "first_name": "A"}}})
    await wait_until(lambda: any(t.startswith("📌 From “Team”") for t in fake_api.texts()))
    assert runner.harness is harness


async def test_inline_mode(make_runner, harness, fake_api):
    runner = await paired_runner(make_runner, harness, fake_api)
    fake_api.push({"inline_query": {"id": "q1", "query": "capital of France?",
                                    "from": {"id": OWNER_ID, "is_bot": False, "first_name": "A"}}},
                  {"inline_query": {"id": "q2", "query": "steal", "from": {"id": 7, "is_bot": False,
                                                                           "first_name": "B"}}})
    await wait_until(lambda: fake_api.sent("answerInlineQuery"))
    await asyncio.sleep(0.2)
    answers = fake_api.sent("answerInlineQuery")
    assert len(answers) == 1 and answers[0]["is_personal"] and answers[0]["cache_time"] == 0
    rid = answers[0]["results"][0]["id"]
    harness.turns.script = [{"reply": "Paris"}]
    fake_api.push({"chosen_inline_result": {"result_id": rid, "inline_message_id": "im1", "query": "x",
                                            "from": {"id": OWNER_ID, "is_bot": False, "first_name": "A"}}})
    await wait_until(lambda: any(p.get("inline_message_id") == "im1" for p in fake_api.sent("editMessageText")))
    assert fake_api.sent("editMessageText")[-1]["text"] == "Paris"
    assert harness.turns.calls[0]["temporary"] is True
    assert runner.settings.value.get("inlineFeedback") is True
    assert any("Inline request from someone else" in e["detail"] for e in runner.security_entries())


async def test_reset_and_chat_commands(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    fake_api.push(private_message("/new"))
    await wait_until(lambda: "Started a new conversation." in fake_api.texts())
    assert harness.turns.cancels == ["reset:" + BOT_CHAT]
    fake_api.push(private_message("/model fast"))
    await wait_until(lambda: "handled /model fast" in fake_api.texts())
    assert harness.turns.calls == []
    fake_api.push(private_message("/goal ship it"))
    await wait_until(lambda: harness.turns.calls)
    assert harness.turns.calls[0]["text"] == "/goal ship it" and harness.turns.commands[-1] == "/goal ship it"


async def test_group_turn_does_not_block_polling(make_runner, harness, fake_api):
    await paired_runner(make_runner, harness, fake_api)
    release = asyncio.Event()

    async def script(chat, text, **kwargs):
        if chat.startswith("-26827") and len(chat) == 18:
            await release.wait()
            yield {"reply": "group answer"}
        else:
            yield {"reply": "dm answer"}

    harness.turns.script = script
    u = private_message("/ask anything")
    u["message"]["chat"] = {"id": -4567, "type": "group", "title": "G"}
    u["message"]["ephemeral_message_id"] = 5
    fake_api.push(u)
    await wait_until(lambda: harness.turns.calls)
    fake_api.push(private_message("meanwhile"))
    await wait_until(lambda: any(p.get("text") == "dm answer"
                                 for p in fake_api.sent() + fake_api.sent("editMessageText")))
    fake_api.push(private_message("/stop"))
    await wait_until(lambda: len(harness.turns.cancels) >= 3)
    assert any(c.startswith("-26827") for c in harness.turns.cancels)
    release.set()


async def test_send_to_chat_waits_for_its_approval_without_stopping_polling(make_runner, harness, fake_api):
    """The group answer's "Send to chat" may wait for the owner's ✅ in this bot chat: polling must go on meanwhile."""
    runner = await paired_runner(make_runner, harness, fake_api)
    runner.set_approve_all(True)        # the gate's request has no chat, so the bot shows it with "approve all" on
    sent: list = []

    class Telegram:
        async def call(self, action, args):
            request = ConfirmRequest(kind=action, title="Send the answer to Team", text=args["text"], remote_ok=True,
                                     lifetime=30)
            result = await harness.approvals.confirm(request)
            if result.answer != "approved":
                raise RuntimeError("declined")
            sent.append((action, args))
            return {"message_id": 5}

    harness.telegram = Telegram()
    harness.turns.script = [{"reply": "All good"}]
    u = private_message("/ask status?")
    u["message"]["chat"] = {"id": -1001234567890, "type": "supergroup", "title": "Team"}
    u["message"]["ephemeral_message_id"] = 77
    fake_api.push(u)
    await wait_until(lambda: any("reply_markup" in p for p in fake_api.sent("editEphemeralMessageText")))
    final = fake_api.sent("editEphemeralMessageText")[-1]
    send = next(b for b in final["reply_markup"]["inline_keyboard"][0] if b["callback_data"].startswith("a:s:"))
    fake_api.push({"callback_query": {"id": "c1", "data": send["callback_data"],
                                      "from": {"id": OWNER_ID, "is_bot": False, "first_name": "A"}}})
    await wait_until(lambda: any(str(b.get("callback_data", "")).startswith("y:")
                                 for p in fake_api.sent() for row in (p.get("reply_markup") or {}).get(
                                     "inline_keyboard", []) for b in row))
    card = next(p for p in fake_api.sent() if p.get("reply_markup"))
    token = card["reply_markup"]["inline_keyboard"][0][0]["callback_data"][2:]
    fake_api.push(_press(f"y:{token}", fake_api.next_id - 1))          # read by the poll loop while the send waits
    await wait_until(lambda: sent)
    assert sent[0][1] == {"chat": "-1001234567890", "text": "All good"}
    await wait_until(lambda: any(b["text"] == "✓ Sent" for p in fake_api.sent("editEphemeralMessageReplyMarkup")
                                 for b in p["reply_markup"]["inline_keyboard"][0]))
