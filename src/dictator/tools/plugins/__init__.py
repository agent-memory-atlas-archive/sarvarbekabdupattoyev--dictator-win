"""Plugins: the `.md` library, integrations.json, the connect resolver and the `plugins` tool service
(port of Plugins/Integrations/PluginTools.swift, study 06 §1.1, §1.2, §1.5).

Install flow as upstream: `install_plugin`/`connect` reply with the plugin's setup and guide; the guest bridge
(harness_mcp.py) writes them, runs the setup and reports `plugin_installed`. The app can also install through
`harness.components["vm_jobs"]` (job `plugin_setup`). In native mode the agent runs on the user's PC, so no setup
script runs before the user approved that exact script (ConfirmRequest kind "plugin-setup").
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ...contracts import ConfirmRequest, ToolContext
from ...core.jsonstore import JsonStore, atomic_write_bytes
from ..kit import Service, ToolFailure, caller_chat, text_arg, tool
from .manifest import (
    BUNDLED,
    MAC_ONLY,
    ManifestError,
    PluginCommand,
    PluginManifest,
    PluginSecret,
    guide_text,
    load_folder,
    parse,
    valid_id,
    valid_secret_name,
)

__all__ = ["PluginManager", "PluginsService", "PluginManifest", "parse"]

MAX_CUSTOM = 40
MAX_TEXT = 32 * 1024
MAX_FILE = 64 * 1024
DEFAULTS = ("telegram-miniapp",)
SETUP_TIMEOUT = 660.0

ALIASES = {"google mail": "gmail", "email": "gmail", "mail": "gmail", "inbox": "gmail", "git hub": "github",
           "repo": "github", "repos": "github", "fly": "fly", "flyio": "fly", "fly io": "fly", "browser": "playwright",
           "chrome": "playwright", "chromium": "playwright", "web": "playwright", "files": "files",
           "folder": "files", "blender 3d": "blender", "3d": "blender", "pdf": "pdf", "google calendar": "calendar",
           "gcal": "calendar", "schedule": "calendar", "agenda": "calendar", "meetings": "calendar",
           "todo": "todoist", "todos": "todoist", "tasks": "todoist", "to do": "todoist", "forecast": "weather",
           "issues": "linear", "notes": "notion", "wiki": "notion", "twitter": "x", "tweets": "x", "x twitter": "x",
           "bsky": "bluesky", "blue sky": "bluesky", "masto": "mastodon", "fediverse": "mastodon",
           "subreddit": "reddit", "hn": "hackernews", "hacker news": "hackernews", "yt": "youtube",
           "you tube": "youtube"}
STOP_WORDS = frozenset("my the a an to connect use with account app please hook up set setup plugin integration and"
                       .split())


def words(text: str) -> list[str]:
    cleaned = "".join(c if c.isalnum() else " " for c in text.lower())
    return [w for w in cleaned.split() if w not in STOP_WORDS]


def resolve(query: str, candidates: list[tuple[str, str, str]]) -> str | None:
    ws = words(query)
    if not ws:
        return None
    ids = {c[0] for c in candidates}
    phrase = " ".join(ws)
    alias = ALIASES.get(phrase) or ALIASES.get("".join(ws)) or next((ALIASES[w] for w in ws if w in ALIASES), None)
    if alias and alias in ids:
        return alias
    exact = next((c[0] for c in candidates if c[0] in (phrase, "-".join(ws)) or c[0] in ws), None)
    if exact:
        return exact
    scored = []
    for cid, name, summary in candidates:
        nw, sw = words(name), words(summary)
        score = sum((3 if w in nw else 0) + (1 if w in sw and len(w) > 3 else 0) for w in ws)
        if score:
            scored.append((score, cid))
    scored.sort(reverse=True)
    if scored and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return scored[0][1]
    return None


def links(text: str) -> list[str]:
    found = []
    for m in re.finditer(r"(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/[^\s)]*)?", text, re.I):
        link = m.group(0).strip(".,;:")
        if "@" in link or link.lower().endswith(".env") or ("/" not in link and link.count(".") < 1):
            continue
        if not link.lower().startswith("http"):
            link = "https://" + link
        if not link.lower().startswith("https://"):
            continue
        found.append(link)
    pages = [x for x in found if len(x.split("/", 3)) > 3 and x.split("/", 3)[3]]
    out: list[str] = []
    for x in pages or found:
        if x not in out:
            out.append(x)
    return out


@dataclass
class Integration:
    id: str
    name: str
    summary: str = ""
    secrets: list[dict[str, str]] = field(default_factory=list)
    setup: str = ""
    guide: str = ""
    custom: bool = False
    commands: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def from_manifest(cls, m: PluginManifest, custom: bool) -> Integration:
        return cls(id=m.id, name=m.name, summary=m.summary, secrets=[asdict(s) for s in m.secrets], setup=m.setup,
                   guide=m.guide, custom=custom, commands=[asdict(c) for c in m.commands])

    def manifest(self) -> PluginManifest:
        return PluginManifest(id=self.id, name=self.name, summary=self.summary,
                              secrets=[PluginSecret(**s) for s in self.secrets], setup=self.setup, guide=self.guide,
                              commands=[PluginCommand(**c) for c in self.commands])


class PluginManager:
    """Built-in + user `.md` plugins and their installed state."""

    def __init__(self, harness: Any, *, builtin: Path | None = BUNDLED, user_dir: Path | None = None):
        self.h = harness
        self.builtin_dir = builtin
        self.user_dir = user_dir if user_dir is not None else harness.paths.home / "plugins"
        self.state = JsonStore(harness.paths.state_file("integrations.json"),
                               lambda: {"custom": [], "installed": {}, "declined": []})
        self._removed_at: dict[str, float] = {}
        self._user_cache: tuple[str, list[tuple[Path, PluginManifest]]] | None = None
        self._builtin = [(p, m) for p, m in load_folder(builtin) if m.id not in MAC_ONLY]
        self.open_url = lambda url: webbrowser.open(url)

    # --- library ---
    def builtin(self) -> list[PluginManifest]:
        return [m for _p, m in self._builtin]

    def user_files(self) -> list[tuple[Path, PluginManifest]]:
        folder = self.user_dir
        if folder is None or not folder.is_dir():
            return []
        stamp = "|".join(f"{p.name}:{p.stat().st_mtime_ns}:{p.stat().st_size}" for p in sorted(folder.glob("*.md")))
        if self._user_cache is None or self._user_cache[0] != stamp:
            builtin_ids = {m.id for m in self.builtin()} | MAC_ONLY
            self._user_cache = (stamp, [(p, m) for p, m in load_folder(folder) if m.id not in builtin_ids])
        return self._user_cache[1]

    def _stored(self) -> dict[str, Any]:
        value = self.state.value
        if not isinstance(value, dict):
            value = {"custom": [], "installed": {}, "declined": []}
        value.setdefault("custom", [])
        value.setdefault("installed", {})
        value.setdefault("declined", [])
        return value

    def all(self) -> list[Integration]:
        out = [Integration.from_manifest(m, False) for m in self.builtin() if m.kind == "vm"]
        files = [m for _p, m in self.user_files()]
        out += [Integration.from_manifest(m, True) for m in files if m.kind == "vm"]
        taken = {i.id for i in out} | {m.id for m in files}
        for entry in self._stored()["custom"]:
            try:
                item = Integration(**entry)
            except TypeError:
                continue
            if item.id not in taken:
                out.append(item)
        return out

    def mcp_presets(self) -> list[PluginManifest]:
        return [m for m in self.builtin() if m.kind == "mcp"] + [m for _p, m in self.user_files() if m.kind == "mcp"]

    def find(self, plugin_id: str) -> Integration | None:
        return next((i for i in self.all() if i.id == plugin_id), None)

    def installed(self) -> dict[str, str]:
        return dict(self._stored()["installed"])

    def is_installed(self, plugin_id: str) -> bool:
        return plugin_id in self._stored()["installed"]

    def mark_installed(self, plugin_id: str, ok: bool, started: float | None = None) -> bool:
        removed = self._removed_at.get(plugin_id)
        if ok and started is not None and removed is not None and removed >= started:
            return False  # removed while it installed: keep it removed

        def change(d: dict[str, Any]) -> None:
            if ok:
                d["installed"][plugin_id] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                if plugin_id in d["declined"]:
                    d["declined"].remove(plugin_id)
            else:
                d["installed"].pop(plugin_id, None)
        self._stored()
        self.state.update(change)
        self.h.log("plugins", f"{plugin_id} {'installed' if ok else 'setup failed'}")
        return True

    def remove(self, plugin_id: str) -> str:
        item = self.find(plugin_id)
        if item is None:
            raise ToolFailure(f"no plugin {plugin_id}; see list_plugins")
        self._removed_at[plugin_id] = time.time()

        def change(d: dict[str, Any]) -> None:
            d["installed"].pop(plugin_id, None)
            if plugin_id in DEFAULTS and plugin_id not in d["declined"]:
                d["declined"].append(plugin_id)
            d["custom"] = [c for c in d["custom"] if c.get("id") != plugin_id]
        self._stored()
        self.state.update(change)
        if item.custom and self.user_dir is not None:
            for path, manifest in self.user_files():
                if manifest.id == plugin_id:
                    path.unlink(missing_ok=True)
                    self._user_cache = None
        return "deleted" if item.custom else "marked not installed"

    def save_custom(self, manifest: PluginManifest) -> Path:
        if manifest.id in {m.id for m in self.builtin()} | MAC_ONLY:
            raise ToolFailure(f"{manifest.id} is a built-in plugin; pick another id")
        if len(manifest.setup) > MAX_TEXT or len(manifest.guide) > MAX_TEXT:
            raise ToolFailure("keep the setup and the guide under 32 KB each")
        text = manifest.markdown
        if len(text.encode()) > MAX_FILE:
            raise ToolFailure("a plugin file can be 64 KB at most")
        existing = [m for _p, m in self.user_files()]
        if manifest.id not in {m.id for m in existing} and len(existing) >= MAX_CUSTOM:
            raise ToolFailure(f"there are already {MAX_CUSTOM} custom plugins; remove one first")
        assert self.user_dir is not None
        self.user_dir.mkdir(parents=True, exist_ok=True)
        path = self.user_dir / f"{manifest.id}.md"
        atomic_write_bytes(path, text.encode("utf-8"))
        self._user_cache = None
        return path

    def commands(self) -> list[tuple[str, PluginCommand]]:
        """Slash commands of installed plugins: [(plugin id, command)]."""
        out = []
        installed = self.installed()
        for item in self.all():
            if item.id in installed:
                out += [(item.id, PluginCommand(**c)) for c in item.commands]
        return out

    # --- install ---
    def stored_secrets(self) -> set[str]:
        try:
            return set(self.h.secrets.env_names())
        except Exception:
            return set()

    def payload(self, item: Integration) -> dict[str, Any]:
        stored = self.stored_secrets()
        return {"id": item.id, "name": item.name, "summary": item.summary, "kind": "vm",
                "secrets": [{**s, "stored": s["name"] in stored} for s in item.secrets],
                "installed": self.is_installed(item.id), "setup": item.setup, "guide": item.guide}

    @property
    def native(self) -> bool:
        return getattr(self.h.config, "runMode", "native") != "docker"

    async def approve_setup(self, item: Integration, chat: str | None) -> bool:
        """Native mode: the setup script would run on the user's PC; the user must approve this exact script."""
        if not self.native or not item.setup.strip():
            return True
        digest = hashlib.sha256(item.setup.encode()).hexdigest()[:16]
        request = ConfirmRequest(kind="plugin-setup", title=f"Run the setup of plugin “{item.name}” on this PC?",
                                 text=item.setup[:4000], key=f"plugin-setup|{item.id}|{digest}",
                                 allow_always=True, remote_ok=False, chat=chat, lifetime=170.0)
        return await self.h.approvals.approved(request)

    async def install_in_vm(self, plugin_id: str, chat: str | None = None) -> dict[str, Any]:
        """App-initiated install: the setup runs through the vm_jobs queue (upstream `plugin_setup` widget job)."""
        item = self.find(plugin_id)
        if item is None:
            raise ToolFailure(f"no plugin {plugin_id}")
        jobs = self.h.components.get("vm_jobs")
        if jobs is None:
            raise ToolFailure("the agent isn't running, so the plugin can't be installed now")
        if not await self.approve_setup(item, chat):
            raise ToolFailure("the user declined running this plugin's setup")
        started = time.time()
        result = await jobs.run("plugin_setup", {"id": item.id, "setup": item.setup, "guide": item.guide},
                                timeout=SETUP_TIMEOUT)
        ok = bool(result.get("ok", result.get("success", False)))
        self.mark_installed(item.id, ok, started)
        return {"id": item.id, "installed": ok, "output": str(result.get("output", ""))[-3000:]}


