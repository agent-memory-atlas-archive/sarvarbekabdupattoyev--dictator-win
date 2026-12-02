"""actions_organize: a few handlers against a recording fake Telethon client."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from telethon.tl import types
from telethon.tl.types import messages as tm

from dictator.contracts import TelegramActionError
from dictator.telegram import executor as ex
from dictator.telegram.executor import ChatResolver, TelethonExecutor
from dictator.telegram.permissions import TelegramPermissions

ORGANIZE_ACTIONS = [
    "mute_chat",
    "notification_settings",
    "notification_exceptions",
    "set_notifications",
    "set_reaction_notifications",
    "archive_chat",
    "pin_chat",
    "create_folder",
    "edit_folder",
    "delete_folder",
    "clear_history",
    "auto_delete",
    "default_auto_delete",
    "delete_chat",
    "folder_links",
    "add_shared_folder",
    "share_folder",
    "revoke_folder_link",
    "chat_translation",
    "dismiss_chat_bar",
    "hide_ads",
    "archive_settings",
    "reorder_folders",
    "folder_tags",
    "saved_tags",
    "name_saved_tag",
    "inactive_chats",
    "muted_chats",
    "payment_receipt",
    "transcribe_voice",
    "summarize_message",
    "translate",
    "message_counts",
    "message_link",
    "read_receipts",
    "reaction_list",
    "scheduled_messages",
    "live_locations",
    "poll_voters",
    "unread_mentions",
    "manage_scheduled",
    "send_poll",
    "send_checklist",
    "update_checklist",
    "send_location",
    "send_sticker",
    "send_custom_emoji",
    "send_dice",
    "vote_poll",
    "close_poll",
    "send_contact",
    "poll_option",
    "send_as",
    "fact_check",
    "share_live_location",
    "chat_themes",
    "set_chat_theme",
    "wallpapers",
    "set_chat_wallpaper",
    "app_language",
    "app_version",
]

ME = types.User(id=1, is_self=True, first_name="Me", access_hash=1)
ALICE = types.User(id=42, first_name="Alice", username="alice", access_hash=2)
SERVICE = types.User(id=777000, first_name="Telegram", access_hash=3)


def updates(*items: Any) -> Any:
    return types.Updates(updates=list(items), users=[], chats=[], date=dt.datetime.now(dt.UTC), seq=0)


class FakeClient:
    def __init__(self, results: dict[str, Any] | None = None):
        self.requests: list[Any] = []
        self.results = results or {}
        self.entities = {"@alice": ALICE, "alice": ALICE, 42: ALICE, 777000: SERVICE, "@telegram": SERVICE}

    async def get_me(self) -> Any:
        return ME

    async def get_entity(self, ref: Any) -> Any:
        if ref in self.entities:
            return self.entities[ref]
        raise ValueError(ref)

    async def get_input_entity(self, entity: Any) -> Any:
        return types.InputPeerUser(user_id=entity.id, access_hash=entity.access_hash or 0)

    async def get_dialogs(self, limit: int = 100, **_: Any) -> list[Any]:
        return []

    async def get_messages(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []

    async def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        result = self.results.get(type(request).__name__)
        return result(request) if callable(result) else result


class FakeAccount:
    key = "1"
    display = "Me"
    username = None
    connected = True

    def __init__(self, client: FakeClient):
        self.client = client
        self.resolver = ChatResolver(client, TelegramPermissions)

    async def ensure_connected(self) -> None:
        return None


def make(results: dict[str, Any] | None = None) -> tuple[TelethonExecutor, FakeClient]:
    client = FakeClient(results)
    return TelethonExecutor(harness=None, accounts={"1": FakeAccount(client)}), client


def last(client: FakeClient, name: str) -> Any:
    found = [r for r in client.requests if type(r).__name__ == name]
    assert found, f"no {name} in {[type(r).__name__ for r in client.requests]}"
    return found[-1]


def test_every_organize_action_is_handled_or_marked_unavailable() -> None:
    ex._load_handlers()
    missing = [n for n in ORGANIZE_ACTIONS if n not in ex.HANDLERS and n not in ex.UNAVAILABLE]
    assert missing == []
    executor, _ = make()
    assert all(executor.why_unavailable(n) is None for n in ORGANIZE_ACTIONS)


async def test_mute_chat_for_an_hour() -> None:
    executor, client = make()
    out = await executor.execute("mute_chat", {"chat": "@alice", "minutes": 60})
    req = last(client, "UpdateNotifySettingsRequest")
    assert req.peer.peer.user_id == 42
    assert req.settings.mute_until > dt.datetime.now(dt.UTC) + dt.timedelta(minutes=50)
    assert out["muted"] is True and out["chat"]["title"] == "Alice"


async def test_mute_refuses_service_notifications() -> None:
    executor, client = make()
    with pytest.raises(TelegramActionError, match="777000"):
        await executor.execute("mute_chat", {"chat": 777000})
    assert client.requests == []


async def test_create_folder_picks_a_free_id_and_includes_chats() -> None:
    existing = types.DialogFilter(
        id=2, title=types.TextWithEntities("Work", []), pinned_peers=[], include_peers=[], exclude_peers=[], groups=True
    )
    executor, client = make({"GetDialogFiltersRequest": tm.DialogFilters(filters=[existing])})
    out = await executor.execute("create_folder", {"title": "Family", "emoji": "🏠", "chats": ["@alice"]})
    req = last(client, "UpdateDialogFilterRequest")
    assert req.id == 3 and req.filter.title.text == "Family" and req.filter.emoticon == "🏠"
    assert [p.user_id for p in req.filter.include_peers] == [42]
    assert out["folder"]["id"] == 3


async def test_create_folder_needs_content() -> None:
    executor, _ = make({"GetDialogFiltersRequest": tm.DialogFilters(filters=[])})
    with pytest.raises(TelegramActionError, match="needs some chats"):
        await executor.execute("create_folder", {"title": "Empty"})


async def test_send_poll() -> None:
    executor, client = make({"SendMediaRequest": updates(types.UpdateMessageID(id=55, random_id=1))})
    out = await executor.execute(
        "send_poll", {"chat": "me", "question": "Lunch?", "options": ["Pizza", "Plov"], "quiz_answer": 1}
    )
    req = last(client, "SendMediaRequest")
    poll = req.media.poll
    assert poll.question.text == "Lunch?" and [a.text.text for a in poll.answers] == ["Pizza", "Plov"]
    assert poll.quiz and req.media.correct_answers == [1]
    assert out["message_id"] == 55


async def test_send_poll_rejects_one_option() -> None:
    executor, _ = make()
    with pytest.raises(TelegramActionError, match="2 to 12"):
        await executor.execute("send_poll", {"chat": "me", "question": "?", "options": ["only"]})


async def test_send_location_as_venue() -> None:
    executor, client = make({"SendMediaRequest": updates()})
    await executor.execute(
        "send_location", {"chat": "@alice", "latitude": 41.31, "longitude": 69.24, "title": "Chorsu"}
    )
    media = last(client, "SendMediaRequest").media
    assert isinstance(media, types.InputMediaVenue)
    assert media.title == "Chorsu" and media.geo_point.lat == pytest.approx(41.31)


async def test_send_location_rejects_bad_coordinates() -> None:
    executor, _ = make()
    with pytest.raises(TelegramActionError, match="latitude"):
        await executor.execute("send_location", {"chat": "me", "latitude": 123, "longitude": 0})


async def test_translate_text() -> None:
    executor, client = make({"TranslateTextRequest": tm.TranslateResult(result=[types.TextWithEntities("Salom", [])])})
    out = await executor.execute("translate", {"text": "Hello", "to": "UZ"})
    req = last(client, "TranslateTextRequest")
    assert req.to_lang == "uz" and req.text[0].text == "Hello"
    assert out == {"to": "uz", "text": "Salom"}


async def test_app_version() -> None:
    executor, _ = make()
    out = await executor.execute("app_version", {})
    assert out["app"] == "Dictator for Windows"
    assert set(out) == {"app", "version", "telethon", "layer"} and out["layer"] > 0
