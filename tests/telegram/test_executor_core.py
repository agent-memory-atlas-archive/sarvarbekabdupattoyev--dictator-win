"""Executor core: chat resolution, hard rules on every chat, core actions, flood waits, pacing."""

from __future__ import annotations

import asyncio

import pytest
from telethon import errors
from tg_fakes import ALI, FAMILY, make_executor

from dictator.contracts import TelegramActionError
from dictator.telegram.executor import WritePacer, flood_guarded, parse_link
from dictator.telegram.permissions import TelegramPermissions


async def test_resolve_by_me_username_id_link_and_title():
    ex, client = make_executor()
    r = ex.accounts[next(iter(ex.accounts))].resolver
    assert (await r.resolve("me")).id == 1000
    assert (await r.resolve("@ali")).id == ALI.id
    assert (await r.resolve(ALI.id)).id == ALI.id
    from telethon import utils

    assert (await r.resolve(str(utils.get_peer_id(FAMILY)))).id == FAMILY.id
    assert (await r.resolve("https://t.me/kunuz")).title == "Kun.uz"
    assert (await r.resolve("oilam")).id == FAMILY.id  # case-insensitive title
    assert (await r.resolve("Vali")).id == 2002  # one exact title beats partial matches
    with pytest.raises(TelegramActionError, match="Several chats match"):
        await r.resolve("Val")
    with pytest.raises(TelegramActionError, match="No chat called"):
        await r.resolve("Nobody here")


async def test_hard_rules_on_every_resolution():
    blocked = TelegramPermissions(fullAccess=True, blockedChats=["oilam"])
    ex, client = make_executor(permissions=lambda: blocked)
    with pytest.raises(TelegramActionError, match="777000"):
        await ex.execute("read_messages", {"chat": 777000})
    with pytest.raises(TelegramActionError, match="777000"):
        await ex.execute("read_messages", {"chat": "Telegram"})
    with pytest.raises(TelegramActionError, match="blocked"):
        await ex.execute("send_message", {"chat": "Oilam", "text": "x"})
    assert client.sent == []


async def test_lists_hide_protected_chats():
    ex, client = make_executor(permissions=lambda: TelegramPermissions(blockedChats=["@ali"]))
    chats = await ex.execute("list_chats", {})
    titles = [c["title"] for c in chats]
    assert "Telegram" not in titles and "Ali Valiyev" not in titles and "Oilam" in titles
    unread = await ex.execute("unread_chats", {})
    assert {c["title"] for c in unread["chats"]} == {"Oilam", "Secret plans"}
    count = await ex.execute("unread_count", {})
    assert count == {"messages": 8, "chats": 2, "mentions": 0}
    found = await ex.execute("search_messages", {"query": "code"})
    assert found["results"] == []  # the 777000 login code never shows


async def test_read_messages_shape_and_max_messages():
    ex, client = make_executor(permissions=lambda: TelegramPermissions(maxMessages=5))
    r = await ex.execute("read_messages", {"chat": "@ali", "limit": 50})
    assert r["chat"]["title"] == "Ali Valiyev" and r["chat"]["unread"] == 2
    assert len(r["messages"]) == 5
    m = r["messages"][0]
    assert {"id", "date", "from", "outgoing", "text", "has_media"} <= set(m)
    assert m["date"].endswith("Z")
    older = await ex.execute("read_messages", {"chat": "@ali", "limit": 3, "before": 10})
    assert [x["id"] for x in older["messages"]] == [9, 8, 7]


async def test_get_messages_and_context():
    ex, client = make_executor()
    r = await ex.execute("get_messages", {"chat": "@ali", "message_ids": [3, 4]})
    assert [m["id"] for m in r["messages"]] == [3, 4]
    with pytest.raises(TelegramActionError, match="No message"):
        await ex.execute("get_messages", {"chat": "@ali", "message_ids": [999]})
    ctx = await ex.execute("message_context", {"chat": "@ali", "message_id": 20, "around": 2})
    assert [m["id"] for m in ctx["messages"]] == [18, 19, 20, 21, 22]


async def test_send_edit_delete():
    ex, client = make_executor()
    r = await ex.execute("send_message", {"chat": "@ali", "text": "Salom!", "silent": True, "reply_to": 5})
    assert r["chat"]["title"] == "Ali Valiyev" and r["message_id"]
    kind, entity, text, kw = client.sent[0]
    assert text == "Salom!" and kw["silent"] is True and kw["reply_to"] == 5
    with pytest.raises(TelegramActionError, match="4096"):
        await ex.execute("send_message", {"chat": "@ali", "text": "x" * 5000})
    await ex.execute("edit_message", {"chat": "@ali", "message_id": 2, "text": "fixed"})
    d = await ex.execute("delete_messages", {"chat": "@ali", "message_ids": [2, 4]})
    assert d["deleted"] == 2 and client.sent[-1][3]["revoke"] is True
    with pytest.raises(TelegramActionError, match="required"):
        await ex.execute("send_message", {"chat": "@ali"})


