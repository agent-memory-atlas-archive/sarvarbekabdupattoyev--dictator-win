"""Actions: organizing chats and folders, notifications, message details (receipts, reactions, polls, translation),
rich sends (polls, checklists, locations, stickers, dice, contacts) and chat look (themes, wallpapers)
(study 03 §3.1-3.4, §3.9)."""

from __future__ import annotations

import collections
import datetime as dt
from typing import Any

from ..contracts import TelegramActionError
from .actions_core import find_folder, folders, is_muted, text_of, visible, visible_dialogs
from .executor import P, X, action, chat_json, display_name, iso, message_json, peer_id, tl, tt

FOREVER = dt.datetime.fromtimestamp(2**31 - 1, dt.UTC)
NEVER = dt.datetime.fromtimestamp(0, dt.UTC)
COUNT_FILTERS = {
    "photo": "InputMessagesFilterPhotos",
    "video": "InputMessagesFilterVideo",
    "file": "InputMessagesFilterDocument",
    "link": "InputMessagesFilterUrl",
    "voice": "InputMessagesFilterVoice",
    "music": "InputMessagesFilterMusic",
    "gif": "InputMessagesFilterGif",
    "round": "InputMessagesFilterRoundVideo",
    "poll": "InputMessagesFilterPoll",
    "pinned": "InputMessagesFilterPinned",
    "location": "InputMessagesFilterGeo",
    "contact": "InputMessagesFilterContacts",
}


# --- helpers ----------------------------------------------------------------------------------------------------------


def twe(text: str) -> Any:
    return tt("TextWithEntities")(text=text, entities=[])


def random_id() -> int:
    from telethon.helpers import generate_random_long

    return generate_random_long()


def by_peer(result: Any) -> dict[int, Any]:
    """Users and chats of a TL result, keyed by bot-API peer id."""
    out: dict[int, Any] = {}
    for e in list(getattr(result, "users", []) or []) + list(getattr(result, "chats", []) or []):
        pid = peer_id(e)
        if pid is not None:
            out[pid] = e
    return out


def name_of(peer: Any, entities: dict[int, Any]) -> str:
    from telethon import utils

    try:
        pid = utils.get_peer_id(peer)
    except (TypeError, ValueError):
        return ""
    entity = entities.get(pid)
    return display_name(entity) if entity is not None else str(pid)


def sent_id(result: Any) -> int | None:
    """The new message id in an Updates result of a raw send."""
    for u in getattr(result, "updates", None) or []:
        msg = getattr(u, "message", None)
        if msg is not None and getattr(msg, "id", None) is not None and type(u).__name__ != "UpdateMessageID":
            return msg.id
    for u in getattr(result, "updates", None) or []:
        if type(u).__name__ == "UpdateMessageID":
            return u.id
    return None


async def input_channel(x: X, entity: Any) -> Any:
    from telethon import utils

    if type(entity).__name__ != "Channel":
        raise TelegramActionError(f'"{display_name(entity)}" isn\'t a channel or supergroup.')
    return utils.get_input_channel(await x.input(entity))


def reply_to(p: P) -> Any:
    reply, topic = p.int("reply_to"), p.int("topic")
    if not (reply or topic):
        return None
    return tt("InputReplyToMessage")(reply_to_msg_id=reply or topic, top_msg_id=topic if reply and topic else None)


async def send_media(x: X, entity: Any, media: Any, p: P, message: str = "") -> dict[str, Any]:
    await x.write()
    result = await x.call(
        tl("messages.SendMediaRequest")(
            peer=await x.input(entity),
            media=media,
            message=message,
            silent=p.bool("silent") or None,
            reply_to=reply_to(p),
            random_id=random_id(),
        )
    )
    out: dict[str, Any] = {"chat": chat_json(entity)}
    mid = sent_id(result)
    if mid is not None:
        out["message_id"] = mid
    return out


async def poll_of(x: X, entity: Any, message_id: int) -> Any:
    msg = await x.message(entity, message_id)
    media = getattr(msg, "media", None)
    poll = getattr(media, "poll", None)
    if poll is None:
        raise TelegramActionError(f"Message {message_id} isn't a poll.")
    return msg, poll


def option_bytes(poll: Any, index: int) -> bytes:
    answers = list(poll.answers)
    if not 0 <= index < len(answers):
        raise TelegramActionError(f"The poll has options 0..{len(answers) - 1}; {index} isn't one of them.")
    return answers[index].option


def mute_text(until: Any) -> Any:
    if isinstance(until, dt.datetime):
        if until <= dt.datetime.now(dt.UTC):
            return None
        return "forever" if until.year >= 2038 else iso(until)
    return None


def settings_json(s: Any) -> dict[str, Any]:
    return {
        "muted": mute_text(getattr(s, "mute_until", None)) is not None,
        "muted_until": mute_text(getattr(s, "mute_until", None)),
        "previews": getattr(s, "show_previews", None),
        "silent": getattr(s, "silent", None),
        "stories_muted": getattr(s, "stories_muted", None),
    }


# --- organize: notifications -----------------------------------------------------------------------------------------


@action("mute_chat")
async def mute_chat(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    if p.bool("unmute"):
        until = NEVER
    elif p.int("minutes"):
        until = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=p.int("minutes", lo=1) or 1)
    else:
        until = FOREVER
    await x.write()
    await x.call(
        tl("account.UpdateNotifySettingsRequest")(
            peer=tt("InputNotifyPeer")(peer=await x.input(entity)),
            settings=tt("InputPeerNotifySettings")(mute_until=until),
        )
    )
    x.resolver.forget()
    return {"chat": chat_json(entity), "muted": until != NEVER, "until": mute_text(until)}


NOTIFY_KINDS = {"private": "InputNotifyUsers", "groups": "InputNotifyChats", "channels": "InputNotifyBroadcasts"}


