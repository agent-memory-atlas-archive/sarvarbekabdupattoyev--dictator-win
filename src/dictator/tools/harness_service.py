"""Service `harness` (the parts of HarnessTools.swift that make sense on Windows; timeout 330).

Rule from upstream: anything that loosens security or raises spend asks the user first; tightening is immediate.
"""
from __future__ import annotations

import re
from typing import Any

from ..contracts import ConfirmRequest, ToolContext
from .kit import Service, ToolFailure, bool_arg, caller_chat, int_arg, text_arg, tool

VM_SERVER_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
RESERVED_IDS = frozenset({"telegram", "mac", "secrets", "tasks", "widgets", "plugins", "macmcp", "harness", "memory",
                          "web", "media", "gmail", "phone"})
WINDOWS = ("overview", "plugins", "model", "telegram", "pc", "secrets", "memory", "activity")


class HarnessService(Service):
    name = "harness"
    timeout = 330
    instructions = ("Dictator itself: status, model, daily request limit, internet, command approvals, extra MCP "
                    "servers for you, and its windows. Loosening security or raising spend asks the user first.")
    unavailable = "harness settings are not available in this mode"
    TOOLS = [
        tool("expand_history", "Call alone to restore a folded part of this conversation for the next model step.",
             {"ref": {"type": "string"}}, ["ref"]),
        tool("status", "Dictator's state: model and provider, requests today vs the limit, internet, plugins, agents, "
             "automations."),
        tool("list_models", "Models the user allowed, and the current one."),
        tool("set_model", "Switch the model (and optionally the reasoning effort) for every chat.",
             {"model": {"type": "string"}, "effort": {"type": "string", "enum": ["", "low", "medium", "high"]}}),
        tool("set_daily_limit", "Set the daily model request limit (0 = unlimited). Raising or removing it asks the "
             "user.", {"limit": {"type": "integer", "minimum": 0}}, ["limit"]),
        tool("set_internet", "Turn your internet access on or off. Turning it on asks the user.",
             {"enabled": {"type": "boolean"}}, ["enabled"]),
        tool("set_auto_approve", "Auto-approve your commands, or ask the user for each. Turning it on asks the user.",
             {"enabled": {"type": "boolean"}}, ["enabled"]),
        tool("add_vm_server", "Add an MCP server that runs next to you (stdio), with named secrets from Dictator as "
             "its environment. The user approves; you restart after this reply.",
             {"id": {"type": "string"}, "command": {"type": "string"}, "args": {"type": "array",
                                                                                "items": {"type": "string"}},
              "secrets": {"type": "array", "items": {"type": "string"}}}, ["id", "command"]),
        tool("remove_vm_server", "Remove an MCP server added with add_vm_server.", {"id": {"type": "string"}}, ["id"]),
        tool("list_vm_servers", "MCP servers added with add_vm_server."),
        tool("show_window", "Open a section of Dictator's window for the user.",
             {"section": {"type": "string", "enum": list(WINDOWS)}}, ["section"]),
        tool("recent_log", "The last lines of Dictator's activity journal (secrets are masked).",
             {"lines": {"type": "integer", "minimum": 1, "maximum": 400}, "filter": {"type": "string"}}),
    ]

    async def _ask(self, title: str, text: str, ctx: ToolContext, kind: str = "loosen") -> bool:
        request = ConfirmRequest(kind=kind, title=title, text=text, allow_always=False, chat=caller_chat(self.h, ctx))
        return await self.h.approvals.approved(request)

    async def t_expand_history(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        ref = text_arg(args, "ref")
        if not re.fullmatch(r"[a-f0-9]{20}", ref):
            raise ToolFailure("Use the reference from the folded messages.")
        return "dictator-history:" + ref

    async def t_status(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        cfg = self.h.config
        out: dict[str, Any] = {"phase": self.h.status.phase, "model": cfg.model, "effort": cfg.effort or "default",
                               "provider": cfg.provider, "daily_limit": cfg.dailyRequestLimit or "unlimited",
                               "internet": cfg.internet, "auto_approve": cfg.autoApprove, "run_mode": cfg.runMode,
                               "lockdown": cfg.lockdown}
        usage = self.h.components.get("usage")
        if usage is not None and hasattr(usage, "requests_today"):
            try:
                out["requests_today"] = usage.requests_today()
            except Exception:
                pass
        hub = self.h.components.get("automation")
        if hub is not None:
            out["agents"] = [a.name for a in hub.agents.visible()]
            out["automations"] = len(hub.automations.all)
            out["background_tasks_running"] = len(hub.tasks.running())
        plugins = self.h.components.get("plugins")
        if plugins is not None:
            out["plugins_installed"] = sorted(plugins.installed())
        memory = self.h.components.get("memory")
        if memory is not None:
            out["memory"] = memory.settings()
        return out

    async def t_list_models(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        cfg = self.h.config
        return {"current": cfg.model, "allowed": cfg.allowedModels or [cfg.model], "fast": cfg.fastModel or None}

    async def t_set_model(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        cfg = self.h.config
        model = text_arg(args, "model") or cfg.model
        if cfg.allowedModels and model not in cfg.allowedModels:
            raise ToolFailure(f"{model} isn't one of the models the user allowed: {', '.join(cfg.allowedModels)}")
        changes: dict[str, Any] = {"model": model}
        effort = args.get("effort")
        if isinstance(effort, str):
            changes["effort"] = effort
        self.h.config_store.set(**changes)
        self.log(f"model set to {model}")
        return {"model": model, "effort": changes.get("effort", cfg.effort) or "default",
                "note": "Takes effect from the next message."}

    async def t_set_daily_limit(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        limit = int_arg(args, "limit")
        if limit is None or limit < 0:
            raise ToolFailure("limit must be 0 (unlimited) or more")
        current = self.h.config.dailyRequestLimit
        raising = limit == 0 and current != 0 or (current != 0 and limit > current)
        if raising and not await self._ask("Raise the daily request limit?",
                                           f"{current or 'unlimited'} → {limit or 'unlimited'}", ctx):
            raise ToolFailure("The user declined raising the limit.")
        self.h.config_store.set(dailyRequestLimit=limit)
        return {"daily_limit": limit or "unlimited"}

    async def t_set_internet(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        enabled = bool_arg(args, "enabled")
        if enabled is None:
            raise ToolFailure("enabled is required")
        if enabled and not self.h.config.internet and not await self._ask("Turn the agent's internet on?", "", ctx):
            raise ToolFailure("The user declined turning internet on.")
        self.h.config_store.set(internet=enabled)
        return {"internet": enabled, "note": "The agent restarts after this reply to apply it."}

    async def t_set_auto_approve(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        enabled = bool_arg(args, "enabled")
        if enabled is None:
            raise ToolFailure("enabled is required")
        if enabled and not self.h.config.autoApprove and not await self._ask(
                "Let the agent run commands without asking?", "", ctx):
            raise ToolFailure("The user declined.")
        self.h.config_store.set(autoApprove=enabled)
        return {"auto_approve": enabled}

    async def t_list_vm_servers(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return {"servers": list(self.h.config.vmServers)}

    async def t_add_vm_server(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        server_id = text_arg(args, "id").lower()
        if not VM_SERVER_ID.match(server_id) or server_id in RESERVED_IDS:
            raise ToolFailure("id must be a-z 0-9 and -, up to 32 characters, and not a built-in service name")
        command = text_arg(args, "command")
        if not command:
            raise ToolFailure("command is required")
        extra = [str(a) for a in args.get("args") or [] if isinstance(a, (str, int, float))]
        secrets = [str(s).upper() for s in args.get("secrets") or [] if isinstance(s, str)]
        shown = " ".join([command, *extra]) + (f"\nsecrets: {', '.join(secrets)}" if secrets else "")
        if not await self._ask(f"Add the MCP server “{server_id}” for the agent?", shown, ctx, kind="mcp-server"):
            raise ToolFailure("The user declined adding this server.")
        servers = [s for s in self.h.config.vmServers if s.get("id") != server_id]
        servers.append({"id": server_id, "command": command, "args": extra, "secrets": secrets})
        retired = [r for r in self.h.config.retiredVMServers if r != server_id]
        self.h.config_store.set(vmServers=servers, retiredVMServers=retired)
        return {"id": server_id, "added": True, "note": "You restart after this reply; its tools appear as "
                f"mcp__{server_id}__<tool>."}

    async def t_remove_vm_server(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        server_id = text_arg(args, "id").lower()
        servers = [s for s in self.h.config.vmServers if s.get("id") != server_id]
        if len(servers) == len(self.h.config.vmServers):
            raise ToolFailure(f"no server {server_id}; see list_vm_servers")
        self.h.config_store.set(vmServers=servers,
                                retiredVMServers=sorted({*self.h.config.retiredVMServers, server_id}))
        return {"id": server_id, "removed": True}

    async def t_show_window(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        section = text_arg(args, "section")
        if section not in WINDOWS:
            raise ToolFailure(f"section must be one of {', '.join(WINDOWS)}")
        ui = self.h.components.get("ui")
        if ui is None or not hasattr(ui, "show_section"):
            raise ToolFailure("Dictator's window isn't available right now")
        ui.show_section(section)
        return {"shown": section}

    async def t_recent_log(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        count = min(max(int_arg(args, "lines") or 60, 1), 400)
        needle = text_arg(args, "filter").lower()
        lines = self.h.journal.tail(2000)
        if needle:
            lines = [x for x in lines if needle in x.lower()]
        return {"lines": [self.h.journal.redact(x) for x in lines[-count:]]}