async def test_flood_wait_is_model_readable():
    ex, client = make_executor()
    client.raise_next = errors.FloodWaitError(request=None, capture=120)
    with pytest.raises(TelegramActionError, match="wait 120 s"):
        await ex.execute("read_messages", {"chat": "@ali"})


async def test_short_flood_wait_is_waited_out_once():
    calls = []
    slept = []

    async def run():
        calls.append(1)
        if len(calls) == 1:
            raise errors.FloodWaitError(request=None, capture=2)
        return "ok"

    async def sleep(s):
        slept.append(s)

    assert await flood_guarded(run, sleep=sleep) == "ok"
    assert slept == [2.5]


async def test_rpc_errors_become_short_text():
    ex, client = make_executor()
    client.raise_next = errors.ChatWriteForbiddenError(request=None)
    with pytest.raises(TelegramActionError, match="can't write in this chat"):
        await ex.execute("send_message", {"chat": "@ali", "text": "x"})


async def test_write_pacer_spaces_and_caps_writes():
    now = [0.0]
    slept = []

    async def sleep(s):
        slept.append(round(s, 2))
        now[0] += s

    pacer = WritePacer(gap=1.0, per_minute=3, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        await pacer.wait()
    assert slept == [1.0, 1.0]
    with pytest.raises(TelegramActionError, match="3 a minute"):
        await pacer.wait()


async def test_unavailable_and_unknown_actions():
    ex, _ = make_executor()
    with pytest.raises(TelegramActionError, match="Telegram for macOS"):
        await ex.execute("widget_click", {})
    with pytest.raises(TelegramActionError, match="unknown Telegram action"):
        await ex.execute("hack_the_planet", {})


async def test_not_signed_in():
    from dictator.telegram.executor import TelethonExecutor

    ex = TelethonExecutor(None)
    assert ex.connected is False
    with pytest.raises(TelegramActionError, match="No Telegram account"):
        await ex.execute("list_chats", {})


async def test_handler_timeout(monkeypatch):
    ex, client = make_executor()
    from dictator.telegram import catalog

    async def slow(*a, **k):
        await asyncio.sleep(5)

    client.get_dialogs = slow
    monkeypatch.setattr(catalog.CATALOG, "timeout", lambda name: 0.05)
    with pytest.raises(TelegramActionError, match="did not answer"):
        await ex.execute("list_chats", {})


async def test_send_file_and_open_links(monkeypatch):
    import base64

    ex, client = make_executor()
    r = await ex.execute(
        "send_file",
        {
            "chat": "@ali",
            "name": "note.txt",
            "data": base64.b64encode(b"abc").decode(),
            "caption": "hi",
            "as": "document",
        },
    )
    assert r["bytes"] == 3 and client.sent[-1][2] == "note.txt" and client.sent[-1][3]["force_document"] is True
    opened = []
    ex.open_url = opened.append
    await ex.execute("open_chat", {"chat": "@kunuz", "message_id": 7})
    assert opened == ["tg://resolve?domain=kunuz&post=7"]
    with pytest.raises(TelegramActionError, match="never opens"):
        await ex.execute("open_in_app", {"link": "tg://login?token=x"})


def test_parse_link():
    assert parse_link("https://t.me/kunuz/123").username == "kunuz"
    assert parse_link("t.me/kunuz/123").post == 123
    assert parse_link("https://t.me/+AbCdEf").invite == "AbCdEf"
    assert parse_link("https://t.me/joinchat/XYZ").invite == "XYZ"
    c = parse_link("https://t.me/c/123456/78")
    assert (c.channel_id, c.post) == (123456, 78)
    assert parse_link("tg://resolve?domain=durov").username == "durov"
    assert parse_link("hello") is None


def test_message_json_shows_hidden_links():
    from telethon.tl import types
    from tg_fakes import ALI, message

    from dictator.telegram.executor import message_json

    msg = message(5, "Hujjat shu yerda", ALI)
    msg.entities = [types.MessageEntityTextUrl(offset=0, length=6, url="https://docs.example.uz/f/9"),
                    types.MessageEntityBold(offset=7, length=3)]
    msg.reply_markup = types.ReplyInlineMarkup(rows=[types.KeyboardButtonRow(buttons=[
        types.KeyboardButton(text="Ochish", type=types.InlineButtonTypeUrl(url="https://docs.example.uz/f/10")),
        types.KeyboardButton(text="Yana", type=types.InlineButtonTypeUrl(url="https://docs.example.uz/f/9"))])])
    out = message_json(msg)
    assert out["links"] == ["https://docs.example.uz/f/9", "https://docs.example.uz/f/10"]
    assert "links" not in message_json(message(6, "oddiy", ALI))
    assert "links" not in message_json(msg, short=True)
