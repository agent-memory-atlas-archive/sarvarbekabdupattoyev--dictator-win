"""Actions: your account, Telegram Business, files and stickers, news, bots, stories, mini apps (study 03 §3.3,
§3.6-3.8, §3.10).

Left out on purpose (study 03 §3.12): ending sessions, passwords and 2-step settings (account_checkup reports yes/no
facts only, never the hint, an email or a code), payments and anything that spends Stars, applying gift codes,
connecting a Business chatbot (disconnecting is covered).
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import html
import io
import json
import mimetypes
import os
from typing import Any

from ..contracts import TelegramActionError
from .actions_core import person_json, sent_json, visible
from .executor import (
    NOT_ON_WINDOWS,
    P,
    X,
    action,
    chat_json,
    display_name,
    entity_kind,
    iso,
    message_json,
    peer_id,
    tl,
    tl_has,
    to_plain,
    tt,
    unavailable,
)

# --- helpers ----------------------------------------------------------------------------------------------------------


def by_id(*groups: Any) -> dict[int, Any]:
    """Map peer ids (both the raw id and the bot-API id) to users/chats from a TL result."""
    out: dict[int, Any] = {}
    for group in groups:
        for e in group or []:
            out[getattr(e, "id", 0)] = e
            pid = peer_id(e)
            if pid is not None:
                out[pid] = e
    return out


def peer_name(peer: Any, entities: dict[int, Any]) -> str | None:
    if peer is None:
        return None
    for attr in ("user_id", "channel_id", "chat_id"):
        value = getattr(peer, attr, None)
        if value is not None:
            e = entities.get(value)
            return display_name(e) if e is not None else str(value)
    return None


def stars(amount: Any) -> float | int | None:
    if amount is None:
        return None
    if isinstance(amount, (int, float)):
        return amount
    whole = getattr(amount, "amount", 0) or 0
    nanos = getattr(amount, "nanos", 0) or 0
    return whole + nanos / 1e9 if nanos else whole


def json_value(value: Any) -> Any:
    """help.AppConfig's JSONValue tree as plain Python."""
    name = type(value).__name__
    if name == "JsonObject":
        return {kv.key: json_value(kv.value) for kv in value.value}
    if name == "JsonArray":
        return [json_value(v) for v in value.value]
    if name in ("JsonString", "JsonNumber", "JsonBool"):
        return value.value
    return None


def markdown(text: str) -> tuple[str, list[Any] | None]:
    from telethon.extensions import markdown as md

    plain, entities = md.parse(text or "")
    return plain, entities or None


def random_ids(n: int) -> list[int]:
    return [int.from_bytes(os.urandom(8), "big", signed=True) for _ in range(n)]


async def self_peer() -> Any:
    return tt("InputPeerSelf")()


async def upload_media(x: X, data: bytes, name: str) -> Any:
    """InputMediaUploaded* for a story or sticker: a photo for images, a document (with attributes) otherwise."""
    from telethon import utils

    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    uploaded = await x.run(lambda: x.client.upload_file(data, file_name=name))
    if mime in ("image/jpeg", "image/png") and "sticker" not in name.lower():
        return tt("InputMediaUploadedPhoto")(file=uploaded)
    buf = io.BytesIO(data)
    buf.name = name
    try:
        attributes, mime = utils.get_attributes(buf, mime_type=mime)
    except Exception:  # noqa: BLE001  (hachoir can't parse every file; a plain document still works)
        attributes = [tt("DocumentAttributeFilename")(file_name=name)]
    return tt("InputMediaUploadedDocument")(file=uploaded, mime_type=mime, attributes=attributes)


def story_json(item: Any) -> dict[str, Any]:
    if type(item).__name__ != "StoryItem":
        return {"id": getattr(item, "id", None), "deleted": type(item).__name__ == "StoryItemDeleted"}
    out: dict[str, Any] = {
        "id": item.id,
        "date": iso(item.date),
        "expires": iso(item.expire_date),
        "caption": item.caption or "",
    }
    media = type(getattr(item, "media", None)).__name__
    out["media"] = {"MessageMediaPhoto": "photo", "MessageMediaDocument": "video"}.get(media, media)
    if item.pinned:
        out["on_profile"] = True
    if item.close_friends:
        out["audience"] = "close_friends"
    elif item.contacts:
        out["audience"] = "contacts"
    elif item.selected_contacts:
        out["audience"] = "selected"
    elif item.public:
        out["audience"] = "everyone"
    views = getattr(item, "views", None)
    if views is not None:
        out["views"] = views.views_count
        if getattr(views, "reactions_count", None):
            out["reactions"] = views.reactions_count
    return out


def set_json(s: Any) -> dict[str, Any]:
    inner = getattr(s, "set", s)
    return {
        "id": inner.id,
        "title": inner.title,
        "short_name": inner.short_name,
        "count": inner.count,
        "emojis": bool(getattr(inner, "emojis", False)),
        "archived": bool(getattr(inner, "archived", False)),
        "link": f"https://t.me/addstickers/{inner.short_name}",
    }


def set_name(raw: str) -> str:
    text = raw.strip().rstrip("/")
    for prefix in ("addstickers/", "addemoji/"):
        if prefix in text:
            text = text.split(prefix, 1)[1]
    return text.split("?")[0].strip()


def require_any(p: P, *keys: str) -> None:
    if not any(k in p for k in keys):
        raise TelegramActionError(f"{p.action}: give at least one of {', '.join(keys)}")


# --- account ----------------------------------------------------------------------------------------------------------


@action("update_profile")
async def update_profile(x: X, p: P) -> Any:
    require_any(p, "first_name", "last_name", "bio")
    if "bio" in p and len(p.str("bio") or "") > 140:
        raise TelegramActionError("The bio is limited to 70 characters (140 with Premium).")
    await x.write()
    me = await x.call(
        tl("account.UpdateProfileRequest")(
            first_name=p.str("first_name"), last_name=p.str("last_name"), about=p.str("bio")
        )
    )
    return {"updated": [k for k in ("first_name", "last_name", "bio") if k in p], "name": display_name(me)}


@action("set_emoji_status")
async def set_emoji_status(x: X, p: P) -> Any:
    doc = p.int("document_id")
    status = tt("EmojiStatus")(document_id=doc, until=p.date("until")) if doc else tt("EmojiStatusEmpty")()
    await x.write()
    await x.call(tl("account.UpdateEmojiStatusRequest")(emoji_status=status))
    return {"emoji_status": doc or None, "until": iso(p.date("until"))}


@action("premium_limits")
async def premium_limits(x: X, p: P) -> Any:
    result = await x.call(tl("help.GetAppConfigRequest")(hash=0))
    config = json_value(getattr(result, "config", None)) or {}
    limits: dict[str, dict[str, Any]] = {}
    for key, value in config.items() if isinstance(config, dict) else ():
        for suffix, tier in (("_limit_default", "free"), ("_limit_premium", "premium")):
            if key.endswith(suffix):
                limits.setdefault(key[: -len(suffix)], {})[tier] = value
    me = await x.run(lambda: x.client.get_me())
    return {"premium": bool(getattr(me, "premium", False)), "limits": limits}


@action("stars_balance", needs=("payments.GetStarsStatusRequest",))
async def stars_balance(x: X, p: P) -> Any:
    result = await x.call(tl("payments.GetStarsStatusRequest")(peer=await self_peer()))
    return {"stars": stars(result.balance)}


