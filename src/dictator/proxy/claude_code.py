"""Claude Code on this PC: its models and its usage, read only through documented, user-visible channels.

Anthropic keeps the Claude subscription login for Claude Code and its own apps
(code.claude.com/docs/en/legal-and-compliance, "Authentication and credential use": third-party apps may not
"offer Claude.ai login", "route requests through Free, Pro, Max, or Ultra plan credentials", or "collect, store,
or intermediate Claude.ai credentials or session tokens"). So Dictator never reads `.credentials.json` and never
sends model requests with the subscription; its agent uses Claude through an API key (provider "anthropic").
What this module does instead:

  models  the aliases Claude Code accepts (code.claude.com/docs/en/model-config) and current model IDs. Picking
          one writes the `model` field of Claude Code's user settings.json, the same field `/model` writes
          (settings-reference: "Set the model every new session uses").
  limits  the plan's 5-hour and weekly limits, which Claude Code hands to its status line command
          (code.claude.com/docs/en/statusline: rate_limits.five_hour / seven_day .used_percentage and .resets_at,
          Unix seconds; only for Pro/Max/Ultra and only after the session's first answer). Opt-in: "connect"
          installs a small PowerShell status line script that saves them for Dictator and prints a short line.
          PowerShell is the form the docs show working whether Claude Code runs it through Git Bash or PowerShell.
          An existing status line is never replaced silently; "disconnect" restores what was there.
  tokens  best-effort totals per model from Claude Code's session logs (projects/**/*.jsonl). The docs say that
          format is internal and changes between versions, so every field is optional, unknown lines are
          skipped, and a failure only hides the table.

CLAUDE_CONFIG_DIR is honoured like Claude Code does (env-vars docs); the default is ~/.claude.
"""
# ruff: noqa: BLE001 - Claude Code's files belong to another app; nothing here may raise into the proxy or the UI
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .catalog import ModelInfo
from .usage import Usage, Window

PROVIDER_ID = "claude-code"
INSTALL_DOCS = "https://code.claude.com/docs/en/setup"
SCRIPT_NAME = "dictator-statusline.ps1"
SCRIPT_MARK = "# Dictator status line bridge"
LIMITS_FILE = "claude-code-limits.json"
SAVED_FILE = "dictator-statusline.previous.json"
LOG_DAYS = 7
FIVE_HOURS = 5 * 3600

# Aliases documented in model-config; the ids are the current Claude models (Claude API model table).
ALIASES: tuple[tuple[str, str], ...] = (
    ("default", "Account default"),
    ("fable", "Fable — hardest, longest tasks"),
    ("opus", "Opus — complex reasoning"),
    ("sonnet", "Sonnet — daily coding"),
    ("haiku", "Haiku — fast, simple tasks"),
    ("opusplan", "Opus in plan mode, Sonnet to execute"),
    ("opus[1m]", "Opus, 1M context"),
    ("sonnet[1m]", "Sonnet, 1M context"),
)
MODELS: tuple[tuple[str, str, int], ...] = (
    ("claude-fable-5-2", "Claude Fable 5.2", 1_000_000),
    ("claude-opus-5-5", "Claude Opus 5.5", 1_000_000),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5", 1_000_000),
    ("claude-haiku-5-5", "Claude Haiku 5.5", 1_000_000),
)
# The API model an alias stands for, used when the user moves Dictator's agent to an Anthropic API key.
API_MODEL = {"fable": "claude-fable-5-2", "opus": "claude-opus-5-5", "opus[1m]": "claude-opus-5-5",
             "opusplan": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "sonnet[1m]": "claude-sonnet-5-5",
             "haiku": "claude-haiku-5-5", "default": "claude-opus-5-5"}

