"""actions_account: account, business, media, news, bots, stories, mini apps (with a self-contained fake client)."""

from __future__ import annotations

import base64
import datetime as dt
import json
from typing import Any

import pytest
from telethon.tl import types

from dictator.telegram import executor as ex_mod
from dictator.telegram.executor import ChatResolver, TelethonExecutor
from dictator.telegram.permissions import TelegramPermissions

NAMES = [
    "set_emoji_status",
    "premium_limits",
    "stars_balance",
    "stars_history",
    "giveaway_status",
    "gift_code_info",
    "account_checkup",
    "collectible_info",
    "export_stars_history",
    "stars_subscriptions",
    "profile_gifts",
    "update_profile",
    "active_sessions",
    "web_sessions",
    "privacy_settings",
    "set_privacy",
    "set_username",
    "usernames",
    "name_color",
    "main_profile_tab",
    "import_chat",
    "personal_channel",
    "profile_music",
    "quick_reaction",
    "my_profile_photos",
    "privacy_exceptions",
    "arrange_profile_gift",
    "quick_replies",
    "send_quick_reply",
    "business_settings",
    "set_business_hours",
    "set_business_location",
    "set_greeting_message",
    "set_away_message",
    "set_business_intro",
    "create_quick_reply",
    "delete_quick_reply",
    "business_links",
    "create_business_link",
    "edit_business_link",
    "delete_business_link",
    "disconnect_business_bot",
    "chat_business_bot",
    "sticker_sets",
    "add_sticker_set",
    "remove_sticker_set",
    "recent_calls",
    "export_chat",
    "export_chat_html",
    "save_media",
    "notification_sounds",
    "my_sticker_sets",
    "search_sticker_sets",
    "featured_sticker_sets",
    "saved_stickers",
    "clear_call_history",
    "reorder_sticker_sets",
    "news_feed",
    "search_news",
    "news_feedback",
    "news_interests",
    "search_posts",
    "bot_commands",
    "start_bot",
    "press_button",
    "inline_query",
    "send_inline_result",
    "similar_bots",
    "affiliate_programs",
    "my_bots",
    "list_stories",
    "search_stories",
    "read_stories",
    "post_story",
    "story_viewers",
    "react_story",
    "reply_story",
    "delete_story",
    "story_archive",
    "show_story_on_profile",
    "story_albums",
    "edit_story",
    "hide_stories",
    "story_stealth",
    "mini_apps",
]

NOW = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.UTC)


class User:
    """Named like telethon's User so entity_kind() sees a person."""

    def __init__(self, id: int, first_name: str = "", username: str | None = None, bot: bool = False):
        self.id = id
        self.first_name = first_name
        self.last_name = None
        self.username = username
        self.bot = bot
        self.contact = False


class Obj:
    def __init__(self, **kw: Any):
        self.__dict__.update(kw)


class Msg:
    def __init__(self, id: int, text: str = "", date: dt.datetime = NOW, out: bool = False, buttons: Any = None):
        self.id = id
        self.message = text
        self.date = date
        self.out = out
        self.media = None
        self.sender = None
        self.sender_id = 7
        self.buttons = buttons


class FakeClient:
    def __init__(self) -> None:
        self.me = User(1, "Me", "me_user")
        self.entities: dict[Any, Any] = {"@alice": User(7, "Alice", "alice"), 7: User(7, "Alice", "alice")}
        self.requests: list[Any] = []
        self.answers: dict[str, Any] = {}
        self.messages: dict[int, Msg] = {}
        self.history: list[Msg] = []

    async def get_me(self) -> Any:
        return self.me

    async def get_entity(self, ref: Any) -> Any:
        if ref in self.entities:
            return self.entities[ref]
        raise ValueError(f"no entity {ref!r}")

    async def get_input_entity(self, entity: Any) -> Any:
        return types.InputPeerUser(user_id=getattr(entity, "id", 0), access_hash=0)

    async def get_dialogs(self, limit: int = 100, **_: Any) -> list[Any]:
        return []

    async def get_messages(self, entity: Any, ids: Any = None, **_: Any) -> Any:
        if ids is not None:
            return [self.messages.get(i) for i in ids]
        return list(self.history)

    async def iter_messages(self, entity: Any, limit: int = 100, offset_date: Any = None, **_: Any):
        for m in self.history[:limit]:
            yield m

    async def upload_file(self, data: bytes, file_name: str = "") -> Any:
        return types.InputFile(id=1, parts=1, name=file_name, md5_checksum="")

    async def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        answer = self.answers.get(type(request).__name__)
        return answer(request) if callable(answer) else answer

    def sent(self, name: str) -> list[Any]:
        return [r for r in self.requests if type(r).__name__ == name]