@action("notification_settings")
async def notification_settings(x: X, p: P) -> Any:
    out = {}
    for kind, cls in NOTIFY_KINDS.items():
        s = await x.call(tl("account.GetNotifySettingsRequest")(peer=tt(cls)()))
        out[kind] = settings_json(s)
    return out


@action("notification_exceptions")
async def notification_exceptions(x: X, p: P) -> Any:
    result = await x.call(tl("account.GetNotifyExceptionsRequest")())
    entities = by_peer(result)
    out = []
    for u in getattr(result, "updates", None) or []:
        peer = getattr(getattr(u, "peer", None), "peer", None)
        if peer is None:
            continue
        from telethon import utils

        entity = entities.get(utils.get_peer_id(peer))
        if entity is None or not visible(x, entity):
            continue
        out.append({"chat": chat_json(entity), **settings_json(u.notify_settings)})
    return {"exceptions": out}


@action("set_notifications")
async def set_notifications(x: X, p: P) -> Any:
    kind = p.str("kind", required=True) or ""
    if kind not in NOTIFY_KINDS:
        raise TelegramActionError("kind must be private, groups or channels")
    settings: dict[str, Any] = {}
    if "mute" in p:
        settings["mute_until"] = FOREVER if p.bool("mute") else NEVER
    if "preview" in p:
        settings["show_previews"] = p.bool("preview")
    sound = p.str("sound")
    if sound:
        settings["sound"] = (
            tt("NotificationSoundNone")()
            if sound.lower() in ("none", "off", "silent")
            else tt("NotificationSoundDefault")()
        )
    if not settings:
        raise TelegramActionError("set_notifications: give mute, preview or sound")
    await x.write()
    await x.call(
        tl("account.UpdateNotifySettingsRequest")(
            peer=tt(NOTIFY_KINDS[kind])(), settings=tt("InputPeerNotifySettings")(**settings)
        )
    )
    return {
        "kind": kind,
        **{k: (mute_text(v) if k == "mute_until" else v) for k, v in settings.items() if k != "sound"},
        **({"sound": sound} if sound else {}),
    }


REACTION_FROM = {"off": None, "contacts": "ReactionNotificationsFromContacts", "all": "ReactionNotificationsFromAll"}


@action("set_reaction_notifications", needs=("account.SetReactionsNotifySettingsRequest",))
async def set_reaction_notifications(x: X, p: P) -> Any:
    current = await x.call(tl("account.GetReactionsNotifySettingsRequest")())

    def pick(key: str, now: Any) -> Any:
        value = p.str(key)
        if value is None:
            return now
        if value not in REACTION_FROM:
            raise TelegramActionError(f"{key} must be off, contacts or all")
        return tt(REACTION_FROM[value])() if REACTION_FROM[value] else None

    settings = tt("ReactionsNotifySettings")(
        sound=current.sound,
        show_previews=current.show_previews,
        messages_notify_from=pick("messages", current.messages_notify_from),
        stories_notify_from=pick("stories", current.stories_notify_from),
        poll_votes_notify_from=getattr(current, "poll_votes_notify_from", None),
    )
    await x.write()
    await x.call(tl("account.SetReactionsNotifySettingsRequest")(settings=settings))
    return {"messages": p.str("messages"), "stories": p.str("stories")}


# --- organize: chat list ---------------------------------------------------------------------------------------------


