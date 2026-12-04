"""The pack actions shared by the agent's tools, the /skills command and the Settings page, with their consent.

Who asked decides the consent: the agent's own request always needs the user's yes (the items become its
instructions); a command the user typed is their yes for clean items, and risky items and hooks still show the
findings and ask. The Settings page asks in its own dialog and calls with `asked=True`.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ..contracts import ConfirmRequest
from . import audit as audit_mod
from .manager import PackError, PackManager
from .text import t


async def confirm(h: Any, title: str, text: str, chat: str | None, key: str) -> bool:
    request = ConfirmRequest(kind="skill-pack", title=title, text=text, key=key, allow_always=False,
                             remote_ok=True, chat=chat, lifetime=300.0)
    return await h.approvals.approved(request)


def _lockdown(h: Any, by_agent: bool) -> None:
    if by_agent and getattr(h.config, "lockdown", False):
        raise PackError(t("lockdown", h))


async def ensure_index(mgr: PackManager, pack: str) -> Any:
    idx = mgr.index(pack)
    return idx if idx is not None else await mgr.fetch(pack)


async def enable(h: Any, mgr: PackManager, pack: str, refs: list[str], *, group: str = "", chat: str | None = None,
                 by_agent: bool = False, asked: bool = False) -> dict[str, Any]:
    _lockdown(h, by_agent)
    await ensure_index(mgr, pack)
    src, idx, items = mgr.resolve(pack, refs, group)
    plan = mgr.check_enable(src, idx, items)
    wanted = plan["ok"] + plan["risky"]
    needs_yes = wanted if by_agent else plan["risky"]
    if needs_yes and not asked:
        ok = await confirm(h, t("approve.enable", h, pack=src.title, n=len(wanted)),
                            mgr.approval_text(src, idx, wanted if by_agent else needs_yes), chat,
                            f"skill-pack|{src.id}|{','.join(sorted(i.key for i in wanted))}"[:300])
        if not ok:
            return {"on": [], "declined": True, "refused": [f"{i.key}: {why}" for i, why in plan["refused"]]}
    applied = await mgr.set_items(src.id, on=wanted) if wanted else {}
    return {"pack": src.id, "on": [i.key for i in wanted],
            "refused": [f"{i.key}: {why}" for i, why in plan["refused"]],
            "conflicts": applied.get("conflicts", []), "applied": applied.get("applied", False),
            "note": "" if applied.get("applied", True) else applied.get("reason", "")}


async def disable(mgr: PackManager, pack: str, refs: list[str], *, group: str = "",
                  everything: bool = False) -> dict[str, Any]:
    src = mgr.source(pack)
    if everything:
        before = mgr.enabled(src.id)
        await mgr.set_items(src.id, all_off=True)
        return {"pack": src.id, "off": before}
    _src, _idx, items = mgr.resolve(pack, refs, group)
    on = set(mgr.enabled(src.id))
    off = [i for i in items if i.key in on]
    if off:
        await mgr.set_items(src.id, off=off)
    return {"pack": src.id, "off": [i.key for i in off]}


async def add(h: Any, mgr: PackManager, text: str, *, chat: str | None = None, by_agent: bool = False) -> dict[str, Any]:
    from . import fetch
    from .catalog import parse_repo

    _lockdown(h, by_agent)
    owner, repo, ref = parse_repo(text)
    existing = mgr.find_source(owner, repo)
    commit = ""
    if by_agent and existing is None:
        commit = await fetch.resolve_commit(owner, repo, ref)
        if not await confirm(h, t("approve.add", h, repo=f"github.com/{owner}/{repo}"),
                              t("approve.add.text", h, commit=commit[:12]), chat, f"skill-pack-add|{owner}/{repo}"):
            return {"added": False, "declined": True}
    src = await mgr.add_source(f"{owner}/{repo}" + (f"@{ref}" if ref else ""), commit=commit)  # the approved one
    try:
        idx = await mgr.fetch(src.id)
    except Exception:
        if existing is None:                    # only a pack this call added goes again
            await mgr.remove_source(src.id)
        raise
    counts: dict[str, int] = {}
    for item in idx.items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return {"added": True, "pack": src.id, "url": src.url, "commit": src.short, "items": counts,
            "groups": [g["id"] for g in idx.groups][:40],
            "risky": [i.key for i in idx.items if idx.verdict(i) in ("risky", "blocked")][:40]}


def hermes_home(h: Any) -> Path | None:
    runtime = h.components.get("runtime")
    home = getattr(runtime, "home", None)
    return home if getattr(runtime, "mode", "") == "native" and isinstance(home, Path) else None


async def audit(h: Any) -> dict[str, Any]:
    return await asyncio.to_thread(audit_mod.audit, h, hermes_home(h))


__all__ = ["PackError", "add", "audit", "confirm", "disable", "enable", "ensure_index", "hermes_home"]
