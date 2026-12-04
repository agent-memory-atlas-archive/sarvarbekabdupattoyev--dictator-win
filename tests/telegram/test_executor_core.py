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
        await r.resolve("Val", loose=True)
    with pytest.raises(TelegramActionError, match=r'Which chat\? No chat is called exactly "Val"; close matches'):
        await r.resolve("Val")                         # a write never takes a title that only contains the name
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


async def test_open_in_app_opens_only_rebuilt_telegram_links(tmp_path):
    from dictator.telegram import actions_core

    ex, client = make_executor()
    opened: list[str] = []
    ex.open_url = opened.append
    bad = [
        "t.me/s/../../marker.bat",                        # os.startfile would run it as a relative path
        r"t.me/s/..\..\..\Users\u\Downloads\x.js",
        r"t.me\s\..\..\marker.bat",
        "https://t.me/s/../../marker.bat",
        "https://t.me/s/%2e%2e/x",
        "https://t.me@evil.example.org/kunuz",
        "https://t.me:8080/kunuz",
        "https://example.org/t.me/kunuz",
        "http://t.me/kunuz",
        "file:///C:/Windows/System32/calc.exe",
        str(tmp_path / "marker.bat"),
        "t.me/kunuz x",
        "t.me/kunuz\x00",
        "t.me/ku\u202enuz",
        "tg://settings",
        "tg://openmessage?user_id=777000",
        "tg:resolve?domain=kunuz",
        "tg://user?id=777000x",                           # names no chat that can be checked
        "tg://resolve",
        "tg://privatepost?channel=abc&post=1",
    ]
    for link in bad:
        with pytest.raises(TelegramActionError):
            await ex.execute("open_in_app", {"link": link})
    assert opened == []
    await ex.execute("open_in_app", {"link": "t.me/kunuz/5"})
    await ex.execute("open_in_app", {"link": "tg://resolve?domain=kunuz&post=7#x"})
    await ex.execute("open_in_app", {"link": "https://t.me/addstickers/Animals"})
    assert opened == ["https://t.me/kunuz/5", "tg://resolve?domain=kunuz&post=7", "https://t.me/addstickers/Animals"]
    with pytest.raises(TelegramActionError):                 # nothing reaches os.startfile that isn't a link
        actions_core.open_url(type("X", (), {"executor": ex})(), "t.me/s/../../marker.bat")


async def test_open_in_app_applies_the_hard_rules_to_special_paths():
    blocked = TelegramPermissions(blockedChats=["@kunuz"])
    ex, client = make_executor(permissions=lambda: blocked)
    opened: list[str] = []
    ex.open_url = opened.append
    for link in ("https://t.me/s/kunuz", "https://t.me/boost/kunuz", "tg://resolve?domain=kunuz"):
        with pytest.raises(TelegramActionError, match="blocked"):
            await ex.execute("open_in_app", {"link": link})
    with pytest.raises(TelegramActionError, match="777000"):
        await ex.execute("open_in_app", {"link": "tg://user?id=777000"})
    assert opened == []


class ContactsClient:
    """Dialogs: Natalia (no exact "Ali"). Contacts search: the contact Ali, and a stranger also named Ali."""

    def __init__(self):
        from tg_fakes import dialog, user

        self.natalia = user(1, "Natalia")
        self.ali = user(2, "Ali", contact=True)
        self.stranger = user(3, "Ali", username="ali_somebody")
        self.found = [self.ali, self.stranger]
        self.dialog_list = [dialog(self.natalia)]

    async def get_dialogs(self, limit=500, **kw):
        return self.dialog_list

    async def __call__(self, request):
        from types import SimpleNamespace

        return SimpleNamespace(users=self.found, chats=[], my_results=[], results=[])

    async def get_entity(self, ref):
        raise ValueError(ref)


async def test_a_name_resolves_to_the_exact_contact_before_a_title_that_contains_it():
    from dictator.telegram.executor import ChatResolver

    client = ContactsClient()
    r = ChatResolver(client, TelegramPermissions)
    assert (await r.resolve("Ali")).id == 2                         # the contact, not "Natalia" (contains "ali")
    assert (await r.resolve("Ali", loose=True)).id == 2
    client.found = [client.stranger]                                # only a stranger from the global search
    with pytest.raises(TelegramActionError, match=r'Which chat\? No chat is called exactly "Ali".*"Natalia"'):
        await r.resolve("Ali")                                      # a write: "which chat?", with the candidates
    assert (await r.resolve("Ali", loose=True)).id == 1             # a read may take the one partial match


async def test_the_group_command_prompt_names_a_chat_the_resolver_finds():
    import re

    from telethon import utils
    from telethon.tl import types

    from dictator.telegram.bot import extras, rules

    ex, client = make_executor()
    r = ex.accounts[next(iter(ex.accounts))].resolver
    supergroup = utils.get_peer_id(FAMILY)                              # its Bot API id, -100…
    prompt = extras._prompt(rules.GroupCommand("tldr", "", supergroup, "Oilam", None, 7, 42))
    named = re.search(r"chat id (-?\d+)", prompt).group(1)
    assert (await r.resolve(named, loose=True)).id == FAMILY.id
    assert type(utils.get_peer(int(named))) is types.PeerChannel       # not PeerUser(9824502482)-style ids
    basic = extras._prompt(rules.GroupCommand("draft", "", -4567, "G", None, 7, 42))
    assert utils.resolve_id(int(re.search(r"chat id (-?\d+)", basic).group(1))) == (4567, types.PeerChat)


async def test_writes_need_an_exact_chat_reads_may_take_a_partial_title():
    ex, client = make_executor()
    with pytest.raises(TelegramActionError, match=r"Which chat\?.*Ali Valiyev"):
        await ex.execute("send_message", {"chat": "Valiyev", "text": "x"})
    assert client.sent == []
    r = await ex.execute("read_messages", {"chat": "Valiyev", "limit": 1})
    assert r["chat"]["title"] == "Ali Valiyev"
    await ex.execute("send_message", {"chat": "ali", "text": "x"})  # a username given without @ is exact too
    assert client.sent[-1][1].id == ALI.id
