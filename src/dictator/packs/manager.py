"""PackManager: the user's skill packs, what is turned on, and keeping Hermes' skills and hooks in step.

State (state/packs.json): the sources the user added (the built-in catalog is code) and, per pack, the item keys
that are on ("skill:tdd-workflow", "agent:code-reviewer", "hook:config-protection", ...). Unpacked packs live in
<home>/packs/<id>/<commit[:12]>/ with a cached index and scan (.dictator-index.json).

Applying (apply) writes the items that are on into HERMES_HOME/skills/<pack>/ and the hook scripts into
HERMES_HOME/hooks/dictator/<pack>/; hermes_settings() gives the config.yaml `hooks:` block for the runtime to set.
Both are called by the native runtime at boot and through refresh() when something changes.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..core.jsonstore import atomic_write_json, load_json
from . import fetch, index, materialize, shield
from .catalog import BUILTIN, SUGGESTED, HookSpec, PackSource, pack_id, parse_repo
from .text import t

INDEX_FILE = ".dictator-index.json"
INDEX_VERSION = 1
MAX_SOURCES = 12
MAX_ENABLED = 150
PROMPT_WARN_TOKENS = 4000
RESERVED_IDS = frozenset({"harness", "packs", "dictator", "hermes"})
HOOKS_DIR = ("hooks", "dictator")
ALLOWLIST = "shell-hooks-allowlist.json"


class PackError(Exception):
    """A pack request that can't be done, in words for the user."""


@dataclass
class PackIndex:
    pack: str
    commit: str
    items: list[index.PackItem]
    groups: list[dict[str, Any]]
    scan: dict[str, dict[str, Any]] = field(default_factory=dict)
    stats: dict[str, int] = field(default_factory=dict)

    def item(self, key_or_id: str) -> index.PackItem | None:
        key_or_id = key_or_id.strip()
        for i in self.items:
            if i.key == key_or_id:
                return i
        matches = [i for i in self.items if i.id == key_or_id.lower() or i.name.lower() == key_or_id.lower()]
        order = {k: n for n, k in enumerate(index.KINDS)}
        return sorted(matches, key=lambda i: order.get(i.kind, 99))[0] if matches else None

    def verdict(self, item: index.PackItem) -> str:
        return self.scan.get(item.key, {}).get("verdict", "clean")

    def findings(self, item: index.PackItem) -> list[dict[str, Any]]:
        return self.scan.get(item.key, {}).get("findings", [])

    def group(self, gid: str) -> list[index.PackItem]:
        gid = gid.strip().lower()
        return [i for i in self.items if gid in i.groups]


def prompt_tokens(item: index.PackItem) -> int:
    """About what one item costs in every prompt: Hermes lists a skill's name and a description cut to 60 chars."""
    return (len(item.id) + min(len(item.description), 60) + 12) // 4 + 1


