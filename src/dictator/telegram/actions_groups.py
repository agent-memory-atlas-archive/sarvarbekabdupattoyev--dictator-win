"""Groups and channels, people and contacts (study 03 §3.5, §3.6)."""

from __future__ import annotations

import datetime as dt
import io
import json
from typing import Any

from ..contracts import TelegramActionError
from .actions_core import person_json, visible
from .executor import P, X, action, chat_json, display_name, entity_kind, iso, message_json, peer_id, tl, tt

# --- helpers ----------------------------------------------------------------------------------------------------------


def is_channel(entity: Any) -> bool:
    return type(entity).__name__ == "Channel"


def is_basic(entity: Any) -> bool:
    return type(entity).__name__ == "Chat"


async def group(x: X, p: P, key: str = "chat") -> Any:
    """A group or channel (not a person)."""
    entity = await x.chat(p.need(key))
    if entity_kind(entity) in ("user", "bot"):
        raise TelegramActionError(f'"{display_name(entity)}" is a person, not a group or channel.')
    return entity


async def channel(x: X, p: P, what: str = "a supergroup or channel") -> Any:
    entity = await group(x, p)
    if not is_channel(entity):
        raise TelegramActionError(
            f'"{display_name(entity)}" is a basic group; this needs {what} (convert_to_supergroup upgrades it).'
        )
    return entity


def invite_json(inv: Any) -> dict[str, Any]:
    return {
        "link": getattr(inv, "link", None),
        "title": getattr(inv, "title", None),
        "expires": iso(getattr(inv, "expire_date", None)),
        "usage_limit": getattr(inv, "usage_limit", None),
        "usage": getattr(inv, "usage", None) or 0,
        "revoked": bool(getattr(inv, "revoked", False)),
        "request_needed": bool(getattr(inv, "request_needed", False)),
        "pending_requests": getattr(inv, "requested", None),
    }


def users_by_id(result: Any) -> dict[int, Any]:
    return {u.id: u for u in getattr(result, "users", []) or []}


def chats_by_peer(result: Any) -> dict[Any, Any]:
    return {peer_id(c): c for c in list(getattr(result, "chats", []) or []) + list(getattr(result, "users", []) or [])}


def hours_from_now(hours: int | None) -> dt.datetime | None:
    if not hours:
        return None
    return dt.datetime.now(dt.UTC) + dt.timedelta(hours=hours)


def created_chat(result: Any) -> Any:
    chats = getattr(result, "chats", None) or getattr(getattr(result, "updates", None), "chats", None) or []
    if not chats:
        raise TelegramActionError("Telegram didn't return the new chat.")
    return chats[0]


def new_message_id(result: Any) -> int | None:
    for u in getattr(result, "updates", []) or []:
        msg = getattr(u, "message", None)
        if msg is not None and getattr(msg, "id", None):
            return msg.id
        if type(u).__name__ == "UpdateMessageID":
            return u.id
    return None


async def upload_photo(x: X, p: P) -> Any:
    data, name = await p.read_file()
    if not data:
        raise TelegramActionError("The photo is empty.")
    buf = io.BytesIO(data)
    buf.name = name or "photo.jpg"
    return await x.run(lambda: x.client.upload_file(buf, file_name=buf.name))


def stat_value(v: Any) -> Any:
    name = type(v).__name__
    if name == "StatsAbsValueAndPrev":
        return {"current": v.current, "previous": v.previous}
    if name == "StatsPercentValue":
        return {"part": v.part, "total": v.total, "percent": round(100 * v.part / v.total, 1) if v.total else None}
    if name == "StatsDateRangeDays":
        return {"from": iso(v.min_date), "to": iso(v.max_date)}
    return None


def graph_summary(graph: Any) -> Any:
    """StatsGraph JSON {columns: [[x, ...], [y0, ...]], names: {y0: label}} -> {label: total}."""
    if type(graph).__name__ != "StatsGraph":
        return None
    try:
        data = json.loads(graph.json.data)
    except (ValueError, AttributeError):
        return None
    names = data.get("names") or {}
    out = {}
    for column in data.get("columns") or []:
        if not column or column[0] == "x":
            continue
        label = names.get(column[0], column[0])
        out[label] = sum(v for v in column[1:] if isinstance(v, (int, float)))
    return out or None


