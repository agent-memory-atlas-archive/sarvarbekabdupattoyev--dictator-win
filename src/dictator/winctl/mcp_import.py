"""Paste-import of MCP servers (port of MacMCPImport.swift, study 06 §2.4).

Accepts a JSON config (claude_desktop_config.json, Cursor mcp.json, VS Code `servers`, Zed `context_servers`), an
http(s) URL, a plain command line (optional `$ `, `env`, leading KEY=VAL), `/mcp add <id> [name] [command...]`, and
`claude|codex|gemini|cursor-agent|amp|qwen mcp add [flags] <name> [--] <cmd...>` / `mcp add-json <name> '<json>'`.
Windows paths keep their backslashes (only quotes group words).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ImportError_(ValueError):
    pass


CLIS = ("claude", "codex", "gemini", "cursor-agent", "amp", "qwen")
VALUED_FLAGS = {"-t", "--transport", "-s", "--scope", "-e", "--env", "-H", "--header", "--url",
                "--bearer-token-env-var", "--timeout", "--description", "--include-tools", "--exclude-tools"}
RUNNERS = {"npx", "uvx", "bunx", "pnpx", "pipx", "uv", "pnpm", "yarn", "bun", "node", "python", "python3", "py",
           "deno", "docker", "xcrun", "env", "cmd"}
RUNNER_SKIPPED = {"-y", "--yes", "run", "dlx", "exec", "-m", "--rm", "-i", "-it", "--from", "x", "tool", "/c"}
HOST_NOISE = {"www", "mcp", "api", "com", "app", "io", "dev", "ai", "net", "org"}


@dataclass
class MCPImport:
    source: str                         # command | url | json | slash | cli
    name: str | None = None
    preset_id: str | None = None
    command: str = ""
    args: list[str] = field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = field(default_factory=dict)

    @property
    def is_remote(self) -> bool:
        return bool(self.url)

    @property
    def command_line(self) -> str:
        if self.url:
            return self.url
        return " ".join(f'"{p}"' if " " in p else p for p in [self.command, *self.args])

    @property
    def suggested_name(self) -> str:
        if self.name:
            return self.name
        if self.preset_id:
            return self.preset_id
        if self.url:
            host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", self.url, flags=re.IGNORECASE).split("/")[0].split(":")[0]
            parts = [p for p in host.split(".") if p and p not in HOST_NOISE]
            return parts[0] if parts else host
        return name_from_command(self.command, self.args)


def split(line: str) -> list[str]:
    """Shell-like split that keeps backslashes (Windows paths): quotes group, `\\"` inside double quotes escapes."""
    tokens: list[str] = []
    current: list[str] = []
    quote: str | None = None
    has_token = False
    i = 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"' and i + 1 < len(line) and line[i + 1] == '"':
                current.append('"')
                i += 1
            else:
                current.append(c)
        elif c in "\"'":
            quote = c
            has_token = True
        elif c.isspace():
            if current or has_token:
                tokens.append("".join(current))
                current, has_token = [], False
        else:
            current.append(c)
        i += 1
    if current or has_token:
        tokens.append("".join(current))
    return tokens


def _assignment(token: str) -> tuple[str, str] | None:
    key, sep, value = token.partition("=")
    if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return None
    return key, value


def parse(text: str) -> MCPImport:
    line = text.strip()
    if line.startswith("$ "):
        line = line[2:].strip()
    if not line:
        raise ImportError_("paste a command, an https address or an MCP config")
    if line.startswith("{"):
        return _json(line)
    if line.startswith('"'):
        # A JSON fragment ("name": {...}) or, common on Windows, a quoted program path.
        try:
            return _json(line)
        except ImportError_:
            pass
    line = line.replace("\\\n", " ").replace("^\r\n", " ").replace("^\n", " ").replace("`\r\n", " ") \
        .replace("`\n", " ").replace("\r\n", " ").replace("\n", " ")
    if line.lower().startswith(("http://", "https://")):
        return MCPImport(source="url", url=line)
    tokens = split(line)
    if not tokens:
        raise ImportError_("paste a command, an https address or an MCP config")
    first = tokens[0]
    if first == "/mcp":
        return _slash(tokens[1:])
    if len(tokens) > 2 and first in CLIS and tokens[1] == "mcp":
        return _cli(tokens[2:])
    return _command(tokens, "command")


def _command(tokens: list[str], source: str) -> MCPImport:
    result = MCPImport(source=source)
    rest = list(tokens)
    if rest and rest[0] == "env":
        rest = rest[1:]
    while rest and (a := _assignment(rest[0])):
        result.env[a[0]] = a[1]
        rest = rest[1:]
    if not rest:
        raise ImportError_("there's no command to run")
    program = rest[0]
    if program.startswith(("/mcp", "-")):
        raise ImportError_(f"{program} isn't a command; paste the command that starts the server, like "
                           "npx -y some-mcp-server")
    if program.lower().startswith(("http://", "https://")):
        result.url = program
        return result
    result.command = program
    result.args = rest[1:]
    return result


def _slash(tokens: list[str]) -> MCPImport:
    if not tokens or tokens[0].lower() != "add" or len(tokens) < 2:
        raise ImportError_("only /mcp add can be pasted here")
    preset = tokens[1].lower()
    if len(tokens) <= 3:
        return MCPImport(source="slash", name=tokens[2] if len(tokens) > 2 else None, preset_id=preset)
    parsed = _command(tokens[3:], "slash")
    parsed.name = tokens[2]
    return parsed


def _cli(tokens: list[str]) -> MCPImport:
    if not tokens:
        raise ImportError_("only mcp add can be pasted here")
    verb = tokens[0]
    if verb == "add-json" and len(tokens) > 2:
        parsed = _json(tokens[2])
        parsed.source = "cli"
        parsed.name = tokens[1]
        return parsed
    if verb != "add":
        raise ImportError_("only mcp add can be pasted here")
    env: dict[str, str] = {}
    url: str | None = None
    positional: list[str] = []
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            positional.extend(tokens[i + 1:])
            break
        if positional and (len(positional) > 1 or not token.startswith("-")):
            positional.append(token)
            i += 1
            continue
        if token.startswith("-"):
            flag, sep, value = token.partition("=")
            val: str | None = value if sep else None
            if val is None and flag in VALUED_FLAGS and i + 1 < len(tokens):
                val = tokens[i + 1]
                i += 1
            if val is not None:
                if flag in ("-e", "--env") and (a := _assignment(val)):
                    env[a[0]] = a[1]
                elif flag == "--url":
                    url = val
            i += 1
            continue
        positional.append(token)
        i += 1
    if not positional:
        raise ImportError_("the command has no server name")
    name = positional[0]
    if url:
        return MCPImport(source="cli", name=name, url=url, env=env)
    if len(positional) < 2:
        raise ImportError_("the command has no server command or address")
    parsed = _command(positional[1:], "cli")
    parsed.name = name
    for k, v in env.items():
        parsed.env.setdefault(k, v)
    return parsed


def _json(text: str) -> MCPImport:
    obj: Any = None
    for candidate in (text, "{" + text + "}", "{" + text.strip(", \n") + "}"):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            obj = value
            break
    if obj is None:
        raise ImportError_("this isn't valid JSON")
    found = _server_entry(obj)
    if found is None:
        raise ImportError_("the JSON has no server with a command or url")
    name, entry = found
    result = MCPImport(source="json", name=name)
    env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
    result.env = {str(k): (v if isinstance(v, str) else json.dumps(v)) for k, v in env.items()
                  if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
    for key in ("url", "serverUrl", "httpUrl", "uri"):
        if isinstance(entry.get(key), str) and entry[key]:
            result.url = entry[key]
            return result
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ImportError_("the server has no command or url")
    raw_args = entry.get("args") if isinstance(entry.get("args"), list) else []
    args = [a if isinstance(a, str) else json.dumps(a) for a in raw_args
            if isinstance(a, (str, int, float)) and not isinstance(a, bool)]
    if not args and " " in command.strip():
        parts = split(command)
        result.command, result.args = parts[0], parts[1:]
    else:
        result.command, result.args = command, args
    return result


def _is_server(obj: dict[str, Any]) -> bool:
    return any(isinstance(obj.get(k), str) for k in ("command", "url", "serverUrl", "httpUrl", "uri"))


def _server_entry(obj: dict[str, Any]) -> tuple[str | None, dict[str, Any]] | None:
    if _is_server(obj):
        return (obj.get("name") if isinstance(obj.get("name"), str) else None), obj
    for key in ("mcpServers", "servers", "mcp_servers", "context_servers", "mcp"):
        if isinstance(obj.get(key), dict):
            found = _server_entry(obj[key])
            if found:
                return found
    for key in sorted(obj):
        if isinstance(obj[key], dict) and _is_server(obj[key]):
            return key, obj[key]
    return None


def all_servers(text: str) -> list[MCPImport]:
    """Every server in a JSON config (for "import from Claude Desktop"); a non-JSON paste gives one entry."""
    try:
        obj = json.loads(text)
    except ValueError:
        return [parse(text)]
    if not isinstance(obj, dict):
        raise ImportError_("this isn't valid JSON")
    for key in ("mcpServers", "servers", "mcp_servers", "context_servers", "mcp"):
        servers = obj.get(key)
        if isinstance(servers, dict):
            out = []
            for name in sorted(servers):
                if isinstance(servers[name], dict) and _is_server(servers[name]):
                    item = _json(json.dumps({name: servers[name]}))
                    item.name = name
                    out.append(item)
            return out
    return [parse(text)]


def name_from_command(command: str, args: list[str]) -> str:
    program = os.path.basename(command.replace("\\", "/")).lower()
    stem = re.sub(r"\.(exe|cmd|bat)$", "", program)
    if stem == "xcrun" and args[:1] == ["mcpbridge"]:
        return "Xcode"
    candidate = os.path.basename(command.replace("\\", "/"))
    if stem in RUNNERS:
        package = next((a for a in args if not a.startswith("-") and a.lower() not in RUNNER_SKIPPED), None)
        if package:
            candidate = package
    candidate = os.path.basename(candidate.replace("\\", "/"))
    if candidate.startswith("@") and "/" in candidate:
        candidate = candidate.split("/", 1)[1]
    at = candidate.rfind("@")
    if at > 0:
        candidate = candidate[:at]
    candidate = re.sub(r"\.(exe|cmd|bat)$", "", candidate, flags=re.IGNORECASE)
    for prefix in ("mcp-server-", "server-", "mcp-"):
        if candidate.startswith(prefix) and len(candidate) > len(prefix):
            candidate = candidate[len(prefix):]
    for suffix in ("-mcp-server", "-mcp", "-server", ".py", ".js"):
        if candidate.endswith(suffix) and len(candidate) > len(suffix):
            candidate = candidate[: -len(suffix)]
    return candidate or "server"


def claude_desktop_config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Claude" / "claude_desktop_config.json"


def read_claude_desktop(path: Path | None = None) -> list[MCPImport]:
    """Only when the user asks ("Import from Claude Desktop"): the servers in Claude Desktop's config."""
    path = path or claude_desktop_config_path()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ImportError_(f"Claude Desktop's config isn't at {path}") from None
    return all_servers(text)
