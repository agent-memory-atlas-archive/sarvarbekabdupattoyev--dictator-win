"""Tool service `packs`: the agent finds, reads, turns on and off skills from skill packs, and runs the audit.

Turning items on or adding a repository always asks the user (the items become the agent's own instructions).
Text read from a pack comes back fenced as untrusted data.
"""
from __future__ import annotations

import secrets
from typing import Any

from ..contracts import ToolContext, ToolResult
from . import flows
from .fetch import FetchError
from .index import KINDS
from .manager import PackError, PackManager


def _tool(name: str, description: str, properties: dict[str, Any] | None = None,
          required: list[str] | None = None) -> dict[str, Any]:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties or {}, "required": required or []}}


def _list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [v for v in value.replace(",", " ").split() if v]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def _str(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    return value.strip() if isinstance(value, str) else ""


class PacksService:
    name = "packs"
    timeout = 600
    parallel: bool | list[str] = ["overview", "search", "read"]
    instructions = (
        "Skill packs: libraries of skills, roles (agents), commands and coding rules from GitHub, ECC (Everything "
        "Claude Code) built in. search finds an item, read shows it, enable turns items or a whole group on as your "
        "skills (the user approves; they appear in your skill list within seconds). An agent item is a role: follow "
        "it yourself or pass its text to delegate_task. An mcp item is an MCP server entry: add it with "
        "harness.add_vm_server. audit checks your skills, hooks, plugins and MCP servers for risky instructions.")
    TOOLS = [
        _tool("overview", "The packs, what is on, the prompt cost, groups, and repositories the user can add."),
        _tool("search", "Find items in the packs by words (id, name, description).",
              {"query": {"type": "string"}, "pack": {"type": "string"},
               "kind": {"type": "string", "enum": ["", *KINDS]}, "group": {"type": "string"},
               "limit": {"type": "integer", "minimum": 1, "maximum": 100}}),
        _tool("read", "Show one item's text (SKILL.md, the role, the command, a rules file, an MCP entry), the "
              "scan's findings and its files.",
              {"pack": {"type": "string"}, "item": {"type": "string"}, "file": {"type": "string"}},
              ["pack", "item"]),
        _tool("enable", "Turn items (ids or kind:id) or a whole group on as your skills. Asks the user.",
              {"pack": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}},
               "group": {"type": "string"}}, ["pack"]),
        _tool("disable", "Turn items, a group, or everything (all=true) of a pack off.",
              {"pack": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}},
               "group": {"type": "string"}, "all": {"type": "boolean"}}, ["pack"]),
        _tool("add_source", "Add a GitHub repository of skills (https://github.com/owner/repo or owner/repo[@branch]) "
              "as a pack. Asks the user; it is pinned to today's commit.", {"repo": {"type": "string"}}, ["repo"]),
        _tool("remove_source", "Remove an added pack and turn its items off.", {"pack": {"type": "string"}},
              ["pack"]),
        _tool("update_source", "Move an added pack to its branch's newest commit (re-scanned).",
              {"pack": {"type": "string"}}, ["pack"]),
        _tool("audit", "Security check of your own setup: skills (yours too), hooks, plugins, MCP servers, "
              "permission switches."),
    ]

    def __init__(self, harness: Any, manager: PackManager):
        self.h = harness
        self.mgr = manager

    def tools(self) -> list[dict[str, Any]]:
        return self.TOOLS

    async def call(self, action: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        handler = getattr(self, "t_" + action, None)
        if handler is None or action not in {t["name"] for t in self.TOOLS}:
            return ToolResult(False, error=f"unknown packs action {action}")
        try:
            result = await handler(dict(args or {}), ctx)
        except (PackError, FetchError, ValueError) as e:
            return ToolResult(False, error=str(e))
        except Exception as e:  # noqa: BLE001 - model-readable, logged
            self.h.log("packs", f"{action} failed: {e!r}")
            return ToolResult(False, error=f"{action} failed: {e}")
        return result if isinstance(result, ToolResult) else ToolResult(True, result)

    def _chat(self, ctx: ToolContext) -> str | None:
        if ctx.chat:
            return ctx.chat
        hub = self.h.components.get("automation")
        return hub.chat_for_session(ctx.session_key) if hub is not None and ctx.session_key else None

    async def t_overview(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return self.mgr.overview()

    async def t_search(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        pack = _str(args, "pack")
        for src in self.mgr.sources():                # the built-in pack downloads on first use
            if (not pack or src.id == pack.lower()) and self.mgr.index(src.id) is None and src.builtin:
                await self.mgr.fetch(src.id)
        limit = max(1, min(args["limit"], 100)) if isinstance(args.get("limit"), int) else 30
        rows = self.mgr.search(_str(args, "query"), pack, _str(args, "kind"), _str(args, "group"), limit)
        return {"items": rows, "count": len(rows)}

    async def t_read(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        pack = _str(args, "pack")
        await flows.ensure_index(self.mgr, pack)
        out = self.mgr.read(pack, _str(args, "item"), _str(args, "file"))
        if out["kind"] == "mcp":
            out["how_to_add"] = ("harness.add_vm_server with this command and args; put the env names as secrets "
                                 "(the user enters them in Dictator → Secrets)")
        return ToolResult(True, out, fence=secrets.token_hex(6))

    async def t_enable(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return await flows.enable(self.h, self.mgr, _str(args, "pack"), _list(args.get("items")),
                                  group=_str(args, "group"), chat=self._chat(ctx), by_agent=True)

    async def t_disable(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return await flows.disable(self.mgr, _str(args, "pack"), _list(args.get("items")), group=_str(args, "group"),
                                   everything=args.get("all") is True)

    async def t_add_source(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return await flows.add(self.h, self.mgr, _str(args, "repo"), chat=self._chat(ctx), by_agent=True)

    async def t_remove_source(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        await self.mgr.remove_source(_str(args, "pack"))
        return {"removed": _str(args, "pack")}

    async def t_update_source(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        src = self.mgr.source(_str(args, "pack"))
        if self.mgr.enabled(src.id) and not await flows.confirm(
                self.h, f"Update the skill pack {src.id} to its newest commit?",
                f"{src.url}: the {len(self.mgr.enabled(src.id))} item(s) that are on will follow the new text.",
                self._chat(ctx), f"skill-pack-update|{src.id}"):
            return {"updated": False, "declined": True}
        src = await self.mgr.update_source(src.id)
        return {"pack": src.id, "commit": src.short}

    async def t_audit(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return await flows.audit(self.h)