def _manifest_from_fields(args: dict[str, Any]) -> PluginManifest:
    plugin_id = text_arg(args, "id").lower()
    if not valid_id(plugin_id):
        raise ToolFailure("id must be lowercase letters, digits and '-', up to 32 characters")
    name = text_arg(args, "name") or plugin_id
    secrets = []
    for s in args.get("secrets") or []:
        if isinstance(s, dict) and valid_secret_name(str(s.get("name", ""))):
            secrets.append(PluginSecret(str(s["name"]), str(s.get("reason", ""))))
        elif isinstance(s, dict):
            raise ToolFailure(f"secret {s.get('name')} must be an environment variable name like API_KEY")
    guide = text_arg(args, "guide")
    if not guide:
        raise ToolFailure("the guide is required")
    return PluginManifest(id=plugin_id, name=name, summary=text_arg(args, "summary"), secrets=secrets,
                          setup=args.get("setup") if isinstance(args.get("setup"), str) else "", guide=guide)


class PluginsService(Service):
    name = "plugins"
    timeout = 700
    instructions = ("Plugins and integrations (PDF, Gmail, GitHub, Slack, deploy targets, custom) installed into your "
                    "workspace; each plugin is a Markdown file with its setup and guide, and its keys live in "
                    "Dictator.")
    unavailable = "plugins are not available in this mode"
    TOOLS = [
        tool("connect", "The one-step way to connect a service when the user says \"connect my Gmail\", \"use "
             "Notion\", \"hook up GitHub\": finds the plugin from loose words, installs it, opens the page where the "
             "user gets the key in their browser and asks for the key in Dictator. Tell the user what to do in one or "
             "two lines (the page is already open), then call request_secret to wait for the key. If nothing matches, "
             "it says how to build the plugin.",
             {"service": {"type": "string", "description": "What the user wants to connect, in their words."}},
             ["service"]),
        tool("list_plugins", "Plugins and integrations available in Dictator, whether each is installed, and which of "
             "its secrets the user has stored."),
        tool("install_plugin", "Install or reinstall a plugin: writes its helper commands to ~/.local/bin and its "
             "usage guide to ~/.harness/plugins/<id>/GUIDE.md, runs its setup, and tells you which secrets are still "
             "missing (ask for them with request_secret). Read the guide before using the plugin.",
             {"id": {"type": "string", "description": "The plugin id from list_plugins."}}, ["id"]),
        tool("create_plugin", "Save a custom plugin, for example one built from a README or docs the user sent, or a "
             "plugin .md file the user attached or linked. Preferred: pass markdown, a complete plugin file (front "
             "matter with id, name, summary, kind vm or mcp, command for mcp, secrets; then the guide; then a "
             "```bash setup block), see ~/.harness/PLUGINS.md. Or pass the fields. Then install it with "
             "install_plugin.",
             {"markdown": {"type": "string", "description": "A complete plugin .md file; when given, the other fields "
                           "are ignored."},
              "id": {"type": "string"}, "name": {"type": "string"}, "summary": {"type": "string"},
              "setup": {"type": "string", "description": "Bash setup script, idempotent."},
              "guide": {"type": "string", "description": "Markdown usage guide with exact commands."},
              "secrets": {"type": "array", "items": {"type": "object", "properties": {
                  "name": {"type": "string"}, "reason": {"type": "string"}}}}}),
        tool("export_plugin", "A plugin as its Markdown file, to show, share or edit and save again with "
             "create_plugin.", {"id": {"type": "string"}}, ["id"]),
        tool("remove_plugin", "Forget a plugin: built-ins are marked not installed, custom ones are deleted.",
             {"id": {"type": "string"}}, ["id"]),
        tool("plugin_installed", "(internal) The guest bridge reports a plugin setup result.",
             {"id": {"type": "string"}, "ok": {"type": "boolean"}}, ["id"]),
    ]

    def __init__(self, harness: Any, manager: PluginManager):
        super().__init__(harness)
        self.plugins = manager
        self._started: dict[str, float] = {}

    def tools(self) -> list[dict[str, Any]]:
        return [t for t in self.TOOLS if t["name"] != "plugin_installed"]

    @property
    def names(self) -> list[str]:
        return [t["name"] for t in self.TOOLS]

    async def _install_payload(self, item: Integration, ctx: ToolContext) -> dict[str, Any]:
        payload = self.plugins.payload(item)
        if not await self.plugins.approve_setup(item, caller_chat(self.h, ctx)):
            payload.pop("setup", None)
            payload.update(installed=False, declined=True,
                           next="The user declined running this plugin's setup on their PC. Tell them it isn't "
                                "installed; don't run its steps another way.")
            return payload
        self._started[item.id] = time.time()
        return payload

    async def t_list_plugins(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        stored = self.plugins.stored_secrets()
        installed = self.plugins.installed()
        plugins = [{"id": i.id, "name": i.name, "summary": i.summary, "installed": i.id in installed,
                    "custom": i.custom, "secrets": [{"name": s["name"], "stored": s["name"] in stored}
                                                    for s in i.secrets],
                    "commands": ["/" + c["name"] for c in i.commands]} for i in self.plugins.all()]
        presets = [{"id": m.id, "name": m.name, "summary": m.summary, "connected": False}
                   for m in self.plugins.mcp_presets()]
        return {"plugins": plugins, "pc_servers": presets}

    async def t_install_plugin(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        plugin_id = text_arg(args, "id").lower()
        item = self.plugins.find(plugin_id)
        if item is None:
            if any(m.id == plugin_id for m in self.plugins.mcp_presets()):
                return await self._connect_pc_server(plugin_id, ctx)
            raise ToolFailure(f"no plugin {plugin_id}; see list_plugins")
        return await self._install_payload(item, ctx)

    async def t_plugin_installed(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        plugin_id = text_arg(args, "id").lower()
        ok = args.get("ok") is True
        if self.plugins.find(plugin_id) is None:
            raise ToolFailure(f"no plugin {plugin_id}")
        kept = self.plugins.mark_installed(plugin_id, ok, self._started.pop(plugin_id, None))
        return {"id": plugin_id, "installed": ok and kept}

    async def t_connect(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        query = text_arg(args, "service")
        candidates = [(i.id, i.name, i.summary) for i in self.plugins.all()]
        candidates += [(m.id, m.name, m.guide[:300]) for m in self.plugins.mcp_presets()]
        plugin_id = resolve(query, candidates)
        if plugin_id is None:
            known = ", ".join(f"{c[0]} ({c[1]})" for c in candidates)
            raise ToolFailure(f'No plugin matches "{query}". Known: {known}. If it is a different service, build the '
                              "plugin now: find its official API, CLI or MCP server, write a plugin file (format in "
                              "~/.harness/PLUGINS.md; list the keys under secrets with where to get them), save it "
                              "with create_plugin markdown, then call connect again.")
        gmail = self.h.components.get("gmail_connector")
        if plugin_id == "gmail" and gmail is not None and gmail.configured():
            if gmail.signed_in():
                return {"id": "gmail", "kind": "google", "name": "Gmail", "connected": True,
                        "next": "Gmail is connected with Sign in with Google: use mcp__gmail__search, read, draft, "
                                "send and modify. Don't install the gmail plugin."}
            asyncio.ensure_future(gmail.sign_in())
            return {"id": "gmail", "kind": "google", "name": "Gmail",
                    "next": "The Google sign-in page opened in the user's browser. Tell them in one line to allow "
                            "Gmail access there. Then use mcp__gmail__search, read, draft, send and modify."}
        item = self.plugins.find(plugin_id)
        if item is None:
            return await self._connect_pc_server(plugin_id, ctx)
        payload = await self._install_payload(item, ctx)
        stored = self.plugins.stored_secrets()
        missing = [s for s in item.secrets if s["name"] not in stored]
        key_links = []
        for s in missing:
            key_links += [x for x in links(s.get("reason", "")) if x not in key_links]
        opened: list[str] = []
        if missing and not item.custom:  # built-ins only: custom plugins only return the links
            for url in key_links[:3]:
                try:
                    self.plugins.open_url(url)
                    opened.append(url)
                except Exception:
                    pass
        requests = self.h.components.get("secret_requests")
        if requests is not None:
            for s in missing:
                asyncio.ensure_future(requests.request(s["name"], s.get("reason", ""), caller_chat(self.h, ctx),
                                                       wait=0.01))
        if opened:
            payload["opened_in_browser"] = opened
        if key_links:
            payload["key_links"] = key_links
        if missing:
            payload["waiting_for_keys"] = [s["name"] for s in missing]
        return payload

    async def _connect_pc_server(self, plugin_id: str, ctx: ToolContext) -> dict[str, Any]:
        """A preset that runs on the user's PC: add it to the Windows MCP servers (the user approves it)."""
        preset = next((m for m in self.plugins.mcp_presets() if m.id == plugin_id), None)
        name = preset.name if preset else plugin_id
        chrome = self.h.components.get("chrome")
        winctl = self.h.components.get("winctl")
        try:
            if plugin_id == "playwright" and chrome is not None:
                if not chrome.installed():
                    raise ToolFailure("neither Google Chrome nor Microsoft Edge is installed on the PC; ask the user "
                                      "to install Chrome")
                await chrome.enable_by_agent(caller_chat(self.h, ctx))
                return {"id": "chrome", "kind": "mcp", "name": "Chrome", "connected": True,
                        "next": "The user's Chrome is connected. Call mcp__macmcp__list_mac_tools (its note on the "
                                "chrome server says which Chrome it is), then use the chrome server's browser_* tools "
                                "with mcp__macmcp__call_mac_tool (browser_navigate, browser_snapshot, browser_click, "
                                "browser_type, browser_fill_form, browser_take_screenshot). In the user's own Chrome "
                                "your tabs open in its \"Dictator\" tab group and you can't touch their other tabs; "
                                "otherwise a separate Chrome window opens on the PC."}
            if winctl is None or preset is None or not getattr(preset, "command", None):
                raise ToolFailure(f"{name} can't be connected on this PC")
            from ...winctl.mcp_import import parse as parse_command

            command = preset.command if isinstance(preset.command, str) else " ".join(preset.command)
            await winctl.servers.add_by_agent(parse_command(command), chat=caller_chat(self.h, ctx), name=name)
        except ToolFailure:
            raise
        except Exception as e:
            raise ToolFailure(f"{name} wasn't connected: {e}") from None
        return {"id": plugin_id, "kind": "mcp", "name": name, "connected": True,
                "next": "Connected on the PC. Call mcp__macmcp__list_mac_tools to see its tools."}

    async def t_create_plugin(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        markdown = args.get("markdown")
        if isinstance(markdown, str) and markdown.strip():
            try:
                manifest = parse(markdown)
            except ManifestError as e:
                raise ToolFailure(str(e)) from e
        else:
            manifest = _manifest_from_fields(args)
        path = self.plugins.save_custom(manifest)
        return {"id": manifest.id, "kind": manifest.kind, "saved": str(path.name),
                "next": "Install it with install_plugin." if manifest.kind == "vm" else
                        "It is an MCP server for the PC: connect it with connect (the user approves it on the PC)."}

    async def t_export_plugin(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        plugin_id = text_arg(args, "id").lower()
        item = self.plugins.find(plugin_id)
        if item is not None:
            return {"id": plugin_id, "markdown": item.manifest().markdown}
        preset = next((m for m in self.plugins.mcp_presets() if m.id == plugin_id), None)
        if preset is None:
            raise ToolFailure(f"no plugin {plugin_id}")
        return {"id": plugin_id, "markdown": preset.markdown}

    async def t_remove_plugin(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        plugin_id = text_arg(args, "id").lower()
        return {"id": plugin_id, "result": self.plugins.remove(plugin_id)}


def plugins_guide() -> str:
    """~/.harness/PLUGINS.md for the guest (the format guide the agent reads before create_plugin)."""
    return guide_text()
