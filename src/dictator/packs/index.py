"""What a pack holds: skills, commands, agent roles, rules, contexts and MCP server entries.

Skills are folders with a SKILL.md (the Agent Skills format Hermes reads). The other kinds come from the layout
ECC and similar repositories use (agents/*.md, commands/*.md, rules/<language>/*.md, contexts/*.md,
mcp-configs/*.json) and become Hermes skills when they are turned on (see materialize.py). Groups come from an
ECC-style manifests/install-modules.json when the pack has one.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

KINDS = ("skill", "command", "agent", "rule", "context", "mcp", "hook")
MAX_DESCRIPTION = 400
SKIP_SKILL_ROOTS = ("docs", "doc", "legacy", "legacy-command-shims", "examples", "templates", "scaffolds")
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


@dataclass
class PackItem:
    kind: str
    id: str                    # unique per pack and kind; also the Hermes skill name when it becomes one
    name: str
    description: str
    path: str                  # POSIX path inside the pack (a folder for skills and rules, a file otherwise)
    size: int = 0
    files: int = 1
    groups: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PackItem:
        return cls(**{k: data[k] for k in ("kind", "id", "name", "description", "path", "size", "files", "groups",
                                           "extra") if k in data})


def split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """(front matter, body) of a markdown file; ({}, text) when there is none or it isn't a mapping."""
    m = _FRONT.match(text)
    if not m:
        return {}, text
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        data = None
    if not isinstance(data, dict):
        return {}, text[m.end():]
    return data, text[m.end():]


def _first_paragraph(body: str) -> str:
    for block in re.split(r"\n\s*\n", body):
        line = " ".join(x.strip() for x in block.strip().splitlines() if not x.lstrip().startswith("#"))
        if line and not line.startswith(("```", "<!--", "|", "---")):
            return line
    return ""


def _clean(text: Any) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= MAX_DESCRIPTION else text[:MAX_DESCRIPTION - 1] + "…"


def slug(text: str) -> str:
    out = re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-._")
    return out[:64] or "item"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _tree_size(folder: Path) -> tuple[int, int]:
    size = count = 0
    for p in folder.rglob("*"):
        if p.is_file():
            size += p.stat().st_size
            count += 1
    return size, count


def _skills(root: Path) -> list[PackItem]:
    """Every folder holding a SKILL.md; a top-level skills/ folder wins over stray copies elsewhere."""
    base = root / "skills" if (root / "skills").is_dir() else root
    found: list[PackItem] = []
    seen: set[str] = set()
    for skill_md in sorted(base.rglob("SKILL.md")):
        rel = skill_md.parent.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        if base is root and parts and parts[0].lower() in SKIP_SKILL_ROOTS:
            continue
        if any(p.startswith(".") for p in parts):
            continue
        meta, body = split_front_matter(_read(skill_md))
        name = str(meta.get("name") or skill_md.parent.name)
        ident = slug(skill_md.parent.name if _NAME.match(skill_md.parent.name.lower()) else name)
        if ident in seen:
            continue
        seen.add(ident)
        size, count = _tree_size(skill_md.parent)
        found.append(PackItem("skill", ident, name, _clean(meta.get("description") or _first_paragraph(body)), rel,
                              size, count))
    # a skill inside another skill's folder is a part of it (references/, examples/), not a skill of its own
    paths = {i.path for i in found}
    return [i for i in found if not any(i.path.startswith(p + "/") for p in paths if p != i.path)]


def _markdown_items(root: Path, folder: str, kind: str, taken: set[str], suffix: str) -> list[PackItem]:
    items: list[PackItem] = []
    base = root / folder
    if not base.is_dir():
        return items
    for md in sorted(base.glob("*.md")):
        if md.name.lower() in ("readme.md", "index.md", "agents.md"):
            continue
        meta, body = split_front_matter(_read(md))
        ident = slug(str(meta.get("name") or md.stem))
        if ident in taken:
            ident = slug(f"{ident}-{suffix}")
        if ident in taken:
            continue
        taken.add(ident)
        name = str(meta.get("name") or md.stem)
        extra = {k: meta[k] for k in ("argument-hint", "tools", "model") if k in meta}
        items.append(PackItem(kind, ident, name, _clean(meta.get("description") or _first_paragraph(body)),
                              md.relative_to(root).as_posix(), md.stat().st_size, 1, extra=extra))
    return items


