"""Where skill packs come from: the built-in catalog (ECC, pinned) and the sources the user adds.

A pack is one GitHub repository at one commit. Only the commit is trusted: a branch or tag the user names is
resolved to its commit once, when the source is added, so a later push to that repository never changes what
the agent reads until the user updates the pack on purpose.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

# Hermes' file-editing tools (v0.23: patch, write_file) plus the names other harnesses use, as ECC ships them.
EDIT_TOOLS = "patch|write_file|edit|write|apply_patch|str_replace_editor"


@dataclass(frozen=True)
class HookSpec:
    """A Hermes shell hook a pack ships (hooks: block in config.yaml). Only the catalog declares hooks: a source
    the user adds can bring skills, roles and commands, never code that runs on every tool call."""
    id: str
    file: str            # path inside the pack
    event: str           # pre_tool_call | post_tool_call
    matcher: str | None
    timeout: int
    title: str
    description: str


@dataclass
class PackSource:
    id: str
    owner: str
    repo: str
    commit: str
    ref: str = "main"
    title: str = ""
    license: str = ""
    description: str = ""
    builtin: bool = False
    added: str = ""
    hooks: list[HookSpec] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}"

    @property
    def short(self) -> str:
        return self.commit[:12]

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("hooks", None)
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PackSource:
        known = {k: data[k] for k in ("id", "owner", "repo", "commit", "ref", "title", "license", "description",
                                      "added") if k in data}
        return cls(**known)


ECC_COMMIT = "4adeee6732a12d1540f49a4d50a38ce8c97f9a53"   # affaan-m/ECC v2.2.3 (2026-11-19)

ECC = PackSource(
    id="ecc", owner="affaan-m", repo="ECC", commit=ECC_COMMIT, ref="main", builtin=True, license="MIT",
    title="ECC — Everything Claude Code",
    description=("Agents, skills, commands and rules for planning, TDD, code review, security, research, writing "
                 "and operations, with Hermes-native guard hooks."),
    hooks=[
        HookSpec("config-protection", "hooks/hermes/config-protection.py", "pre_tool_call", EDIT_TOOLS, 10,
                 "Protect linter and formatter configs",
                 "Blocks edits to existing ESLint, Prettier, Biome, Ruff, Stylelint and markdownlint configs, so the "
                 "agent fixes the code instead of weakening the check. Creating a new config stays allowed."),
        HookSpec("check-console-log", "hooks/hermes/check-console-log.py", "post_tool_call", EDIT_TOOLS, 10,
                 "Warn about console.log",
                 "After the agent edits a JavaScript or TypeScript file, warns when it now contains console.log() "
                 "(tests and scripts excepted). Never blocks."),
    ],
)

BUILTIN: dict[str, PackSource] = {ECC.id: ECC}

# Well-known skill repositories the user can add by name (resolved to a commit when added).
SUGGESTED = {
    "anthropic-skills": ("anthropics", "skills", "Anthropic's public Agent Skills"),
    "superpowers": ("obra", "superpowers", "Superpowers: planning, TDD, debugging and review workflows"),
}

_GITHUB = re.compile(r"""^(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?
                         (?:/(?:tree|commit)/([^\s?#]+))?/?(?:[?#].*)?$""", re.X)
_SHORT = re.compile(r"^([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})(?:@([^\s]+))?$")
_ID = re.compile(r"[^a-z0-9]+")


def parse_repo(text: str) -> tuple[str, str, str]:
    """'https://github.com/o/r', 'github.com/o/r/tree/v1', 'o/r', 'o/r@ref' or a suggested name -> (owner, repo, ref).
    ref is '' when none was given (the default branch)."""
    text = text.strip().strip("<>").strip()
    if text.lower() in SUGGESTED:
        owner, repo, _ = SUGGESTED[text.lower()]
        return owner, repo, ""
    m = _GITHUB.match(text) or _SHORT.match(text)
    if not m:
        raise ValueError("give a GitHub repository: https://github.com/owner/repo or owner/repo[@branch]")
    owner, repo, ref = m.group(1), m.group(2), (m.group(3) or "").strip("/")
    if repo in (".", ".."):
        raise ValueError("not a repository name")
    return owner, repo, ref


def pack_id(owner: str, repo: str, taken: set[str]) -> str:
    """A short id for the pack (also its skills category name in Hermes)."""
    base = _ID.sub("-", repo.lower()).strip("-")[:24] or "pack"
    if base in taken:
        base = _ID.sub("-", f"{owner}-{repo}".lower()).strip("-")[:32]
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    return out
