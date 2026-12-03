"""The user's Google Chrome as a host MCP server (Playwright MCP, `--browser chrome`).

The agent drives a visible Chrome window on the PC: open pages, click, type, fill forms, read, take screenshots.
It uses its own Chrome profile (kept between runs, so sign-ins made there stay), never the user's main profile and
its saved passwords or cookies. Every browser tool is allowed except the two that reach outside the page
(uploading a local file, running arbitrary Playwright code), which ask; the injection guard still asks for
non-read-only tools after the session has read outside text.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .mcp_import import MCPImport
from .mcp_servers import ServerConfig

CHROME_ID = "chrome"
PACKAGE = "@playwright/mcp@latest"
ASK = ("browser_file_upload", "browser_run_code_unsafe")
TOOLS = ("browser_click", "browser_close", "browser_console_messages", "browser_drag", "browser_drop",
         "browser_emulate_media", "browser_evaluate", "browser_fill_form", "browser_find", "browser_handle_dialog",
         "browser_hover", "browser_navigate", "browser_navigate_back", "browser_network_request",
         "browser_network_requests", "browser_press_key", "browser_resize", "browser_select_option",
         "browser_snapshot", "browser_tabs", "browser_take_screenshot", "browser_type", "browser_wait_for")
CHROME_PATHS = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")


def chrome_installed() -> bool:
    local = Path.home() / "AppData/Local/Google/Chrome/Application/chrome.exe"
    return any(Path(p).exists() for p in CHROME_PATHS) or local.exists()


def node_installed() -> bool:
    return shutil.which("npx") is not None


def profile_dir() -> str:
    return str(Path.home() / ".dictator-chrome")


def chrome_import() -> MCPImport:
    return MCPImport(source="command", name="Chrome", preset_id="playwright", command="npx",
                     args=["-y", PACKAGE, "--browser", "chrome", "--user-data-dir", profile_dir()],
                     env={"NODE_USE_SYSTEM_CA": "1"})


def chrome_rules() -> dict[str, str]:
    rules = {t: "allow" for t in TOOLS}
    rules.update({t: "confirm" for t in ASK})
    return rules


def chrome_config(existing: ServerConfig | None = None, enabled: bool = True) -> ServerConfig:
    item = chrome_import()
    rules = chrome_rules()
    if existing is not None:
        rules.update(existing.rules)            # keep what the user changed
    return ServerConfig(id=CHROME_ID, name="Chrome", command=item.command, args=list(item.args), env=dict(item.env),
                        enabled=enabled, rules=rules,
                        setupHint="Needs Google Chrome and Node.js (npx). The window opens when the agent browses.")


def enable(servers: Any, on: bool = True) -> ServerConfig | None:
    """The user turns Chrome on/off in the app (no prompt: they are the one doing it)."""
    existing = servers.find(CHROME_ID)
    if not on:
        if existing is not None:
            return servers.set_enabled(CHROME_ID, False)
        return None
    return servers.save(chrome_config(existing, True))


async def enable_by_agent(servers: Any, chat: str | None = None) -> ServerConfig:
    """The agent connects Chrome; the user approves adding it (on the PC, or the phone if they allowed that)."""
    existing = servers.find(CHROME_ID)
    if existing is not None and existing.enabled:
        return existing
    if existing is None:
        await servers.add_by_agent(chrome_import(), chat=chat, server_id=CHROME_ID, name="Chrome")
    return servers.save(chrome_config(servers.find(CHROME_ID), True))
