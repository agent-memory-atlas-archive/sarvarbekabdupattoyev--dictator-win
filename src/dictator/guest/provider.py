"""Guest files: what the agent side gets from the host (port of GuestFiles.file(named:)).

Docker mode: served by the proxy at /harness/files/<name> and fetched by bootstrap.sh.
Native mode: written straight into HERMES_HOME by dictator.agent.native (with `native_patch` applied so
the scripts authenticate to the proxy).
"""
from __future__ import annotations

import hashlib
import re
from importlib import resources
from typing import Callable

from ..core.config import HarnessConfig
from . import soul as _soul

FILES = resources.files("dictator.guest") / "files"

# InjectionGuard.readOnlyBuiltins upstream: Hermes built-ins the guard lets through without asking.
READ_ONLY_BUILTINS = sorted({
    "web_search", "web_extract", "todo_list", "clarify", "read_file", "search_files", "vision_analyze",
    "skills_list", "skill_view", "session_search", "kanban_show", "kanban_list", "kanban_attachments",
    "tool_search", "tool_describe"})

NATIVE_PRELUDE = '''
# --- Dictator for Windows (native mode): every request to the host proxy carries the per-boot token. ---
def _dictator_proxy_auth():
    import os as _os
    import urllib.parse as _parse
    import urllib.request as _request
    token = _os.environ.get("HARNESS_TOKEN", "")
    base = _os.environ.get("HARNESS_URL", "")
    if not token or not base:
        return
    origin = "{0.scheme}://{0.netloc}/".format(_parse.urlsplit(base))

    class _Auth(_request.BaseHandler):
        handler_order = 100

        def http_request(self, req):
            if req.full_url.startswith(origin):
                req.add_unredirected_header("X-Harness-Relay", token)
            return req

    _request.install_opener(_request.build_opener(_Auth()))


_dictator_proxy_auth()
'''


def native_patch(source: str) -> str:
    """Insert NATIVE_PRELUDE after the module's import block (before the first top-level statement)."""
    lines = source.split("\n")
    last_import = 0
    for i, line in enumerate(lines):
        if re.match(r"^(import |from \S+ import )", line):
            last_import = i
        elif line and not line.startswith(("#", '"""', "'''")) and not line.startswith((" ", "\t")) and i > 0 \
                and last_import and not re.match(r"^(import |from )", line):
            break
    return "\n".join(lines[: last_import + 1] + NATIVE_PRELUDE.split("\n") + lines[last_import + 1:])


def read_static(name: str) -> bytes | None:
    if ".." in name.split("/") or name.startswith("/") or "\\" in name:
        return None
    node = FILES
    for part in name.split("/"):
        node = node / part
    try:
        return node.read_bytes()
    except (FileNotFoundError, IsADirectoryError, OSError):
        return None


def mcp_tool_names(services: dict) -> set[str]:
    def sanitized(s: str) -> str:
        return re.sub(r"[^A-Za-z0-9_]", "_", s)

    names: set[str] = set()
    for sid, svc in services.items():
        try:
            for tool in svc.tools():
                names.add(f"mcp__{sanitized(sid)}__{sanitized(tool['name'])}")
        except Exception:
            continue
    return names


def guard_module(own_tools: set[str]) -> str:
    template = (FILES / "harness-guard" / "__init__.template.py").read_text(encoding="utf-8")
    ro = ", ".join(f'"{n}"' for n in READ_ONLY_BUILTINS)
    ours = ", ".join(f'"{n}"' for n in sorted(own_tools))
    return template.replace("{{READ_ONLY}}", ro).replace("{{OURS}}", ours)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class GuestFileSet:
    """Everything the agent side needs, by guest path name. `config` and `services` are read live."""

    def __init__(self, config: Callable[[], HarnessConfig], services: Callable[[], dict],
                 plugins_md: Callable[[], str] = lambda: ""):
        self._config = config
        self._services = services
        self._plugins_md = plugins_md

    def generated(self, name: str) -> str | None:
        cfg = self._config()
        if name == "SOUL.md":
            return _soul.soul(cfg)
        if name == "ASSISTANT.md":
            return _soul.handbook(cfg)
        if name == "opencode.json":
            return _soul.opencode_config(cfg.model)
        if name == "PLUGINS.md":
            return self._plugins_md() or "No plugins are installed.\n"
        if name == "harness-guard/__init__.py":
            return guard_module(mcp_tool_names(self._services()))
        return None

    def file(self, name: str) -> bytes | None:
        text = self.generated(name)
        if text is not None:
            return text.encode("utf-8")
        if name.startswith("upstream/") or name.endswith(".template.py"):
            return None
        return read_static(name)

    def guard_digests(self) -> tuple[str, str]:
        manifest = (FILES / "harness-guard" / "plugin.yaml").read_text(encoding="utf-8")
        return sha256(manifest), sha256(self.generated("harness-guard/__init__.py") or "")
