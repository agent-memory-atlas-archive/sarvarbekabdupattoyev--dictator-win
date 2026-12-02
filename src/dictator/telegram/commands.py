"""Chat commands for the Telegram permissions (study 03 §4): a contracts.CommandHandler.

    /permissions                                   show the policy
    /permissions <action> allow|confirm|deny       one rule (also "ask"/"never")
    /permissions full on|off                       Full Access
    /permissions max <1-100>                       max messages per read
    /permissions enable|disable|reset
    /block <chat>, /unblock <chat>

Anything that gives the agent more asks the user first (never answerable from the bot); tightening never asks.
"""

from __future__ import annotations

from typing import Any

from ..contracts import ConfirmRequest
from .catalog import CATALOG
from .i18n import tr, ui_lang
from .permissions import TelegramPermissions

ALIASES = {"ask": "confirm", "never": "deny", "allow": "allow", "confirm": "confirm", "deny": "deny"}


def summary(p: TelegramPermissions, lang: str) -> str:
    lines = [
        tr("perm.enabled", lang, state=tr("perm.on" if p.enabled else "perm.off", lang)),
        tr("perm.full_on" if p.fullAccess else "perm.full_off", lang),
    ]
    if not p.fullAccess:
        changed = {a: r for a, r in p.actions.items() if CATALOG.default_rules.get(a) != r}
        for action in sorted(changed):
            lines.append(f"  {action:<22} {tr('perm.rule.' + changed[action], lang)}")
        if not changed:
            lines.append(
                "  "
                + {
                    "uz": "(standart qoidalar: o'qish ruxsat, yozish so'raladi)",
                    "en": "(default rules: reading allowed, writing asks)",
                    "ru": "(правила по умолчанию: чтение разрешено, запись спрашивается)",
                }[lang]
            )
    lines.append(tr("perm.blocked", lang, chats=", ".join(p.blockedChats) or tr("perm.none", lang)))
    lines.append(tr("perm.protected", lang))
    lines.append(tr("perm.max", lang, n=p.maxMessages))
    return "\n".join(lines)


def parse(text: str) -> list[str] | None:
    """Command text → CLI verbs for TelegramPermissions.applied, [] for show, None if not ours."""
    words = text.strip().split()
    if not words:
        return None
    head = words[0].lower().split("@", 1)[0]
    rest = words[1:]
    if head in ("/block", "/unblock"):
        return [head[1:], " ".join(rest)] if rest else ["usage"]
    if head != "/permissions":
        return None
    if not rest:
        return []
    verb = rest[0].lower()
    if verb in ("full", "full-access") and len(rest) == 2:
        return ["full-access", rest[1].lower()]
    if verb in ("max", "max-messages") and len(rest) == 2:
        return ["max-messages", rest[1]]
    if verb in ("enable", "disable", "reset") and len(rest) == 1:
        return [verb]
    if verb in ("block", "unblock") and len(rest) >= 2:
        return [verb, " ".join(rest[1:])]
    if len(rest) == 2 and rest[1].lower() in ALIASES:
        return ["set", rest[0], ALIASES[rest[1].lower()]]
    if verb == "set" and len(rest) == 3 and rest[2].lower() in ALIASES:
        return ["set", rest[1], ALIASES[rest[2].lower()]]
    return ["usage"]


async def change(harness: Any, store: Any, args: list[str], *, chat: str | None = None) -> str:
    """Apply one verb; ask first when it loosens. Returns the reply text."""
    lang = ui_lang(harness)
    current = store.load()
    try:
        new = current.applied(args)
    except ValueError as e:
        return str(e)
    if current.loosens(new):
        request = ConfirmRequest(
            kind="loosen",
            title=tr("perm.loosen_title", lang),
            text=" ".join(args),
            allow_always=False,
            remote_ok=False,
            chat=chat,
        )
        if not await harness.approvals.approved(request):
            return tr("perm.loosen_declined", lang)
    store.save(new)
    return tr("perm.changed", lang) + "\n\n" + summary(new, lang)


def make_handler(store: Any):
    async def handle(harness: Any, text: str, chat: str | None) -> dict[str, Any] | None:
        if not text.startswith("/"):
            return None
        args = parse(text)
        if args is None:
            return None
        lang = ui_lang(harness)
        if args == []:
            return {"handled": True, "reply": summary(store.load(), lang)}
        if args == ["usage"]:
            return {"handled": True, "reply": tr("perm.usage", lang)}
        return {"handled": True, "reply": await change(harness, store, args, chat=chat)}

    return handle