class FakeAccount:
    def __init__(self, client: FakeClient):
        self.key = "1"
        self.client = client
        self.resolver = ChatResolver(client, TelegramPermissions)
        self.connected = True
        self.display = "Me"
        self.username = "me_user"

    async def ensure_connected(self) -> None:
        return None


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def executor(client: FakeClient) -> TelethonExecutor:
    ex = TelethonExecutor(harness=None, accounts={"1": FakeAccount(client)})
    ex.pacer.gap = 0
    return ex


def test_every_name_is_handled_or_unavailable() -> None:
    ex_mod._load_handlers()
    missing = [n for n in NAMES if n not in ex_mod.HANDLERS and n not in ex_mod.UNAVAILABLE]
    assert missing == []
    ex = TelethonExecutor(harness=None)
    assert {n for n in NAMES if ex.why_unavailable(n)} == {"news_feedback", "news_interests"}


async def test_update_profile_sends_bio(executor: TelethonExecutor, client: FakeClient) -> None:
    client.answers["UpdateProfileRequest"] = User(1, "Me")
    result = await executor.execute("update_profile", {"bio": "Hello"})
    assert result["updated"] == ["bio"]
    (request,) = client.sent("UpdateProfileRequest")
    assert request.about == "Hello" and request.first_name is None


async def test_update_profile_needs_a_field(executor: TelethonExecutor) -> None:
    with pytest.raises(ex_mod.TelegramActionError):
        await executor.execute("update_profile", {})


async def test_account_checkup_never_leaks_hint_or_email(executor: TelethonExecutor, client: FakeClient) -> None:
    client.answers["GetPasswordRequest"] = Obj(
        has_password=True,
        has_recovery=True,
        hint="my cat Tom",
        login_email_pattern="s***@mail.uz",
        email_unconfirmed_pattern=None,
        pending_reset_date=None,
    )
    client.answers["GetAuthorizationsRequest"] = Obj(
        authorizations=[Obj(unconfirmed=False), Obj(unconfirmed=True)], authorization_ttl_days=180
    )
    result = await executor.execute("account_checkup", {})
    text = json.dumps(result)
    assert "Tom" not in text and "mail.uz" not in text
    assert result["two_step_verification"] is True and result["login_email"] is True
    assert result["active_sessions"] == 2 and result["unconfirmed_sessions"] == 1


async def test_active_sessions_is_read_only(executor: TelethonExecutor, client: FakeClient) -> None:
    auth = types.Authorization(
        hash=123456,
        device_model="PC",
        platform="Windows",
        system_version="11",
        api_id=1,
        app_name="Telegram Desktop",
        app_version="6.0",
        date_created=NOW,
        date_active=NOW,
        ip="203.0.113.9",
        country="Uzbekistan",
        region="Tashkent",
        current=True,
    )
    client.answers["GetAuthorizationsRequest"] = Obj(authorizations=[auth], authorization_ttl_days=180)
    result = await executor.execute("active_sessions", {})
    (session,) = result["sessions"]
    assert session["device"] == "PC" and session["current"] is True and session["country"] == "Uzbekistan"
    assert "ip" not in session and "hash" not in session
    assert [type(r).__name__ for r in client.requests] == ["GetAuthorizationsRequest"]


async def test_export_chat_returns_json_file(executor: TelethonExecutor, client: FakeClient) -> None:
    client.history = [Msg(3, "third"), Msg(2, "second"), Msg(1, "first")]
    result = await executor.execute("export_chat", {"chat": "@alice"})
    assert result["name"] == "Alice.json" and result["mime"] == "application/json" and result["count"] == 3
    data = json.loads(base64.b64decode(result["data"]))
    assert [m["text"] for m in data["messages"]] == ["first", "second", "third"]