class PackManager:
    def __init__(self, harness: Any):
        self.h = harness
        self.root = harness.paths.home / "packs"
        self.state_path = harness.paths.state_file("packs.json")
        self._indexes: dict[str, PackIndex] = {}
        self._fetching: dict[str, asyncio.Task] = {}
        self._applying = asyncio.Lock()      # one apply + config update at a time (the page, the agent, a command)
        self.listeners: list[Any] = []

    # ------------------------------------------------------------------ state
    def _state(self) -> dict[str, Any]:
        data = load_json(self.state_path, dict)
        if not isinstance(data.get("sources"), list):
            data["sources"] = []
        if not isinstance(data.get("enabled"), dict):
            data["enabled"] = {}
        return data

    def _save(self, data: dict[str, Any]) -> None:
        data["version"] = 1
        atomic_write_json(self.state_path, data)
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def sources(self) -> list[PackSource]:
        out = list(BUILTIN.values())
        for raw in self._state()["sources"]:
            try:
                src = PackSource.from_json(raw)
            except TypeError:
                continue
            if src.id not in BUILTIN:
                out.append(src)
        return out

    def source(self, pid: str) -> PackSource:
        pid = pid.strip().lower()
        for src in self.sources():
            if src.id == pid or f"{src.owner}/{src.repo}".lower() == pid:
                return src
        known = ", ".join(s.id for s in self.sources())
        raise PackError(f"no pack '{pid}' (packs: {known})")

    def enabled(self, pid: str) -> list[str]:
        keys = self._state()["enabled"].get(pid, [])
        return [k for k in keys if isinstance(k, str)]

    def enabled_total(self) -> int:
        return sum(len(v) for v in self._state()["enabled"].values() if isinstance(v, list))

    # ------------------------------------------------------------------ sources
    def find_source(self, owner: str, repo: str) -> PackSource | None:
        return next((s for s in self.sources()
                     if (s.owner.lower(), s.repo.lower()) == (owner.lower(), repo.lower())), None)

    async def add_source(self, text: str, commit: str = "") -> PackSource:
        """Add a repository (an existing one is returned as it is). `commit`: the one the user approved."""
        owner, repo, ref = parse_repo(text)
        found = self.find_source(owner, repo)
        if found is not None:
            return found
        data = self._state()
        if len(data["sources"]) >= MAX_SOURCES:
            raise PackError(f"at most {MAX_SOURCES} added packs; remove one first")
        commit = commit or await fetch.resolve_commit(owner, repo, ref)
        taken = {s.id for s in self.sources()} | RESERVED_IDS
        src = PackSource(id=pack_id(owner, repo, taken), owner=owner, repo=repo, commit=commit, ref=ref or "HEAD",
                         title=f"{owner}/{repo}", added=time.strftime("%Y-%m-%dT%H:%M:%S"))
        data = self._state()
        data["sources"].append(src.to_json())
        self._save(data)
        self.h.log("packs", f"added pack {src.id}: {src.url} @ {src.short}")
        return src

    async def update_source(self, pid: str) -> dict[str, Any]:
        """Move an added pack to its branch's newest commit (the built-in one moves with Dictator releases).

        The items that are on follow the new text, except those the new scan finds risky or blocked: the user
        said yes to the old text, so those are turned off (listed in "off") and can be turned on again with the
        usual confirmation. Returns {pack, commit, updated, off, applied}."""
        src = self.source(pid)
        if src.builtin:
            raise PackError(f"{src.title} is pinned by Dictator and updates with Dictator itself")
        commit = await fetch.resolve_commit(src.owner, src.repo, "" if src.ref == "HEAD" else src.ref)
        if commit == src.commit:
            return {"pack": src.id, "commit": src.short, "updated": False, "off": []}
        new = PackSource.from_json({**src.to_json(), "commit": commit})
        idx = await self._fetch(new)                        # also removes the old commit's folder
        on = self.enabled(src.id)
        off = [k for k in on if (item := idx.item(k)) is None or idx.verdict(item) in ("risky", "blocked")]
        data = self._state()
        for raw in data["sources"]:
            if raw.get("id") == src.id:
                raw["commit"] = commit
        if off:
            keep = [k for k in on if k not in off]
            if keep:
                data["enabled"][src.id] = keep
            else:
                data["enabled"].pop(src.id, None)
        self._save(data)
        self._indexes[src.id] = idx
        self.h.log("packs", f"pack {src.id} moved to {commit[:12]}" + (f"; turned off {', '.join(off)}" if off
                                                                        else ""))
        report = await self.refresh() if on else {}
        return {"pack": src.id, "commit": new.short, "updated": True, "off": off,
                "applied": report.get("applied", False)}

    async def remove_source(self, pid: str) -> None:
        src = self.source(pid)
        if src.builtin:
            raise PackError(f"{src.title} is built in; turn its items off instead")
        data = self._state()
        data["sources"] = [s for s in data["sources"] if s.get("id") != src.id]
        data["enabled"].pop(src.id, None)
        self._save(data)
        self._indexes.pop(src.id, None)
        shutil.rmtree(self.root / src.id, ignore_errors=True)
        self.h.log("packs", f"removed pack {src.id}")
        await self.refresh()

    # ------------------------------------------------------------------ fetch and index
    def pack_dir(self, src: PackSource) -> Path:
        return self.root / src.id / src.short

    def fetched(self, src: PackSource) -> bool:
        return (self.pack_dir(src) / INDEX_FILE).exists()

    async def fetch(self, pid: str) -> PackIndex:
        """Download (once) and index a pack. Concurrent calls for one pack share one download."""
        src = self.source(pid)
        if self.fetched(src):
            found = self.index(src.id)
            if found is not None:
                return found
        task = self._fetching.get(src.id)
        if task is None or task.done():
            task = asyncio.ensure_future(self._fetch(src))
            self._fetching[src.id] = task
        return await asyncio.shield(task)

    async def _fetch(self, src: PackSource) -> PackIndex:
        dest = self.pack_dir(src)
        if not (dest / INDEX_FILE).exists():
            shutil.rmtree(dest, ignore_errors=True)
            self.h.log("packs", f"downloading {src.url} @ {src.short}")
            stats = await fetch.download(src.owner, src.repo, src.commit, dest)
            built = await asyncio.to_thread(self._build_index, src, dest, stats)
            for old in (self.root / src.id).iterdir():
                if old.is_dir() and old != dest:
                    shutil.rmtree(old, ignore_errors=True)
            self.h.log("packs", f"pack {src.id}: {stats['files']} files, {len(built.items)} items")
            self._indexes[src.id] = built
            for fn in list(self.listeners):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
            return built
        found = self.index(src.id)
        if found is None:
            raise PackError(f"the index of {src.id} could not be read")
        return found

    def _build_index(self, src: PackSource, dest: Path, stats: dict[str, int]) -> PackIndex:
        items, groups = index.build(dest)
        for hook in src.hooks:
            path = dest / hook.file
            if path.is_file():
                items.append(index.PackItem("hook", hook.id, hook.title, hook.description, hook.file,
                                            path.stat().st_size, 1, ["hooks"],
                                            extra={"event": hook.event, "matcher": hook.matcher}))
        scan: dict[str, dict[str, Any]] = {}
        for item in items:
            if item.kind == "mcp":
                continue
            target = dest / item.path
            found = shield.scan_folder(target, target if target.is_dir() else target.parent)
            scan[item.key] = {"verdict": shield.verdict(found), "findings": [f.to_json() for f in found]}
        built = PackIndex(src.id, src.commit, items, groups, scan, stats)
        atomic_write_json(dest / INDEX_FILE, {
            "version": INDEX_VERSION, "pack": src.id, "commit": src.commit, "stats": stats,
            "items": [i.to_json() for i in items], "groups": groups, "scan": scan})
        return built

    def index(self, pid: str) -> PackIndex | None:
        try:
            src = self.source(pid)
        except PackError:
            return None
        cached = self._indexes.get(src.id)
        if cached is not None and cached.commit == src.commit:
            return cached
        data = load_json(self.pack_dir(src) / INDEX_FILE, dict)
        if data.get("version") != INDEX_VERSION or data.get("commit") != src.commit:
            return None
        built = PackIndex(src.id, src.commit, [index.PackItem.from_json(x) for x in data.get("items", [])],
                          data.get("groups", []), data.get("scan", {}), data.get("stats", {}))
        self._indexes[src.id] = built
        return built

    # ------------------------------------------------------------------ search
    def search(self, query: str = "", pack: str = "", kind: str = "", group: str = "",
               limit: int = 30) -> list[dict[str, Any]]:
        words = [w for w in query.lower().split() if w]
        rows: list[tuple[int, dict[str, Any]]] = []
        for src in self.sources():
            if pack and src.id != pack.lower():
                continue
            idx = self.index(src.id)
            if idx is None:
                continue
            on = set(self.enabled(src.id))
            for item in idx.items:
                if kind and item.kind != kind or group and group.lower() not in item.groups:
                    continue
                hay = f"{item.id} {item.name} {item.description} {' '.join(item.groups)}".lower()
                if words and not all(w in hay for w in words):
                    continue
                score = sum(3 if w in item.id else 1 for w in words)
                rows.append((score, self.describe(src, idx, item, on)))
        rows.sort(key=lambda r: (-r[0], r[1]["kind"] != "skill", r[1]["id"]))
        return [r for _, r in (rows if limit <= 0 else rows[:min(limit, 200)])]   # limit <= 0: every match

    def describe(self, src: PackSource, idx: PackIndex, item: index.PackItem,
                 on: set[str] | None = None) -> dict[str, Any]:
        on = set(self.enabled(src.id)) if on is None else on
        return {"pack": src.id, "key": item.key, "kind": item.kind, "id": item.id, "name": item.name,
                "description": item.description, "groups": item.groups, "on": item.key in on,
                "verdict": idx.verdict(item), "size": item.size, "files": item.files}

    def read(self, pid: str, item_ref: str, file: str = "") -> dict[str, Any]:
        src = self.source(pid)
        idx = self.index(src.id)
        if idx is None:
            raise PackError(f"{src.id} isn't downloaded yet")
        item = idx.item(item_ref)
        if item is None:
            raise PackError(f"no item '{item_ref}' in {src.id}")
        base = self.pack_dir(src) / item.path
        if item.kind == "mcp":
            data = json.loads((base).read_text(encoding="utf-8", errors="replace"))
            text = json.dumps((data.get("mcpServers") or {}).get(item.extra.get("entry", item.name), {}), indent=2)
        else:
            target = base / (file or "SKILL.md") if base.is_dir() else base
            if item.kind == "rule" and not file:
                target = sorted(base.glob("*.md"))[0]
            try:
                target.resolve().relative_to(self.pack_dir(src).resolve())
            except ValueError:
                raise PackError("that file is outside the item") from None
            if not target.is_file():
                listing = [p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()] if base.is_dir() else []
                raise PackError(f"no file '{file}' in {item.key}" + (f"; files: {', '.join(listing[:30])}" if listing
                                                                       else ""))
            text = target.read_text(encoding="utf-8-sig", errors="replace")
        files = [p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()] if base.is_dir() else []
        return {**self.describe(src, idx, item), "findings": idx.findings(item), "files": files[:60],
                "text": text[:24000], "truncated": len(text) > 24000}

    # ------------------------------------------------------------------ turning items on and off
    def resolve(self, pid: str, refs: list[str], group: str = "") -> tuple[PackSource, PackIndex,
                                                                           list[index.PackItem]]:
        src = self.source(pid)
        idx = self.index(src.id)
        if idx is None:
            raise PackError(f"{src.id} isn't downloaded yet")
        picked: list[index.PackItem] = []
        if group:
            members = idx.group(group)
            if not members:
                raise PackError(f"no group '{group}' in {src.id} (groups: "
                                + ", ".join(g["id"] for g in idx.groups[:40]) + ")")
            picked += [m for m in members if m.kind != "mcp"]
        missing = []
        for ref in refs:
            item = idx.item(ref)
            if item is None:
                missing.append(ref)
            elif item not in picked:
                picked.append(item)
        if missing:
            raise PackError(f"not in {src.id}: {', '.join(missing)}")
        return src, idx, picked

    def check_enable(self, src: PackSource, idx: PackIndex, items: list[index.PackItem]) -> dict[str, Any]:
        """Split a request into what can be turned on, what needs a yes (risky), and what can't."""
        on = set(self.enabled(src.id))
        ok, risky, refused = [], [], []
        for item in items:
            if item.key in on:
                continue
            verdict = idx.verdict(item)
            if item.kind == "mcp":
                refused.append((item, t("refused.mcp", self.h, name=item.name)))
            elif verdict == "blocked":
                why = "; ".join(f"{f['title']} ({f['file']}:{f['line']})" for f in idx.findings(item)
                                if f["severity"] == "block")[:300]
                refused.append((item, t("refused.blocked", self.h, why=why)))
            elif verdict == "risky" or item.kind == "hook":
                risky.append(item)
            else:
                ok.append(item)
        room = MAX_ENABLED - self.enabled_total()
        over = max(0, len(ok) + len(risky) - room)
        if over:
            for item in (risky + ok)[-over:]:
                refused.append((item, t("refused.limit", self.h, n=MAX_ENABLED)))
            keep = (risky + ok)[:-over]
            ok, risky = [i for i in ok if i in keep], [i for i in risky if i in keep]
        return {"ok": ok, "risky": risky, "refused": refused}

    def approval_text(self, src: PackSource, idx: PackIndex, items: list[index.PackItem]) -> str:
        lines = [f"{src.title} — {src.url} @ {src.short}" + (f", {src.license}" if src.license else "")]
        for item in items[:40]:
            mark = {"clean": "", "caution": " ⚠", "risky": " ⚠⚠"}.get(idx.verdict(item), "")
            lines.append(f"• {item.kind} {item.id}{mark}")
            for f in idx.findings(item):
                if f["severity"] in ("high", "medium") or item.kind == "hook":
                    lines.append(f"    {f['severity']}: {f['title']} — {f['file']}:{f['line']} {f['excerpt'][:90]}")
            if item.kind == "hook":
                lines.append(f"    runs on every {item.extra.get('event')} for tools {item.extra.get('matcher')}: "
                             + item.description[:200])
        if len(items) > 40:
            lines.append(f"… and {len(items) - 40} more")
        lines.append("They become instructions your assistant follows (hooks: code that runs on its tool calls).")
        return "\n".join(lines)[:3800]

    async def set_items(self, pid: str, on: list[index.PackItem] | None = None,
                        off: list[index.PackItem] | None = None, all_off: bool = False) -> dict[str, Any]:
        src = self.source(pid)
        data = self._state()
        keys = [k for k in data["enabled"].get(src.id, []) if isinstance(k, str)]
        if all_off:
            keys = []
        for item in off or []:
            keys = [k for k in keys if k != item.key]
        for item in on or []:
            if item.key not in keys:
                keys.append(item.key)
        if keys:
            data["enabled"][src.id] = keys
        else:
            data["enabled"].pop(src.id, None)
        self._save(data)
        self.h.log("packs", f"{src.id}: {len(keys)} item(s) on" + (f" (+{len(on)})" if on else "")
                   + (f" (-{len(off)})" if off else "") + (" (all off)" if all_off else ""))
        return await self.refresh()

    # ------------------------------------------------------------------ applying to Hermes
    def hooks_on(self, hermes_home: Path) -> list[tuple[PackSource, HookSpec, Path]]:
        out = []
        for src in self.sources():
            on = set(self.enabled(src.id))
            for hook in src.hooks:
                if f"hook:{hook.id}" in on and (self.pack_dir(src) / hook.file).is_file():
                    out.append((src, hook, hermes_home.joinpath(*HOOKS_DIR, src.id, Path(hook.file).name)))
        return out

    @staticmethod
    def hook_command(python: str, script: Path) -> str:
        return f'"{python}" "{script}"'

    def hermes_settings(self, hermes_home: Path, python: str | None) -> tuple[list[tuple[str, str]], list[str]]:
        """config.yaml's `hooks:` block: the hooks that are on, next to any hooks that aren't ours (kept as they
        are). Returns (set, unset): ["hooks"] in unset when ours go and nothing else is left."""
        current = self._config_hooks(hermes_home)
        marker = str(Path(*HOOKS_DIR))
        theirs: dict[str, list[Any]] = {}
        had_ours = False
        for event, entries in current.items():
            for e in entries if isinstance(entries, list) else []:
                command = str(e.get("command", "")) if isinstance(e, dict) else str(e)
                if marker in command:
                    had_ours = True
                else:
                    theirs.setdefault(str(event), []).append(e)
        block = {k: list(v) for k, v in theirs.items()}
        for _src, hook, script in self.hooks_on(hermes_home) if python else []:
            entry: dict[str, Any] = {"command": self.hook_command(python or "", script), "timeout": hook.timeout}
            if hook.matcher:
                entry["matcher"] = hook.matcher
            block.setdefault(hook.event, []).append(entry)
        if block == theirs and not had_ours:
            return [], []                                   # none of ours, before or now: leave the block alone
        if block:
            return [("hooks", json.dumps(block))], []
        return [], ["hooks"]

    @staticmethod
    def _config_hooks(hermes_home: Path) -> dict[str, Any]:
        try:
            cfg = yaml.safe_load((hermes_home / "config.yaml").read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return {}
        hooks = cfg.get("hooks") if isinstance(cfg, dict) else None
        return hooks if isinstance(hooks, dict) else {}

    def apply(self, hermes_home: Path, python: str | None = None) -> dict[str, Any]:
        """Write the items that are on into Hermes' skills and hooks folders; remove what this manager wrote
        earlier and is now off. Returns {skills, hooks, conflicts, missing}."""
        skills_root = hermes_home / "skills"
        report: dict[str, Any] = {"skills": 0, "hooks": 0, "conflicts": [], "missing": []}
        sources = {s.id: s for s in self.sources()}
        managed: dict[str, dict[str, str]] = {}
        if skills_root.is_dir():
            for cat in skills_root.iterdir():
                manifest = materialize.read_manifest(cat) if cat.is_dir() else {}
                if manifest.get("managed_by") == "dictator-packs":
                    managed[cat.name] = dict(manifest.get("managed") or {})
        skip = {skills_root / cat / f for cat, folders in managed.items() for f in folders}
        others = materialize.other_skill_names(skills_root, skip)
        # A category that is already there without our manifest (Hermes' own "research", the agent's) isn't ours:
        # nothing is written into it.
        taken = {pid for pid in sources if pid not in managed and (skills_root / pid).is_dir()
                 and any((skills_root / pid).iterdir())}
        claimed: dict[str, str] = {}
        for pid in sorted(set(managed) | set(sources)):
            src = sources.get(pid)
            idx = self.index(pid) if src else None
            category = skills_root / pid
            wanted: dict[str, dict[str, bytes]] = {}
            if src is not None and idx is not None:
                for key in self.enabled(pid):
                    item = idx.item(key)
                    if item is None or item.kind not in materialize.MATERIAL_KINDS:
                        if item is None:
                            report["missing"].append(f"{pid}/{key}")
                        continue
                    if idx.verdict(item) == "blocked":
                        continue
                    try:
                        files = materialize.skill_files(self.pack_dir(src), src, item)
                    except OSError as e:
                        report["missing"].append(f"{pid}/{key}: {e}")
                        continue
                    if pid in taken:
                        report["conflicts"].append({"pack": pid, "item": key, "name": item.id,
                                                    "with": f"skills/{pid} (a category that isn't Dictator's)"})
                        continue
                    name = materialize.skill_name(files, item.id)
                    clash = others.get(name)
                    if clash is not None or name in claimed:
                        report["conflicts"].append({"pack": pid, "item": key, "name": name,
                                                    "with": str(clash) if clash else claimed[name]})
                        continue
                    claimed[name] = f"{pid}/{item.id}"
                    wanted[item.id] = files
            elif src is not None and self.enabled(pid):
                report["missing"].append(f"{pid}: not downloaded")
                continue                                     # keep what is there until the pack is back
            old = managed.get(pid, {})
            for folder in old:
                if folder not in wanted:
                    shutil.rmtree(category / folder, ignore_errors=True)
            digests = {}
            for folder, files in wanted.items():
                d = materialize.digest(files)
                if old.get(folder) != d or not (category / folder / "SKILL.md").exists():
                    materialize.write_tree(category / folder, files)
                digests[folder] = d
            report["skills"] += len(wanted)
            if wanted:
                category.mkdir(parents=True, exist_ok=True)
                atomic_write_json(category / materialize.MANIFEST, {
                    "managed_by": "dictator-packs", "pack": pid, "commit": src.commit if src else "",
                    "managed": digests})
                desc = (f"Skills from {src.title} ({src.url}, {src.license or 'see the repository'}), turned on in "
                        "Dictator → Settings → Skills.\n") if src else ""
                desc_path = category / "DESCRIPTION.md"
                if desc and (not desc_path.exists() or desc_path.read_text(encoding="utf-8") != desc):
                    desc_path.write_text(desc, encoding="utf-8", newline="\n")
            elif category.is_dir() and pid in managed:
                (category / materialize.MANIFEST).unlink(missing_ok=True)
                (category / "DESCRIPTION.md").unlink(missing_ok=True)
                if not any(category.iterdir()):
                    category.rmdir()
        report["hooks"] = self._apply_hooks(hermes_home, python)
        if report["conflicts"]:
            self.h.log("packs", "name clashes skipped: " + ", ".join(
                f"{c['pack']}/{c['item']}" for c in report["conflicts"][:10]))
        return report

    def _apply_hooks(self, hermes_home: Path, python: str | None) -> int:
        hooks = self.hooks_on(hermes_home) if python else []
        base = hermes_home.joinpath(*HOOKS_DIR)
        wanted = {script for _s, _h, script in hooks}
        for src, hook, script in hooks:
            data = (self.pack_dir(src) / hook.file).read_bytes().replace(b"\r\n", b"\n")
            if not script.exists() or script.read_bytes() != data:
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_bytes(data)
        if base.is_dir():
            for p in sorted(base.rglob("*"), reverse=True):
                if p.is_file() and p not in wanted:
                    p.unlink(missing_ok=True)
                elif p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
        self._allowlist(hermes_home, [(hook.event, self.hook_command(python or "", script), script)
                                      for _s, hook, script in hooks])
        return len(hooks)

    def _allowlist(self, hermes_home: Path, entries: list[tuple[str, str, Path]]) -> None:
        """Record the user's yes (given in Dictator) in Hermes' hook consent file, and drop ours that are off."""
        path = hermes_home / ALLOWLIST
        data = load_json(path, dict)
        approvals = data.get("approvals") if isinstance(data.get("approvals"), list) else []
        marker = str(Path(*HOOKS_DIR))
        kept = [e for e in approvals if not (isinstance(e, dict) and marker in str(e.get("command", "")))]
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        ours = []
        for event, command, script in entries:
            prior = next((e for e in approvals if isinstance(e, dict) and e.get("event") == event
                          and e.get("command") == command), None)
            mtime = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(script.stat().st_mtime)) if script.exists() else None
            ours.append(prior or {"event": event, "command": command, "approved_at": stamp,
                                  "script_mtime_at_approval": mtime})
        new = {**data, "approvals": kept + ours}
        if new != data and (approvals or ours):
            atomic_write_json(path, new)

    async def refresh(self) -> dict[str, Any]:
        """Apply now through the runtime (native mode), which also updates config.yaml for hooks."""
        runtime = self.h.components.get("runtime")
        refresh = getattr(runtime, "refresh_addons", None)
        if refresh is None:
            return {"applied": False, "reason": "skill packs apply to the agent in the native (default) mode"}
        async with self._applying:
            report = await refresh()
        return {"applied": True, **(report or {})}

    # ------------------------------------------------------------------ overview
    def overview(self) -> dict[str, Any]:
        packs = []
        tokens = 0
        for src in self.sources():
            idx = self.index(src.id)
            on = self.enabled(src.id)
            cost = 0
            if idx is not None:
                for key in on:
                    item = idx.item(key)
                    if item is not None and item.kind in materialize.MATERIAL_KINDS:
                        cost += prompt_tokens(item)
            tokens += cost
            counts: dict[str, int] = {}
            for item in idx.items if idx else []:
                counts[item.kind] = counts.get(item.kind, 0) + 1
            packs.append({"id": src.id, "title": src.title, "url": src.url, "commit": src.short, "ref": src.ref,
                          "license": src.license, "builtin": src.builtin, "description": src.description,
                          "downloaded": idx is not None, "items": counts, "on": len(on),
                          "groups": [{"id": g["id"], "count": g["count"], "description": g["description"]}
                                     for g in (idx.groups if idx else [])],
                          "prompt_tokens": cost})
        suggested = [{"name": k, "repo": f"{o}/{r}", "description": d} for k, (o, r, d) in SUGGESTED.items()
                     if not any((s.owner, s.repo) == (o, r) for s in self.sources())]
        return {"packs": packs, "on": self.enabled_total(), "limit": MAX_ENABLED, "prompt_tokens": tokens,
                "prompt_warning": tokens > PROMPT_WARN_TOKENS, "suggested": suggested}