def _rules(root: Path, taken: set[str]) -> list[PackItem]:
    items: list[PackItem] = []
    base = root / "rules"
    if not base.is_dir():
        return items
    for folder in sorted(p for p in base.iterdir() if p.is_dir()):
        files = sorted(folder.glob("*.md"))
        if not files:
            continue
        ident = slug(f"rules-{folder.name}")
        if ident in taken:
            continue
        taken.add(ident)
        topics = ", ".join(f.stem.replace("-", " ") for f in files if f.name.lower() != "readme.md")
        label = folder.name.replace("-", " ")
        desc = (f"Coding rules for {label}: {topics}. Load before writing or reviewing {label} code."
                if folder.name != "common" else f"Language-agnostic engineering rules: {topics}.")
        items.append(PackItem("rule", ident, f"rules/{folder.name}", _clean(desc),
                              folder.relative_to(root).as_posix(), sum(f.stat().st_size for f in files), len(files)))
    return items


def _mcp(root: Path) -> list[PackItem]:
    items: list[PackItem] = []
    base = root / "mcp-configs"
    if not base.is_dir():
        return items
    for cfg in sorted(base.glob("*.json")):
        try:
            data = json.loads(_read(cfg))
        except ValueError:
            continue
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            continue
        for name, spec in servers.items():
            if not isinstance(spec, dict):
                continue
            desc = spec.get("description") or spec.get("_comment") or ""
            cmd = " ".join(str(x) for x in [spec.get("command", ""), *spec.get("args", [])] if x) or spec.get("url", "")
            needs = sorted((spec.get("env") or {}).keys()) if isinstance(spec.get("env"), dict) else []
            items.append(PackItem("mcp", slug(name), name, _clean(desc or f"MCP server: {cmd}"),
                                  cfg.relative_to(root).as_posix(), 0, 1,
                                  extra={"command": str(cmd)[:300], "env": needs, "entry": name}))
    return items


def _groups(root: Path, items: list[PackItem]) -> list[dict[str, Any]]:
    """ECC's install modules as groups: each item joins every module whose paths cover it."""
    path = root / "manifests" / "install-modules.json"
    try:
        data = json.loads(_read(path)) if path.exists() else {}
    except ValueError:
        data = {}
    modules = data.get("modules") if isinstance(data, dict) else None
    out: list[dict[str, Any]] = []
    if not isinstance(modules, list):
        return out
    for module in modules:
        if not isinstance(module, dict) or not isinstance(module.get("paths"), list):
            continue
        mid = slug(str(module.get("id") or ""))
        prefixes = [str(p).strip("/") for p in module["paths"] if isinstance(p, str)]
        members = [i for i in items if i.kind != "mcp"
                   and any(i.path == p or i.path.startswith(p + "/") for p in prefixes)]
        if not members:
            continue
        for item in members:
            if mid not in item.groups:
                item.groups.append(mid)
        out.append({"id": mid, "description": _clean(module.get("description")), "count": len(members),
                    "kinds": sorted({i.kind for i in members})})
    return out


def build(root: Path) -> tuple[list[PackItem], list[dict[str, Any]]]:
    """Every item in an unpacked pack, and its groups."""
    items = _skills(root)
    taken = {i.id for i in items}
    items += _markdown_items(root, "commands", "command", taken, "command")
    items += _markdown_items(root, "agents", "agent", taken, "agent")
    items += _rules(root, taken)
    items += _markdown_items(root, "contexts", "context", taken, "context")
    items += _mcp(root)
    groups = _groups(root, items)
    return items, groups
