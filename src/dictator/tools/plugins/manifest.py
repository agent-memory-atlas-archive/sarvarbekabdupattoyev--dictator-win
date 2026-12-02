"""The `.md` plugin format (exact port of PluginManifest.swift, study 06 §1.1)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SETUP_FENCE_INFO = "bash setup"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SECRET_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
COMMAND_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")

# Built-in chat commands a plugin may not reuse (ClientServer.commands upstream + this port's own).
BUILTIN_COMMANDS = frozenset(
    "status model models limit log vm restart login logout harness commands tools tool tasks stop automations pause "
    "resume cancel agents ask hooks loop goal plan memory recall remember forget plugins plugin install uninstall mcp "
    "permissions block unblock scripts secrets approvals new reset kick timers missions groups compact".split())

MAC_ONLY = frozenset({"mac-apps", "xcode"})   # bundled upstream plugins that only work on macOS


class ManifestError(ValueError):
    pass


def valid_id(value: str) -> bool:
    return bool(ID_RE.match(value))


def valid_secret_name(value: str) -> bool:
    return bool(SECRET_RE.match(value))


@dataclass
class PluginSecret:
    name: str
    reason: str = ""


@dataclass
class PluginCommand:
    name: str
    prompt: str

    def expand(self, arguments: str) -> str:
        trimmed = arguments.strip()
        if "{args}" in self.prompt:
            return self.prompt.replace("{args}", trimmed)
        return f"{self.prompt}\n\n{trimmed}" if trimmed else self.prompt


@dataclass
class PluginManifest:
    id: str
    name: str
    summary: str = ""
    kind: str = "vm"                      # vm | mcp
    secrets: list[PluginSecret] = field(default_factory=list)
    command: list[str] = field(default_factory=list)
    setup: str = ""
    guide: str = ""
    commands: list[PluginCommand] = field(default_factory=list)

    @property
    def markdown(self) -> str:
        lines = ["---", f"id: {self.id}", f"name: {self.name}", f"summary: {self.summary}"]
        if self.kind != "vm":
            lines.append(f"kind: {self.kind}")
        if self.command:
            lines.append("command: " + " ".join(f'"{c}"' if " " in c else c for c in self.command))
        if self.secrets:
            lines.append("secrets:")
            lines += [f"  {s.name}: {s.reason}" for s in self.secrets]
        if self.commands:
            lines.append("commands:")
            lines += [f"  {c.name}: {c.prompt}" for c in self.commands]
        lines.append("---")
        text = "\n".join(lines) + "\n\n" + self.guide.strip() + "\n"
        if self.setup:
            fence = "````" if "```" in self.setup else "```"
            text += f"\n## Setup\n\n{fence}{SETUP_FENCE_INFO}\n{self.setup.strip(chr(10))}\n{fence}\n"
        return text


def unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def split(line: str) -> list[str]:
    parts: list[str] = []
    current = ""
    quote: str | None = None
    started = False
    for ch in line:
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                current += ch
        elif ch in "\"'":
            quote, started = ch, True
        elif ch in " \t":
            if started:
                parts.append(current)
                current, started = "", False
        else:
            current += ch
            started = True
    if started:
        parts.append(current)
    return parts


def extract_setup(body: str) -> tuple[str, str]:
    lines = body.split("\n")
    start = None
    for index, line in enumerate(lines):
        trimmed = line.strip(" \t")
        fence = len(trimmed) - len(trimmed.lstrip("`"))
        if fence >= 3 and trimmed[fence:].strip(" \t") == SETUP_FENCE_INFO:
            start = index
            break
    if start is None:
        return body.strip(), ""
    stripped = lines[start].strip(" \t")
    fence_text = stripped[: len(stripped) - len(stripped.lstrip("`"))]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip(" \t") == fence_text), len(lines))
    setup = "\n".join(lines[start + 1:end])
    del lines[start:min(end + 1, len(lines))]
    heading = start - 1
    while heading >= 0 and not lines[heading].strip(" \t"):
        heading -= 1
    if heading >= 0 and lines[heading].strip(" \t").lower() == "## setup":
        del lines[heading:start]
    return "\n".join(lines).strip(), setup


def parse(text: str) -> PluginManifest:
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and not lines[0].strip(" \t"):
        lines.pop(0)
    if not lines or lines[0].strip(" \t") != "---":
        raise ManifestError("a plugin file starts with front matter between --- lines: id, name, summary")
    end = next((i for i in range(1, len(lines)) if lines[i].strip(" \t") == "---"), None)
    if end is None:
        raise ManifestError("a plugin file starts with front matter between --- lines: id, name, summary")
    fields: dict[str, str] = {}
    secrets: list[PluginSecret] = []
    commands: list[PluginCommand] = []
    section: str | None = None
    for line in lines[1:end]:
        trimmed = line.strip(" \t")
        if not trimmed or trimmed.startswith("#"):
            continue
        indented = line[:1] in (" ", "\t")
        item = trimmed[2:] if trimmed.startswith("- ") else trimmed
        if ":" not in item:
            raise ManifestError(f'front matter line "{trimmed}" needs key: value')
        key, _, rest = item.partition(":")
        key = key.strip(" \t")
        value = unquote(rest.strip(" \t"))
        if indented and section == "secrets":
            secrets.append(PluginSecret(key, value))
        elif indented and section == "commands":
            name = (key[1:] if key.startswith("/") else key).lower()
            if not COMMAND_RE.match(name):
                raise ManifestError(f"command {key} must be lowercase letters, digits and _, like weather")
            if name in BUILTIN_COMMANDS:
                raise ManifestError(f"/{name} is a built-in command; pick another name")
            if not value:
                raise ManifestError(f"command {name} needs a prompt, e.g. {name}: Show the forecast for {{args}}")
            commands.append(PluginCommand(name, value))
        elif indented:
            raise ManifestError(f"unexpected nested key {key}")
        elif not value:
            section = key
        else:
            section = None
            fields[key] = value
    guide, setup = extract_setup("\n".join(lines[end + 1:]))
    plugin_id = fields.get("id", "").lower()
    if not valid_id(plugin_id):
        raise ManifestError("id must be lowercase letters, digits and '-', up to 32 characters")
    name = fields.get("name", "")
    if not name:
        raise ManifestError("name is required")
    kind = fields.get("kind", "vm")
    if kind not in ("vm", "mcp"):
        raise ManifestError("kind must be vm or mcp")
    bad = next((s for s in secrets if not valid_secret_name(s.name)), None)
    if bad is not None:
        raise ManifestError(f"secret {bad.name} must be an environment variable name like API_KEY")
    command = split(fields.get("command", ""))
    if kind == "mcp" and not command:
        raise ManifestError("an mcp plugin needs command: the program and arguments that start the server on the PC")
    if kind == "vm" and not guide:
        raise ManifestError("the guide is required: explain how to use the plugin below the front matter")
    return PluginManifest(id=plugin_id, name=name, summary=fields.get("summary", ""), kind=kind, secrets=secrets,
                          command=command, setup=setup, guide=guide, commands=commands)


def load_folder(folder: Path | None) -> list[tuple[Path, PluginManifest]]:
    """All *.md except README, sorted by file name; the first file with an id wins; broken files are skipped."""
    if folder is None or not folder.is_dir():
        return []
    seen: set[str] = set()
    out = []
    for path in sorted(folder.glob("*.md")):
        if path.name == "README.md":
            continue
        try:
            manifest = parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ManifestError):
            continue
        if manifest.id in seen:
            continue
        seen.add(manifest.id)
        out.append((path, manifest))
    return out


BUNDLED = Path(__file__).with_name("bundled")


def guide_text() -> str:
    try:
        return (BUNDLED / "README.md").read_text(encoding="utf-8")
    except OSError:
        return ("A plugin is a Markdown file: front matter (id, name, summary, kind vm or mcp, command, secrets), the "
                "usage guide, then a ```bash setup block.")