@action("archive_chat")
async def archive_chat(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    folder_id = 0 if p.bool("unarchive") else 1
    await x.write()
    await x.call(
        tl("folders.EditPeerFoldersRequest")(
            folder_peers=[tt("InputFolderPeer")(peer=await x.input(entity), folder_id=folder_id)]
        )
    )
    return {"chat": chat_json(entity), "archived": folder_id == 1}


@action("pin_chat")
async def pin_chat(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    pinned = not p.bool("unpin")
    await x.write()
    await x.call(
        tl("messages.ToggleDialogPinRequest")(
            peer=tt("InputDialogPeer")(peer=await x.input(entity)), pinned=pinned or None
        )
    )
    return {"chat": chat_json(entity), "pinned": pinned}


@action("muted_chats")
async def muted_chats(x: X, p: P) -> Any:
    limit = x.limit(p, 50, cap=200)
    dialogs = [d for d in await visible_dialogs(x, refresh=True) if is_muted(d)]
    return {
        "chats": [chat_json(d.entity, unread=getattr(d, "unread_count", 0) or 0) for d in dialogs[:limit]],
        "total": len(dialogs),
    }


@action("inactive_chats")
async def inactive_chats(x: X, p: P) -> Any:
    result = await x.call(tl("channels.GetInactiveChannelsRequest")())
    dates = list(getattr(result, "dates", []) or [])
    out = []
    for i, chat in enumerate(getattr(result, "chats", []) or []):
        if not visible(x, chat):
            continue
        last = dates[i] if i < len(dates) else None
        when = iso(dt.datetime.fromtimestamp(last, dt.UTC)) if isinstance(last, int) else iso(last)
        out.append(chat_json(chat, last_active=when))
    return {"chats": out}


@action("saved_tags", needs=("messages.GetSavedReactionTagsRequest",))
async def saved_tags(x: X, p: P) -> Any:
    result = await x.call(tl("messages.GetSavedReactionTagsRequest")(hash=0))
    tags = []
    for tag in getattr(result, "tags", []) or []:
        r = tag.reaction
        tags.append(
            {
                "emoji": getattr(r, "emoticon", None),
                "custom_emoji_id": getattr(r, "document_id", None),
                "title": tag.title,
                "count": tag.count,
            }
        )
    return {"tags": tags}


@action("name_saved_tag", needs=("messages.UpdateSavedReactionTagRequest",))
async def name_saved_tag(x: X, p: P) -> Any:
    emoji = p.str("emoji", required=True) or ""
    title = p.str("title") or None
    await x.write()
    await x.call(
        tl("messages.UpdateSavedReactionTagRequest")(reaction=tt("ReactionEmoji")(emoticon=emoji), title=title)
    )
    return {"emoji": emoji, "title": title}


# --- organize: folders -----------------------------------------------------------------------------------------------


async def free_folder_id(x: X) -> int:
    used = {f.id for f in await folders(x)}
    for i in range(2, 256):
        if i not in used:
            return i
    raise TelegramActionError("No room for another folder.")


async def inputs(x: X, refs: list[Any]) -> list[Any]:
    out = []
    for ref in refs:
        out.append(await x.input(await x.chat(ref)))
    return out


FOLDER_FLAGS = ("contacts", "non_contacts", "groups", "channels", "bots")


@action("create_folder")
async def create_folder(x: X, p: P) -> Any:
    title = (p.str("title", required=True) or "").strip()
    if len(title) > 12:
        raise TelegramActionError("Folder titles are at most 12 characters.")
    include = await inputs(x, p.list("chats"))
    flags = {("broadcasts" if k == "channels" else k): True for k in FOLDER_FLAGS if p.bool(k)}
    if not include and not flags:
        raise TelegramActionError("A folder needs some chats or a chat type (contacts, groups, channels, bots…).")
    fid = await free_folder_id(x)
    folder = tt("DialogFilter")(
        id=fid,
        title=twe(title),
        pinned_peers=[],
        include_peers=include,
        exclude_peers=[],
        emoticon=p.str("emoji") or None,
        **flags,
    )
    await x.write()
    await x.call(tl("messages.UpdateDialogFilterRequest")(id=fid, filter=folder))
    return {"folder": {"id": fid, "title": title, "chats": len(include), "includes": sorted(flags)}}


def _without(peers: list[Any], drop: set[int]) -> list[Any]:
    from telethon import utils

    return [peer for peer in peers if utils.get_peer_id(peer) not in drop]


@action("edit_folder")
async def edit_folder(x: X, p: P) -> Any:
    from telethon import utils

    f = await find_folder(x, p.need("folder"))
    add = await inputs(x, p.list("add"))
    remove = {utils.get_peer_id(i) for i in await inputs(x, p.list("remove"))}
    title = p.str("title")
    if title is not None and len(title.strip()) > 12:
        raise TelegramActionError("Folder titles are at most 12 characters.")
    include = _without(list(f.include_peers), remove)
    have = {utils.get_peer_id(i) for i in include}
    include += [i for i in add if utils.get_peer_id(i) not in have]
    common = {
        "id": f.id,
        "title": twe(title.strip()) if title else f.title,
        "pinned_peers": _without(list(f.pinned_peers), remove),
        "include_peers": include,
        "emoticon": p.str("emoji") if "emoji" in p else getattr(f, "emoticon", None),
        "color": getattr(f, "color", None),
    }
    if type(f).__name__ == "DialogFilterChatlist":
        new = tt("DialogFilterChatlist")(has_my_invites=getattr(f, "has_my_invites", None), **common)
    else:
        exclude = list(f.exclude_peers) + [
            i
            for i in await inputs(x, p.list("remove"))
            if utils.get_peer_id(i) not in {utils.get_peer_id(e) for e in f.exclude_peers}
            and any(getattr(f, k, False) for k in ("contacts", "non_contacts", "groups", "broadcasts", "bots"))
        ]
        new = tt("DialogFilter")(
            exclude_peers=exclude,
            contacts=f.contacts,
            non_contacts=f.non_contacts,
            groups=f.groups,
            broadcasts=f.broadcasts,
            bots=f.bots,
            exclude_muted=f.exclude_muted,
            exclude_read=f.exclude_read,
            exclude_archived=f.exclude_archived,
            **common,
        )
    await x.write()
    await x.call(tl("messages.UpdateDialogFilterRequest")(id=f.id, filter=new))
    return {"folder": {"id": f.id, "title": text_of(new.title), "chats": len(include)}}


@action("delete_folder")
async def delete_folder(x: X, p: P) -> Any:
    f = await find_folder(x, p.need("folder"))
    await x.write()
    await x.call(tl("messages.UpdateDialogFilterRequest")(id=f.id))
    return {"deleted": {"id": f.id, "title": text_of(f.title)}}


@action("reorder_folders")
async def reorder_folders(x: X, p: P) -> Any:
    existing = await folders(x)
    order: list[int] = []
    for ref in p.list("order", required=True):
        f = await find_folder(x, ref)
        if f.id not in order:
            order.append(f.id)
    order += [f.id for f in existing if f.id not in order]
    await x.write()
    await x.call(tl("messages.UpdateDialogFiltersOrderRequest")(order=order))
    titles = {f.id: text_of(f.title) for f in existing}
    return {"order": [titles.get(i, str(i)) for i in order]}


@action("folder_tags", needs=("messages.ToggleDialogFilterTagsRequest",))
async def folder_tags(x: X, p: P) -> Any:
    on = p.bool("on", True)
    await x.write()
    await x.call(tl("messages.ToggleDialogFilterTagsRequest")(enabled=on))
    return {"folder_tags": on}


def _slug(link: str) -> str:
    text = link.strip().rstrip("/")
    for marker in ("addlist/", "slug="):
        if marker in text:
            return text.split(marker, 1)[1].split("?")[0].split("&")[0]
    if "/" not in text and ":" not in text:
        return text
    raise TelegramActionError("Not a shared folder link (t.me/addlist/…).")


@action("folder_links", needs=("chatlists.GetExportedInvitesRequest",))
async def folder_links(x: X, p: P) -> Any:
    f = await find_folder(x, p.need("folder"))
    result = await x.call(
        tl("chatlists.GetExportedInvitesRequest")(chatlist=tt("InputChatlistDialogFilter")(filter_id=f.id))
    )
    return {
        "folder": text_of(f.title),
        "links": [{"title": i.title, "url": i.url, "chats": len(i.peers)} for i in result.invites],
    }


@action("add_shared_folder", needs=("chatlists.JoinChatlistInviteRequest",))
async def add_shared_folder(x: X, p: P) -> Any:
    from telethon import utils

    slug = _slug(p.str("link", required=True) or "")
    result = await x.call(tl("chatlists.CheckChatlistInviteRequest")(slug=slug))
    entities = by_peer(result)
    peers = getattr(result, "peers", None)
    if peers is None:
        peers = getattr(result, "missing_peers", []) or []
    allowed = []
    for peer in peers:
        entity = entities.get(utils.get_peer_id(peer))
        if entity is not None and visible(x, entity):
            allowed.append(await x.input(entity))
    if not allowed:
        return {"joined": 0, "note": "The user already has every chat of that folder (or none may be joined)."}
    await x.write()
    await x.call(tl("chatlists.JoinChatlistInviteRequest")(slug=slug, peers=allowed))
    x.resolver.forget()
    return {"title": text_of(getattr(result, "title", "")), "joined": len(allowed)}


@action("share_folder", needs=("chatlists.ExportChatlistInviteRequest",))
async def share_folder(x: X, p: P) -> Any:
    f = await find_folder(x, p.need("folder"))
    peers = await inputs(x, p.list("chats")) if p.list("chats") else list(f.include_peers)
    if not peers:
        raise TelegramActionError("A shared folder link needs some chats in the folder.")
    await x.write()
    result = await x.call(
        tl("chatlists.ExportChatlistInviteRequest")(
            chatlist=tt("InputChatlistDialogFilter")(filter_id=f.id), title=p.str("title") or "", peers=peers
        )
    )
    invite = result.invite
    return {"folder": text_of(f.title), "url": invite.url, "chats": len(invite.peers)}


@action("revoke_folder_link", needs=("chatlists.DeleteExportedInviteRequest",))
async def revoke_folder_link(x: X, p: P) -> Any:
    f = await find_folder(x, p.need("folder"))
    slug = _slug(p.str("link", required=True) or "")
    await x.write()
    await x.call(
        tl("chatlists.DeleteExportedInviteRequest")(chatlist=tt("InputChatlistDialogFilter")(filter_id=f.id), slug=slug)
    )
    return {"folder": text_of(f.title), "revoked": slug}


# --- organize: history and chat removal ------------------------------------------------------------------------------


async def _delete_history(x: X, entity: Any, *, just_clear: bool, revoke: bool) -> None:
    peer = await x.input(entity)
    for _ in range(50):
        result = await x.call(
            tl("messages.DeleteHistoryRequest")(
                peer=peer, max_id=0, just_clear=just_clear or None, revoke=revoke or None
            )
        )
        if not getattr(result, "offset", 0):
            return


@action("clear_history")
async def clear_history(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    everyone = p.bool("for_everyone")
    await x.write()
    if type(entity).__name__ == "Channel":
        latest = await x.run(lambda: x.client.get_messages(entity, limit=1))
        max_id = latest[0].id if latest else 0
        await x.call(
            tl("channels.DeleteHistoryRequest")(
                channel=await input_channel(x, entity), max_id=max_id, for_everyone=everyone or None
            )
        )
    else:
        await _delete_history(x, entity, just_clear=True, revoke=everyone)
    return {"chat": chat_json(entity), "cleared": True, "for_everyone": everyone}


@action("delete_chat")
async def delete_chat(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    everyone = p.bool("for_everyone")
    kind = type(entity).__name__
    await x.write()
    if kind == "Channel" and everyone and getattr(entity, "creator", False):
        await x.call(tl("channels.DeleteChannelRequest")(channel=await input_channel(x, entity)))
        done = "deleted for everyone"
    elif kind == "Chat" and everyone and getattr(entity, "creator", False):
        await x.call(tl("messages.DeleteChatRequest")(chat_id=entity.id))
        done = "deleted for everyone"
    elif kind == "User":
        await _delete_history(x, entity, just_clear=False, revoke=everyone)
        done = "deleted" + (" for both sides" if everyone else "")
    else:
        await x.run(lambda: x.client.delete_dialog(entity, revoke=everyone))
        done = "left and removed from the chat list"
    x.resolver.forget()
    return {"chat": chat_json(entity), "result": done}


@action("auto_delete")
async def auto_delete(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    period = p.int("period", required=True, lo=0) or 0
    await x.write()
    await x.call(tl("messages.SetHistoryTTLRequest")(peer=await x.input(entity), period=period))
    return {"chat": chat_json(entity), "auto_delete_seconds": period}


@action("default_auto_delete")
async def default_auto_delete(x: X, p: P) -> Any:
    if "period" in p:
        period = p.int("period", lo=0) or 0
        await x.write()
        await x.call(tl("messages.SetDefaultHistoryTTLRequest")(period=period))
        return {"default_auto_delete_seconds": period, "changed": True}
    result = await x.call(tl("messages.GetDefaultHistoryTTLRequest")())
    return {"default_auto_delete_seconds": getattr(result, "period", 0)}


@action("chat_translation", needs=("messages.TogglePeerTranslationsRequest",))
async def chat_translation(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    on = p.bool("on", True)
    await x.write()
    await x.call(tl("messages.TogglePeerTranslationsRequest")(peer=await x.input(entity), disabled=(not on) or None))
    return {"chat": chat_json(entity), "translation_bar": on}


@action("dismiss_chat_bar")
async def dismiss_chat_bar(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    await x.write()
    await x.call(tl("messages.HidePeerSettingsBarRequest")(peer=await x.input(entity)))
    return {"chat": chat_json(entity), "dismissed": True}


@action("hide_ads", needs=("account.ToggleSponsoredMessagesRequest",))
async def hide_ads(x: X, p: P) -> Any:
    on = p.bool("on", True)
    await x.write()
    await x.call(tl("account.ToggleSponsoredMessagesRequest")(enabled=not on))
    return {"ads_hidden": on}


ARCHIVE_KEYS = {
    "keep_unmuted": "keep_archived_unmuted",
    "keep_folders": "keep_archived_folders",
    "archive_new": "archive_and_mute_new_noncontact_peers",
}


@action("archive_settings")
async def archive_settings(x: X, p: P) -> Any:
    current = await x.call(tl("account.GetGlobalPrivacySettingsRequest")())
    changes = {tl_key: p.bool(key) for key, tl_key in ARCHIVE_KEYS.items() if key in p}
    if changes:
        fields = (
            "archive_and_mute_new_noncontact_peers",
            "keep_archived_unmuted",
            "keep_archived_folders",
            "hide_read_marks",
            "new_noncontact_peers_require_premium",
            "display_gifts_button",
            "noncontact_peers_paid_stars",
            "disallowed_gifts",
        )
        settings = {k: getattr(current, k, None) for k in fields}
        settings.update(changes)
        await x.write()
        current = await x.call(
            tl("account.SetGlobalPrivacySettingsRequest")(settings=tt("GlobalPrivacySettings")(**settings))
        )
    return {key: bool(getattr(current, tl_key, False)) for key, tl_key in ARCHIVE_KEYS.items()}


# --- messages: details -----------------------------------------------------------------------------------------------


@action("payment_receipt")
async def payment_receipt(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    r = await x.call(
        tl("payments.GetPaymentReceiptRequest")(peer=await x.input(entity), msg_id=p.int("message_id", required=True))
    )
    return {
        "title": getattr(r, "title", None),
        "description": getattr(r, "description", None),
        "date": iso(getattr(r, "date", None)),
        "currency": getattr(r, "currency", None),
        "total_amount": getattr(r, "total_amount", None),
        "tip_amount": getattr(r, "tip_amount", None),
        "note": "Amounts are in the currency's smallest unit (cents); XTR = Stars.",
        "paid_with": getattr(r, "credentials_title", None),
    }


@action("transcribe_voice", needs=("messages.TranscribeAudioRequest",))
async def transcribe_voice(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    r = await x.call(tl("messages.TranscribeAudioRequest")(peer=await x.input(entity), msg_id=mid))
    out: dict[str, Any] = {"chat": chat_json(entity), "message_id": mid, "text": r.text, "pending": bool(r.pending)}
    if r.pending:
        out["note"] = "Telegram is still transcribing; ask again in a few seconds for the full text."
    if getattr(r, "trial_remains_num", None) is not None:
        out["free_transcriptions_left"] = r.trial_remains_num
    return out


@action("summarize_message", needs=("messages.SummarizeTextRequest",))
async def summarize_message(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    r = await x.call(
        tl("messages.SummarizeTextRequest")(peer=await x.input(entity), id=mid, to_lang=p.str("to") or None)
    )
    return {"chat": chat_json(entity), "message_id": mid, "summary": text_of(r)}


@action("translate", needs=("messages.TranslateTextRequest",))
async def translate(x: X, p: P) -> Any:
    to = (p.str("to", required=True) or "").strip().lower()
    if "text" in p:
        r = await x.call(tl("messages.TranslateTextRequest")(to_lang=to, text=[twe(p.str("text") or "")]))
        return {"to": to, "text": text_of(r.result[0]) if r.result else ""}
    if "chat" not in p or not p.ints("message_ids"):
        raise TelegramActionError("translate: give text, or chat and message_ids")
    entity = await x.chat(p.get("chat"))
    ids = p.ints("message_ids")[:20]
    r = await x.call(tl("messages.TranslateTextRequest")(to_lang=to, peer=await x.input(entity), id=ids))
    return {
        "to": to,
        "chat": chat_json(entity),
        "messages": [{"id": i, "text": text_of(t)} for i, t in zip(ids, r.result, strict=False)],
    }


@action("message_counts")
async def message_counts(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    by = p.str("by", "type") or "type"
    total = await x.run(lambda: x.client.get_messages(entity, limit=0))
    out: dict[str, Any] = {"chat": chat_json(entity), "total": getattr(total, "total", None)}
    if by == "type":
        names = list(COUNT_FILTERS)
        r = await x.call(
            tl("messages.GetSearchCountersRequest")(
                peer=await x.input(entity), filters=[tt(COUNT_FILTERS[n])() for n in names]
            )
        )
        out["by_type"] = {n: c.count for n, c in zip(names, r, strict=False)}
        return out
    sample = await x.run(lambda: x.client.get_messages(entity, limit=500))
    counter: collections.Counter[str] = collections.Counter()
    for m in sample:
        if by == "sender":
            counter["You" if m.out else display_name(getattr(m, "sender", None)) or str(m.sender_id)] += 1
        else:
            counter[m.date.astimezone().date().isoformat() if m.date else "?"] += 1
    out["by_" + ("sender" if by == "sender" else "date")] = dict(counter.most_common(50))
    out["sample"] = len(sample)
    out["note"] = f"Counted over the latest {len(sample)} messages."
    return out


@action("message_link")
async def message_link(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    if type(entity).__name__ != "Channel":
        raise TelegramActionError("Only channels and supergroups have message links.")
    r = await x.call(
        tl("channels.ExportMessageLinkRequest")(
            channel=await input_channel(x, entity), id=mid, thread=p.bool("thread") or None
        )
    )
    return {"chat": chat_json(entity), "message_id": mid, "link": r.link}


@action("read_receipts")
async def read_receipts(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    r = await x.call(tl("messages.GetMessageReadParticipantsRequest")(peer=await x.input(entity), msg_id=mid))
    readers = list(r or [])
    users: dict[int, Any] = {}
    if readers:
        found = await x.run(lambda: x.client.get_entity([i.user_id for i in readers]))
        users = {u.id: u for u in (found if isinstance(found, list) else [found])}
    return {
        "chat": chat_json(entity),
        "message_id": mid,
        "read_by": [
            {"user": display_name(users.get(i.user_id)) or str(i.user_id), "user_id": i.user_id, "date": iso(i.date)}
            for i in readers
        ],
    }


@action("reaction_list")
async def reaction_list(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    emoji = p.str("emoji")
    r = await x.call(
        tl("messages.GetMessageReactionsListRequest")(
            peer=await x.input(entity),
            id=mid,
            limit=p.int("limit", 50, lo=1, hi=100) or 50,
            reaction=tt("ReactionEmoji")(emoticon=emoji) if emoji else None,
        )
    )
    entities = by_peer(r)
    return {
        "chat": chat_json(entity),
        "message_id": mid,
        "count": r.count,
        "reactions": [
            {
                "from": name_of(i.peer_id, entities),
                "emoji": getattr(i.reaction, "emoticon", "custom"),
                "date": iso(i.date),
            }
            for i in r.reactions
        ],
    }


@action("scheduled_messages")
async def scheduled_messages(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    r = await x.call(tl("messages.GetScheduledHistoryRequest")(peer=await x.input(entity), hash=0))
    msgs = [m for m in getattr(r, "messages", []) or [] if type(m).__name__ == "Message"]
    return {
        "chat": chat_json(entity),
        "scheduled": [{**message_json(m, chat=entity), "send_at": iso(m.date)} for m in msgs],
    }


@action("live_locations")
async def live_locations(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    r = await x.call(
        tl("messages.GetRecentLocationsRequest")(
            peer=await x.input(entity), limit=p.int("limit", 20, lo=1, hi=100) or 20, hash=0
        )
    )
    entities = by_peer(r)
    out = []
    for m in getattr(r, "messages", []) or []:
        geo = getattr(getattr(m, "media", None), "geo", None)
        if geo is None or not hasattr(geo, "lat"):
            continue
        out.append(
            {
                "id": m.id,
                "from": "You" if m.out else name_of(m.from_id or m.peer_id, entities),
                "date": iso(m.date),
                "latitude": geo.lat,
                "longitude": geo.long,
                "period_seconds": getattr(m.media, "period", None),
            }
        )
    return {"chat": chat_json(entity), "locations": out}


@action("poll_voters")
async def poll_voters(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    _msg, poll = await poll_of(x, entity, mid)
    option = p.int("option")
    r = await x.call(
        tl("messages.GetPollVotesRequest")(
            peer=await x.input(entity),
            id=mid,
            limit=p.int("limit", 50, lo=1, hi=100) or 50,
            option=option_bytes(poll, option) if option is not None else None,
        )
    )
    options = {a.option: i for i, a in enumerate(poll.answers)}
    entities = by_peer(r)
    votes = []
    for v in r.votes:
        chosen = [options.get(o) for o in getattr(v, "options", None) or [getattr(v, "option", None)] if o is not None]
        votes.append({"from": name_of(v.peer, entities), "options": chosen, "date": iso(getattr(v, "date", None))})
    return {
        "chat": chat_json(entity),
        "message_id": mid,
        "question": text_of(poll.question),
        "options": [text_of(a.text) for a in poll.answers],
        "count": r.count,
        "votes": votes,
    }


@action("unread_mentions")
async def unread_mentions(x: X, p: P) -> Any:
    limit = p.int("limit", 20, lo=1, hi=max(1, x.max_messages)) or 20
    if "chat" in p:
        entity = await x.chat(p.get("chat"))
        r = await x.call(
            tl("messages.GetUnreadMentionsRequest")(
                peer=await x.input(entity), offset_id=0, add_offset=0, limit=limit, max_id=0, min_id=0
            )
        )
        return {
            "chat": chat_json(entity),
            "messages": [
                message_json(m, chat=entity) for m in getattr(r, "messages", []) or [] if type(m).__name__ == "Message"
            ],
        }
    dialogs = [
        d
        for d in await visible_dialogs(x, refresh=True)
        if (getattr(d, "unread_mentions_count", 0) or 0) > 0
        or (getattr(getattr(d, "dialog", None), "unread_reactions_count", 0) or 0) > 0
    ]
    return {
        "chats": [
            chat_json(
                d.entity,
                mentions=getattr(d, "unread_mentions_count", 0) or 0,
                reactions=getattr(getattr(d, "dialog", None), "unread_reactions_count", 0) or 0,
            )
            for d in dialogs[:limit]
        ]
    }


# --- writing: rich messages ------------------------------------------------------------------------------------------


@action("manage_scheduled")
async def manage_scheduled(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    ids = p.ints("message_ids", required=True)
    what = p.str("action", required=True)
    if what not in ("send_now", "cancel"):
        raise TelegramActionError("action must be send_now or cancel")
    name = "messages.SendScheduledMessagesRequest" if what == "send_now" else "messages.DeleteScheduledMessagesRequest"
    await x.write()
    await x.call(tl(name)(peer=await x.input(entity), id=ids))
    return {"chat": chat_json(entity), "message_ids": ids, "done": what}


@action("send_poll")
async def send_poll(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    question = p.str("question", required=True) or ""
    options = [str(o) for o in p.list("options", required=True)]
    if not 2 <= len(options) <= 12:
        raise TelegramActionError("A poll needs 2 to 12 options.")
    quiz = p.int("quiz_answer")
    if quiz is not None and not 0 <= quiz < len(options):
        raise TelegramActionError("quiz_answer must be the index of one option.")
    poll = tt("Poll")(
        id=random_id(),
        question=twe(question),
        hash=0,
        answers=[tt("PollAnswer")(text=twe(o), option=bytes([i])) for i, o in enumerate(options)],
        quiz=quiz is not None or None,
        multiple_choice=p.bool("multiple") or None,
        public_voters=(not p.bool("anonymous", True)) or None,
    )
    media = tt("InputMediaPoll")(poll=poll, correct_answers=[quiz] if quiz is not None else None)
    out = await send_media(x, entity, media, p)
    out["question"] = question
    return out


@action("vote_poll")
async def vote_poll(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    _msg, poll = await poll_of(x, entity, mid)
    chosen = [option_bytes(poll, i) for i in p.ints("options")]
    await x.write()
    await x.call(tl("messages.SendVoteRequest")(peer=await x.input(entity), msg_id=mid, options=chosen))
    return {"chat": chat_json(entity), "message_id": mid, "voted": p.ints("options") or "retracted"}


@action("close_poll")
async def close_poll(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    _msg, poll = await poll_of(x, entity, mid)
    closed = tt("Poll")(
        id=poll.id,
        question=poll.question,
        answers=list(poll.answers),
        hash=0,
        closed=True,
        quiz=poll.quiz,
        multiple_choice=poll.multiple_choice,
        public_voters=poll.public_voters,
    )
    await x.write()
    await x.call(
        tl("messages.EditMessageRequest")(peer=await x.input(entity), id=mid, media=tt("InputMediaPoll")(poll=closed))
    )
    return {"chat": chat_json(entity), "message_id": mid, "closed": True}


@action("poll_option", needs=("messages.AddPollAnswerRequest", "messages.DeletePollAnswerRequest"))
async def poll_option(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    _msg, poll = await poll_of(x, entity, mid)
    peer = await x.input(entity)
    if "add" in p:
        used = {a.option for a in poll.answers}
        option = next(bytes([i]) for i in range(256) if bytes([i]) not in used)
        await x.write()
        await x.call(
            tl("messages.AddPollAnswerRequest")(
                peer=peer, msg_id=mid, answer=tt("PollAnswer")(text=twe(p.str("add") or ""), option=option)
            )
        )
        return {"chat": chat_json(entity), "message_id": mid, "added": p.str("add")}
    if p.int("remove") is None:
        raise TelegramActionError("poll_option: give add (text) or remove (option index)")
    option = option_bytes(poll, p.int("remove") or 0)
    await x.write()
    await x.call(tl("messages.DeletePollAnswerRequest")(peer=peer, msg_id=mid, option=option))
    return {"chat": chat_json(entity), "message_id": mid, "removed": p.int("remove")}


@action("send_checklist", needs=("messages.ToggleTodoCompletedRequest",))
async def send_checklist(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    items = [str(i) for i in p.list("items", required=True)]
    if not 1 <= len(items) <= 30:
        raise TelegramActionError("A checklist has 1 to 30 items.")
    todo = tt("TodoList")(
        title=twe(p.str("title", required=True) or ""),
        list=[tt("TodoItem")(id=i + 1, title=twe(t)) for i, t in enumerate(items)],
    )
    out = await send_media(x, entity, tt("InputMediaTodo")(todo=todo), p)
    out["items"] = {i + 1: t for i, t in enumerate(items)}
    return out


@action("update_checklist", needs=("messages.ToggleTodoCompletedRequest", "messages.AppendTodoListRequest"))
async def update_checklist(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    peer = await x.input(entity)
    done, undone, add = p.ints("done"), p.ints("undone"), [str(a) for a in p.list("add")]
    if not (done or undone or add):
        raise TelegramActionError("update_checklist: give done, undone or add")
    if done or undone:
        await x.write()
        await x.call(
            tl("messages.ToggleTodoCompletedRequest")(peer=peer, msg_id=mid, completed=done, incompleted=undone)
        )
    if add:
        msg = await x.message(entity, mid)
        todo = getattr(getattr(msg, "media", None), "todo", None)
        if todo is None:
            raise TelegramActionError(f"Message {mid} isn't a checklist.")
        start = max([i.id for i in todo.list] or [0]) + 1
        await x.write()
        await x.call(
            tl("messages.AppendTodoListRequest")(
                peer=peer, msg_id=mid, list=[tt("TodoItem")(id=start + i, title=twe(t)) for i, t in enumerate(add)]
            )
        )
    return {"chat": chat_json(entity), "message_id": mid, "done": done, "undone": undone, "added": add}


def geo(p: P) -> Any:
    lat, lon = p.float("latitude", required=True), p.float("longitude", required=True)
    if not (-90 <= (lat or 0) <= 90 and -180 <= (lon or 0) <= 180):
        raise TelegramActionError("latitude must be -90..90 and longitude -180..180")
    return tt("InputGeoPoint")(lat=lat, long=lon)


@action("send_location")
async def send_location(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    point = geo(p)
    if "title" in p:
        media = tt("InputMediaVenue")(
            geo_point=point,
            title=p.str("title") or "",
            address=p.str("address") or "",
            provider="",
            venue_id="",
            venue_type="",
        )
    else:
        media = tt("InputMediaGeoPoint")(geo_point=point)
    return await send_media(x, entity, media, p)


@action("share_live_location")
async def share_live_location(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    minutes = p.int("minutes", required=True, lo=15) or 15
    period = 0x7FFFFFFF if minutes >= 60 * 24 * 365 else minutes * 60
    out = await send_media(x, entity, tt("InputMediaGeoLive")(geo_point=geo(p), period=period), p)
    out["minutes"] = minutes
    out["note"] = (
        "This shares a fixed point for that time; Dictator doesn't move it, so tell the user to update it "
        "from Telegram if they move."
    )
    return out


@action("send_sticker")
async def send_sticker(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    emoji = p.str("emoji", required=True) or ""
    found = await x.call(tl("messages.GetStickersRequest")(emoticon=emoji, hash=0))
    stickers = list(getattr(found, "stickers", []) or [])
    if not stickers:
        raise TelegramActionError(f"No sticker for {emoji} in the user's sticker sets.")
    kwargs: dict[str, Any] = {}
    if p.int("reply_to") or p.int("topic"):
        kwargs["reply_to"] = p.int("reply_to") or p.int("topic")
    await x.write()
    msg = await x.run(lambda: x.client.send_file(entity, stickers[0], **kwargs))
    return {"chat": chat_json(entity), "message_id": getattr(msg, "id", None), "emoji": emoji}


def utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


@action("send_custom_emoji")
async def send_custom_emoji(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    emoji = p.str("emoji", required=True) or ""
    prefix = (p.str("text") or "").rstrip()
    prefix = prefix + " " if prefix else ""
    entities = [
        tt("MessageEntityCustomEmoji")(
            offset=utf16_len(prefix), length=utf16_len(emoji), document_id=p.int("document_id", required=True)
        )
    ]
    await x.write()
    msg = await x.run(lambda: x.client.send_message(entity, prefix + emoji, formatting_entities=entities))
    return {"chat": chat_json(entity), "message_id": getattr(msg, "id", None)}


@action("send_dice")
async def send_dice(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    emoji = p.str("emoji", "🎲") or "🎲"
    return await send_media(x, entity, tt("InputMediaDice")(emoticon=emoji), p)


@action("send_contact")
async def send_contact(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    phone, first, last = p.str("phone") or "", p.str("first_name") or "", p.str("last_name") or ""
    if "user" in p:
        person = await x.user(p.get("user"))
        phone = phone or (("+" + person.phone) if getattr(person, "phone", None) else "")
        first = first or person.first_name or ""
        last = last or person.last_name or ""
    if not phone or not first:
        raise TelegramActionError("send_contact needs a contact whose phone the user can see, or phone and first_name.")
    media = tt("InputMediaContact")(phone_number=phone, first_name=first, last_name=last, vcard="")
    return await send_media(x, entity, media, p)


@action("send_as", needs=("channels.GetSendAsRequest", "messages.SaveDefaultSendAsRequest"))
async def send_as(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    peer = await x.input(entity)
    if "as" not in p:
        r = await x.call(tl("channels.GetSendAsRequest")(peer=peer))
        entities = by_peer(r)
        return {
            "chat": chat_json(entity),
            "choices": [
                {"name": name_of(s.peer, entities), "premium_required": bool(s.premium_required)} for s in r.peers
            ],
        }
    who = await x.chat(p.get("as"))
    await x.write()
    await x.call(tl("messages.SaveDefaultSendAsRequest")(peer=peer, send_as=await x.input(who)))
    return {"chat": chat_json(entity), "send_as": chat_json(who)}


@action("fact_check", needs=("messages.EditFactCheckRequest", "messages.DeleteFactCheckRequest"))
async def fact_check(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    mid = p.int("message_id", required=True)
    peer = await x.input(entity)
    text = p.str("text")
    await x.write()
    if text:
        await x.call(tl("messages.EditFactCheckRequest")(peer=peer, msg_id=mid, text=twe(text)))
    else:
        await x.call(tl("messages.DeleteFactCheckRequest")(peer=peer, msg_id=mid))
    return {"chat": chat_json(entity), "message_id": mid, "fact_check": text or None}


# --- storage: chat look, languages, version --------------------------------------------------------------------------


@action("chat_themes")
async def chat_themes(x: X, p: P) -> Any:
    r = await x.call(tl("account.GetChatThemesRequest")(hash=0))
    themes = []
    for t in getattr(r, "themes", []) or []:
        name = getattr(t, "emoticon", None) or getattr(t, "slug", None) or getattr(t, "title", None)
        if name:
            themes.append(name)
    return {"themes": themes, "note": "Use the emoji with set_chat_theme."}


@action("set_chat_theme")
async def set_chat_theme(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    emoticon = p.str("emoticon")
    theme = tt("InputChatTheme")(emoticon=emoticon) if emoticon else tt("InputChatThemeEmpty")()
    await x.write()
    await x.call(tl("messages.SetChatThemeRequest")(peer=await x.input(entity), theme=theme))
    return {"chat": chat_json(entity), "theme": emoticon or None}


@action("wallpapers")
async def wallpapers(x: X, p: P) -> Any:
    r = await x.call(tl("account.GetWallPapersRequest")(hash=0))
    out = []
    for w in getattr(r, "wallpapers", []) or []:
        slug = getattr(w, "slug", None)
        if slug:
            out.append(
                {"slug": slug, "dark": bool(getattr(w, "dark", False)), "pattern": bool(getattr(w, "pattern", False))}
            )
    return {"wallpapers": out[:60]}


@action("set_chat_wallpaper")
async def set_chat_wallpaper(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    slug = p.str("slug")
    wallpaper = tt("InputWallPaperSlug")(slug=slug) if slug else tt("InputWallPaperNoFile")(id=0)
    await x.write()
    await x.call(
        tl("messages.SetChatWallPaperRequest")(
            peer=await x.input(entity), wallpaper=wallpaper, for_both=p.bool("for_both") or None
        )
    )
    return {"chat": chat_json(entity), "wallpaper": slug or None}


@action("app_language")
async def app_language(x: X, p: P) -> Any:
    r = await x.call(tl("langpack.GetLanguagesRequest")(lang_pack="tdesktop"))
    return {
        "languages": [{"code": lang.lang_code, "name": lang.name, "native_name": lang.native_name} for lang in r or []],
        "note": "Telegram Desktop's language is changed in its own Settings › Language.",
    }


@action("app_version")
async def app_version(x: X, p: P) -> Any:
    import telethon
    from telethon.tl.alltlobjects import LAYER

    try:
        from .. import __version__ as version  # type: ignore[attr-defined]
    except ImportError:
        version = None
    if not version:
        try:
            from importlib.metadata import version as dist_version

            version = dist_version("dictator-win")
        except (ImportError, ValueError, LookupError):
            version = "unknown"
    return {"app": "Dictator for Windows", "version": version, "telethon": telethon.__version__, "layer": LAYER}
