"""Turn pack items into Hermes skills: HERMES_HOME/skills/<pack>/<item>/SKILL.md (+ the skill's own files).

Hermes lists every skill under HERMES_HOME/skills in its prompt (name + a short description) and loads the body
only on demand, so a pack costs a line per item that is on, not its text. Skills keep their files as they are;
commands, agent roles, rules and contexts get a SKILL.md written around their text. Only folders this module
wrote (recorded in .dictator-pack.json) are ever changed or removed: a skill the agent saved in the same
category stays.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from .index import PackItem, split_front_matter

MANIFEST = ".dictator-pack.json"
MAX_RULE_INLINE = 12 * 1024
MATERIAL_KINDS = ("skill", "command", "agent", "rule", "context")


def _front(meta: dict[str, Any]) -> str:
    return "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000).strip() + "\n---\n\n"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")


def _source(pack: Any) -> str:
    return f"{pack.url} @ {pack.short}" + (f" ({pack.license})" if pack.license else "")


def skill_files(root: Path, pack: Any, item: PackItem) -> dict[str, bytes]:
    """{path inside the skill folder: bytes} for one item."""
    src = root / item.path
    if item.kind == "skill":
        out: dict[str, bytes] = {}
        for p in sorted(src.rglob("*")):
            if p.is_file():
                data = p.read_bytes()
                if p.suffix.lower() in (".md", ".py", ".sh", ".txt", ".json", ".yaml", ".yml"):
                    data = data.replace(b"\r\n", b"\n")
                out[p.relative_to(src).as_posix()] = data
        return out
    if item.kind == "rule":
        files = sorted(f for f in src.glob("*.md") if f.name.lower() != "readme.md")
        texts = [(f, _text(f)) for f in files]
        body = [f"# {item.name}\n", f"From {_source(pack)}. Follow these rules while writing or reviewing code they "
                                    "cover; the project's own conventions win where they differ.\n"]
        out = {}
        if sum(len(t) for _, t in texts) <= MAX_RULE_INLINE:
            for f, t in texts:
                body.append(f"\n## {f.stem.replace('-', ' ').capitalize()}\n\n{split_front_matter(t)[1].strip()}\n")
        else:
            body.append("\nRead the file for the topic at hand with skill_view(name, file_path):\n")
            for f, t in texts:
                head = next((x.lstrip("# ").strip() for x in t.splitlines() if x.startswith("#")), f.stem)
                body.append(f"- references/{f.name} — {head}")
                out[f"references/{f.name}"] = t.encode("utf-8")
        meta = {"name": item.id, "description": item.description, "source": _source(pack)}
        out["SKILL.md"] = (_front(meta) + "\n".join(body).rstrip() + "\n").encode("utf-8")
        return out
    meta_in, body = split_front_matter(_text(src))
    body = body.strip()
    if item.kind == "command":
        hint = meta_in.get("argument-hint")
        intro = (f"Procedure from {_source(pack)} (its /{item.name} command). Use it when the user asks for this or "
                 "types /" + item.id + ". What the user wrote after the command is the input this text calls "
                 "$ARGUMENTS" + (f" (expected: {hint})" if hint else "") + ".")
        description = item.description
    elif item.kind == "agent":
        intro = (f"A role from {_source(pack)}. When a job fits it, either do the job yourself following the role, or "
                 "hand it to a sub-agent with delegate_task and put the role text below into the task's context. "
                 "The role's tool names come from another harness: use your own equivalents (read_file, "
                 "search_files, terminal, patch).")
        description = f"Role: {item.description}"
    else:
        intro = f"A working mode from {_source(pack)}. Apply it while the user's request calls for this mode."
        description = item.description or f"Working mode: {item.name}"
    meta = {"name": item.id, "description": description[:1000], "source": _source(pack)}
    return {"SKILL.md": (_front(meta) + f"> {intro}\n\n" + body + "\n").encode("utf-8")}


def skill_name(files: dict[str, bytes], fallback: str) -> str:
    meta, _ = split_front_matter(files.get("SKILL.md", b"").decode("utf-8", "replace"))
    return str(meta.get("name") or fallback).strip()


def digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    return h.hexdigest()


def other_skill_names(skills_root: Path, skip: set[Path]) -> dict[str, Path]:
    """name -> folder of every skill under HERMES_HOME/skills except the folders in `skip`."""
    names: dict[str, Path] = {}
    if not skills_root.is_dir():
        return names
    for md in skills_root.rglob("SKILL.md"):
        folder = md.parent
        if any(folder == s or s in folder.parents for s in skip):
            continue
        try:
            meta, _ = split_front_matter(md.read_text(encoding="utf-8-sig", errors="replace")[:4096])
        except OSError:
            continue
        names[str(meta.get("name") or folder.name).strip()] = folder
    return names


def read_manifest(category: Path) -> dict[str, Any]:
    try:
        data = json.loads((category / MANIFEST).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_tree(folder: Path, files: dict[str, bytes]) -> None:
    """Make folder hold exactly `files` (removing others), writing only what differs."""
    import shutil

    folder.mkdir(parents=True, exist_ok=True)
    wanted = {folder.joinpath(*name.split("/")) for name in files}
    for p in sorted(folder.rglob("*"), reverse=True):
        if p.is_file() and p not in wanted:
            p.unlink(missing_ok=True)
        elif p.is_dir() and not any(p.iterdir()):
            shutil.rmtree(p, ignore_errors=True)
    for name, data in files.items():
        target = folder.joinpath(*name.split("/"))
        if not target.exists() or target.read_bytes() != data:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