# USD per 1M tokens: input, output, cache read (None = 0.1 x input). Cache writes: 1.25 x input (5 min), 2 x (1 h).
PRICES: dict[str, tuple[float, float, float | None]] = {
    "claude-fable-5-2": (8.0, 40.0, 0.20), "claude-mythos-5-2": (8.0, 40.0, 0.20),
    "claude-fable-5-1": (10.0, 50.0, None), "claude-mythos-5-1": (10.0, 50.0, None),
    "claude-fable-5": (10.0, 50.0, None),
    "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-opus-5": (5.0, 25.0, None), "claude-opus-4-8": (5.0, 25.0, None),
    "claude-opus-4-7": (5.0, 25.0, None), "claude-opus-4-6": (5.0, 25.0, None),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-sonnet-5": (2.0, 10.0, None),
    "claude-sonnet-4-6": (3.0, 15.0, None),
    "claude-haiku-5-5": (0.10, 0.50, None), "claude-haiku-4-5": (1.0, 5.0, None),
}


def config_dir() -> Path:
    custom = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(custom).expanduser() if custom else Path.home() / ".claude"


def settings_path() -> Path:
    return config_dir() / "settings.json"


def find_cli() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    for candidate in (home / ".local" / "bin" / "claude.exe", local / "Microsoft" / "WinGet" / "Links" / "claude.exe",
                      roaming / "npm" / "claude.cmd", home / ".claude" / "local" / "claude.exe"):
        if candidate.is_file():
            return str(candidate)
    return None


async def cli_version(path: str, timeout: float = 15.0) -> str:
    """`claude --version` → "2.1.302" ("" when it can't be run)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = await asyncio.create_subprocess_exec(path, "--version", stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL, creationflags=flags)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except Exception:
        return ""
    text = out.decode("utf-8", "replace").strip().split()
    return text[0] if text else ""


# --- settings.json -------------------------------------------------------------------------------------------------

def read_settings(path: Path | None = None) -> dict[str, Any]:
    path = path or settings_path()
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(f"Claude Code's settings file can't be read ({path}): {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"Claude Code's settings file is not a JSON object ({path})")
    return data


def write_settings(data: dict[str, Any], path: Path | None = None) -> None:
    """Keep the user's key order and 2-space indent; atomic replace so Claude Code never reads half a file.
    A symlinked settings.json (dotfiles repos) is written through to its target, not replaced by a plain file."""
    path = (path or settings_path()).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.dictator.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def current_model() -> tuple[str, str]:
    """(model, where it comes from): ANTHROPIC_MODEL wins over settings.json for new sessions."""
    env = os.environ.get("ANTHROPIC_MODEL", "").strip()
    if env:
        return env, "env"
    try:
        value = read_settings().get("model")
    except ValueError:
        value = None
    return (value, "settings") if isinstance(value, str) and value.strip() else ("default", "default")


def set_model(model: str) -> None:
    """Write Claude Code's default model ("default" removes the key: the account default applies again)."""
    model = model.strip()
    if not model or len(model) > 120 or any(c in model for c in "\"\r\n\t"):
        raise ValueError("not a model name")
    data = read_settings()
    if model == "default":
        data.pop("model", None)
    else:
        data["model"] = model
    write_settings(data)


def catalog(seen: list[str] | None = None) -> list[ModelInfo]:
    out = [ModelInfo(alias, title, tag="alias") for alias, title in ALIASES]
    out += [ModelInfo(mid, name, context=ctx) for mid, name, ctx in MODELS]
    known = {m.id for m in out}
    out += [ModelInfo(m, tag="used") for m in seen or [] if m and m not in known and not m.startswith("<")]
    return out


# --- status line bridge (plan limits) ------------------------------------------------------------------------------

