"""TurnService lines -> stream events and an outcome (port of TelegramBotTurn, study 04 §7)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PUBLIC_TOOLS = {"web_search", "web_fetch", "web_extract"}


def activity(progress: Any) -> tuple[str | None, str | None]:
    """(activity line, tool name) for one {"progress": ...} payload."""
    if not isinstance(progress, dict):
        return None, None
    kind = progress.get("type")
    if kind == "tool":
        tool = progress.get("tool") if isinstance(progress.get("tool"), str) else None
        if progress.get("status") == "completed":
            return None, tool
        label = progress.get("label") if isinstance(progress.get("label"), str) and progress.get("label") else (
            tool.replace("_", " ") if tool else "")
        emoji = progress.get("emoji") if isinstance(progress.get("emoji"), str) else ""
        line = f"{emoji} {label}".strip() if label else None
        return line, tool
    if kind == "status" and isinstance(progress.get("text"), str):
        return progress["text"], None
    return None, None


@dataclass
class Outcome:
    """kind: reply | error | stopped | late."""
    kind: str
    text: str = ""
    tools: list[str] = field(default_factory=list)


def outcome(lines: list[dict[str, Any]]) -> Outcome:
    for line in reversed(lines):
        if isinstance(line.get("reply"), str):
            return Outcome("reply", line["reply"])
        if line.get("error") is not None:
            err = line["error"]
            return Outcome("error", err if isinstance(err, str) else str(err.get("message", err))
                           if isinstance(err, dict) else str(err))
        if line.get("stopped"):
            return Outcome("stopped")
    return Outcome("late")
