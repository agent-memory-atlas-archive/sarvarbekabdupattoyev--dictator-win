"""Building blocks for harness tool services (port of ToolKit.swift).

A service implements `contracts.ToolService`: `tools()` returns MCP descriptors and `call()` dispatches to an
`async def t_<tool>(args, ctx)` method. Handlers return a plain result (-> {ok: true, result}) or a `ToolResult`, and
raise `ToolFailure` (or an area error) for a model-readable {ok: false, error}.
"""
from __future__ import annotations

import time
from typing import Any

from ..automation.common import AutomationError
from ..contracts import ToolContext, ToolResult
from ..memory import MemoryError_

MAX_SIGNATURE = 60
LONGEST_CONFIRMATION = 190


class ToolFailure(Exception):
    """A model-readable failure."""


def signature(properties: dict[str, Any], required: list[str]) -> str:
    if not properties:
        return ""
    names = sorted(properties, key=lambda n: (n not in required, n))
    parts: list[str] = []
    for name in names:
        part = name + "*" if name in required else name
        if len(", ".join(parts + [part])) + 2 > MAX_SIGNATURE and name not in required:
            parts.append("…")
            break
        parts.append(part)
    return "(" + ", ".join(parts) + ")"


def tool(name: str, description: str, properties: dict[str, Any] | None = None,
         required: list[str] | None = None) -> dict[str, Any]:
    properties = properties or {}
    required = required or []
    sig = signature(properties, required)
    text = description if not sig or description.startswith("(") else f"{sig} {description}"
    return {"name": name, "description": text,
            "inputSchema": {"type": "object", "properties": properties, "required": required}}


def serial_wait(timeout: int) -> int:
    return max(10, timeout - LONGEST_CONFIRMATION)


HOST_ONLY = ("_tainted", "_said", "_source", "_host", "_redirect_gate")


class Service:
    name = ""
    timeout = 240
    parallel: bool | list[str] = False
    instructions = ""
    unavailable = "this service is not available"
    TOOLS: list[dict[str, Any]] = []

    def __init__(self, harness: Any):
        self.h = harness

    def tools(self) -> list[dict[str, Any]]:
        return self.TOOLS

    @property
    def names(self) -> list[str]:
        return [t["name"] for t in self.tools()]

    def available(self) -> bool:
        return True

    def log(self, message: str) -> None:
        self.h.log(self.name, message)

    async def call(self, action: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if not self.available():
            return ToolResult(False, error=self.unavailable)
        handler = getattr(self, "t_" + action, None)
        if handler is None or action not in self.names:
            return ToolResult(False, error=f"unknown {self.name} action {action}")
        args = dict(args or {})
        started = time.monotonic()
        try:
            result = await handler(args, ctx)
        except (ToolFailure, AutomationError, MemoryError_, ValueError) as e:
            return ToolResult(False, error=str(e) or e.__class__.__name__)
        except TimeoutError:
            return ToolResult(False, error=f"{action} timed out")
        except Exception as e:  # a bug or an outside failure: model-readable, logged for diagnostics
            self.log(f"{action} failed after {time.monotonic() - started:.1f}s: {e!r}")
            return ToolResult(False, error=f"{action} failed: {e}")
        return result if isinstance(result, ToolResult) else ToolResult(True, result)


# ---------------------------------------------------------------- caller attribution

def caller_chat(harness: Any, ctx: ToolContext) -> str | None:
    """The chat a call reports to: the turn's chat, or the chat a detached session (task, automation) belongs to."""
    if ctx.chat:
        return ctx.chat
    hub = harness.components.get("automation")
    if hub is not None and ctx.session_key:
        return hub.chat_for_session(ctx.session_key)
    return None


def text_arg(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    return value.strip() if isinstance(value, str) else ""


def int_arg(args: dict[str, Any], name: str) -> int | None:
    value = args.get(name)
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def bool_arg(args: dict[str, Any], name: str) -> bool | None:
    value = args.get(name)
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return None


def need_int(args: dict[str, Any], name: str = "id") -> int:
    value = int_arg(args, name)
    if value is None:
        raise ToolFailure(f"{name} is required")
    return value