def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def statusline_script(limits_path: Path) -> str:
    """Saved as UTF-8 with a BOM (see Bridge.connect): Windows PowerShell 5.1 reads a BOM-less script in the ANSI
    code page, which would garble a non-ASCII profile path such as C:/Users/Пользователь."""
    return "\r\n".join((
        SCRIPT_MARK + ": saves Claude Code's plan limits for Dictator's Model page, then prints a short line.",
        "# Written by Dictator. Disconnect it in Dictator -> Settings -> Model -> Claude Code.",
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"$out = {_ps_quote(str(limits_path))}",
        "$raw = [Console]::In.ReadToEnd()",
        "$data = $null",
        "try { $data = $raw | ConvertFrom-Json } catch {}",
        "if ($data) {",
        "  $now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()",
        "  $saved = [ordered]@{ at = $now; version = $data.version; model = $data.model; cost = $data.cost;",
        "                       rate_limits = $data.rate_limits; rate_limits_at = $now }",
        "  if (-not $data.rate_limits) {",
        "    $saved.rate_limits_at = $null",
        "    try {",
        "      $old = Get-Content -Raw -LiteralPath $out | ConvertFrom-Json",
        "      if ($old.rate_limits) { $saved.rate_limits = $old.rate_limits; $saved.rate_limits_at = $old.rate_limits_at }",
        "    } catch {}",
        "  }",
        "  try {",
        "    New-Item -ItemType Directory -Force -Path (Split-Path -LiteralPath $out) | Out-Null",
        "    $tmp = $out + '.tmp'",
        "    ($saved | ConvertTo-Json -Depth 8 -Compress) | Set-Content -LiteralPath $tmp -Encoding UTF8",
        "    Move-Item -Force -LiteralPath $tmp -Destination $out",
        "  } catch {}",
        "}",
        "$parts = @()",
        "if ($data.model.display_name) { $parts += [string]$data.model.display_name }",
        "$rl = $data.rate_limits",
        "if ($null -ne $rl.five_hour.used_percentage) { $parts += ('5h ' + [math]::Round([double]$rl.five_hour.used_percentage) + '%') }",
        "if ($null -ne $rl.seven_day.used_percentage) { $parts += ('7d ' + [math]::Round([double]$rl.seven_day.used_percentage) + '%') }",
        "Write-Output ($parts -join ' | ')",
        "",
    ))


def statusline_command(script: Path) -> str:
    # Forward slashes (Git Bash drops unquoted backslashes); `powershell` itself is on PATH, so only the argument
    # is quoted, which both Git Bash and PowerShell accept. Both shells expand $ and ` inside double quotes and
    # neither inside single quotes, so a path with those characters is single-quoted.
    path = script.as_posix()
    quoted = f"'{path}'" if any(c in path for c in "$`") and "'" not in path else f'"{path}"'
    return f"powershell -NoProfile -ExecutionPolicy Bypass -File {quoted}"


