"""Host-side MCP servers, "Windows servers" (port of MacMCP.swift, study 06 §2.2).

Stored in `mcp.json` as `{servers: [...], builtIns: []}`; at most 20; id `^[a-z0-9][a-z0-9-]{0,31}$`. Each tool has
a rule allow|confirm|deny, Ask (confirm) by default. "Always" on an approval rewrites the tool's rule (allow or
deny) instead of keeping a remembered answer, as upstream. Remote (http) servers are kept in the config but run
only through the remote-MCP part, which is not in this package.

A server may have an Adapter (winctl/chrome.py for Chrome): it picks the configuration a call really runs with
(which browser; for an acting watch run a separate process "<id>~<name>"), may switch to a fallback when a call
fails (the call is then retried once, with a note), and describes the server for the agent's tool list.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..contracts import BROWSER_SERVER, ConfirmRequest, ConfirmResult, browser_download_dir
from ..core.jsonstore import JsonStore
from . import l10n
from .mcp_client import MCPError, StdioMCPClient
from .mcp_import import MCPImport
from .policy import RULES, loosens

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MAX_SERVERS = 20
RESULT_LIMIT = 60_000
ARGS_SHOWN = 600
SAFE_RE = re.compile(
    r"^(Xcode)?(Get|List|LS|Glob|Grep|Read|Search|Find|Show|Describe|Fetch|Lookup|View|Inspect|Status|Documentation)"
    r"|^(get|list|read|search|find|show|describe|fetch|lookup|view|inspect|status)(_|[A-Z]|$)")
AGENT_ARGUMENTS = ("_teleharness", "_agent")

Confirm = Callable[[ConfirmRequest], Awaitable[ConfirmResult]]


def looks_safe(tool: str) -> bool:
    """Read-only-looking tool names (UI default suggestions only; the rule is still Ask)."""
    return bool(SAFE_RE.search(tool))


def base_id(server_id: str) -> str:
    """"chrome~acting" -> "chrome": the saved server a separate process of it belongs to."""
    return server_id.split("~", 1)[0]


def start_backoff(failures: int) -> float:
    return min(600.0, 15.0 * 2 ** max(0, failures - 1))


@dataclass
class ServerConfig:
    id: str
    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    secrets: list[str] = field(default_factory=list)
    enabled: bool = True
    rules: dict[str, str] = field(default_factory=dict)
    setupHint: str = ""

    def rule(self, tool: str) -> str:
        rule = self.rules.get(tool, "confirm")
        return rule if rule in RULES else "confirm"

    @property
    def is_remote(self) -> bool:
        return bool(self.url)

    @property
    def command_line(self) -> str:
        if self.url:
            return self.url
        return " ".join(f'"{p}"' if " " in p else p for p in [self.command, *self.args])

    @classmethod
    def from_json(cls, obj: dict[str, Any]) -> ServerConfig:
        def strs(v: Any) -> list[str]:
            return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []

        def smap(v: Any) -> dict[str, str]:
            return {str(k): x for k, x in v.items() if isinstance(x, str)} if isinstance(v, dict) else {}

        return cls(id=str(obj.get("id", "")), name=str(obj.get("name") or obj.get("id", "")),
                   command=str(obj.get("command") or ""), args=strs(obj.get("args")),
                   url=obj.get("url") if isinstance(obj.get("url"), str) and obj.get("url") else None,
                   env=smap(obj.get("env")), secrets=strs(obj.get("secrets")),
                   enabled=obj.get("enabled") if isinstance(obj.get("enabled"), bool) else True,
                   rules={k: v for k, v in smap(obj.get("rules")).items() if v in RULES},
                   setupHint=str(obj.get("setupHint") or ""))

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def _launch_key(s: ServerConfig) -> tuple[Any, ...]:
    return s.command, tuple(s.args), s.url, tuple(sorted(s.env.items())), tuple(s.secrets), s.enabled


@dataclass
class Adapter:
    """How one saved server's calls run (registered in MCPServers.adapters under the server's id)."""
    # (saved config, acting) -> the configuration the process runs with; its id may be "<id>~<name>"
    effective: Callable[[ServerConfig, bool], ServerConfig] = lambda server, acting: server
    # (saved config, acting, error) -> a note when it switched to a fallback (the call is retried once), "" = no
    recover: Callable[[ServerConfig, bool, str], str] = lambda server, acting, error: ""
    # saved config -> one line for the agent's tool list ("" = none)
    describe: Callable[[ServerConfig], str] = lambda server: ""


def validate_server(server: ServerConfig) -> None:
    if not ID_RE.match(server.id):
        raise ValueError("the id must be 1-32 lowercase letters, digits or dashes, starting with a letter or digit")
    if not server.name.strip():
        raise ValueError("the server needs a name")
    if server.url:
        u = server.url.lower()
        local = re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", u)
        if not (u.startswith("https://") or local):
            raise ValueError("a server address must be https (or http on 127.0.0.1/localhost)")
    elif not server.command.strip():
        raise ValueError("the server needs a command")
    for key in server.env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"{key} isn't a valid environment variable name")


def suggest_id(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")[:28] or "server"
    if not base[0].isalnum():
        base = "s" + base
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base[:28]}-{n}"
        n += 1
    return candidate


def path_extras() -> list[str]:
    """Folders where Node/uv/pipx put their launchers for this user (prefixed to PATH, like upstream's brew dirs)."""
    home = Path.home()
    appdata = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
    local = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
    candidates = [Path(appdata) / "npm", home / ".local" / "bin", home / ".cargo" / "bin",
                  Path(local) / "Programs" / "Python" / "Launcher", Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs"]
    return [str(p) for p in candidates if p.is_dir()]


class MCPServers:
    def __init__(self, path: Path, *, confirm: Confirm, secret: Callable[[str], str | None] = lambda name: None,
                 log: Callable[[str], None] = lambda m: None, remember: Callable[[str], None] = lambda t: None,
                 client_factory: Callable[..., Any] = StdioMCPClient, now: Callable[[], float] = time.monotonic,
                 remembered_forget: Callable[[str], None] = lambda key: None,
                 remember_downloads: Callable[[str], None] = lambda t: None):
        self.store = JsonStore(path, lambda: {"servers": [], "builtIns": []})
        self.confirm = confirm
        self.secret = secret
        self.log = log
        self.remember = remember                        # FileGate.remember
        self.remember_downloads = remember_downloads    # the same, limited to the browser's download folder
        self.client_factory = client_factory
        self.now = now
        self.remembered_forget = remembered_forget
        self._clients: dict[str, Any] = {}
        self._tools: dict[str, list[dict[str, Any]]] = {}
        self._failures: dict[str, tuple[int, float, str]] = {}
        self._generation: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._launched: dict[str, tuple[Any, ...]] = {}      # process key -> the launch it was (last) started with
        self.adapters: dict[str, Adapter] = {}

    # ------------------------------------------------------------------ config
    @property
    def all(self) -> list[ServerConfig]:
        raw = self.store.value.get("servers", []) if isinstance(self.store.value, dict) else []
        return [ServerConfig.from_json(s) for s in raw if isinstance(s, dict) and s.get("id")]

    def find(self, server_id: str) -> ServerConfig | None:
        return next((s for s in self.all if s.id == server_id), None)

    def save(self, server: ServerConfig) -> ServerConfig:
        validate_server(server)
        old = self.find(server.id)
        relaunch = old is None or _launch_key(old) != _launch_key(server)

        def update(data: dict[str, Any]) -> None:
            servers = [s for s in data.get("servers", []) if isinstance(s, dict)]
            for i, s in enumerate(servers):
                if s.get("id") == server.id:
                    servers[i] = server.to_json()
                    break
            else:
                if len(servers) >= MAX_SERVERS:
                    raise ValueError(f"at most {MAX_SERVERS} servers")
                servers.append(server.to_json())
            data["servers"] = servers
            data.setdefault("builtIns", [])
        self.store.update(update)
        if relaunch:
            self._bump(server.id)
        return server

    def remove(self, server_id: str) -> bool:
        removed = False

        def update(data: dict[str, Any]) -> None:
            nonlocal removed
            before = len(data.get("servers", []))
            data["servers"] = [s for s in data.get("servers", []) if not (isinstance(s, dict) and s.get("id") == server_id)]
            removed = len(data["servers"]) != before
        self.store.update(update)
        self._bump(server_id)
        return removed

    def from_import(self, item: MCPImport, *, server_id: str | None = None, name: str | None = None,
                    secrets: list[str] | None = None) -> ServerConfig:
        name = name or item.suggested_name
        sid = server_id or suggest_id(name, {s.id for s in self.all})
        return ServerConfig(id=sid, name=name, command=item.command, args=list(item.args), url=item.url,
                            env=dict(item.env), secrets=list(secrets or []))

    def add(self, item: MCPImport, **kwargs: Any) -> ServerConfig:
        """The user adds a server in the app (no prompt: they are the one adding it)."""
        server = self.from_import(item, **kwargs)
        self.log(f"mcp server {server.id} added")
        return self.save(server)

    async def add_by_agent(self, item: MCPImport, *, chat: str | None = None, **kwargs: Any) -> ServerConfig:
        server = self.from_import(item, **kwargs)
        validate_server(server)
        result = await self.confirm(ConfirmRequest(
            kind="mcp-add", title=l10n.tr("mcp.add", name=server.name), text=server.command_line,
            allow_always=False, remote_ok=True, chat=chat))
        if result.answer != "approved":
            raise ValueError("the user declined adding this server")
        self.log(f"mcp server {server.id} added by the agent with approval")
        return self.save(server)

    async def set_rule(self, server_id: str, tool: str, rule: str, *, by_agent: bool = False,
                       chat: str | None = None) -> ServerConfig:
        server = self.find(server_id)
        if server is None:
            raise ValueError(f"no MCP server {server_id}")
        if rule not in RULES:
            raise ValueError("rule must be allow, confirm or deny")
        if by_agent and loosens(server.rule(tool), rule):
            result = await self.confirm(ConfirmRequest(
                kind="loosen", title=l10n.tr("mcp.loosen", name=server.name, tool=tool, rule=l10n.tr(f"rule.{rule}")),
                allow_always=False, remote_ok=False, chat=chat))
            if result.answer != "approved":
                raise ValueError("the user declined loosening this rule")
        server.rules[tool] = rule
        return self.save(server)

    def set_enabled(self, server_id: str, enabled: bool) -> ServerConfig:
        server = self.find(server_id)
        if server is None:
            raise ValueError(f"no MCP server {server_id}")
        server.enabled = enabled
        return self.save(server)

    def _bump(self, server_id: str) -> None:
        """The saved server changed: its processes (its "<id>~..." ones too) start again on the next call."""
        keys = {server_id} | {k for k in (*self._clients, *self._failures, *self._launched)
                              if k.startswith(server_id + "~")}
        for key in keys:
            self._generation[key] = self._generation.get(key, 0) + 1
            self._failures.pop(key, None)
            self._tools.pop(key, None)
            self._launched.pop(key, None)
            self._stop_later(self._clients.pop(key, None))

    def restart(self, server_id: str) -> None:
        """Start the server's processes again on the next call (an Adapter's choice changed)."""
        self._bump(server_id)

    @staticmethod
    def _stop_later(client: Any) -> None:
        if client is not None:
            try:
                asyncio.get_running_loop().create_task(client.stop())
            except RuntimeError:
                pass

    def effective(self, server: ServerConfig, acting: bool = False) -> ServerConfig:
        """The configuration a call to `server` runs with (the saved one unless an Adapter says otherwise)."""
        adapter = self.adapters.get(server.id)
        if adapter is None:
            return server
        try:
            return adapter.effective(server, acting)
        except Exception as e:  # noqa: BLE001 - a broken adapter must not take the server down
            self.log(f"mcp {server.id}: {e}")
            return server

    # ------------------------------------------------------------------ processes
    def environment(self, server: ServerConfig) -> dict[str, str]:
        env = dict(os.environ)
        path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
        env[path_key] = os.pathsep.join(path_extras() + [env.get(path_key, "")])
        env.update(server.env)
        if base_id(server.id) == BROWSER_SERVER:
            # downloads and other output files in one known folder, named by absolute paths in the answers (the
            # agent's workspace is elsewhere; an acting watch sends back only what Chrome saved there)
            for name, value in (("PLAYWRIGHT_MCP_OUTPUT_DIR", str(browser_download_dir())),
                                ("PLAYWRIGHT_MCP_FILE_PATHS", "absolute")):
                if name not in server.env:
                    env[name] = value
        for name in server.secrets:
            value = self.secret(name)
            if value is not None:
                env[name] = value
        return env

    @staticmethod
    def expand_args(args: list[str]) -> list[str]:
        home = str(Path.home())
        return [home + a[1:] if a == "~" or a.startswith(("~/", "~\\")) else a for a in args]

    async def client(self, server: ServerConfig) -> Any:
        if server.is_remote:
            raise MCPError(f"{server.name} is an online server; online servers are connected through Plugins")
        lock = self._locks.setdefault(server.id, asyncio.Lock())
        async with lock:
            launch = _launch_key(server)
            existing = self._clients.get(server.id)
            if existing is not None and self._launched.get(server.id) != launch:
                # the same server now runs differently (an Adapter switched to its fallback): a new process
                self._clients.pop(server.id, None)
                self._tools.pop(server.id, None)
                await existing.stop()
                existing = None
            if existing is not None and existing.alive:
                return existing
            if self._launched.get(server.id) != launch:
                self._failures.pop(server.id, None)          # an earlier failure was another launch
            self._launched[server.id] = launch
            failed = self._failures.get(server.id)
            if failed:
                count, at, message = failed
                wait = start_backoff(count) - (self.now() - at)
                if wait > 0:
                    raise MCPError(f"{server.name} failed to start ({message}); next try in {math.ceil(wait)} s")
            generation = self._generation.get(server.id, 0)
            client = self.client_factory(server.command, self.expand_args(server.args), self.environment(server),
                                         cwd=str(Path.home()), on_note=lambda text: self.log(f"{server.id}: {text}"))
            try:
                await client.start()
                tools = await client.list_tools()
            except Exception as e:  # noqa: BLE001
                count = (failed[0] if failed else 0) + 1
                self._failures[server.id] = (count, self.now(), str(e)[:300])
                self.log(f"mcp {server.id} failed to start: {e}")
                await client.stop()
                raise MCPError(str(e)) from None
            if self._generation.get(server.id, 0) != generation:   # the config changed while starting
                await client.stop()
                raise MCPError(f"{server.name} changed while starting; try again")
            self._failures.pop(server.id, None)
            self._clients[server.id] = client
            self._tools[server.id] = tools
            self.log(f"mcp {server.id} started with {len(tools)} tools")
            return client

    async def tools(self, server: ServerConfig, acting: bool = False) -> list[dict[str, Any]]:
        run = self.effective(server, acting)
        client = self._clients.get(run.id)
        if run.id not in self._tools or client is None or not client.alive \
                or self._launched.get(run.id) != _launch_key(run):
            await self.client(run)
        return self._tools.get(run.id, [])

    async def catalog(self) -> list[dict[str, Any]]:
        out = []
        for server in self.all:
            entry: dict[str, Any] = {"id": server.id, "name": server.name, "enabled": server.enabled}
            adapter = self.adapters.get(server.id)
            if adapter is not None and server.enabled:
                try:
                    note = adapter.describe(server)
                except Exception:  # noqa: BLE001
                    note = ""
                if note:
                    entry["note"] = note
            if server.enabled:
                try:
                    tools = await self.tools(server)
                    entry["tools"] = [{"name": t["name"], "description": t.get("description", ""),
                                       "inputSchema": t.get("inputSchema", {"type": "object"}),
                                       "rule": server.rule(t["name"])}
                                      for t in tools if server.rule(t["name"]) != "deny"]
                except MCPError as e:
                    entry["error"] = str(e)
            out.append(entry)
        return out

    async def stop_all(self) -> None:
        clients = list(self._clients.values())
        self._clients.clear()
        await asyncio.gather(*(c.stop() for c in clients), return_exceptions=True)

    # ------------------------------------------------------------------ calls
    async def call(self, server_id: str, tool: str, arguments: dict[str, Any] | None, *, chat: str | None = None,
                   tainted: bool = False, acting: bool = False) -> str:
        arguments = {k: v for k, v in (arguments or {}).items() if k not in AGENT_ARGUMENTS}
        server = self.find(server_id)
        if server is None:
            raise MCPError(f"no MCP server {server_id}; call list_mac_tools")
        if not server.enabled:
            raise MCPError(f"{server.name} is turned off in Dictator")
        rule = server.rule(tool)
        if rule == "deny":
            self.log(f"{server.id}.{tool} denied by the user's rule")
            raise MCPError(f"the user doesn't allow {server.name} → {tool}")
        summary = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
        # a watch run that acts: the proxy guard already narrowed it to opening the posted links and clicking there,
        # which the user approved when they turned acting on
        if rule == "confirm" or (tainted and not acting and not looks_safe(tool)):
            text = summary if len(summary) <= ARGS_SHOWN else summary[:ARGS_SHOWN] + "…"
            key = f"mcp:{server.id}.{tool}"
            result = await self.confirm(ConfirmRequest(kind="mcp-tool", title=f"{server.name}: {tool}", text=text,
                                                       key=key, allow_always=not tainted, remote_ok=True, chat=chat))
            if result.always and result.answer in ("approved", "declined"):
                # "Always" becomes the tool's rule (visible and editable in the server's settings).
                self.remembered_forget(key)
                server.rules[tool] = "allow" if result.answer == "approved" else "deny"
                self.save(server)
                self.log(f"{server.id}.{tool} always {'allowed' if result.answer == 'approved' else 'denied'}")
            if result.answer != "approved":
                self.log(f"{server.id}.{tool} declined")
                raise MCPError(f"the user declined {server.name} → {tool}")
        try:
            text = await self._run(self.effective(server, acting), tool, arguments)
        except MCPError as e:
            adapter = self.adapters.get(server.id)
            try:
                note = adapter.recover(server, acting, str(e)) if adapter is not None else ""
            except Exception:  # noqa: BLE001
                note = ""
            if not note:
                raise
            self.log(f"{server.id}.{tool}: switched to the fallback, trying once more")
            try:
                text = await self._run(self.effective(server, acting), tool, arguments)
            except MCPError as again:
                raise MCPError(f"{note}\n{again}") from None
            text = f"[{note}]\n{text}"
        self._remember_result(server, text, tainted=tainted)
        return text

    def _remember_result(self, server: ServerConfig, text: str, *, tainted: bool) -> None:
        """Feed a result's file paths to the file gate. Never the agent's own arguments (it could name any file),
        never a tainted session's results, and from the browser only files in its download folder (a web page can
        write any path)."""
        if tainted:
            return
        if base_id(server.id) == BROWSER_SERVER:
            self.remember_downloads(text)
        else:
            self.remember(text)

    async def _run(self, run: ServerConfig, tool: str, arguments: dict[str, Any]) -> str:
        client = await self.client(run)
        if tool not in {t["name"] for t in self._tools.get(run.id, [])}:
            raise MCPError(f"{run.name} has no tool {tool}; call list_mac_tools")
        self.log(f"{run.id}.{tool} called")
        text, is_error = await client.call_tool(tool, arguments)
        if len(text) > RESULT_LIMIT:
            text = text[:RESULT_LIMIT] + "\n[truncated]"
        if is_error:
            raise MCPError(text or f"{tool} failed")
        return text