def transaction_json(t: Any, entities: dict[int, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": t.id, "stars": stars(t.amount), "date": iso(t.date)}
    peer = getattr(t, "peer", None)
    inner = getattr(peer, "peer", None)
    out["with"] = (
        peer_name(inner, entities)
        if inner is not None
        else type(peer).__name__.removeprefix("StarsTransactionPeer").lower() or None
    )
    for key in ("title", "description"):
        if getattr(t, key, None):
            out[key] = getattr(t, key)
    flags = [
        k for k in ("refund", "pending", "failed", "gift", "reaction", "subscription_period") if getattr(t, k, None)
    ]
    if flags:
        out["kind"] = flags
    return out


async def transactions(x: X, p: P, cap: int) -> list[dict[str, Any]]:
    limit = p.int("limit", 50, lo=1, hi=cap) or 50
    out: list[dict[str, Any]] = []
    offset = ""
    while len(out) < limit:
        result = await x.call(
            tl("payments.GetStarsTransactionsRequest")(
                peer=await self_peer(),
                offset=offset,
                limit=min(100, limit - len(out)),
                inbound=p.bool("inbound") or None,
                outbound=p.bool("outbound") or None,
            )
        )
        entities = by_id(result.users, result.chats)
        out += [transaction_json(t, entities) for t in result.history or []]
        offset = getattr(result, "next_offset", None) or ""
        if not offset or not result.history:
            break
    return out[:limit]


@action("stars_history", needs=("payments.GetStarsTransactionsRequest",))
async def stars_history(x: X, p: P) -> Any:
    return {"transactions": await transactions(x, p, 100)}


@action("export_stars_history", needs=("payments.GetStarsTransactionsRequest",))
async def export_stars_history(x: X, p: P) -> Any:
    rows = await transactions(x, p, 1000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "date", "stars", "with", "title", "description"])
    for r in rows:
        writer.writerow(
            [r["id"], r["date"], r["stars"], r.get("with") or "", r.get("title") or "", r.get("description") or ""]
        )
    data = buf.getvalue().encode("utf-8-sig")
    return {
        "name": "stars-history.csv",
        "mime": "text/csv",
        "count": len(rows),
        "bytes": len(data),
        "data": base64.b64encode(data).decode(),
    }


@action("stars_subscriptions", needs=("payments.GetStarsSubscriptionsRequest",))
async def stars_subscriptions(x: X, p: P) -> Any:
    result = await x.call(tl("payments.GetStarsSubscriptionsRequest")(peer=await self_peer(), offset=""))
    entities = by_id(result.users, result.chats)
    out = []
    for s in result.subscriptions or []:
        pricing = getattr(s, "pricing", None)
        out.append(
            {
                "id": s.id,
                "with": peer_name(s.peer, entities),
                "title": getattr(s, "title", None),
                "until": iso(s.until_date),
                "canceled": bool(s.canceled),
                "stars": getattr(pricing, "amount", None),
                "period_days": (getattr(pricing, "period", 0) or 0) // 86400 or None,
            }
        )
    return {"subscriptions": out, "balance": stars(result.balance)}


@action("giveaway_status", needs=("payments.GetGiveawayInfoRequest",))
async def giveaway_status(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    result = await x.call(
        tl("payments.GetGiveawayInfoRequest")(peer=await x.input(entity), msg_id=p.int("message_id", required=True))
    )
    return {"chat": chat_json(entity), "giveaway": to_plain(result)}


@action("gift_code_info", needs=("payments.CheckGiftCodeRequest",))
async def gift_code_info(x: X, p: P) -> Any:
    code = (p.str("code", required=True) or "").strip().rstrip("/").split("/")[-1]
    result = await x.call(tl("payments.CheckGiftCodeRequest")(slug=code))
    entities = by_id(result.users, result.chats)
    return {
        "code": code,
        "months": getattr(result, "months", None),
        "days": getattr(result, "days", None),
        "from": peer_name(result.from_id, entities),
        "date": iso(result.date),
        "used": result.used_date is not None,
        "used_date": iso(result.used_date),
        "via_giveaway": bool(result.via_giveaway),
        "note": "Only checked; Dictator never applies gift codes.",
    }


@action("account_checkup")
async def account_checkup(x: X, p: P) -> Any:
    pw = await x.call(tl("account.GetPasswordRequest")())
    sessions = await x.call(tl("account.GetAuthorizationsRequest")())
    # Facts only: never the hint, an email pattern or a code.
    return {
        "two_step_verification": bool(pw.has_password),
        "recovery_email": bool(pw.has_recovery),
        "login_email": bool(getattr(pw, "login_email_pattern", None)),
        "unconfirmed_email": bool(getattr(pw, "email_unconfirmed_pattern", None)),
        "password_reset_pending": getattr(pw, "pending_reset_date", None) is not None,
        "active_sessions": len(sessions.authorizations),
        "unconfirmed_sessions": sum(1 for a in sessions.authorizations if getattr(a, "unconfirmed", False)),
    }


@action("collectible_info", needs=("fragment.GetCollectibleInfoRequest",))
async def collectible_info(x: X, p: P) -> Any:
    require_any(p, "username", "phone")
    if "username" in p:
        item = tt("InputCollectibleUsername")(username=(p.str("username") or "").lstrip("@"))
    else:
        item = tt("InputCollectiblePhone")(phone=(p.str("phone") or "").lstrip("+"))
    result = await x.call(tl("fragment.GetCollectibleInfoRequest")(collectible=item))
    return {
        "purchased": iso(result.purchase_date),
        "currency": result.currency,
        "amount": result.amount,
        "crypto_currency": result.crypto_currency,
        "crypto_amount": result.crypto_amount,
        "url": result.url,
    }


def gift_json(g: Any, entities: dict[int, Any]) -> dict[str, Any]:
    gift = g.gift
    out: dict[str, Any] = {
        "date": iso(g.date),
        "from": peer_name(g.from_id, entities),
        "title": getattr(gift, "title", None) or type(gift).__name__,
        "stars": getattr(gift, "stars", None),
        "hidden": bool(g.unsaved),
        "pinned": bool(g.pinned_to_top),
    }
    if getattr(gift, "slug", None):
        out["gift"] = gift.slug
    elif g.msg_id:
        out["gift"] = str(g.msg_id)
    if g.message is not None:
        out["message"] = getattr(g.message, "text", None)
    return out


@action("profile_gifts", needs=("payments.GetSavedStarGiftsRequest",))
async def profile_gifts(x: X, p: P) -> Any:
    entity = await x.chat(p.get("user") or "me")
    result = await x.call(
        tl("payments.GetSavedStarGiftsRequest")(
            peer=await x.input(entity), offset="", limit=p.int("limit", 30, lo=1, hi=100)
        )
    )
    entities = by_id(result.users, result.chats)
    return {"chat": chat_json(entity), "count": result.count, "gifts": [gift_json(g, entities) for g in result.gifts]}


@action("arrange_profile_gift", needs=("payments.SaveStarGiftRequest", "payments.ToggleStarGiftsPinnedToTopRequest"))
async def arrange_profile_gift(x: X, p: P) -> Any:
    ref = (p.str("gift", required=True) or "").strip()
    gift = (
        tt("InputSavedStarGiftUser")(msg_id=int(ref))
        if ref.isdigit()
        else tt("InputSavedStarGiftSlug")(slug=ref.rstrip("/").split("/")[-1])
    )
    require_any(p, "pin", "hide")
    await x.write()
    done: dict[str, Any] = {"gift": ref}
    if "hide" in p:
        await x.call(tl("payments.SaveStarGiftRequest")(stargift=gift, unsave=p.bool("hide")))
        done["hidden"] = p.bool("hide")
    if "pin" in p:
        await x.call(
            tl("payments.ToggleStarGiftsPinnedToTopRequest")(
                peer=await self_peer(), stargift=[gift] if p.bool("pin") else []
            )
        )
        done["pinned"] = p.bool("pin")
    return done


@action("active_sessions")
async def active_sessions(x: X, p: P) -> Any:
    result = await x.call(tl("account.GetAuthorizationsRequest")())
    sessions = [
        {
            "device": a.device_model,
            "platform": a.platform,
            "system": a.system_version,
            "app": a.app_name,
            "app_version": a.app_version,
            "official_app": bool(a.official_app),
            "created": iso(a.date_created),
            "active": iso(a.date_active),
            "country": a.country,
            "region": a.region,
            "current": bool(a.current),
            "unconfirmed": bool(getattr(a, "unconfirmed", False)),
        }
        for a in result.authorizations
    ]
    return {
        "sessions": sessions,
        "auto_end_after_days": result.authorization_ttl_days,
        "note": "Read-only: Dictator never ends sessions. The user can do it in Telegram › Settings › Devices.",
    }


@action("web_sessions")
async def web_sessions(x: X, p: P) -> Any:
    result = await x.call(tl("account.GetWebAuthorizationsRequest")())
    entities = by_id(result.users)
    return {
        "sessions": [
            {
                "site": a.domain,
                "bot": display_name(entities.get(a.bot_id)),
                "browser": a.browser,
                "platform": a.platform,
                "created": iso(a.date_created),
                "active": iso(a.date_active),
                "region": a.region,
            }
            for a in result.authorizations
        ],
        "note": "Read-only: Dictator never ends sessions.",
    }


PRIVACY_KEYS = {
    "last_seen": "InputPrivacyKeyStatusTimestamp",
    "phone": "InputPrivacyKeyPhoneNumber",
    "photo": "InputPrivacyKeyProfilePhoto",
    "forwards": "InputPrivacyKeyForwards",
    "calls": "InputPrivacyKeyPhoneCall",
    "groups": "InputPrivacyKeyChatInvite",
    "bio": "InputPrivacyKeyAbout",
    "birthday": "InputPrivacyKeyBirthday",
    "voice": "InputPrivacyKeyVoiceMessages",
}


def privacy_key(name: str | None) -> Any:
    if name not in PRIVACY_KEYS:
        raise TelegramActionError(f"key must be one of {', '.join(PRIVACY_KEYS)}")
    return tt(PRIVACY_KEYS[name])()


def describe_rules(rules: list[Any], entities: dict[int, Any]) -> dict[str, Any]:
    value = "nobody"
    allow: list[str] = []
    disallow: list[str] = []
    for r in rules:
        name = type(r).__name__
        if name == "PrivacyValueAllowAll":
            value = "everybody"
        elif name == "PrivacyValueAllowContacts" and value != "everybody":
            value = "contacts"
        elif name in ("PrivacyValueAllowCloseFriends",):
            allow.append("close friends")
        elif name == "PrivacyValueAllowPremium":
            allow.append("Premium users")
        elif name == "PrivacyValueAllowBots":
            allow.append("bots")
        elif name == "PrivacyValueAllowUsers":
            allow += [display_name(entities.get(u)) or str(u) for u in r.users]
        elif name == "PrivacyValueDisallowUsers":
            disallow += [display_name(entities.get(u)) or str(u) for u in r.users]
        elif name == "PrivacyValueAllowChatParticipants":
            allow += [display_name(entities.get(c)) or str(c) for c in r.chats]
        elif name == "PrivacyValueDisallowChatParticipants":
            disallow += [display_name(entities.get(c)) or str(c) for c in r.chats]
    out: dict[str, Any] = {"value": value}
    if allow:
        out["always_allow"] = allow
    if disallow:
        out["never_allow"] = disallow
    return out


@action("privacy_settings")
async def privacy_settings(x: X, p: P) -> Any:
    keys = [p.str("key")] if "key" in p else list(PRIVACY_KEYS)
    out = {}
    for key in keys:
        result = await x.call(tl("account.GetPrivacyRequest")(key=privacy_key(key)))
        out[key] = describe_rules(result.rules, by_id(result.users, result.chats))
    return {"privacy": out}


@action("privacy_exceptions")
async def privacy_exceptions(x: X, p: P) -> Any:
    key = p.str("key", required=True)
    result = await x.call(tl("account.GetPrivacyRequest")(key=privacy_key(key)))
    described = describe_rules(result.rules, by_id(result.users, result.chats))
    return {
        "key": key,
        "always_allow": described.get("always_allow", []),
        "never_allow": described.get("never_allow", []),
    }


@action("set_privacy")
async def set_privacy(x: X, p: P) -> Any:
    key = privacy_key(p.str("key", required=True))
    value = p.str("value", required=True)
    rules: list[Any] = []
    allow = [await x.input(await x.user(u)) for u in p.list("allow_users")]
    disallow = [await x.input(await x.user(u)) for u in p.list("disallow_users")]
    if allow:
        rules.append(tt("InputPrivacyValueAllowUsers")(users=allow))
    if disallow:
        rules.append(tt("InputPrivacyValueDisallowUsers")(users=disallow))
    if value == "everybody":
        rules.append(tt("InputPrivacyValueAllowAll")())
    elif value == "contacts":
        rules.append(tt("InputPrivacyValueAllowContacts")())
        rules.append(tt("InputPrivacyValueDisallowAll")())
    elif value == "nobody":
        rules.append(tt("InputPrivacyValueDisallowAll")())
    else:
        raise TelegramActionError("value must be everybody, contacts or nobody")
    await x.write()
    result = await x.call(tl("account.SetPrivacyRequest")(key=key, rules=rules))
    return {"key": p.str("key"), **describe_rules(result.rules, by_id(result.users, result.chats))}


@action("set_username")
async def set_username(x: X, p: P) -> Any:
    username = (p.str("username") or "").lstrip("@").strip()
    await x.write()
    if "chat" in p:
        entity = await x.chat(p.get("chat"))
        if type(entity).__name__ != "Channel":
            raise TelegramActionError("Only channels and supergroups have public usernames.")
        await x.call(tl("channels.UpdateUsernameRequest")(channel=await x.input(entity), username=username))
        return {"chat": chat_json(entity), "username": ("@" + username) if username else None}
    await x.call(tl("account.UpdateUsernameRequest")(username=username))
    return {"username": ("@" + username) if username else None}


@action("usernames")
async def usernames(x: X, p: P) -> Any:
    entity = await x.chat(p.get("chat") or "me")
    names = [
        {"username": "@" + u.username, "active": bool(u.active), "editable": bool(u.editable)}
        for u in getattr(entity, "usernames", None) or []
    ]
    if not names and getattr(entity, "username", None):
        names = [{"username": "@" + entity.username, "active": True, "editable": True}]
    return {"chat": chat_json(entity), "usernames": names}


@action("name_color")
async def name_color(x: X, p: P) -> Any:
    require_any(p, "color", "background_emoji")
    await x.write()
    if "chat" in p:
        entity = await x.chat(p.get("chat"))
        await x.call(
            tl("channels.UpdateColorRequest")(
                channel=await x.input(entity),
                for_profile=p.bool("profile"),
                color=p.int("color"),
                background_emoji_id=p.int("background_emoji"),
            )
        )
        return {"chat": chat_json(entity), "color": p.int("color")}
    color = tt("PeerColor")(color=p.int("color"), background_emoji_id=p.int("background_emoji"))
    await x.call(tl("account.UpdateColorRequest")(for_profile=p.bool("profile"), color=color))
    return {"color": p.int("color"), "profile": p.bool("profile")}


PROFILE_TABS = {
    "posts": "ProfileTabPosts",
    "gifts": "ProfileTabGifts",
    "media": "ProfileTabMedia",
    "files": "ProfileTabFiles",
    "music": "ProfileTabMusic",
    "voice": "ProfileTabVoice",
    "links": "ProfileTabLinks",
    "gifs": "ProfileTabGifs",
}


@action("main_profile_tab", needs=("account.SetMainProfileTabRequest",))
async def main_profile_tab(x: X, p: P) -> Any:
    tab = (p.str("tab", required=True) or "").lower()
    if tab not in PROFILE_TABS:
        raise TelegramActionError(f"tab must be one of {', '.join(PROFILE_TABS)}")
    await x.write()
    await x.call(tl("account.SetMainProfileTabRequest")(tab=tt(PROFILE_TABS[tab])()))
    return {"main_tab": tab}


@action("personal_channel")
async def personal_channel(x: X, p: P) -> Any:
    await x.write()
    if "chat" not in p:
        await x.call(tl("account.UpdatePersonalChannelRequest")(channel=tt("InputChannelEmpty")()))
        return {"personal_channel": None}
    entity = await x.chat(p.get("chat"))
    if entity_kind(entity) != "channel":
        raise TelegramActionError("The personal channel must be a channel.")
    await x.call(tl("account.UpdatePersonalChannelRequest")(channel=await x.input(entity)))
    return {"personal_channel": chat_json(entity)}


@action("profile_music", needs=("account.SaveMusicRequest",))
async def profile_music(x: X, p: P) -> Any:
    from telethon import utils

    entity = await x.chat(p.need("chat"))
    msg = await x.message(entity, p.int("message_id", required=True))
    if not getattr(msg, "audio", None):
        raise TelegramActionError("That message has no music file.")
    await x.write()
    await x.call(tl("account.SaveMusicRequest")(id=utils.get_input_document(msg.document)))
    return {"added": getattr(getattr(msg, "file", None), "title", None) or "music", "chat": chat_json(entity)}


@action("quick_reaction")
async def quick_reaction(x: X, p: P) -> Any:
    if "emoji" in p:
        await x.write()
        await x.call(tl("messages.SetDefaultReactionRequest")(reaction=tt("ReactionEmoji")(emoticon=p.str("emoji"))))
        return {"quick_reaction": p.str("emoji"), "changed": True}
    config = await x.call(tl("help.GetConfigRequest")())
    reaction = getattr(config, "reactions_default", None)
    return {"quick_reaction": getattr(reaction, "emoticon", None) or (type(reaction).__name__ if reaction else None)}


@action("my_profile_photos")
async def my_profile_photos(x: X, p: P) -> Any:
    result = await x.call(
        tl("photos.GetUserPhotosRequest")(
            user_id=tt("InputUserSelf")(), offset=0, max_id=0, limit=p.int("limit", 20, lo=1, hi=100)
        )
    )
    return {
        "photos": [
            {"id": ph.id, "date": iso(getattr(ph, "date", None)), "video": bool(getattr(ph, "video_sizes", None))}
            for ph in result.photos
        ],
        "count": getattr(result, "count", len(result.photos)),
    }


@action("import_chat")
async def import_chat(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    data, name = await p.read_file()
    head = "\n".join(data.decode("utf-8", errors="replace").splitlines()[:100])
    parsed = await x.call(tl("messages.CheckHistoryImportRequest")(import_head=head))
    if not (parsed.pm or parsed.group):
        raise TelegramActionError("Telegram doesn't recognise this file as a chat export (WhatsApp .txt export).")
    peer = await x.input(entity)
    await x.call(tl("messages.CheckHistoryImportPeerRequest")(peer=peer))
    await x.write()
    uploaded = await x.run(lambda: x.client.upload_file(data, file_name=name or "chat.txt"))
    started = await x.call(tl("messages.InitHistoryImportRequest")(peer=peer, file=uploaded, media_count=0))
    await x.call(tl("messages.StartHistoryImportRequest")(peer=peer, import_id=started.id))
    return {
        "chat": chat_json(entity),
        "imported": True,
        "title": parsed.title,
        "note": "Text only: attachments in the export are not imported.",
    }


# --- business ---------------------------------------------------------------------------------------------------------


async def quick_reply_list(x: X) -> Any:
    return await x.call(tl("messages.GetQuickRepliesRequest")(hash=0))


async def find_shortcut(x: X, name: str) -> Any:
    wanted = name.strip().lstrip("/").casefold()
    result = await quick_reply_list(x)
    for q in result.quick_replies:
        if q.shortcut.casefold() == wanted:
            return q
    names = ", ".join("/" + q.shortcut for q in result.quick_replies) or "none"
    raise TelegramActionError(f"No quick reply /{wanted}. The user's quick replies: {names}.")


@action("quick_replies")
async def quick_replies(x: X, p: P) -> Any:
    result = await quick_reply_list(x)
    tops = {m.id: m for m in result.messages}
    return {
        "quick_replies": [
            {
                "shortcut": "/" + q.shortcut,
                "id": q.shortcut_id,
                "messages": q.count,
                "text": getattr(tops.get(q.top_message), "message", "") or "",
            }
            for q in result.quick_replies
        ]
    }


@action("send_quick_reply")
async def send_quick_reply(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    q = await find_shortcut(x, p.str("shortcut", required=True) or "")
    msgs = await x.call(tl("messages.GetQuickReplyMessagesRequest")(shortcut_id=q.shortcut_id, hash=0))
    ids = [m.id for m in getattr(msgs, "messages", [])]
    if not ids:
        raise TelegramActionError(f"/{q.shortcut} has no messages.")
    await x.write()
    await x.call(
        tl("messages.SendQuickReplyMessagesRequest")(
            peer=await x.input(entity), shortcut_id=q.shortcut_id, id=ids, random_id=random_ids(len(ids))
        )
    )
    return {"chat": chat_json(entity), "shortcut": "/" + q.shortcut, "messages_sent": len(ids)}


@action("create_quick_reply")
async def create_quick_reply(x: X, p: P) -> Any:
    shortcut = (p.str("shortcut", required=True) or "").lstrip("/").strip()
    text, entities = markdown(p.str("text", required=True) or "")
    await x.write()
    await x.call(
        tl("messages.SendMessageRequest")(
            peer=await self_peer(),
            message=text,
            entities=entities,
            quick_reply_shortcut=tt("InputQuickReplyShortcut")(shortcut=shortcut),
        )
    )
    return {"shortcut": "/" + shortcut, "created": True}


@action("delete_quick_reply")
async def delete_quick_reply(x: X, p: P) -> Any:
    q = await find_shortcut(x, p.str("shortcut", required=True) or "")
    await x.write()
    await x.call(tl("messages.DeleteQuickReplyShortcutRequest")(shortcut_id=q.shortcut_id))
    return {"shortcut": "/" + q.shortcut, "deleted": True}


@action("business_settings")
async def business_settings(x: X, p: P) -> Any:
    full = await x.call(tl("users.GetFullUserRequest")(tt("InputUserSelf")()))
    fu = full.full_user
    out: dict[str, Any] = {}
    hours = getattr(fu, "business_work_hours", None)
    if hours is not None:
        out["hours"] = {
            "timezone": hours.timezone_id,
            "open_now": bool(hours.open_now),
            "weekly": [weekly_json(w) for w in hours.weekly_open],
        }
    loc = getattr(fu, "business_location", None)
    if loc is not None:
        geo = getattr(loc, "geo_point", None)
        out["location"] = {
            "address": loc.address,
            "latitude": getattr(geo, "lat", None),
            "longitude": getattr(geo, "long", None),
        }
    for key in ("business_greeting_message", "business_away_message"):
        value = getattr(fu, key, None)
        if value is not None:
            out[key.removeprefix("business_")] = to_plain(value)
    intro = getattr(fu, "business_intro", None)
    if intro is not None:
        out["intro"] = {"title": intro.title, "description": intro.description}
    if not out:
        out["note"] = "No Telegram Business settings (or no Premium)."
    return out


DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def weekly_json(w: Any) -> dict[str, Any]:
    day, start = divmod(w.start_minute, 1440)
    end = w.end_minute - day * 1440
    return {
        "day": day % 7,
        "name": DAYS[day % 7],
        "open": f"{start // 60:02d}:{start % 60:02d}",
        "close": f"{(end // 60) % 24:02d}:{end % 60:02d}" if end < 1440 else "24:00",
    }


def minutes(value: str) -> int:
    try:
        h, m = str(value).split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        raise TelegramActionError(f"times must look like 09:00, not {value!r}") from None


@action("set_business_hours")
async def set_business_hours(x: X, p: P) -> Any:
    hours = p.list("hours")
    await x.write()
    if not hours:
        await x.call(tl("account.UpdateBusinessWorkHoursRequest")())
        return {"hours": None}
    weekly = []
    for h in hours:
        if not isinstance(h, dict) or "day" not in h:
            raise TelegramActionError('each hours item is {day: 0-6 (Mon=0), open: "09:00", close: "18:00"}')
        day = int(h["day"]) % 7
        start, end = minutes(h.get("open", "00:00")), minutes(h.get("close", "24:00"))
        if end <= start:
            end += 1440
        weekly.append(tt("BusinessWeeklyOpen")(start_minute=day * 1440 + start, end_minute=day * 1440 + end))
    work = tt("BusinessWorkHours")(timezone_id=p.str("timezone", required=True), weekly_open=weekly)
    await x.call(tl("account.UpdateBusinessWorkHoursRequest")(business_work_hours=work))
    return {"hours": {"timezone": p.str("timezone"), "weekly": [weekly_json(w) for w in weekly]}}


@action("set_business_location")
async def set_business_location(x: X, p: P) -> Any:
    await x.write()
    if "address" not in p:
        await x.call(tl("account.UpdateBusinessLocationRequest")())
        return {"location": None}
    geo = None
    if p.float("latitude") is not None and p.float("longitude") is not None:
        geo = tt("InputGeoPoint")(lat=p.float("latitude"), long=p.float("longitude"))
    await x.call(tl("account.UpdateBusinessLocationRequest")(geo_point=geo, address=p.str("address")))
    return {
        "location": {"address": p.str("address"), "latitude": p.float("latitude"), "longitude": p.float("longitude")}
    }


def all_private_chats() -> Any:
    return tt("InputBusinessRecipients")(existing_chats=True, new_chats=True, contacts=True, non_contacts=True)


@action("set_greeting_message")
async def set_greeting_message(x: X, p: P) -> Any:
    await x.write()
    if "shortcut" not in p:
        await x.call(tl("account.UpdateBusinessGreetingMessageRequest")())
        return {"greeting": None}
    q = await find_shortcut(x, p.str("shortcut") or "")
    days = p.int("no_activity_days", 7) or 7
    days = min((7, 14, 21, 28), key=lambda d: abs(d - days))
    message = tt("InputBusinessGreetingMessage")(
        shortcut_id=q.shortcut_id, recipients=all_private_chats(), no_activity_days=days
    )
    await x.call(tl("account.UpdateBusinessGreetingMessageRequest")(message=message))
    return {"greeting": "/" + q.shortcut, "no_activity_days": days}


@action("set_away_message")
async def set_away_message(x: X, p: P) -> Any:
    await x.write()
    if "shortcut" not in p:
        await x.call(tl("account.UpdateBusinessAwayMessageRequest")())
        return {"away": None}
    q = await find_shortcut(x, p.str("shortcut") or "")
    message = tt("InputBusinessAwayMessage")(
        shortcut_id=q.shortcut_id,
        schedule=tt("BusinessAwayMessageScheduleAlways")(),
        recipients=all_private_chats(),
        offline_only=p.bool("offline_only"),
    )
    await x.call(tl("account.UpdateBusinessAwayMessageRequest")(message=message))
    return {"away": "/" + q.shortcut, "offline_only": p.bool("offline_only")}


@action("set_business_intro")
async def set_business_intro(x: X, p: P) -> Any:
    await x.write()
    if "title" not in p and "description" not in p:
        await x.call(tl("account.UpdateBusinessIntroRequest")())
        return {"intro": None}
    intro = tt("InputBusinessIntro")(title=p.str("title", "") or "", description=p.str("description", "") or "")
    await x.call(tl("account.UpdateBusinessIntroRequest")(intro=intro))
    return {"intro": {"title": p.str("title"), "description": p.str("description")}}


def link_slug(link: str) -> str:
    return link.strip().rstrip("/").split("/")[-1].removeprefix("m/")


def business_link_json(link: Any) -> dict[str, Any]:
    return {"link": link.link, "message": link.message, "title": getattr(link, "title", None), "views": link.views}


@action("business_links")
async def business_links(x: X, p: P) -> Any:
    result = await x.call(tl("account.GetBusinessChatLinksRequest")())
    return {"links": [business_link_json(link) for link in result.links]}


@action("create_business_link")
async def create_business_link(x: X, p: P) -> Any:
    text, entities = markdown(p.str("message", required=True) or "")
    await x.write()
    link = await x.call(
        tl("account.CreateBusinessChatLinkRequest")(
            link=tt("InputBusinessChatLink")(message=text, entities=entities, title=p.str("title"))
        )
    )
    return business_link_json(link)


@action("edit_business_link")
async def edit_business_link(x: X, p: P) -> Any:
    slug = link_slug(p.str("link", required=True) or "")
    current = None
    if "message" not in p or "title" not in p:
        result = await x.call(tl("account.GetBusinessChatLinksRequest")())
        current = next((link for link in result.links if link_slug(link.link) == slug), None)
        if current is None:
            raise TelegramActionError("No business link like that; see business_links.")
    text, entities = markdown(p.str("message") if "message" in p else current.message)
    title = p.str("title") if "title" in p else getattr(current, "title", None)
    await x.write()
    link = await x.call(
        tl("account.EditBusinessChatLinkRequest")(
            slug=slug, link=tt("InputBusinessChatLink")(message=text, entities=entities, title=title)
        )
    )
    return business_link_json(link)


@action("delete_business_link")
async def delete_business_link(x: X, p: P) -> Any:
    slug = link_slug(p.str("link", required=True) or "")
    await x.write()
    await x.call(tl("account.DeleteBusinessChatLinkRequest")(slug=slug))
    return {"link": slug, "deleted": True}


@action("disconnect_business_bot")
async def disconnect_business_bot(x: X, p: P) -> Any:
    result = await x.call(tl("account.GetConnectedBotsRequest")())
    if not result.connected_bots:
        return {"disconnected": None, "note": "No chatbot is connected to the account."}
    bot = by_id(result.users).get(result.connected_bots[0].bot_id)
    if bot is None:
        raise TelegramActionError("Telegram didn't say which bot is connected.")
    await x.write()
    await x.call(
        tl("account.UpdateConnectedBotRequest")(
            bot=await x.input(bot), recipients=tt("InputBusinessBotRecipients")(), deleted=True
        )
    )
    return {"disconnected": chat_json(bot)}


@action("chat_business_bot")
async def chat_business_bot(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    what = p.str("action", required=True)
    await x.write()
    if what in ("pause", "resume"):
        await x.call(tl("account.ToggleConnectedBotPausedRequest")(peer=await x.input(entity), paused=what == "pause"))
    elif what == "remove":
        await x.call(tl("account.DisablePeerConnectedBotRequest")(peer=await x.input(entity)))
    else:
        raise TelegramActionError("action must be pause, resume or remove")
    return {"chat": chat_json(entity), "business_bot": what}


# --- stickers, files, calls ------------------------------------------------------------------------------------------


@action("sticker_sets")
async def sticker_sets(x: X, p: P) -> Any:
    result = await x.call(tl("messages.GetAllStickersRequest")(hash=0))
    return {"sets": [set_json(s) for s in getattr(result, "sets", [])]}


@action("add_sticker_set")
async def add_sticker_set(x: X, p: P) -> Any:
    name = set_name(p.str("set", required=True) or "")
    await x.write()
    await x.call(
        tl("messages.InstallStickerSetRequest")(
            stickerset=tt("InputStickerSetShortName")(short_name=name), archived=False
        )
    )
    return {"set": name, "added": True}


@action("remove_sticker_set")
async def remove_sticker_set(x: X, p: P) -> Any:
    name = set_name(p.str("set", required=True) or "")
    await x.write()
    await x.call(tl("messages.UninstallStickerSetRequest")(stickerset=tt("InputStickerSetShortName")(short_name=name)))
    return {"set": name, "removed": True}


@action("reorder_sticker_sets")
async def reorder_sticker_sets(x: X, p: P) -> Any:
    order = [set_name(str(s)).casefold() for s in p.list("order", required=True)]
    result = await x.call(tl("messages.GetAllStickersRequest")(hash=0))
    sets = list(getattr(result, "sets", []))
    by_name = {s.short_name.casefold(): s for s in sets}
    missing = [n for n in order if n not in by_name]
    if missing:
        raise TelegramActionError(f"Not among the user's sticker sets: {', '.join(missing)}")
    ids = [by_name[n].id for n in order] + [s.id for s in sets if s.short_name.casefold() not in order]
    await x.write()
    await x.call(tl("messages.ReorderStickerSetsRequest")(order=ids))
    return {"order": [by_name[n].short_name for n in order]}


@action("search_sticker_sets")
async def search_sticker_sets(x: X, p: P) -> Any:
    result = await x.call(tl("messages.SearchStickerSetsRequest")(q=p.str("query", required=True), hash=0))
    limit = p.int("limit", 20, lo=1, hi=50) or 20
    return {"sets": [set_json(s) for s in getattr(result, "sets", [])][:limit]}


@action("featured_sticker_sets")
async def featured_sticker_sets(x: X, p: P) -> Any:
    result = await x.call(tl("messages.GetFeaturedStickersRequest")(hash=0))
    limit = p.int("limit", 20, lo=1, hi=50) or 20
    return {"sets": [set_json(s) for s in getattr(result, "sets", [])][:limit]}


@action("saved_stickers")
async def saved_stickers(x: X, p: P) -> Any:
    faved = await x.call(tl("messages.GetFavedStickersRequest")(hash=0))
    gifs = await x.call(tl("messages.GetSavedGifsRequest")(hash=0))
    recent = await x.call(tl("messages.GetRecentStickersRequest")(hash=0))
    return {
        "favorite_stickers": len(getattr(faved, "stickers", [])),
        "favorite_emojis": sorted({pk.emoticon for pk in getattr(faved, "packs", [])}),
        "saved_gifs": len(getattr(gifs, "gifs", [])),
        "recent_stickers": len(getattr(recent, "stickers", [])),
    }


@action("save_media")
async def save_media(x: X, p: P) -> Any:
    from telethon import utils

    entity = await x.chat(p.need("chat"))
    msg = await x.message(entity, p.int("message_id", required=True))
    doc = getattr(msg, "document", None)
    if doc is None:
        raise TelegramActionError("Only stickers and GIFs can be saved this way.")
    unsave = p.bool("unsave")
    await x.write()
    if getattr(msg, "gif", None):
        await x.call(tl("messages.SaveGifRequest")(id=utils.get_input_document(doc), unsave=unsave))
        kind = "gif"
    elif getattr(msg, "sticker", None):
        await x.call(tl("messages.FaveStickerRequest")(id=utils.get_input_document(doc), unfave=unsave))
        kind = "sticker"
    else:
        raise TelegramActionError("Only stickers and GIFs can be saved this way.")
    return {"chat": chat_json(entity), "message_id": msg.id, "saved": not unsave, "kind": kind}


@action("notification_sounds")
async def notification_sounds(x: X, p: P) -> Any:
    from telethon import utils

    added = None
    if "data" in p or "path" in p:
        data, name = await p.read_file()
        if len(data) > 300 * 1024:
            raise TelegramActionError("Notification sounds are limited to 300 KB and 5 seconds.")
        mime = mimetypes.guess_type(name)[0] or "audio/mpeg"
        await x.write()
        uploaded = await x.run(lambda: x.client.upload_file(data, file_name=name))
        doc = await x.call(tl("account.UploadRingtoneRequest")(file=uploaded, file_name=name, mime_type=mime))
        await x.call(tl("account.SaveRingtoneRequest")(id=utils.get_input_document(doc), unsave=False))
        added = name
    result = await x.call(tl("account.GetSavedRingtonesRequest")(hash=0))
    sounds = []
    for d in getattr(result, "ringtones", []):
        name = next((a.file_name for a in getattr(d, "attributes", []) if hasattr(a, "file_name")), None)
        sounds.append({"id": d.id, "name": name, "mime": d.mime_type})
    return {"sounds": sounds, **({"added": added} if added else {})}


@action("my_sticker_sets")
async def my_sticker_sets(x: X, p: P) -> Any:
    from telethon import utils

    title = p.str("title", required=True) or ""
    items = p.list("stickers", required=True)
    if len(items) > 120:
        raise TelegramActionError("A sticker set holds at most 120 stickers.")
    stickers = []
    await x.write()
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise TelegramActionError("each sticker is {path or data, emoji}")
        sub = P(
            "my_sticker_sets",
            {"data": item.get("data"), "path": item.get("path"), "name": item.get("name") or f"sticker{i}.webp"},
        )
        data, name = await sub.read_file()
        media = await upload_media(x, data, name)
        uploaded = await x.call(tl("messages.UploadMediaRequest")(peer=await self_peer(), media=media))
        document = utils.get_input_document(uploaded.document)
        stickers.append(tt("InputStickerSetItem")(document=document, emoji=item.get("emoji") or "🙂"))
    short = p.str("short_name") or "".join(c for c in title.lower() if c.isalnum())[:40] or "stickers"
    result = await x.call(
        tl("stickers.CreateStickerSetRequest")(
            user_id=tt("InputUserSelf")(), title=title, short_name=short, stickers=stickers
        )
    )
    return set_json(result)


@action("recent_calls")
async def recent_calls(x: X, p: P) -> Any:
    limit = p.int("limit", 20, lo=1, hi=100) or 20
    result = await x.call(
        tl("messages.SearchRequest")(
            peer=tt("InputPeerEmpty")(),
            q="",
            filter=tt("InputMessagesFilterPhoneCalls")(),
            min_date=None,
            max_date=None,
            offset_id=0,
            add_offset=0,
            limit=limit,
            max_id=0,
            min_id=0,
            hash=0,
        )
    )
    entities = by_id(getattr(result, "users", []), getattr(result, "chats", []))
    calls = []
    for m in getattr(result, "messages", []):
        act = getattr(m, "action", None)
        reason = type(getattr(act, "reason", None)).__name__.removeprefix("PhoneCallDiscardReason").lower()
        calls.append(
            {
                "with": peer_name(m.peer_id, entities),
                "date": iso(m.date),
                "outgoing": bool(m.out),
                "video": bool(getattr(act, "video", False)),
                "duration": getattr(act, "duration", None),
                "missed": reason == "missed",
                "ended": reason or None,
            }
        )
    return {"calls": calls}


@action("clear_call_history")
async def clear_call_history(x: X, p: P) -> Any:
    await x.write()
    deleted = 0
    for _ in range(20):
        result = await x.call(tl("messages.DeletePhoneCallHistoryRequest")(revoke=p.bool("revoke") or None))
        deleted += getattr(result, "pts_count", 0) or 0
        if not getattr(result, "offset", 0):
            break
    return {"cleared": True, "deleted": deleted}


async def collect_export(x: X, p: P) -> tuple[Any, list[dict[str, Any]]]:
    entity = await x.chat(p.need("chat"))
    limit = p.int("limit", 500, lo=1, hi=5000) or 500
    start, end = p.date("from"), p.date("to")
    if end is not None and (end.hour, end.minute) == (0, 0):
        end = end + dt.timedelta(days=1)
    out: list[dict[str, Any]] = []

    async def gather() -> None:
        async for m in x.client.iter_messages(entity, limit=limit, offset_date=end):
            if start is not None and m.date is not None and m.date < start:
                break
            out.append(message_json(m, chat=entity))

    await x.run(gather)
    out.reverse()
    return entity, out


@action("export_chat")
async def export_chat(x: X, p: P) -> Any:
    entity, messages = await collect_export(x, p)
    data = json.dumps(
        {"chat": chat_json(entity), "exported": iso(dt.datetime.now(dt.UTC)), "messages": messages},
        ensure_ascii=False,
        indent=1,
    ).encode()
    name = "".join(c for c in display_name(entity) if c.isalnum() or c in " -_").strip() or "chat"
    return {
        "name": f"{name}.json",
        "mime": "application/json",
        "count": len(messages),
        "bytes": len(data),
        "data": base64.b64encode(data).decode(),
    }


@action("export_chat_html")
async def export_chat_html(x: X, p: P) -> Any:
    entity, messages = await collect_export(x, p)
    title = html.escape(display_name(entity))
    rows = []
    for m in messages:
        text = html.escape(m.get("text") or "").replace("\n", "<br>")
        media = f" <em>[{html.escape(m['media'])}]</em>" if m.get("media") else ""
        rows.append(
            f'<div class="m{" out" if m.get("outgoing") else ""}"><span class="d">'
            f"{html.escape(m.get('date') or '')}</span> <b>{html.escape(m.get('from') or '')}</b>: "
            f"{text}{media}</div>"
        )
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>' + title + "</title><style>body{font:14px "
        "system-ui;max-width:780px;margin:24px auto;padding:0 16px}.m{margin:6px 0}.out{color:#1b5e9a}"
        ".d{color:#888;font-size:12px}</style></head><body><h1>" + title + "</h1>" + "\n".join(rows) + "</body></html>"
    ).encode()
    name = "".join(c for c in display_name(entity) if c.isalnum() or c in " -_").strip() or "chat"
    return {
        "name": f"{name}.html",
        "mime": "text/html",
        "count": len(messages),
        "bytes": len(page),
        "data": base64.b64encode(page).decode(),
    }


# --- news (local substitute: Telegram's News tab API isn't public) ----------------------------------------------------


def post_json(m: Any, chat: Any) -> dict[str, Any]:
    out = message_json(m, chat=chat, short=True)
    out["chat"] = chat_json(chat) if chat is not None else None
    if getattr(m, "views", None):
        out["views"] = m.views
    return out


@action("news_feed")
async def news_feed(x: X, p: P) -> Any:
    limit = x.limit(p, 20, cap=50)
    channels = [
        d for d in await x.resolver.dialogs(refresh=True) if entity_kind(d.entity) == "channel" and visible(x, d.entity)
    ][:25]
    posts: list[tuple[Any, Any]] = []
    for d in channels:
        msgs = await x.run(lambda d=d: x.client.get_messages(d.entity, limit=3))
        posts += [(m, d.entity) for m in msgs if not getattr(m, "action", None)]
    posts.sort(key=lambda mc: mc[0].date or dt.datetime.min.replace(tzinfo=dt.UTC), reverse=True)
    return {
        "posts": [post_json(m, c) for m, c in posts[:limit]],
        "note": "Latest posts from the user's channels (Dictator's own feed).",
    }


@action("search_news")
async def search_news(x: X, p: P) -> Any:
    limit = x.limit(p, 20, cap=50)
    result = await x.call(
        tl("messages.SearchGlobalRequest")(
            q=p.str("query", required=True),
            filter=tt("InputMessagesFilterEmpty")(),
            min_date=None,
            max_date=None,
            offset_rate=0,
            offset_peer=tt("InputPeerEmpty")(),
            offset_id=0,
            limit=limit,
            broadcasts_only=True,
        )
    )
    entities = by_id(getattr(result, "chats", []), getattr(result, "users", []))
    posts = []
    for m in getattr(result, "messages", []):
        chat = entities.get(getattr(m.peer_id, "channel_id", None))
        if chat is None or not visible(x, chat):
            continue
        posts.append(post_json(m, chat))
    return {"posts": posts}


@action("search_posts", needs=("channels.SearchPostsRequest",))
async def search_posts(x: X, p: P) -> Any:
    query = (p.str("query", required=True) or "").strip()
    limit = x.limit(p, 20, cap=50)
    kwargs: dict[str, Any] = {"hashtag": query[1:]} if query.startswith("#") and " " not in query else {"query": query}
    result = await x.call(
        tl("channels.SearchPostsRequest")(
            offset_rate=0, offset_peer=tt("InputPeerEmpty")(), offset_id=0, limit=limit, **kwargs
        )
    )
    entities = by_id(getattr(result, "chats", []), getattr(result, "users", []))
    posts = []
    for m in getattr(result, "messages", []):
        chat = entities.get(getattr(m.peer_id, "channel_id", None))
        if chat is not None and visible(x, chat):
            posts.append(post_json(m, chat))
    return {"posts": posts}


unavailable(NOT_ON_WINDOWS, "news_feedback", "news_interests")


# --- bots -------------------------------------------------------------------------------------------------------------


async def bot_entity(x: X, ref: Any) -> Any:
    entity = await x.chat(ref, what="bot")
    if entity_kind(entity) != "bot":
        raise TelegramActionError(f'"{display_name(entity)}" isn\'t a bot.')
    return entity


@action("bot_commands")
async def bot_commands(x: X, p: P) -> Any:
    bot = await bot_entity(x, p.need("bot"))
    full = await x.call(tl("users.GetFullUserRequest")(await x.input(bot)))
    info = getattr(full.full_user, "bot_info", None)
    return {
        "bot": chat_json(bot),
        "description": getattr(info, "description", None),
        "commands": [
            {"command": "/" + c.command, "description": c.description} for c in getattr(info, "commands", None) or []
        ],
    }


@action("start_bot")
async def start_bot(x: X, p: P) -> Any:
    bot = await bot_entity(x, p.need("bot"))
    await x.write()
    if "start" in p:
        await x.call(
            tl("messages.StartBotRequest")(bot=await x.input(bot), peer=await x.input(bot), start_param=p.str("start"))
        )
    else:
        await x.run(lambda: x.client.send_message(bot, "/start"))
    return {"bot": chat_json(bot), "started": True}


SAFE_BUTTONS = (
    "ButtonTypeDefault",
    "InlineButtonTypeCallback",
    "InlineButtonTypeUrl",
    "InlineButtonTypeSwitchInline",
    "InlineButtonTypeGame",
    "InlineButtonTypeCopy",
    "KeyboardButton",
    "KeyboardButtonCallback",
    "KeyboardButtonUrl",
    "KeyboardButtonSwitchInline",
    "KeyboardButtonGame",
    "KeyboardButtonCopy",
)


@action("press_button")
async def press_button(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    msg = await x.message(entity, p.int("message_id", required=True))
    rows = getattr(msg, "buttons", None) or []
    flat = [b for row in rows for b in row]
    if not flat:
        raise TelegramActionError("That message has no buttons.")
    wanted = str(p.need("button")).strip()
    button = None
    if wanted.isdigit() and int(wanted) < len(flat):
        button = flat[int(wanted)]
    else:
        matches = [b for b in flat if (b.text or "").strip().casefold() == wanted.casefold()] or [
            b for b in flat if wanted.casefold() in (b.text or "").casefold()
        ]
        button = matches[0] if matches else None
    if button is None:
        names = ", ".join(f"{i}: {b.text!r}" for i, b in enumerate(flat))
        raise TelegramActionError(f"No button {wanted!r}. Buttons: {names}")
    original = getattr(button, "button", None)
    kind = type(getattr(original, "type", None) or original).__name__
    if kind not in SAFE_BUTTONS:
        raise TelegramActionError(
            f"The button {button.text!r} would share the phone number, location, pay, sign in "
            "or open a mini app; the user has to press it themselves."
        )
    url = getattr(button, "url", None)
    if url:
        return {"button": button.text, "url": url, "note": "A link button: nothing was opened."}
    await x.write()
    answer = await x.run(lambda: button.click())
    out: dict[str, Any] = {"chat": chat_json(entity), "button": button.text, "pressed": True}
    if answer is not None:
        if type(answer).__name__ == "BotCallbackAnswer":
            if getattr(answer, "message", None):
                out["answer"] = answer.message
            if getattr(answer, "alert", False):
                out["alert"] = True
            if getattr(answer, "url", None):
                out["url"] = answer.url
        elif getattr(answer, "id", None) is not None and hasattr(answer, "message"):
            out["sent_message_id"] = answer.id
    return out


@action("inline_query")
async def inline_query(x: X, p: P) -> Any:
    bot = await bot_entity(x, p.need("bot"))
    entity = await x.chat(p.get("chat")) if "chat" in p else None
    results = await x.run(lambda: x.client.inline_query(bot, p.str("query", required=True), entity=entity))
    out = []
    for i, r in enumerate(list(results)[:20]):
        raw = getattr(r, "result", None)
        out.append(
            {
                "index": i,
                "result_id": getattr(raw, "id", None),
                "type": getattr(r, "type", None),
                "title": getattr(r, "title", None),
                "description": getattr(r, "description", None),
                "url": getattr(r, "url", None),
            }
        )
    return {"bot": chat_json(bot), "results": out}


@action("send_inline_result")
async def send_inline_result(x: X, p: P) -> Any:
    entity = await x.chat(p.need("chat"))
    bot = await bot_entity(x, p.need("bot"))
    wanted = p.str("result_id", required=True)
    results = await x.run(lambda: x.client.inline_query(bot, p.str("query", required=True), entity=entity))
    chosen = next((r for r in results if str(getattr(getattr(r, "result", None), "id", "")) == wanted), None)
    if chosen is None and wanted.isdigit() and int(wanted) < len(results):
        chosen = results[int(wanted)]
    if chosen is None:
        raise TelegramActionError("That result isn't in the bot's answer any more; run inline_query again.")
    await x.write()
    msg = await x.run(lambda: chosen.click(entity))
    return sent_json(entity, msg)


@action("similar_bots", needs=("bots.GetBotRecommendationsRequest",))
async def similar_bots(x: X, p: P) -> Any:
    bot = await bot_entity(x, p.need("bot"))
    result = await x.call(tl("bots.GetBotRecommendationsRequest")(bot=await x.input(bot)))
    return {"bots": [chat_json(u) for u in getattr(result, "users", []) if visible(x, u)]}


@action("affiliate_programs", needs=("payments.GetSuggestedStarRefBotsRequest",))
async def affiliate_programs(x: X, p: P) -> Any:
    peer_entity = await bot_entity(x, p.get("bot")) if "bot" in p else None
    peer = await x.input(peer_entity) if peer_entity is not None else await self_peer()
    limit = p.int("limit", 20, lo=1, hi=100) or 20
    suggested = await x.call(tl("payments.GetSuggestedStarRefBotsRequest")(peer=peer, offset="", limit=limit))
    entities = by_id(getattr(suggested, "users", []))
    programs = []
    for s in getattr(suggested, "suggested_bots", []):
        programs.append(
            {
                "bot": display_name(entities.get(s.bot_id)),
                "commission_permille": s.commission_permille,
                "months": getattr(s, "duration_months", None),
            }
        )
    out: dict[str, Any] = {"programs": programs}
    if tl_has("payments.GetConnectedStarRefBotsRequest"):
        connected = await x.call(tl("payments.GetConnectedStarRefBotsRequest")(peer=peer, limit=limit))
        cent = by_id(getattr(connected, "users", []))
        out["joined"] = [
            {"bot": display_name(cent.get(c.bot_id)), "link": c.url, "participants": c.participants}
            for c in getattr(connected, "connected_bots", [])
        ]
    out["note"] = "Read-only: Dictator doesn't join programs or touch Stars."
    return out


@action("my_bots", needs=("bots.GetAdminedBotsRequest",))
async def my_bots(x: X, p: P) -> Any:
    result = await x.call(tl("bots.GetAdminedBotsRequest")())
    return {"bots": [chat_json(u) for u in result]}


# --- stories ----------------------------------------------------------------------------------------------------------

PRIVACY_RULES = {
    "everyone": ["InputPrivacyValueAllowAll"],
    "contacts": ["InputPrivacyValueAllowContacts"],
    "close_friends": ["InputPrivacyValueAllowCloseFriends"],
}


def story_privacy(value: str | None) -> list[Any]:
    key = value or "everyone"
    if key == "selected":
        raise TelegramActionError(
            "'selected' needs a list of people, which this action doesn't take; use contacts or close_friends."
        )
    if key not in PRIVACY_RULES:
        raise TelegramActionError("privacy must be everyone, contacts or close_friends")
    return [tt(name)() for name in PRIVACY_RULES[key]]


@action("list_stories")
async def list_stories(x: X, p: P) -> Any:
    limit = p.int("limit", 20, lo=1, hi=100) or 20
    if "user" in p:
        entity = await x.chat(p.get("user"))
        result = await x.call(tl("stories.GetPeerStoriesRequest")(peer=await x.input(entity)))
        return {"chat": chat_json(entity), "stories": [story_json(s) for s in result.stories.stories][:limit]}
    result = await x.call(tl("stories.GetAllStoriesRequest")())
    entities = by_id(result.users, result.chats)
    out = []
    for ps in getattr(result, "peer_stories", []):
        owner = entities.get(peer_id(ps.peer)) or entities.get(
            getattr(ps.peer, "user_id", None) or getattr(ps.peer, "channel_id", None)
        )
        if owner is not None and not visible(x, owner):
            continue
        out.append(
            {
                "chat": chat_json(owner) if owner is not None else None,
                "unread": sum(1 for s in ps.stories if s.id > (ps.max_read_id or 0)),
                "stories": [story_json(s) for s in ps.stories],
            }
        )
        if len(out) >= limit:
            break
    return {"peers": out}


@action("search_stories", needs=("stories.SearchPostsRequest",))
async def search_stories(x: X, p: P) -> Any:
    tag = (p.str("hashtag") or p.str("query") or "").strip().lstrip("#")
    if not tag:
        raise TelegramActionError("search_stories needs a hashtag")
    result = await x.call(
        tl("stories.SearchPostsRequest")(offset="", limit=p.int("limit", 20, lo=1, hi=50), hashtag=tag)
    )
    entities = by_id(result.users, result.chats)
    found = []
    for f in result.stories:
        owner = entities.get(getattr(f.peer, "user_id", None) or getattr(f.peer, "channel_id", None))
        if owner is not None and not visible(x, owner):
            continue
        found.append({"chat": chat_json(owner) if owner is not None else None, **story_json(f.story)})
    return {"hashtag": "#" + tag, "stories": found}


@action("read_stories")
async def read_stories(x: X, p: P) -> Any:
    entity = await x.chat(p.need("user"))
    ids = p.ints("story_ids")
    if not ids:
        result = await x.call(tl("stories.GetPeerStoriesRequest")(peer=await x.input(entity)))
        ids = [s.id for s in result.stories.stories]
    if not ids:
        return {"chat": chat_json(entity), "read": []}
    await x.call(tl("stories.ReadStoriesRequest")(peer=await x.input(entity), max_id=max(ids)))
    return {"chat": chat_json(entity), "read_up_to": max(ids)}


@action("post_story")
async def post_story(x: X, p: P) -> Any:
    data, name = await p.read_file()
    caption, entities = markdown(p.str("caption") or "")
    period = p.int("period")
    media = await upload_media(x, data, name)
    await x.write()
    result = await x.call(
        tl("stories.SendStoryRequest")(
            peer=await self_peer(),
            media=media,
            privacy_rules=story_privacy(p.str("privacy")),
            caption=caption or None,
            entities=entities,
            period=period * 3600 if period else None,
            random_id=random_ids(1)[0],
        )
    )
    story_id = None
    for update in getattr(result, "updates", []) or []:
        story = getattr(update, "story", None)
        if story is not None and getattr(story, "id", None):
            story_id = story.id
    return {"posted": True, "story_id": story_id}


@action("edit_story")
async def edit_story(x: X, p: P) -> Any:
    require_any(p, "caption", "data", "path")
    kwargs: dict[str, Any] = {}
    if "caption" in p:
        kwargs["caption"], kwargs["entities"] = markdown(p.str("caption") or "")
    if "data" in p or "path" in p:
        data, name = await p.read_file()
        kwargs["media"] = await upload_media(x, data, name)
    await x.write()
    await x.call(tl("stories.EditStoryRequest")(peer=await self_peer(), id=p.int("story_id", required=True), **kwargs))
    return {"story_id": p.int("story_id"), "edited": [k for k in ("caption", "media") if k in kwargs]}


@action("story_viewers")
async def story_viewers(x: X, p: P) -> Any:
    result = await x.call(
        tl("stories.GetStoryViewsListRequest")(
            peer=await self_peer(),
            id=p.int("story_id", required=True),
            offset="",
            limit=p.int("limit", 50, lo=1, hi=100),
        )
    )
    entities = by_id(result.users, result.chats)
    viewers = []
    for v in result.views:
        who = entities.get(getattr(v, "user_id", None) or peer_id(getattr(v, "peer", None)))
        item: dict[str, Any] = {"name": display_name(who) if who is not None else None, "date": iso(v.date)}
        reaction = getattr(v, "reaction", None)
        if reaction is not None:
            item["reaction"] = getattr(reaction, "emoticon", "custom")
        viewers.append(item)
    return {"views": result.views_count, "reactions": result.reactions_count, "viewers": viewers}


@action("react_story")
async def react_story(x: X, p: P) -> Any:
    entity = await x.chat(p.need("user"))
    emoji = p.str("emoji")
    reaction = tt("ReactionEmoji")(emoticon=emoji) if emoji else tt("ReactionEmpty")()
    await x.write()
    await x.call(
        tl("stories.SendReactionRequest")(
            peer=await x.input(entity), story_id=p.int("story_id", required=True), reaction=reaction
        )
    )
    return {"chat": chat_json(entity), "story_id": p.int("story_id"), "reaction": emoji or None}


@action("reply_story")
async def reply_story(x: X, p: P) -> Any:
    entity = await x.user(p.need("user"))
    text, entities = markdown(p.str("text", required=True) or "")
    peer = await x.input(entity)
    await x.write()
    await x.call(
        tl("messages.SendMessageRequest")(
            peer=peer,
            message=text,
            entities=entities,
            reply_to=tt("InputReplyToStory")(peer=peer, story_id=p.int("story_id", required=True)),
        )
    )
    return {"chat": chat_json(entity), "story_id": p.int("story_id"), "replied": True}


@action("delete_story")
async def delete_story(x: X, p: P) -> Any:
    ids = p.ints("story_ids", required=True)
    await x.write()
    result = await x.call(tl("stories.DeleteStoriesRequest")(peer=await self_peer(), id=ids))
    return {"deleted": list(result) if isinstance(result, list) else ids}


@action("story_archive")
async def story_archive(x: X, p: P) -> Any:
    result = await x.call(
        tl("stories.GetStoriesArchiveRequest")(
            peer=await self_peer(), offset_id=0, limit=p.int("limit", 30, lo=1, hi=100)
        )
    )
    return {"count": result.count, "stories": [story_json(s) for s in result.stories]}


@action("show_story_on_profile")
async def show_story_on_profile(x: X, p: P) -> Any:
    ids = p.ints("story_ids", required=True)
    on = p.bool("on", True)
    await x.write()
    await x.call(tl("stories.TogglePinnedRequest")(peer=await self_peer(), id=ids, pinned=on))
    return {"story_ids": ids, "on_profile": on}


@action("story_albums", needs=("stories.GetAlbumsRequest",))
async def story_albums(x: X, p: P) -> Any:
    entity = await x.chat(p.get("user") or "me")
    result = await x.call(tl("stories.GetAlbumsRequest")(peer=await x.input(entity), hash=0))
    return {
        "chat": chat_json(entity),
        "albums": [{"id": a.album_id, "title": a.title} for a in getattr(result, "albums", [])],
    }


@action("hide_stories")
async def hide_stories(x: X, p: P) -> Any:
    entity = await x.chat(p.need("user"))
    hidden = not p.bool("unhide")
    await x.write()
    await x.call(tl("stories.TogglePeerStoriesHiddenRequest")(peer=await x.input(entity), hidden=hidden))
    return {"chat": chat_json(entity), "stories_hidden": hidden}


@action("story_stealth")
async def story_stealth(x: X, p: P) -> Any:
    past, future = p.bool("past", True), p.bool("future", True)
    await x.write()
    await x.call(tl("stories.ActivateStealthModeRequest")(past=past or None, future=future or None))
    return {"stealth": True, "past": past, "future": future, "note": "Needs Telegram Premium."}


# --- mini apps --------------------------------------------------------------------------------------------------------


@action("mini_apps")
async def mini_apps(x: X, p: P) -> Any:
    result = await x.call(tl("messages.GetAttachMenuBotsRequest")(hash=0))
    entities = by_id(getattr(result, "users", []))
    apps = []
    for b in getattr(result, "bots", []):
        bot = entities.get(b.bot_id)
        apps.append(
            {
                "name": b.short_name,
                "bot": person_json(bot) if bot is not None else b.bot_id,
                "in_attach_menu": bool(b.show_in_attach_menu),
                "in_side_menu": bool(b.show_in_side_menu),
            }
        )
    return {
        "mini_apps": apps,
        "note": "Listing only: mini apps open in Telegram Desktop; Dictator can't drive them on Windows.",
    }
