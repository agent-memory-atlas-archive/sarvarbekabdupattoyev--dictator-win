"""The Telegram action catalog at run time (port of TelegramCatalog.swift + ActionBroker timeouts).

Built from `catalog_spec.SPECS` (argument schemas, rules, groups) and the titles in `data/titles.json` (en, ru)
and `data/titles_uz.json` (uz). `CATALOG.export()` gives the upstream `telegram-tools.json` shape.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from . import catalog_spec as spec

DATA = Path(__file__).with_name("data")
LANGS = ("uz", "en", "ru")
DEFAULT_LANG = "uz"


def _load(name: str) -> dict[str, Any]:
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class Tool:
    name: str
    group: str
    rule: str  # default rule: allow | confirm
    kind: str  # read | write
    description: str
    parameters: dict[str, Any]
    required: list[str]
    timeout: int
    titles: dict[str, dict[str, str]] = field(default_factory=dict, compare=False)  # lang -> {title, subtitle}

    @property
    def writes(self) -> bool:
        return self.kind == "write"

    def title(self, lang: str = DEFAULT_LANG) -> str:
        for code in (lang, "en"):
            value = self.titles.get(code, {}).get("title")
            if value:
                return value
        return self.name

    def subtitle(self, lang: str = DEFAULT_LANG) -> str:
        for code in (lang, "en"):
            value = self.titles.get(code, {}).get("subtitle")
            if value:
                return value
        return ""

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": "object", "properties": self.parameters}
        if self.required:
            out["required"] = list(self.required)
        return out

    def mcp(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "inputSchema": self.schema()}


def default_timeout(name: str, rule: str) -> int:
    """ActionBroker.actions: send_file/download_media 300 s, slow app actions, allow 60 s, anything else 180 s."""
    if name in ("send_file", "download_media"):
        return 300
    return {"create_app_theme": 200, "set_app_appearance": 120}.get(name, 60 if rule == "allow" else 180)


class Catalog:
    def __init__(self) -> None:
        titles = _load("titles.json")
        uz = _load("titles_uz.json")
        self.group_titles: dict[str, dict[str, str]] = {}
        for gid, by_lang in titles.get("groups", {}).items():
            self.group_titles[gid] = dict(by_lang)
        for gid, value in uz.get("groups", {}).items():
            self.group_titles.setdefault(gid, {})["uz"] = value
        tool_titles: dict[str, dict[str, dict[str, str]]] = {k: dict(v) for k, v in titles.get("tools", {}).items()}
        for name, value in uz.get("tools", {}).items():
            tool_titles.setdefault(name, {})["uz"] = value
        self.tools: dict[str, Tool] = {}
        for s in spec.SPECS:
            if s["name"] in spec.DEVELOPER_ONLY:
                continue
            names = tool_titles.get(s["name"], {})
            description = s["description"] or names.get("en", {}).get("subtitle") or s["name"].replace("_", " ")
            self.tools[s["name"]] = Tool(
                name=s["name"],
                group=s["group"],
                rule=s["rule"],
                kind=s["kind"],
                description=description,
                parameters=s["parameters"],
                required=s["required"],
                timeout=s["timeout"] or default_timeout(s["name"], s["rule"]),
                titles=names,
            )

    def __contains__(self, name: object) -> bool:
        return name in self.tools

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    @cached_property
    def default_rules(self) -> dict[str, str]:
        return {name: tool.rule for name, tool in self.tools.items()}

    def group_title(self, gid: str, lang: str = DEFAULT_LANG) -> str:
        by_lang = self.group_titles.get(gid, {})
        return by_lang.get(lang) or by_lang.get("en") or gid

    @property
    def groups(self) -> list[str]:
        seen: list[str] = []
        for tool in self.tools.values():
            if tool.group not in seen:
                seen.append(tool.group)
        return seen

    def timeout(self, name: str) -> int:
        tool = self.tools.get(name)
        return tool.timeout if tool else 180

    def export(self) -> dict[str, Any]:
        """Upstream telegram-tools.json shape (titles in English)."""
        return {
            "groups": [{"id": g, "title": self.group_title(g, "en")} for g in self.groups],
            "tools": [
                {
                    "name": t.name,
                    "group": t.group,
                    "title": t.title("en"),
                    "subtitle": t.subtitle("en"),
                    "rule": t.rule,
                    "kind": t.kind,
                    "description": t.description,
                    "parameters": t.parameters,
                    "required": t.required,
                    "timeout": t.timeout,
                }
                for t in self.tools.values()
            ],
        }


CATALOG = Catalog()