async def test_export_chat_html_escapes(executor: TelethonExecutor, client: FakeClient) -> None:
    client.history = [Msg(1, "<script>x</script>")]
    result = await executor.execute("export_chat_html", {"chat": "@alice"})
    page = base64.b64decode(result["data"]).decode()
    assert "<script>x" not in page and "&lt;script&gt;" in page


class Button:
    def __init__(self, text: str, kind: str, url: str | None = None):
        self.text = text
        self.url = url
        self.button = Obj(type=type(kind, (), {})())
        self.clicked = False

    async def click(self) -> Any:
        self.clicked = True
        return types.messages.BotCallbackAnswer(cache_time=0, message="Done!")


async def test_press_button_url_returns_link_without_opening(executor: TelethonExecutor, client: FakeClient) -> None:
    link = Button("Site", "InlineButtonTypeUrl", url="https://example.com")
    client.messages[5] = Msg(5, "pick", buttons=[[link]])
    result = await executor.execute("press_button", {"chat": "@alice", "message_id": 5, "button": "Site"})
    assert result["url"] == "https://example.com" and not link.clicked


async def test_press_button_callback_and_refuses_phone(executor: TelethonExecutor, client: FakeClient) -> None:
    ok = Button("Yes", "InlineButtonTypeCallback")
    phone = Button("Share phone", "ButtonTypeRequestPhone")
    client.messages[6] = Msg(6, "pick", buttons=[[ok, phone]])
    result = await executor.execute("press_button", {"chat": "@alice", "message_id": 6, "button": "0"})
    assert ok.clicked and result["answer"] == "Done!"
    with pytest.raises(ex_mod.TelegramActionError, match="themselves"):
        await executor.execute("press_button", {"chat": "@alice", "message_id": 6, "button": "Share phone"})
    assert not phone.clicked


async def test_list_stories_hides_service_notifications(executor: TelethonExecutor, client: FakeClient) -> None:
    story = types.StoryItem(
        id=11, date=NOW, expire_date=NOW, media=types.MessageMediaEmpty(), caption="hi", public=True
    )
    client.answers["GetAllStoriesRequest"] = Obj(
        peer_stories=[
            types.PeerStories(peer=types.PeerUser(7), stories=[story], max_read_id=0),
            types.PeerStories(peer=types.PeerUser(777000), stories=[story], max_read_id=0),
        ],
        users=[User(7, "Alice", "alice"), User(777000, "Telegram")],
        chats=[],
    )
    result = await executor.execute("list_stories", {})
    assert [p["chat"]["title"] for p in result["peers"]] == ["Alice"]
    (s,) = result["peers"][0]["stories"]
    assert s == {
        "id": 11,
        "date": "2026-12-01T12:00:00Z",
        "expires": "2026-12-01T12:00:00Z",
        "caption": "hi",
        "media": "MessageMediaEmpty",
        "audience": "everyone",
    }
    assert result["peers"][0]["unread"] == 1


async def test_set_business_hours_builds_week_minutes(executor: TelethonExecutor, client: FakeClient) -> None:
    result = await executor.execute(
        "set_business_hours", {"timezone": "Asia/Tashkent", "hours": [{"day": 1, "open": "09:00", "close": "18:00"}]}
    )
    (request,) = client.sent("UpdateBusinessWorkHoursRequest")
    (week,) = request.business_work_hours.weekly_open
    assert (week.start_minute, week.end_minute) == (1440 + 540, 1440 + 1080)
    assert result["hours"]["weekly"] == [{"day": 1, "name": "Tue", "open": "09:00", "close": "18:00"}]


async def test_set_privacy_contacts(executor: TelethonExecutor, client: FakeClient) -> None:
    client.answers["SetPrivacyRequest"] = Obj(
        rules=[types.PrivacyValueAllowContacts(), types.PrivacyValueDisallowAll()], users=[], chats=[]
    )
    result = await executor.execute("set_privacy", {"key": "phone", "value": "contacts"})
    (request,) = client.sent("SetPrivacyRequest")
    assert type(request.key).__name__ == "InputPrivacyKeyPhoneNumber"
    assert [type(r).__name__ for r in request.rules] == [
        "InputPrivacyValueAllowContacts",
        "InputPrivacyValueDisallowAll",
    ]
    assert result["value"] == "contacts"
