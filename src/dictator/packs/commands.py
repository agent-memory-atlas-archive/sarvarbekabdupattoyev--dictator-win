"""The /skills chat command (alias /packs): the user's own words are their yes for clean items."""
from __future__ import annotations

from typing import Any

from .fetch import FetchError
from .manager import PackError
from .text import t

WORDS = ("/skills", "/packs")


def _reply(text: str) -> dict[str, Any]:
    return {"handled": True, "reply": text}


async def handle_command(harness: Any, text: str, chat: str | None) -> dict[str, Any] | None:
    stripped = text.strip()
    word, _, rest = stripped.partition(" ")
    if word.lower().split("@", 1)[0] not in WORDS:
        return None
    mgr = harness.components.get("packs")
    if mgr is None:
        return None
    try:
        return _reply(await _run(harness, mgr, rest.split(), chat))
    except (PackError, FetchError, ValueError) as e:
        return _reply(str(e))


async def _run(h: Any, mgr: Any, args: list[str], chat: str | None) -> str:
    from . import flows

    sub = args[0].lower() if args else ""
    if sub in ("", "list", "status"):
        return _status(h, mgr)
    if sub in ("help", "?"):
        return t("usage", h)
    if sub == "search":
        for src in mgr.sources():
            if src.builtin and mgr.index(src.id) is None:
                await mgr.fetch(src.id)
        rows = mgr.search(" ".join(args[1:]), limit=15)
        if not rows:
            return t("nothing", h)
        return "\n".join(f"{'●' if r['on'] else '○'} {r['pack']} {r['kind']}:{r['id']}"
                         + (" ⚠" if r["verdict"] in ("risky", "caution") else "") + f" — {r['description'][:90]}"
                         for r in rows)
    if sub in ("on", "enable", "group") and len(args) >= 2:
        pack = args[1]
        group = args[2] if sub == "group" and len(args) > 2 else ""
        refs = [] if sub == "group" else args[2:]
        if not refs and not group:
            return t("usage", h)
        result = await flows.enable(h, mgr, pack, refs, group=group, chat=chat)
        return _enable_reply(h, result)
    if sub in ("off", "disable") and len(args) >= 2:
        everything = len(args) == 2 or args[2].lower() == "all"
        result = await flows.disable(mgr, args[1], [] if everything else args[2:], everything=everything)
        return t("off.done", h, items=", ".join(result["off"]) or "—")
    if sub == "add" and len(args) >= 2:
        result = await flows.add(h, mgr, args[1], chat=chat)
        return t("added", h, pack=result["pack"], items=sum(result["items"].values()))
    if sub == "remove" and len(args) >= 2:
        await mgr.remove_source(args[1])
        return t("removed", h, pack=args[1])
    if sub == "update" and len(args) >= 2:
        return update_text(h, await mgr.update_source(args[1]))
    if sub == "audit":
        report = await flows.audit(h)
        return audit_text(h, report)
    return t("usage", h)


def update_text(h: Any, result: dict[str, Any]) -> str:
    line = t("updated" if result.get("updated") else "updated.same", h, pack=result["pack"], commit=result["commit"])
    if result.get("off"):
        line += "\n" + t("updated.off", h, items=", ".join(result["off"]))
    return line


def _enable_reply(h: Any, result: dict[str, Any]) -> str:
    if result.get("declined"):
        return t("declined", h)
    lines = []
    if result.get("on"):
        lines.append(t("on.done", h, items=", ".join(result["on"])))
    if result.get("refused"):
        lines.append(t("refused", h, items="; ".join(result["refused"])))
    if result.get("conflicts"):
        lines.append(t("conflicts", h, items=", ".join(c["item"] for c in result["conflicts"])))
    if result.get("note"):
        lines.append(t("docker", h))
    return "\n".join(lines) or t("nothing", h)


def _status(h: Any, mgr: Any) -> str:
    view = mgr.overview()
    lines = []
    for p in view["packs"]:
        state = "" if p["downloaded"] else t("status.not_downloaded", h)
        lines.append(t("status.pack", h, title=p["title"], on=p["on"], state=state))
    lines.append(t("status.total", h, on=view["on"], limit=view["limit"], tokens=view["prompt_tokens"]))
    if view["prompt_warning"]:
        lines.append(t("status.warning", h))
    lines.append("")
    lines.append(t("usage", h))
    return "\n".join(lines)


def audit_text(h: Any, report: dict[str, Any]) -> str:
    c = report["counts"]
    lines = [t("audit.head", h, high=c["high"], medium=c["medium"], low=c["low"], skills=report["skills_scanned"])]
    icon = {"high": "🔴", "medium": "🟠", "low": "⚪"}
    for f in report["findings"][:25]:
        lines.append(f"{icon.get(f['severity'], '•')} {f['title']}" + (f"\n   {f['detail'][:200]}" if f["detail"]
                                                                       else ""))
    if not report["findings"]:
        lines.append(t("audit.clean", h))
    return "\n".join(lines)
