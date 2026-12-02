"""Groups and people actions against a small fake Telethon client (no network)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from telethon import utils
from telethon.tl import types

from dictator.contracts import TelegramActionError
from dictator.telegram import executor as ex
from dictator.telegram.executor import ChatResolver, TelethonExecutor, WritePacer
from dictator.telegram.permissions import TelegramPermissions

_GROUP_ACTION_NAMES = (
    "boost_status boosters chat_stats message_stats voice_chat create_topic edit_topic create_group create_channel "
    "add_members remove_member edit_chat invite_link chat_members removed_members join_chat leave_chat "
    "similar_channels member_info audience_stats public_shares post_author set_photo set_admin member_tag "
    "restrict_member chat_permissions group_sticker_set channel_direct_messages suggested_posts "
    "review_suggested_post my_boosts give_boost join_requests review_join_request admin_log chat_options invite_links "
    "edit_invite_link revoke_invite_link delete_invite_link invite_link_joins report set_forum delete_member_messages "
    "topic_action chat_settings convert_to_supergroup start_voice_chat antispam_mistake revenue communities "
    "add_contact delete_contact block_user list_blocked peer_trust_info common_groups contact_note suggest_birthday "
    "contact_photo contact_birthdays close_friends frequent_contacts"
)
GROUP_ACTIONS = _GROUP_ACTION_NAMES.split()


def channel(cid: int, title: str, *, forum: bool = False, username: str | None = None) -> types.Channel:
    return types.Channel(
        id=cid,
        title=title,
        photo=types.ChatPhotoEmpty(),
        date=None,
        megagroup=True,
        forum=forum,
        access_hash=1,
        username=username,
    )


def user(uid: int, first: str, username: str | None = None) -> types.User:
    return types.User(id=uid, first_name=first, access_hash=1, username=username)


class FakeClient:
    def __init__(self) -> None:
        self.requests: list[Any] = []
        self.calls: list[tuple[str, tuple, dict]] = []
        self.entities: dict[Any, Any] = {}
        self.replies: dict[str, Any] = {}
        self.participants: list[Any] = []

    def add(self, entity: Any, *keys: Any) -> Any:
        for k in keys:
            self.entities[k] = entity
        self.entities[entity.id] = entity
        self.entities[utils.get_peer_id(entity)] = entity
        return entity

    async def get_entity(self, ref: Any) -> Any:
        if ref in self.entities:
            return self.entities[ref]
        raise ValueError(f"no entity {ref!r}")

    async def get_input_entity(self, entity: Any) -> Any:
        return utils.get_input_peer(entity)

    async def get_me(self) -> Any:
        return user(1, "Me")

    async def get_dialogs(self, limit: int = 100, **_: Any) -> list[Any]:
        return []

    async def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        return self.replies.get(type(request).__name__)

    async def edit_permissions(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append(("edit_permissions", args, kwargs))

    async def kick_participant(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append(("kick_participant", args, kwargs))

    async def get_participants(self, entity: Any, limit: int | None = None, **kwargs: Any) -> list[Any]:
        self.calls.append(("get_participants", (entity,), {"limit": limit, **kwargs}))
        return self.participants


class FakeAccount:
    def __init__(self, client: FakeClient, permissions: TelegramPermissions):
        self.key = "1"
        self.client = client
        self.resolver = ChatResolver(client, lambda: permissions)
        self.connected = True
        self.display = "Me"
        self.username = "me"

    async def ensure_connected(self) -> None:
        return None


@pytest.fixture
def env() -> tuple[TelethonExecutor, FakeClient, TelegramPermissions]:
    client = FakeClient()
    perms = TelegramPermissions()
    executor = TelethonExecutor(harness=None, accounts={"1": FakeAccount(client, perms)}, permissions=lambda: perms)
    executor.pacer = WritePacer(gap=0, per_minute=10_000)
    client.add(channel(100, "Team", forum=True, username="team"), "@team")
    client.add(user(5, "Alice", "alice"), "@alice")
    client.add(user(6, "Bob", "bob"), "@bob")
    return executor, client, perms


def sent(client: FakeClient, name: str) -> list[Any]:
    return [r for r in client.requests if type(r).__name__ == name]


def test_every_group_action_is_registered_or_unavailable() -> None:
    ex._load_handlers()
    missing = [n for n in GROUP_ACTIONS if n not in ex.HANDLERS and n not in ex.UNAVAILABLE]
    assert missing == []
    executor = TelethonExecutor(harness=None)
    assert [n for n in GROUP_ACTIONS if n in ex.HANDLERS and executor.why_unavailable(n)] == []


async def test_create_topic_returns_new_topic_id(env) -> None:
    executor, client, _ = env
    client.replies["CreateForumTopicRequest"] = SimpleNamespace(
        updates=[SimpleNamespace(message=SimpleNamespace(id=77))]
    )
    result = await executor.execute("create_topic", {"chat": "@team", "title": "Plans"})
    assert result["topic"] == 77 and result["title"] == "Plans"
    (req,) = sent(client, "CreateForumTopicRequest")
    assert req.title == "Plans"


async def test_create_topic_refuses_non_forum(env) -> None:
    executor, client, _ = env
    client.add(channel(200, "Plain"), "@plain")
    with pytest.raises(TelegramActionError, match="no topics"):
        await executor.execute("create_topic", {"chat": "@plain", "title": "x"})


async def test_add_members_caps_the_list(env) -> None:
    executor, client, _ = env
    with pytest.raises(TelegramActionError, match="At most 50"):
        await executor.execute("add_members", {"chat": "@team", "users": [f"@u{i}" for i in range(51)]})
    assert client.requests == []
    client.replies["InviteToChannelRequest"] = SimpleNamespace(missing_invitees=[])
    result = await executor.execute("add_members", {"chat": "@team", "users": ["@alice", "@bob"]})
    assert result["added"] == 2
    (req,) = sent(client, "InviteToChannelRequest")
    assert len(req.users) == 2


async def test_invite_link_shape(env) -> None:
    executor, client, _ = env
    client.replies["ExportChatInviteRequest"] = types.ChatInviteExported(
        link="https://t.me/+abc", admin_id=1, date=None, title="friends", usage_limit=5, request_needed=True
    )
    result = await executor.execute(
        "invite_link",
        {"chat": "@team", "title": "friends", "expire_hours": 2, "usage_limit": 5, "request_needed": True},
    )
    for key in ("link", "title", "expires", "usage_limit", "usage", "revoked", "request_needed"):
        assert key in result
    assert result["link"] == "https://t.me/+abc" and result["usage"] == 0 and result["revoked"] is False
    (req,) = sent(client, "ExportChatInviteRequest")
    assert req.usage_limit == 5 and req.expire_date is not None


async def test_block_and_unblock(env) -> None:
    executor, client, _ = env
    assert (await executor.execute("block_user", {"user": "@alice"}))["blocked"] is True
    assert (await executor.execute("block_user", {"user": "@alice", "unblock": True}))["blocked"] is False
    assert [type(r).__name__ for r in client.requests] == ["BlockRequest", "UnblockRequest"]


async def test_block_user_respects_blocked_chats(env) -> None:
    executor, client, perms = env
    perms.blockedChats = ["@alice"]
    with pytest.raises(TelegramActionError, match="blocked this chat"):
        await executor.execute("block_user", {"user": "@alice"})
    assert client.requests == []


async def test_chat_members_caps_limit_and_hides_service_account(env) -> None:
    executor, client, _ = env
    alice = user(5, "Alice", "alice")
    alice.participant = types.ChannelParticipantAdmin(
        user_id=5, promoted_by=1, date=None, admin_rights=types.ChatAdminRights(), rank="boss"
    )
    client.participants = [alice, user(777000, "Telegram")]
    result = await executor.execute("chat_members", {"chat": "@team", "limit": 5000, "filter": "admins"})
    assert [m["title"] for m in result["members"]] == ["Alice"]
    assert result["members"][0]["role"] == "admin" and result["members"][0]["rank"] == "boss"
    name, _, kwargs = client.calls[-1]
    assert name == "get_participants" and kwargs["limit"] == 200
    assert isinstance(kwargs["filter"], types.ChannelParticipantsAdmins)


async def test_restrict_member_mute_and_kick(env) -> None:
    executor, client, _ = env
    await executor.execute(
        "restrict_member", {"chat": "@team", "user": "@bob", "action": "mute", "until": "2030-01-01T10:00"}
    )
    name, args, kwargs = client.calls[-1]
    assert name == "edit_permissions" and kwargs == {"send_messages": False} and args[2] is not None
    await executor.execute("restrict_member", {"chat": "@team", "user": "@bob", "action": "kick"})
    assert client.calls[-1][0] == "kick_participant"
    with pytest.raises(TelegramActionError, match="action must be"):
        await executor.execute("restrict_member", {"chat": "@team", "user": "@bob", "action": "explode"})


async def test_user_actions_refuse_groups(env) -> None:
    executor, _, _ = env
    with pytest.raises(TelegramActionError, match="not a person"):
        await executor.execute("add_contact", {"user": "@team", "first_name": "X"})