def stats_json(stats: Any, *, graphs: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (stats.to_dict() if hasattr(stats, "to_dict") else {}).items():
        attr = getattr(stats, key, None)
        plain = stat_value(attr)
        if plain is not None:
            out[key] = plain
        elif graphs and key.endswith("_graph"):
            summary = graph_summary(attr)
            if summary:
                out[key.removesuffix("_graph")] = summary
        elif isinstance(value, (int, float, str)) and key != "_":
            out[key] = value
    return out


# --- stats and boosts -------------------------------------------------------------------------------------------------


@action("chat_stats")
async def chat_stats(x: X, p: P) -> Any:
    entity = await channel(x, p)
    stats = await x.run(lambda: x.client.get_stats(entity))
    return {"chat": chat_json(entity), "stats": stats_json(stats, graphs=False)}


@action("audience_stats")
async def audience_stats(x: X, p: P) -> Any:
    entity = await channel(x, p)
    stats = await x.run(lambda: x.client.get_stats(entity))
    out: dict[str, Any] = {"chat": chat_json(entity), "audience": stats_json(stats, graphs=True)}
    users = users_by_id(stats)
    for key in ("top_posters", "top_admins", "top_inviters"):
        items = getattr(stats, key, None)
        if items:
            out[key] = [
                {
                    "user": display_name(users.get(i.user_id)) or i.user_id,
                    **{k: v for k, v in i.to_dict().items() if k not in ("_", "user_id")},
                }
                for i in items[:10]
            ]
    return out


@action("message_stats")
async def message_stats(x: X, p: P) -> Any:
    entity = await channel(x, p, "a channel")
    mid = p.int("message_id", required=True)
    msg = await x.message(entity, mid)
    stats = await x.run(lambda: x.client.get_stats(entity, message=mid))
    out = {
        "chat": chat_json(entity),
        "message_id": mid,
        "views": getattr(msg, "views", None),
        "forwards": getattr(msg, "forwards", None),
        "graphs": stats_json(stats, graphs=True),
    }
    if getattr(msg, "reactions", None):
        out["reactions"] = message_json(msg).get("reactions")
    return out


@action("boost_status", needs=("premium.GetBoostsStatusRequest",))
async def boost_status(x: X, p: P) -> Any:
    entity = await group(x, p)
    s = await x.call(tl("premium.GetBoostsStatusRequest")(peer=await x.input(entity)))
    return {
        "chat": chat_json(entity),
        "level": s.level,
        "boosts": s.boosts,
        "current_level_boosts": s.current_level_boosts,
        "next_level_boosts": s.next_level_boosts,
        "gift_boosts": s.gift_boosts,
        "my_boost": bool(s.my_boost),
        "boost_url": s.boost_url,
        "premium_audience": stat_value(s.premium_audience) if s.premium_audience else None,
    }


@action("boosters", needs=("premium.GetBoostsListRequest",))
async def boosters(x: X, p: P) -> Any:
    entity = await group(x, p)
    limit = p.int("limit", 50, lo=1, hi=100)
    r = await x.call(tl("premium.GetBoostsListRequest")(peer=await x.input(entity), offset="", limit=limit))
    users = users_by_id(r)
    return {
        "chat": chat_json(entity),
        "count": r.count,
        "boosts": [
            {
                "user": display_name(users.get(b.user_id)) if b.user_id else None,
                "user_id": b.user_id,
                "date": iso(b.date),
                "expires": iso(b.expires),
                "multiplier": b.multiplier or 1,
                "gift": bool(b.gift),
                "giveaway": bool(b.giveaway),
            }
            for b in r.boosts
        ],
    }


@action("my_boosts", needs=("premium.GetMyBoostsRequest",))
async def my_boosts(x: X, p: P) -> Any:
    r = await x.call(tl("premium.GetMyBoostsRequest")())
    chats = chats_by_peer(r)
    from .executor import peer_of

    return {
        "boosts": [
            {
                "slot": b.slot,
                "chat": display_name(chats.get(peer_of(b.peer))) if b.peer else None,
                "date": iso(b.date),
                "expires": iso(b.expires),
                "cooldown_until": iso(b.cooldown_until_date),
            }
            for b in r.my_boosts
        ]
    }


@action("give_boost", needs=("premium.ApplyBoostRequest",))
async def give_boost(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    await x.call(tl("premium.ApplyBoostRequest")(peer=await x.input(entity)))
    return {"chat": chat_json(entity), "boosted": True}


@action("revenue", needs=("payments.GetStarsRevenueStatsRequest",))
async def revenue(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    r = await x.call(tl("payments.GetStarsRevenueStatsRequest")(peer=await x.input(entity)))
    status = r.status

    def amount(a: Any) -> Any:
        return {"amount": getattr(a, "amount", None), "nanos": getattr(a, "nanos", 0)} if a is not None else None

    return {
        "chat": chat_json(entity),
        "currency": "Stars",
        "current_balance": amount(status.current_balance),
        "available_balance": amount(status.available_balance),
        "overall_revenue": amount(status.overall_revenue),
        "usd_rate": getattr(r, "usd_rate", None),
    }


# --- voice chats ------------------------------------------------------------------------------------------------------


async def full_chat(x: X, entity: Any) -> Any:
    if is_basic(entity):
        return (await x.call(tl("messages.GetFullChatRequest")(entity.id))).full_chat
    return (await x.call(tl("channels.GetFullChannelRequest")(await x.input(entity)))).full_chat


@action("voice_chat")
async def voice_chat(x: X, p: P) -> Any:
    entity = await group(x, p)
    full = await full_chat(x, entity)
    call = getattr(full, "call", None)
    if call is None:
        return {"chat": chat_json(entity), "active": False}
    r = await x.call(tl("phone.GetGroupCallRequest")(call=call, limit=50))
    c = r.call
    names = [display_name(u) for u in getattr(r, "users", [])][:50]
    return {
        "chat": chat_json(entity),
        "active": type(c).__name__ == "GroupCall",
        "title": getattr(c, "title", None),
        "participants": getattr(c, "participants_count", None),
        "scheduled": iso(getattr(c, "schedule_date", None)),
        "speakers": names,
    }


@action("start_voice_chat")
async def start_voice_chat(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    await x.call(
        tl("phone.CreateGroupCallRequest")(
            peer=await x.input(entity), title=p.str("title"), schedule_date=p.date("schedule")
        )
    )
    return {
        "chat": chat_json(entity),
        "started": p.date("schedule") is None,
        "scheduled": iso(p.date("schedule")),
        "note": "The voice chat is open; the user joins it in Telegram (Dictator can't speak in calls).",
    }


# --- topics -----------------------------------------------------------------------------------------------------------


async def forum(x: X, p: P) -> Any:
    entity = await channel(x, p, "a forum")
    if not getattr(entity, "forum", False):
        raise TelegramActionError(f'"{display_name(entity)}" has no topics (set_forum turns them on).')
    return entity


@action("create_topic", needs=("messages.CreateForumTopicRequest",))
async def create_topic(x: X, p: P) -> Any:
    entity = await forum(x, p)
    title = p.str("title", required=True)
    await x.write()
    r = await x.call(
        tl("messages.CreateForumTopicRequest")(peer=await x.input(entity), title=title, icon_color=p.int("icon_color"))
    )
    return {"chat": chat_json(entity), "topic": new_message_id(r), "title": title}


@action("edit_topic", needs=("messages.EditForumTopicRequest",))
async def edit_topic(x: X, p: P) -> Any:
    entity = await forum(x, p)
    topic = p.int("topic", required=True)
    closed = p.bool("closed") if "closed" in p else None
    hidden = p.bool("hidden") if "hidden" in p else None
    if not (p.str("title") or closed is not None or hidden is not None):
        raise TelegramActionError("edit_topic: give a title, closed or hidden")
    await x.write()
    await x.call(
        tl("messages.EditForumTopicRequest")(
            peer=await x.input(entity), topic_id=topic, title=p.str("title"), closed=closed, hidden=hidden
        )
    )
    return {"chat": chat_json(entity), "topic": topic, "title": p.str("title"), "closed": closed, "hidden": hidden}


@action("topic_action", needs=("messages.UpdatePinnedForumTopicRequest", "messages.DeleteTopicHistoryRequest"))
async def topic_action(x: X, p: P) -> Any:
    entity = await forum(x, p)
    topic = p.int("topic", required=True)
    what = p.str("action", required=True)
    peer = await x.input(entity)
    await x.write()
    if what in ("pin", "unpin"):
        await x.call(tl("messages.UpdatePinnedForumTopicRequest")(peer=peer, topic_id=topic, pinned=what == "pin"))
    elif what == "delete":
        for _ in range(50):
            r = await x.call(tl("messages.DeleteTopicHistoryRequest")(peer=peer, top_msg_id=topic))
            if not getattr(r, "offset", 0):
                break
    elif what == "read":
        latest = await x.run(lambda: x.client.get_messages(entity, limit=1, reply_to=topic))
        if latest:
            await x.call(tl("messages.ReadDiscussionRequest")(peer=peer, msg_id=topic, read_max_id=latest[0].id))
    else:
        raise TelegramActionError("action must be pin, unpin, delete or read")
    return {"chat": chat_json(entity), "topic": topic, "done": what}


@action("set_forum")
async def set_forum(x: X, p: P) -> Any:
    entity = await channel(x, p, "a supergroup")
    on = p.bool("on")
    await x.write()
    await x.call(
        tl("channels.ToggleForumRequest")(channel=await x.input(entity), enabled=on, tabs=False, sidebar=False)
    )
    return {"chat": chat_json(entity), "forum": on}


# --- creating and editing chats ---------------------------------------------------------------------------------------

MAX_ADD = 50


async def input_users(x: X, refs: list[Any]) -> list[Any]:
    if len(refs) > MAX_ADD:
        raise TelegramActionError(f"At most {MAX_ADD} people per call; split the list.")
    return [await x.input(await x.user(r)) for r in refs]


@action("create_group")
async def create_group(x: X, p: P) -> Any:
    title = p.str("title", required=True)
    users = await input_users(x, p.list("users"))
    await x.write()
    r = await x.call(
        tl("channels.CreateChannelRequest")(
            title=title, about=p.str("about") or "", megagroup=True, forum=p.bool("forum") or None
        )
    )
    chat = created_chat(r)
    out: dict[str, Any] = {"chat": chat_json(chat), "created": True}
    if users:
        await x.write()
        invited = await x.call(tl("channels.InviteToChannelRequest")(channel=chat, users=users))
        missing = getattr(invited, "missing_invitees", None) or []
        out["added"] = len(users) - len(missing)
        if missing:
            out["not_added"] = len(missing)
            out["note"] = "Some people's privacy settings don't allow adding them; send them an invite link."
    return out


@action("create_channel")
async def create_channel(x: X, p: P) -> Any:
    title = p.str("title", required=True)
    await x.write()
    r = await x.call(tl("channels.CreateChannelRequest")(title=title, about=p.str("about") or "", broadcast=True))
    chat = created_chat(r)
    out: dict[str, Any] = {"chat": chat_json(chat), "created": True}
    username = (p.str("public_username") or "").lstrip("@")
    if username:
        try:
            await x.call(tl("channels.UpdateUsernameRequest")(channel=chat, username=username))
            out["username"] = "@" + username
        except TelegramActionError as e:
            out["username_error"] = str(e)
    return out


@action("convert_to_supergroup")
async def convert_to_supergroup(x: X, p: P) -> Any:
    entity = await group(x, p)
    if not is_basic(entity):
        raise TelegramActionError(f'"{display_name(entity)}" is already a supergroup or channel.')
    await x.write()
    r = await x.call(tl("messages.MigrateChatRequest")(chat_id=entity.id))
    new = [c for c in getattr(r, "chats", []) if is_channel(c)]
    return {"chat": chat_json(new[0]) if new else None, "converted": True}


@action("edit_chat")
async def edit_chat(x: X, p: P) -> Any:
    entity = await group(x, p)
    title, about = p.str("title"), p.str("about")
    if title is None and about is None:
        raise TelegramActionError("edit_chat: give a title or about")
    if title:
        await x.write()
        if is_basic(entity):
            await x.call(tl("messages.EditChatTitleRequest")(chat_id=entity.id, title=title))
        else:
            await x.call(tl("channels.EditTitleRequest")(channel=await x.input(entity), title=title))
    if about is not None:
        await x.write()
        await x.call(tl("messages.EditChatAboutRequest")(peer=await x.input(entity), about=about))
    return {"chat": chat_json(entity, title=title or display_name(entity)), "about": about}


@action("set_photo")
async def set_photo(x: X, p: P) -> Any:
    if "chat" in p and str(p.get("chat")).lower() not in ("me", "self"):
        entity = await group(x, p)
        file = await upload_photo(x, p)
        photo = tt("InputChatUploadedPhoto")(file=file)
        await x.write()
        if is_basic(entity):
            await x.call(tl("messages.EditChatPhotoRequest")(chat_id=entity.id, photo=photo))
        else:
            await x.call(tl("channels.EditPhotoRequest")(channel=await x.input(entity), photo=photo))
        return {"chat": chat_json(entity), "photo": "updated"}
    file = await upload_photo(x, p)
    await x.write()
    await x.call(tl("photos.UploadProfilePhotoRequest")(file=file))
    return {"profile": "me", "photo": "updated"}


@action("set_admin")
async def set_admin(x: X, p: P) -> Any:
    entity = await group(x, p)
    user = await x.user(p.need("user"))
    names = {
        "change_info": "change_info",
        "post": "post_messages",
        "edit": "edit_messages",
        "delete": "delete_messages",
        "ban": "ban_users",
        "invite": "invite_users",
        "pin": "pin_messages",
        "manage_call": "manage_call",
        "add_admins": "add_admins",
        "anonymous": "anonymous",
    }
    kwargs: dict[str, Any] = {}
    if p.bool("demote"):
        kwargs = {v: False for v in names.values()}
        kwargs["is_admin"] = False
    else:
        rights = [str(r).strip().lower() for r in p.list("rights")] or ["delete", "ban", "invite", "pin"]
        unknown = [r for r in rights if r not in names and r not in ("topics", "stories")]
        if unknown:
            raise TelegramActionError(
                f"Unknown rights: {', '.join(unknown)}. Use: {', '.join(names)}, topics, stories."
            )
        kwargs = {names[r]: True for r in rights if r in names}
        kwargs["is_admin"] = True
        if p.str("title"):
            kwargs["title"] = p.str("title")
    await x.write()
    await x.run(lambda: x.client.edit_admin(entity, user, **kwargs))
    return {
        "chat": chat_json(entity),
        "user": person_json(user),
        "admin": not p.bool("demote"),
        "rights": sorted(k for k, v in kwargs.items() if v is True and k != "is_admin"),
    }


@action("member_tag", needs=("messages.EditChatParticipantRankRequest",))
async def member_tag(x: X, p: P) -> Any:
    entity = await group(x, p)
    user = await x.user(p.need("user"))
    tag = p.str("tag") or ""
    await x.write()
    await x.call(
        tl("messages.EditChatParticipantRankRequest")(
            peer=await x.input(entity), participant=await x.input(user), rank=tag
        )
    )
    return {"chat": chat_json(entity), "user": person_json(user), "tag": tag or None}


def until(p: P) -> dt.datetime | None:
    return p.date("until")


@action("restrict_member")
async def restrict_member(x: X, p: P) -> Any:
    entity = await group(x, p)
    user = await x.user(p.need("user"))
    what = p.str("action", required=True)
    await x.write()
    if what == "kick":
        await x.run(lambda: x.client.kick_participant(entity, user))
    elif what == "mute":
        await x.run(lambda: x.client.edit_permissions(entity, user, until(p), send_messages=False))
    elif what == "unmute":
        await x.run(lambda: x.client.edit_permissions(entity, user))
    elif what == "ban":
        await x.run(lambda: x.client.edit_permissions(entity, user, until(p), view_messages=False))
    elif what == "unban":
        await x.run(lambda: x.client.edit_permissions(entity, user))
    else:
        raise TelegramActionError("action must be mute, unmute, ban, unban or kick")
    return {"chat": chat_json(entity), "user": person_json(user), "done": what, "until": iso(until(p))}


@action("remove_member")
async def remove_member(x: X, p: P) -> Any:
    entity = await group(x, p)
    user = await x.user(p.need("user"))
    await x.write()
    await x.run(lambda: x.client.kick_participant(entity, user))
    return {"chat": chat_json(entity), "removed": person_json(user)}


@action("add_members")
async def add_members(x: X, p: P) -> Any:
    entity = await group(x, p)
    users = await input_users(x, p.list("users", required=True))
    await x.write()
    missing: list[Any] = []
    if is_basic(entity):
        for u in users:
            r = await x.call(tl("messages.AddChatUserRequest")(chat_id=entity.id, user_id=u, fwd_limit=100))
            missing += getattr(r, "missing_invitees", None) or []
    else:
        r = await x.call(tl("channels.InviteToChannelRequest")(channel=await x.input(entity), users=users))
        missing = getattr(r, "missing_invitees", None) or []
    out: dict[str, Any] = {"chat": chat_json(entity), "added": len(users) - len(missing)}
    if missing:
        out["not_added"] = len(missing)
        out["note"] = "Some people's privacy settings don't allow adding them; send them an invite link instead."
    return out


PERMISSION_KEYS = {
    "send_messages": "send_messages",
    "send_media": "send_media",
    "send_stickers": "send_stickers",
    "send_polls": "send_polls",
    "embed_links": "embed_link_previews",
    "invite_users": "invite_users",
    "pin_messages": "pin_messages",
    "change_info": "change_info",
}


@action("chat_permissions")
async def chat_permissions(x: X, p: P) -> Any:
    entity = await group(x, p)
    if entity_kind(entity) == "channel":
        raise TelegramActionError("Channels have no member permissions; this is for groups.")
    given = {k: p.bool(k) for k in list(PERMISSION_KEYS) + ["manage_topics"] if k in p}
    if not given:
        raise TelegramActionError(
            f"chat_permissions: give at least one of {', '.join(PERMISSION_KEYS)}, manage_topics (true = members may)"
        )
    full = await full_chat(x, entity)
    current = getattr(entity, "default_banned_rights", None) or getattr(full, "default_banned_rights", None)
    rights: dict[str, Any] = {}
    for field in (
        "send_messages",
        "send_media",
        "send_stickers",
        "send_gifs",
        "send_games",
        "send_inline",
        "embed_links",
        "send_polls",
        "change_info",
        "invite_users",
        "pin_messages",
        "manage_topics",
    ):
        rights[field] = bool(getattr(current, field, False)) if current is not None else False
    for key, allowed in given.items():
        field = "embed_links" if key == "embed_links" else key
        rights[field] = not allowed
        if key == "send_stickers":
            rights.update(send_gifs=not allowed, send_games=not allowed, send_inline=not allowed)
    await x.write()
    banned = tt("ChatBannedRights")(until_date=None, **rights)
    await x.call(tl("messages.EditChatDefaultBannedRightsRequest")(peer=await x.input(entity), banned_rights=banned))
    return {"chat": chat_json(entity), "members_may": {k: v for k, v in given.items()}}


@action("group_sticker_set")
async def group_sticker_set(x: X, p: P) -> Any:
    entity = await channel(x, p, "a supergroup")
    name = (p.str("set") or "").strip()
    if "/addstickers/" in name:
        name = name.rsplit("/", 1)[-1]
    stickerset = tt("InputStickerSetShortName")(short_name=name) if name else tt("InputStickerSetEmpty")()
    await x.write()
    await x.call(tl("channels.SetStickersRequest")(channel=await x.input(entity), stickerset=stickerset))
    return {"chat": chat_json(entity), "sticker_set": name or None}


@action("chat_options")
async def chat_options(x: X, p: P) -> Any:
    entity = await group(x, p)
    done: dict[str, Any] = {}
    peer = await x.input(entity)

    async def run(key: str, request: Any) -> None:
        await x.write()
        await x.call(request)
        done[key] = p.get(key)

    if "slow_mode" in p:
        await run("slow_mode", tl("channels.ToggleSlowModeRequest")(channel=peer, seconds=p.int("slow_mode", 0)))
    if "join_requests" in p:
        await run(
            "join_requests", tl("channels.ToggleJoinRequestRequest")(channel=peer, enabled=p.bool("join_requests"))
        )
    if "join_to_send" in p:
        await run("join_to_send", tl("channels.ToggleJoinToSendRequest")(channel=peer, enabled=p.bool("join_to_send")))
    if "no_forwards" in p:
        await run("no_forwards", tl("messages.ToggleNoForwardsRequest")(peer=peer, enabled=p.bool("no_forwards")))
    if "signatures" in p:
        await run(
            "signatures", tl("channels.ToggleSignaturesRequest")(channel=peer, signatures_enabled=p.bool("signatures"))
        )
    if "hidden_history" in p:
        await run(
            "hidden_history",
            tl("channels.TogglePreHistoryHiddenRequest")(channel=peer, enabled=p.bool("hidden_history")),
        )
    if p.get("reactions") is not None:
        emojis = [str(e) for e in p.list("reactions")]
        reactions = (
            tt("ChatReactionsSome")(reactions=[tt("ReactionEmoji")(emoticon=e) for e in emojis])
            if emojis
            else tt("ChatReactionsNone")()
        )
        await x.write()
        await x.call(tl("messages.SetChatAvailableReactionsRequest")(peer=peer, available_reactions=reactions))
        done["reactions"] = emojis
    if not done:
        raise TelegramActionError(
            "chat_options: give slow_mode, join_requests, join_to_send, no_forwards, "
            "signatures, hidden_history or reactions"
        )
    return {"chat": chat_json(entity), "changed": done}


@action("chat_settings")
async def chat_settings(x: X, p: P) -> Any:
    entity = await group(x, p)
    peer = await x.input(entity)
    done: dict[str, Any] = {}
    if "protected" in p:
        await x.write()
        await x.call(tl("messages.ToggleNoForwardsRequest")(peer=peer, enabled=p.bool("protected")))
        done["protected"] = p.bool("protected")
    if "signatures" in p:
        await x.write()
        await x.call(tl("channels.ToggleSignaturesRequest")(channel=peer, signatures_enabled=p.bool("signatures")))
        done["signatures"] = p.bool("signatures")
    if "hidden_history" in p:
        await x.write()
        await x.call(tl("channels.TogglePreHistoryHiddenRequest")(channel=peer, enabled=p.bool("hidden_history")))
        done["hidden_history"] = p.bool("hidden_history")
    if not done:
        raise TelegramActionError("chat_settings: give protected, signatures or hidden_history")
    return {"chat": chat_json(entity), "changed": done}


@action("channel_direct_messages", needs=("channels.UpdatePaidMessagesPriceRequest",))
async def channel_direct_messages(x: X, p: P) -> Any:
    entity = await channel(x, p, "a channel")
    on = p.bool("on")
    price = p.int("price", 0, lo=0) or 0
    await x.write()
    await x.call(
        tl("channels.UpdatePaidMessagesPriceRequest")(
            channel=await x.input(entity), send_paid_messages_stars=price if on else 0, broadcast_messages_allowed=on
        )
    )
    return {"chat": chat_json(entity), "direct_messages": on, "price_stars": price if on else 0}


async def monoforum(x: X, entity: Any) -> Any:
    """The channel's direct-messages chat (where suggested posts arrive)."""
    if getattr(entity, "monoforum", False):
        return entity
    linked = getattr(entity, "linked_monoforum_id", None)
    if not linked:
        raise TelegramActionError(
            f'"{display_name(entity)}" has no direct messages (channel_direct_messages turns them on).'
        )
    full = await x.call(tl("channels.GetFullChannelRequest")(await x.input(entity)))
    for c in getattr(full, "chats", []):
        if c.id == linked:
            return c
    raise TelegramActionError("Telegram didn't return the channel's direct-messages chat.")


@action("suggested_posts", needs=("messages.ToggleSuggestedPostApprovalRequest",))
async def suggested_posts(x: X, p: P) -> Any:
    entity = await channel(x, p, "a channel")
    mono = await monoforum(x, entity)
    limit = x.limit(p, 30)
    msgs = await x.run(lambda: x.client.get_messages(mono, limit=max(limit * 3, 50)))
    posts = []
    for m in msgs:
        sp = getattr(m, "suggested_post", None)
        if sp is None:
            continue
        item = message_json(m)
        item["state"] = "accepted" if sp.accepted else "rejected" if sp.rejected else "pending"
        item["price"] = getattr(getattr(sp, "price", None), "amount", None)
        item["schedule"] = iso(sp.schedule_date)
        posts.append(item)
        if len(posts) >= limit:
            break
    return {"chat": chat_json(entity), "direct_messages_chat": chat_json(mono), "posts": posts}


@action("review_suggested_post", needs=("messages.ToggleSuggestedPostApprovalRequest",))
async def review_suggested_post(x: X, p: P) -> Any:
    entity = await channel(x, p, "a channel")
    mono = await monoforum(x, entity)
    mid = p.int("message_id", required=True)
    approve = p.bool("approve")
    await x.write()
    await x.call(
        tl("messages.ToggleSuggestedPostApprovalRequest")(
            peer=await x.input(mono), msg_id=mid, reject=None if approve else True
        )
    )
    return {"chat": chat_json(entity), "message_id": mid, "approved": approve}


# --- invite links -----------------------------------------------------------------------------------------------------


@action("invite_link")
async def invite_link(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    inv = await x.call(
        tl("messages.ExportChatInviteRequest")(
            peer=await x.input(entity),
            title=p.str("title"),
            expire_date=hours_from_now(p.int("expire_hours")),
            usage_limit=p.int("usage_limit"),
            request_needed=p.bool("request_needed") or None,
        )
    )
    return {"chat": chat_json(entity), **invite_json(inv)}


@action("invite_links")
async def invite_links(x: X, p: P) -> Any:
    entity = await group(x, p)
    limit = p.int("limit", 50, lo=1, hi=100)
    r = await x.call(
        tl("messages.GetExportedChatInvitesRequest")(
            peer=await x.input(entity), admin_id=tt("InputUserSelf")(), limit=limit, revoked=p.bool("revoked") or None
        )
    )
    return {
        "chat": chat_json(entity),
        "count": getattr(r, "count", None),
        "links": [invite_json(i) for i in getattr(r, "invites", [])],
    }


def edited_invite(r: Any) -> dict[str, Any]:
    if type(r).__name__ == "ExportedChatInviteReplaced":
        return {**invite_json(r.invite), "replaced_by": invite_json(r.new_invite)}
    return invite_json(getattr(r, "invite", r))


@action("edit_invite_link")
async def edit_invite_link(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    r = await x.call(
        tl("messages.EditExportedChatInviteRequest")(
            peer=await x.input(entity),
            link=p.str("link", required=True),
            title=p.str("title"),
            expire_date=hours_from_now(p.int("expire_hours")),
            usage_limit=p.int("usage_limit"),
            request_needed=p.bool("request_needed") if "request_needed" in p else None,
        )
    )
    return {"chat": chat_json(entity), **edited_invite(r)}


@action("revoke_invite_link")
async def revoke_invite_link(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    r = await x.call(
        tl("messages.EditExportedChatInviteRequest")(
            peer=await x.input(entity), link=p.str("link", required=True), revoked=True
        )
    )
    return {"chat": chat_json(entity), **edited_invite(r)}


@action("delete_invite_link")
async def delete_invite_link(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    if "link" in p:
        await x.call(tl("messages.DeleteExportedChatInviteRequest")(peer=await x.input(entity), link=p.str("link")))
        return {"chat": chat_json(entity), "deleted": p.str("link")}
    await x.call(
        tl("messages.DeleteRevokedExportedChatInvitesRequest")(
            peer=await x.input(entity), admin_id=tt("InputUserSelf")()
        )
    )
    return {"chat": chat_json(entity), "deleted": "all revoked links"}


def importers_json(x: X, r: Any) -> list[dict[str, Any]]:
    users = users_by_id(r)
    out = []
    for i in getattr(r, "importers", []):
        u = users.get(i.user_id)
        if u is not None and not visible(x, u):
            continue
        out.append(
            {
                **(person_json(u) if u is not None else {"id": i.user_id}),
                "date": iso(i.date),
                "about": getattr(i, "about", None),
                "via_chatlist": bool(getattr(i, "via_chatlist", False)),
            }
        )
    return out


@action("invite_link_joins")
async def invite_link_joins(x: X, p: P) -> Any:
    entity = await group(x, p)
    r = await x.call(
        tl("messages.GetChatInviteImportersRequest")(
            peer=await x.input(entity),
            offset_date=None,
            offset_user=tt("InputUserEmpty")(),
            limit=p.int("limit", 50, lo=1, hi=100),
            link=p.str("link"),
        )
    )
    return {"chat": chat_json(entity), "count": getattr(r, "count", None), "joined": importers_json(x, r)}


@action("join_requests")
async def join_requests(x: X, p: P) -> Any:
    entity = await group(x, p)
    r = await x.call(
        tl("messages.GetChatInviteImportersRequest")(
            peer=await x.input(entity),
            offset_date=None,
            offset_user=tt("InputUserEmpty")(),
            limit=p.int("limit", 50, lo=1, hi=100),
            requested=True,
        )
    )
    return {"chat": chat_json(entity), "count": getattr(r, "count", None), "requests": importers_json(x, r)}


@action("review_join_request")
async def review_join_request(x: X, p: P) -> Any:
    entity = await group(x, p)
    approve = p.bool("approve")
    await x.write()
    if "user" in p:
        user = await x.user(p.get("user"))
        await x.call(
            tl("messages.HideChatJoinRequestRequest")(
                peer=await x.input(entity), user_id=await x.input(user), approved=approve or None
            )
        )
        return {"chat": chat_json(entity), "user": person_json(user), "approved": approve}
    await x.call(tl("messages.HideAllChatJoinRequestsRequest")(peer=await x.input(entity), approved=approve or None))
    return {"chat": chat_json(entity), "all": True, "approved": approve}


# --- membership -------------------------------------------------------------------------------------------------------


@action("join_chat")
async def join_chat(x: X, p: P) -> Any:
    from .executor import parse_link
    from .permissions import check_target

    ref = p.need("chat")
    link = parse_link(str(ref)) if isinstance(ref, str) else None
    if link is not None and link.invite:
        check = await x.call(tl("messages.CheckChatInviteRequest")(hash=link.invite))
        if getattr(check, "chat", None) is not None:
            x.resolver.guard(check.chat)
            return {"chat": chat_json(check.chat), "joined": True, "note": "The user was already a member."}
        refusal = check_target(x.permissions, peer_id=None, names=[getattr(check, "title", "")])
        if refusal:
            raise TelegramActionError(refusal)
        await x.write()
        r = await x.call(tl("messages.ImportChatInviteRequest")(hash=link.invite))
        chat = created_chat(r) if getattr(r, "chats", None) else None
        if getattr(check, "request_needed", False) and chat is None:
            return {
                "requested": True,
                "title": getattr(check, "title", None),
                "note": "The admins must approve the join request.",
            }
        return {
            "chat": chat_json(chat) if chat is not None else {"title": getattr(check, "title", None)},
            "joined": True,
        }
    entity = await group(x, p)
    if is_basic(entity):
        raise TelegramActionError("Basic groups can only be joined with an invite link.")
    await x.write()
    await x.call(tl("channels.JoinChannelRequest")(channel=await x.input(entity)))
    x.resolver.forget()
    return {"chat": chat_json(entity), "joined": True}


@action("leave_chat")
async def leave_chat(x: X, p: P) -> Any:
    entity = await group(x, p)
    await x.write()
    if is_basic(entity):
        await x.call(tl("messages.DeleteChatUserRequest")(chat_id=entity.id, user_id=tt("InputUserSelf")()))
    else:
        await x.call(tl("channels.LeaveChannelRequest")(channel=await x.input(entity)))
    x.resolver.forget()
    return {"chat": chat_json(entity), "left": True}


MEMBER_FILTERS = {
    "admins": "ChannelParticipantsAdmins",
    "bots": "ChannelParticipantsBots",
    "recent": "ChannelParticipantsRecent",
    "kicked": "ChannelParticipantsKicked",
    "banned": "ChannelParticipantsBanned",
    "contacts": "ChannelParticipantsContacts",
}


def participant_json(x: X, u: Any) -> dict[str, Any] | None:
    if not visible(x, u):
        return None
    out = person_json(u)
    part = getattr(u, "participant", None)
    if part is not None:
        role = type(part).__name__.removeprefix("ChannelParticipant").removeprefix("ChatParticipant").lower()
        out["role"] = role or "member"
        if getattr(part, "rank", None):
            out["rank"] = part.rank
        if getattr(part, "date", None):
            out["joined"] = iso(part.date)
    return out


async def members(x: X, entity: Any, kind: str, query: str, limit: int) -> list[dict[str, Any]]:
    kwargs: dict[str, Any] = {"limit": limit}
    if query:
        kwargs["search"] = query
    if kind != "all" and is_channel(entity):
        cls = tt(MEMBER_FILTERS[kind])
        kwargs["filter"] = cls(q=query) if kind in ("kicked", "banned", "contacts") else cls()
    found = await x.run(lambda: x.client.get_participants(entity, **kwargs))
    return [j for j in (participant_json(x, u) for u in found) if j is not None]


@action("chat_members")
async def chat_members(x: X, p: P) -> Any:
    entity = await group(x, p)
    kind = p.str("filter", "all") or "all"
    if kind != "all" and kind not in MEMBER_FILTERS:
        raise TelegramActionError(f"filter must be all, {', '.join(MEMBER_FILTERS)}")
    limit = p.int("limit", 50, lo=1, hi=200) or 50
    items = await members(x, entity, kind, p.str("query") or "", limit)
    return {"chat": chat_json(entity), "members": items, "count": len(items)}


@action("removed_members")
async def removed_members(x: X, p: P) -> Any:
    entity = await channel(x, p, "a supergroup")
    limit = p.int("limit", 50, lo=1, hi=200) or 50
    return {"chat": chat_json(entity), "removed": await members(x, entity, "kicked", "", limit)}


@action("member_info")
async def member_info(x: X, p: P) -> Any:
    entity = await group(x, p)
    user = await x.user(p.need("user"))
    out: dict[str, Any] = {"chat": chat_json(entity), "user": person_json(user)}
    if is_basic(entity):
        full = await x.call(tl("messages.GetFullChatRequest")(entity.id))
        for part in getattr(getattr(full.full_chat, "participants", None), "participants", []) or []:
            if part.user_id == user.id:
                out["role"] = type(part).__name__.removeprefix("ChatParticipant").lower() or "member"
                out["joined"] = iso(getattr(part, "date", None))
                return out
        out["member"] = False
        return out
    r = await x.call(
        tl("channels.GetParticipantRequest")(channel=await x.input(entity), participant=await x.input(user))
    )
    part = r.participant
    role = type(part).__name__.removeprefix("ChannelParticipant").lower() or "member"
    out.update({"role": role, "joined": iso(getattr(part, "date", None)), "rank": getattr(part, "rank", None)})
    rights = getattr(part, "admin_rights", None)
    if rights is not None:
        out["admin_rights"] = sorted(k for k, v in rights.to_dict().items() if v is True)
    banned = getattr(part, "banned_rights", None)
    if banned is not None:
        out["restricted"] = sorted(k for k, v in banned.to_dict().items() if v is True)
        out["until"] = iso(banned.until_date)
    return out


@action("delete_member_messages")
async def delete_member_messages(x: X, p: P) -> Any:
    entity = await channel(x, p, "a supergroup")
    user = await x.user(p.need("user"))
    await x.write()
    for _ in range(50):
        r = await x.call(
            tl("channels.DeleteParticipantHistoryRequest")(
                channel=await x.input(entity), participant=await x.input(user)
            )
        )
        if not getattr(r, "offset", 0):
            break
    return {"chat": chat_json(entity), "user": person_json(user), "deleted": "all their messages"}


@action("admin_log")
async def admin_log(x: X, p: P) -> Any:
    entity = await channel(x, p, "a supergroup or channel")
    limit = p.int("limit", 30, lo=1, hi=100) or 30
    r = await x.call(
        tl("channels.GetAdminLogRequest")(
            channel=await x.input(entity), q=p.str("query") or "", max_id=0, min_id=0, limit=limit
        )
    )
    users = users_by_id(r)
    events = []
    for e in getattr(r, "events", []):
        a = e.action
        item: dict[str, Any] = {
            "date": iso(e.date),
            "by": display_name(users.get(e.user_id)) or e.user_id,
            "action": type(a).__name__.removeprefix("ChannelAdminLogEventAction"),
        }
        for key in ("message", "new_message", "prev_message"):
            m = getattr(a, key, None)
            if m is not None and getattr(m, "id", None):
                item[key] = {"id": m.id, "text": getattr(m, "message", "") or ""}
        for key in ("new_value", "prev_value"):
            v = getattr(a, key, None)
            if isinstance(v, (str, int, bool)):
                item[key] = v
        participant = getattr(a, "participant", None) or getattr(a, "new_participant", None)
        if participant is not None and getattr(participant, "user_id", None):
            item["user"] = display_name(users.get(participant.user_id)) or participant.user_id
        events.append(item)
    return {"chat": chat_json(entity), "events": events}


@action("similar_channels")
async def similar_channels(x: X, p: P) -> Any:
    entity = await channel(x, p, "a channel") if "chat" in p else None
    r = await x.call(
        tl("channels.GetChannelRecommendationsRequest")(channel=await x.input(entity) if entity is not None else None)
    )
    return {
        "chat": chat_json(entity) if entity is not None else None,
        "channels": [
            chat_json(c, members=getattr(c, "participants_count", None))
            for c in getattr(r, "chats", [])
            if visible(x, c)
        ],
    }


@action("communities", needs=("communities.GetJoinedCommunitiesRequest",))
async def communities(x: X, p: P) -> Any:
    r = await x.call(tl("communities.GetJoinedCommunitiesRequest")())
    return {
        "communities": [
            {"id": c.id, "title": getattr(c, "title", ""), "creator": bool(getattr(c, "creator", 0))}
            for c in getattr(r, "chats", []) or []
        ]
    }


@action("public_shares")
async def public_shares(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    limit = p.int("limit", 20, lo=1, hi=100)
    if "story_id" in p:
        r = await x.call(
            tl("stats.GetStoryPublicForwardsRequest")(
                peer=await x.input(entity), id=p.int("story_id"), offset="", limit=limit
            )
        )
    elif "message_id" in p:
        r = await x.call(
            tl("stats.GetMessagePublicForwardsRequest")(
                channel=await x.input(entity), msg_id=p.int("message_id"), offset="", limit=limit
            )
        )
    else:
        raise TelegramActionError("public_shares: give message_id or story_id")
    from .executor import peer_of

    chats = chats_by_peer(r)
    shares = []
    for f in getattr(r, "forwards", []):
        m = getattr(f, "message", None)
        if m is not None:
            chat = chats.get(peer_of(m.peer_id))
            if chat is not None and not visible(x, chat):
                continue
            shares.append(
                {
                    "chat": chat_json(chat) if chat is not None else None,
                    "message_id": m.id,
                    "date": iso(m.date),
                    "views": getattr(m, "views", None),
                }
            )
        else:
            chat = chats.get(peer_of(getattr(f, "peer", None)))
            shares.append(
                {
                    "chat": chat_json(chat) if chat is not None else None,
                    "story_id": getattr(getattr(f, "story", None), "id", None),
                }
            )
    return {"chat": chat_json(entity), "count": getattr(r, "count", None), "shares": shares}


@action("post_author")
async def post_author(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    msg = await x.message(entity, p.int("message_id", required=True))
    sender = getattr(msg, "sender", None)
    return {
        "chat": chat_json(entity),
        "message_id": msg.id,
        "signature": getattr(msg, "post_author", None),
        "sender": chat_json(sender) if sender is not None and peer_id(sender) != peer_id(entity) else None,
    }


@action("antispam_mistake")
async def antispam_mistake(x: X, p: P) -> Any:
    entity = await channel(x, p, "a supergroup")
    mid = p.int("message_id", required=True)
    await x.write()
    await x.call(tl("channels.ReportAntiSpamFalsePositiveRequest")(channel=await x.input(entity), msg_id=mid))
    return {"chat": chat_json(entity), "message_id": mid, "reported": "not spam"}


REPORT_REASONS = {
    "spam": "InputReportReasonSpam",
    "violence": "InputReportReasonViolence",
    "pornography": "InputReportReasonPornography",
    "child_abuse": "InputReportReasonChildAbuse",
    "copyright": "InputReportReasonCopyright",
    "fake": "InputReportReasonFake",
    "drugs": "InputReportReasonIllegalDrugs",
    "personal_details": "InputReportReasonPersonalDetails",
    "other": "InputReportReasonOther",
}


@action("report")
async def report(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    reason = p.str("reason", "spam") or "spam"
    if reason not in REPORT_REASONS:
        raise TelegramActionError(f"reason must be one of {', '.join(REPORT_REASONS)}")
    comment = p.str("comment") or ""
    ids = p.ints("message_ids")
    peer = await x.input(entity)
    await x.write()
    if not ids:
        await x.call(tl("account.ReportPeerRequest")(peer=peer, reason=tt(REPORT_REASONS[reason])(), message=comment))
        return {"chat": chat_json(entity), "reported": reason}
    option = b""
    for _ in range(4):
        r = await x.call(tl("messages.ReportRequest")(peer=peer, id=ids, option=option, message=comment))
        kind = type(r).__name__
        if kind == "ReportResultReported":
            return {"chat": chat_json(entity), "message_ids": ids, "reported": reason}
        if kind == "ReportResultAddComment":
            option = r.option
            if not comment:
                comment = reason.replace("_", " ")
            continue
        options = getattr(r, "options", [])
        words = reason.replace("_", " ").split()
        pick = (
            next((o for o in options if any(w in o.text.lower() for w in words)), None)
            or next((o for o in options if "other" in o.text.lower()), None)
            or (options[0] if options else None)
        )
        if pick is None:
            break
        option = pick.option
    raise TelegramActionError("Telegram asked more questions than expected; the user can report it in Telegram.")


# --- people -----------------------------------------------------------------------------------------------------------


@action("add_contact")
async def add_contact(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    await x.write()
    await x.call(
        tl("contacts.AddContactRequest")(
            id=await x.input(user),
            first_name=p.str("first_name", required=True),
            last_name=p.str("last_name") or "",
            phone=p.str("phone") or "",
            add_phone_privacy_exception=p.bool("share_phone") or None,
        )
    )
    x.resolver.forget()
    return {"contact": person_json(user), "added": True}


@action("delete_contact")
async def delete_contact(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    await x.write()
    await x.call(tl("contacts.DeleteContactsRequest")(id=[await x.input(user)]))
    x.resolver.forget()
    return {"contact": person_json(user), "deleted": True}


@action("block_user")
async def block_user(x: X, p: P) -> Any:
    entity = await x.chat(p.need("user"), what="person")
    unblock = p.bool("unblock")
    await x.write()
    request = tl("contacts.UnblockRequest" if unblock else "contacts.BlockRequest")
    await x.call(request(id=await x.input(entity)))
    return {"user": chat_json(entity), "blocked": not unblock}


@action("list_blocked")
async def list_blocked(x: X, p: P) -> Any:
    limit = p.int("limit", 100, lo=1, hi=200) or 100
    r = await x.call(tl("contacts.GetBlockedRequest")(offset=0, limit=limit))
    from .executor import peer_of

    chats = chats_by_peer(r)
    out = []
    for b in getattr(r, "blocked", []):
        e = chats.get(peer_of(b.peer_id))
        item = chat_json(e) if e is not None else {"id": peer_of(b.peer_id)}
        item["date"] = iso(b.date)
        out.append(item)
    return {"blocked": out, "count": getattr(r, "count", len(out))}


@action("peer_trust_info")
async def peer_trust_info(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    full = await x.call(tl("users.GetFullUserRequest")(await x.input(user)))
    fu = full.full_user
    s = getattr(fu, "settings", None)
    out = {
        "user": person_json(user),
        "verified": bool(user.verified),
        "scam": bool(user.scam),
        "fake": bool(user.fake),
        "premium": bool(getattr(user, "premium", False)),
        "bot": bool(user.bot),
        "is_contact": bool(user.contact),
        "mutual_contact": bool(user.mutual_contact),
        "common_groups": fu.common_chats_count,
        "blocked": bool(fu.blocked),
        "security_risk": bool(getattr(fu, "unofficial_security_risk", False)),
    }
    if s is not None:
        out.update(
            {
                "registered": getattr(s, "registration_month", None),
                "phone_country": getattr(s, "phone_country", None),
                "name_changed": iso(getattr(s, "name_change_date", None)),
                "photo_changed": iso(getattr(s, "photo_change_date", None)),
                "telegram_suggests_report": bool(getattr(s, "report_spam", False)),
            }
        )
    if getattr(fu, "bot_verification", None) is not None:
        out["bot_verification"] = getattr(fu.bot_verification, "description", None)
    return {k: v for k, v in out.items() if v is not None}


@action("common_groups")
async def common_groups(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    r = await x.call(
        tl("messages.GetCommonChatsRequest")(
            user_id=await x.input(user), max_id=0, limit=p.int("limit", 50, lo=1, hi=100)
        )
    )
    return {"user": person_json(user), "groups": [chat_json(c) for c in getattr(r, "chats", []) if visible(x, c)]}


@action("contact_note", needs=("contacts.UpdateContactNoteRequest",))
async def contact_note(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    note = p.str("note") or ""
    await x.write()
    await x.call(
        tl("contacts.UpdateContactNoteRequest")(
            id=await x.input(user), note=tt("TextWithEntities")(text=note, entities=[])
        )
    )
    return {"contact": person_json(user), "note": note or None}


@action("suggest_birthday", needs=("users.SuggestBirthdayRequest",))
async def suggest_birthday(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    day, month = p.int("day", required=True), p.int("month", required=True)
    if not (1 <= day <= 31 and 1 <= month <= 12):
        raise TelegramActionError("day must be 1-31 and month 1-12")
    await x.write()
    await x.call(
        tl("users.SuggestBirthdayRequest")(
            id=await x.input(user), birthday=tt("Birthday")(day=day, month=month, year=p.int("year"))
        )
    )
    return {"user": person_json(user), "suggested": f"{p.int('year') or '????'}-{month:02d}-{day:02d}"}


@action("contact_photo")
async def contact_photo(x: X, p: P) -> Any:
    user = await x.user(p.need("user"))
    file = await upload_photo(x, p)
    suggest = p.bool("suggest")
    await x.write()
    await x.call(
        tl("photos.UploadContactProfilePhotoRequest")(
            user_id=await x.input(user), suggest=suggest or None, save=None if suggest else True, file=file
        )
    )
    return {"contact": person_json(user), "suggested" if suggest else "set": True}


@action("contact_birthdays", needs=("contacts.GetBirthdaysRequest",))
async def contact_birthdays(x: X, p: P) -> Any:
    r = await x.call(tl("contacts.GetBirthdaysRequest")())
    users = users_by_id(r)
    out = []
    for c in getattr(r, "contacts", []):
        b = c.birthday
        u = users.get(c.contact_id)
        out.append(
            {
                **(person_json(u) if u is not None else {"id": c.contact_id}),
                "birthday": f"{b.year or '????'}-{b.month:02d}-{b.day:02d}",
            }
        )
    return {"birthdays": out}


@action("close_friends")
async def close_friends(x: X, p: P) -> Any:
    refs = p.list("users", required=True)
    if len(refs) > 200:
        raise TelegramActionError("At most 200 close friends.")
    users = [await x.user(r) for r in refs]
    await x.write()
    await x.call(tl("contacts.EditCloseFriendsRequest")(id=[u.id for u in users]))
    return {"close_friends": [person_json(u) for u in users]}


@action("frequent_contacts")
async def frequent_contacts(x: X, p: P) -> Any:
    limit = p.int("limit", 20, lo=1, hi=100)
    r = await x.call(
        tl("contacts.GetTopPeersRequest")(
            offset=0, limit=limit, hash=0, correspondents=True, groups=True, channels=True
        )
    )
    if type(r).__name__ == "TopPeersDisabled":
        return {"disabled": True, "note": "The user turned off frequent contacts in Telegram."}
    from .executor import peer_of

    chats = chats_by_peer(r)
    out: dict[str, list[Any]] = {}
    for cat in getattr(r, "categories", []):
        name = type(cat.category).__name__.removeprefix("TopPeerCategory").lower()
        items = []
        for tp in cat.peers:
            e = chats.get(peer_of(tp.peer))
            if e is not None and visible(x, e):
                items.append(chat_json(e))
        out[name] = items
    return {"frequent": out}