@dataclass
class Bridge:
    """Install / remove the status line script; read what it saved."""

    state_dir: Path
    config: Path = field(default_factory=config_dir)

    @property
    def script(self) -> Path:
        return self.config / SCRIPT_NAME

    @property
    def limits_path(self) -> Path:
        return self.state_dir / LIMITS_FILE

    @property
    def saved_path(self) -> Path:
        # Beside the script in Claude Code's folder, so wiping Dictator's data can't lose the user's own line.
        return self.config / SAVED_FILE

    def _settings(self) -> dict[str, Any]:
        return read_settings(self.config / "settings.json")

    def status(self) -> dict[str, Any]:
        """{"connected": bool, "other": a short description of a status line that isn't Dictator's, or ""}."""
        try:
            line = self._settings().get("statusLine")
        except ValueError as e:
            return {"connected": False, "other": "", "error": str(e)}
        if line is None:
            return {"connected": False, "other": ""}
        command = line.get("command") if isinstance(line, dict) else None
        if isinstance(command, str) and SCRIPT_NAME in command:
            return {"connected": self.script.is_file(), "other": ""}
        shown = command if isinstance(command, str) and command.strip() else json.dumps(line)[:80]
        return {"connected": False, "other": shown}

    def connect(self, replace: bool = False) -> None:
        settings_file = self.config / "settings.json"
        data = self._settings()
        line = data.get("statusLine")
        command = line.get("command") if isinstance(line, dict) else None
        if line is not None and not (isinstance(command, str) and SCRIPT_NAME in command):
            if not replace:
                raise FileExistsError("Claude Code already has a status line")
            self.saved_path.parent.mkdir(parents=True, exist_ok=True)
            self.saved_path.write_text(json.dumps({"statusLine": line}, indent=2), encoding="utf-8")
        self.script.parent.mkdir(parents=True, exist_ok=True)
        self.script.write_bytes(statusline_script(self.limits_path).encode("utf-8-sig"))
        data["statusLine"] = {"type": "command", "command": statusline_command(self.script)}
        write_settings(data, settings_file)

    def disconnect(self) -> None:
        settings_file = self.config / "settings.json"
        data = self._settings()
        line = data.get("statusLine")
        command = line.get("command") if isinstance(line, dict) else None
        if isinstance(command, str) and SCRIPT_NAME in command:
            previous = None
            try:
                previous = json.loads(self.saved_path.read_text("utf-8")).get("statusLine")
            except (OSError, ValueError, AttributeError):
                pass
            if previous is not None:
                data["statusLine"] = previous
            else:
                data.pop("statusLine", None)
            write_settings(data, settings_file)
        for path in (self.script, self.saved_path):
            try:
                path.unlink()
            except OSError:
                pass

    def read(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.limits_path.read_text("utf-8-sig"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None


def limit_windows(saved: dict[str, Any] | None, now: float | None = None) -> list[Window]:
    """The saved windows; one whose reset time has passed is dropped (its old share no longer holds)."""
    limits = (saved or {}).get("rate_limits")
    out: list[Window] = []
    if not isinstance(limits, dict):
        return out
    now = time.time() if now is None else now
    for name, key, minutes in (("five_hour", "5h", 300), ("seven_day", "week", 10080)):
        item = limits.get(name)
        if not isinstance(item, dict):
            continue
        used = item.get("used_percentage")
        reset = item.get("resets_at")
        reset = float(reset) if isinstance(reset, (int, float)) and not isinstance(reset, bool) else None
        if reset is not None and reset <= now:
            continue
        if isinstance(used, (int, float)) and not isinstance(used, bool):
            out.append(Window(key, used_percent=float(used), window_minutes=minutes, resets_at=reset))
    spend = limits.get("spend_limit")
    if isinstance(spend, dict) and isinstance(spend.get("used_percentage"), (int, float)):
        out.append(Window("spend", used_percent=float(spend["used_percentage"]),
                          resets_at=spend.get("resets_at") if isinstance(spend.get("resets_at"), (int, float)) else None,
                          used=spend.get("used_usd"), limit=spend.get("limit_usd"), unit="usd"))
    return out


# --- local session logs (token totals) -----------------------------------------------------------------------------

@dataclass
class _Entry:
    at: float
    model: str
    tokens: tuple[int, int, int, int, int]     # input, output, cache write 5m, cache write 1h, cache read


def _timestamp(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _entry(line: str) -> tuple[str, _Entry] | None:
    if '"assistant"' not in line or '"usage"' not in line:
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.get("type") != "assistant":
        return None
    message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
    usage = message.get("usage") if isinstance(message.get("usage"), dict) else None
    model = message.get("model")
    at = _timestamp(obj.get("timestamp"))
    if usage is None or not isinstance(model, str) or model.startswith("<") or at is None:
        return None
    created = _count(usage.get("cache_creation_input_tokens"))
    split = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    hour = _count(split.get("ephemeral_1h_input_tokens"))
    five = _count(split.get("ephemeral_5m_input_tokens"))
    if hour + five != created:
        five, hour = created, 0
    # One answer is logged once per content block with the same usage: count it once.
    key = f"{message.get('id') or ''}:{obj.get('requestId') or ''}"
    if key == ":":
        key = str(obj.get("uuid") or line[:200])
    return key, _Entry(at, model, (_count(usage.get("input_tokens")), _count(usage.get("output_tokens")),
                                   five, hour, _count(usage.get("cache_read_input_tokens"))))


def cost(model: str, tokens: tuple[int, ...]) -> float | None:
    base = model.split("[")[0]
    price = PRICES.get(base) or next((v for k, v in PRICES.items() if base.startswith(k)), None)
    if price is None:
        return None
    inp, out, read = price
    read = inp * 0.1 if read is None else read
    i, o, w5, w1, r = tokens
    return (i * inp + o * out + w5 * inp * 1.25 + w1 * inp * 2 + r * read) / 1_000_000


class LogScanner:
    """Token totals per model for the last 5 hours, today and the last 7 days. Re-reads only changed files."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root
        self._files: dict[str, tuple[float, int, dict[str, _Entry]]] = {}
        self._lock = threading.Lock()         # the model list and the usage card may scan at the same time

    def scan(self, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            return self._scan(time.time() if now is None else now)

    def _scan(self, now: float) -> dict[str, Any]:
        root = self.root or (config_dir() / "projects")
        since = now - LOG_DAYS * 86400
        entries: dict[str, _Entry] = {}
        seen_files: set[str] = set()
        files = 0
        try:
            paths = list(root.rglob("*.jsonl")) if root.is_dir() else []
        except OSError:
            paths = []
        for path in paths:
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_mtime < since:
                continue
            name = str(path)
            seen_files.add(name)
            cached = self._files.get(name)
            if cached is None or cached[0] != st.st_mtime or cached[1] != st.st_size:
                found: dict[str, _Entry] = {}
                try:
                    with path.open(encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            item = _entry(line)
                            if item is not None:
                                found[item[0]] = item[1]
                except OSError:
                    continue
                cached = (st.st_mtime, st.st_size, found)
                self._files[name] = cached
            files += 1
            entries.update(cached[2])
        for name in list(self._files):
            if name not in seen_files:
                del self._files[name]
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        buckets = {"5h": now - FIVE_HOURS, "today": midnight, "7d": since}
        table: dict[str, dict[str, list[int]]] = {b: {} for b in buckets}
        requests: dict[str, dict[str, int]] = {b: {} for b in buckets}
        last = 0.0
        for e in entries.values():
            last = max(last, e.at)
            for bucket, start in buckets.items():
                if e.at >= start:
                    row = table[bucket].setdefault(e.model, [0, 0, 0, 0, 0])
                    for n, value in enumerate(e.tokens):
                        row[n] += value
                    requests[bucket][e.model] = requests[bucket].get(e.model, 0) + 1
        out: dict[str, Any] = {"files": files, "last": last or None}
        for bucket in buckets:
            rows = []
            for model, t in sorted(table[bucket].items(), key=lambda kv: -sum(kv[1])):
                c = cost(model, tuple(t))
                rows.append({"model": model, "requests": requests[bucket][model], "input": t[0], "output": t[1],
                             "cache_write": t[2] + t[3], "cache_read": t[4],
                             "cost": round(c, 4) if c is not None else None})
            out[bucket] = rows
        return out


async def usage(bridge: Bridge, scanner: LogScanner) -> Usage:
    result = Usage(PROVIDER_ID, "local")
    saved = await asyncio.to_thread(bridge.read)
    result.windows = limit_windows(saved)
    if result.windows:
        result.source = "statusline"
        at = (saved or {}).get("rate_limits_at")
        result.extra["limits_at"] = at if isinstance(at, (int, float)) else None
    model = (saved or {}).get("model")
    if isinstance(model, dict) and isinstance(model.get("display_name"), str):
        result.extra["last_model"] = model["display_name"]
    result.extra["bridge"] = await asyncio.to_thread(bridge.status)
    try:
        result.extra["tokens"] = await asyncio.to_thread(scanner.scan)
    except Exception as e:
        result.extra["tokens"] = None
        result.notes.append(f"Claude Code's session logs couldn't be read: {e}")
    return result


def python_note() -> str:
    """For the About page / logs: the interpreter the bridge does NOT depend on (PowerShell runs it)."""
    return sys.executable
