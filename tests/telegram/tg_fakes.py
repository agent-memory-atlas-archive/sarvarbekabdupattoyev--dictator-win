"""Fakes for the Telegram area tests: a Telethon-like client, an account, a harness and an approval desk.

Nothing here talks to Telegram.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
from types import SimpleNamespace
from typing import Any

from telethon.tl import types

from dictator.contracts import ConfirmRequest, ConfirmResult
from dictator.core.harness import Harness
from dictator.core.paths import Paths
from dictator.telegram.executor import ChatResolver, TelethonExecutor, WritePacer
from dictator.telegram.permissions import TelegramPermissions

NOW = dt.datetime(2026, 12, 1, 9, 30, tzinfo=dt.UTC)


def user(uid: int, first: str, last: str | None = None, username: str | None = None, **kw: Any) -> types.User:
    return types.User(id=uid, first_name=first, last_name=last, username=username, access_hash=uid * 7, **kw)


def channel(cid: int, title: str, username: str | None = None, megagroup: bool = False, **kw: Any) -> types.Channel:
    return types.Channel(
        id=cid,
        title=title,
        photo=types.ChatPhotoEmpty(),
        date=NOW,
        username=username,
        megagroup=megagroup,
        broadcast=not megagroup,
        access_hash=cid * 3,
        **kw,
    )


def dialog(entity: Any, unread: int = 0, **kw: Any) -> SimpleNamespace:
    return SimpleNamespace(
        entity=entity,
        unread_count=unread,
        unread_mentions_count=0,
        pinned=False,
        archived=False,
        dialog=SimpleNamespace(notify_settings=None, unread_mark=False),
        **kw,
    )


def message(mid: int, text: str, sender: Any = None, out: bool = False, minutes: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        id=mid,
        date=NOW + dt.timedelta(minutes=minutes),
        out=out,
        message=text,
        media=None,
        sender=sender,
        sender_id=getattr(sender, "id", None),
        fwd_from=None,
        reply_to=None,
        edit_date=None,
        pinned=False,
        reactions=None,
        buttons=None,
        action=None,
        file=None,
        peer_id=None,
        chat=None,
    )


ME = user(1000, "Jasur", username="me_user", is_self=True)
ALI = user(2001, "Ali", "Valiyev", username="ali", contact=True)
VALI = user(2002, "Vali", contact=True)
VALI2 = user(2003, "Vali", "Karimov")
SERVICE = user(777000, "Telegram")
FAMILY = channel(3001, "Oilam", megagroup=True)
NEWS = channel(3002, "Kun.uz", username="kunuz")
SECRETIVE = channel(3003, "Secret plans", megagroup=True)


class FakeClient:
    """Enough of TelegramClient for the core actions; records what it was asked."""

    def __init__(self) -> None:
        self.me = ME
        self.entities: list[Any] = [ME, ALI, VALI, VALI2, SERVICE, FAMILY, NEWS, SECRETIVE]
        self.dialogs = [
            dialog(ALI, 2),
            dialog(FAMILY, 5),
            dialog(SERVICE, 1),
            dialog(NEWS, 0),
            dialog(VALI, 0),
            dialog(VALI2, 0),
            dialog(SECRETIVE, 3),
        ]
        self.history: dict[int, list[Any]] = {
            ALI.id: [message(i, f"salom {i}", ALI if i % 2 else ME, out=not i % 2, minutes=i) for i in range(1, 41)],
            FAMILY.id: [message(i, f"oila {i}", VALI, minutes=i) for i in range(1, 11)],
            SERVICE.id: [message(1, "Login code: 12345", SERVICE)],
        }
        self.sent: list[tuple[str, Any, Any, dict]] = []
        self.requests: list[Any] = []
        self.raise_next: Exception | None = None
        self.hold: asyncio.Event | None = None
        self.connected = True

    # --- connection ---
    def is_connected(self) -> bool:
        return self.connected

    async def connect(self) -> None:
        self.connected = True

    async def get_me(self) -> Any:
        return self.me

    # --- entities ---
    async def get_entity(self, ref: Any) -> Any:
        self._maybe_raise()
        for e in self.entities:
            if isinstance(ref, int) and (e.id == ref or _pid(e) == ref):
                return e
            if isinstance(ref, str):
                name = ref.lstrip("@").lower()
                if getattr(e, "username", None) and e.username.lower() == name:
                    return e
        raise ValueError(f"no entity {ref!r}")

    async def get_input_entity(self, entity: Any) -> Any:
        from telethon import utils

        return utils.get_input_peer(entity)

    async def get_dialogs(self, limit: int = 100, archived: bool | None = None, **kw: Any) -> list[Any]:
        self._maybe_raise()
        return [d for d in self.dialogs if bool(d.archived) == bool(archived)][:limit]

    # --- messages ---
    async def get_messages(
        self,
        entity: Any,
        limit: int = 20,
        ids: Any = None,
        offset_id: int = 0,
        min_id: int = 0,
        reverse: bool = False,
        search: str | None = None,
        **kw: Any,
    ) -> Any:
        self._maybe_raise()
        if entity is None:
            found = []
            for cid, msgs in self.history.items():
                chat = next(e for e in self.entities if e.id == cid)
                for m in msgs:
                    if search and search in m.message:
                        found.append(SimpleNamespace(**{**vars(m), "chat": chat}))
            return found[:limit]
        msgs = list(self.history.get(entity.id, []))
        if ids is not None:
            wanted = ids if isinstance(ids, list) else [ids]
            by_id = {m.id: m for m in msgs}
            return [by_id.get(i) for i in wanted]
        if search:
            msgs = [m for m in msgs if search in m.message]
        if offset_id:
            msgs = [m for m in msgs if m.id < offset_id]
        if min_id:
            msgs = [m for m in msgs if m.id > min_id]
        msgs.sort(key=lambda m: m.id, reverse=not reverse)
        return msgs[:limit]

    async def send_message(self, entity: Any, text: str, **kw: Any) -> Any:
        self._maybe_raise()
        msg = message(500 + len(self.sent), text, ME, out=True)
        self.sent.append(("send_message", entity, text, kw))
        return msg

    async def send_file(self, entity: Any, file: Any, **kw: Any) -> Any:
        if self.hold is not None:  # a test holds an upload "in flight" until it sets the event
            await self.hold.wait()
        self._maybe_raise()
        name = os.path.basename(file) if isinstance(file, str) else getattr(file, "name", None)
        self.sent.append(("send_file", entity, name, kw))
        return message(600 + len(self.sent), kw.get("caption", ""), ME, out=True)

    async def edit_message(self, entity: Any, mid: int, text: str, **kw: Any) -> Any:
        self.sent.append(("edit_message", entity, (mid, text), kw))
        return message(mid, text, ME, out=True)

    async def delete_messages(self, entity: Any, ids: list[int], revoke: bool = True) -> list[Any]:
        self.sent.append(("delete_messages", entity, ids, {"revoke": revoke}))
        return [SimpleNamespace(pts_count=len(ids))]

    async def send_read_acknowledge(self, entity: Any, **kw: Any) -> None:
        self.sent.append(("read", entity, None, kw))

    async def __call__(self, request: Any) -> Any:
        self._maybe_raise()
        self.requests.append(request)
        name = type(request).__name__
        if name == "SearchRequest":
            return SimpleNamespace(users=[], chats=[])
        if name == "GetFullUserRequest":
            return SimpleNamespace(
                full_user=SimpleNamespace(
                    about="bio", common_chats_count=1, blocked=False, birthday=None, bot_info=None
                )
            )
        return SimpleNamespace()

    def _maybe_raise(self) -> None:
        if self.raise_next is not None:
            e, self.raise_next = self.raise_next, None
            raise e


def _pid(e: Any) -> int:
    from telethon import utils

    return utils.get_peer_id(e)


class FakeAccount:
    def __init__(self, client: FakeClient, permissions: Any = TelegramPermissions):
        self.key = str(ME.id)
        self.client = client
        self.resolver = ChatResolver(client, permissions)
        self.connected = True
        self.display = "Jasur"
        self.username = "me_user"

    async def ensure_connected(self) -> None:
        return None


def make_executor(
    client: FakeClient | None = None, permissions: Any = TelegramPermissions, harness: Any = None
) -> tuple[TelethonExecutor, FakeClient]:
    client = client or FakeClient()
    account = FakeAccount(client, permissions)
    ex = TelethonExecutor(
        harness, accounts={account.key: account}, permissions=permissions, pacer=WritePacer(gap=0, per_minute=1000)
    )
    return ex, client


class Desk:
    """An approval desk with scripted answers; records the requests it was shown."""

    def __init__(self, answer: str = "approved", name: str = "ui", always: bool = False):
        self.name = name
        self.answer = answer
        self.always = always
        self.seen: list[ConfirmRequest] = []

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        self.seen.append(request)
        return ConfirmResult(answer=self.answer, always=self.always, answered_by=self.name)  # type: ignore[arg-type]

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        return None


def make_harness(tmp_path: Any, monkeypatch: Any) -> Harness:
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    return Harness(Paths(tmp_path / "home"))
