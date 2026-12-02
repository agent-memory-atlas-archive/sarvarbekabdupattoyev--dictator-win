"""/plan <task>: plan first, act after the user approves (port of PlanMode.swift, study 06 §5.5).

The turns pipeline owns /plan (it prepends its own wrapper); this module keeps upstream's exact instructions so the
pipeline can switch to them (`prompt(task)`), and `task()` parses the command the same way upstream does.
"""
from __future__ import annotations

COMMAND = "plan"

INSTRUCTIONS = """[Plan mode: the user wants a plan first, not the work. Look things up only with read-only steps \
(read chats, messages, files, the web). Don't send, edit, delete, create, install, schedule or change anything in \
Telegram, in your workspace or on the PC; Telegram refuses changing actions during this turn. Then answer with at most \
a short note and the plan in exactly this format:
```plan
Title: <short title>
1. <first step>
2. <next step>
```
Keep steps concrete: what, where and with which tool, at most 12. If something important is unclear, ask about it in \
the note instead of guessing. The user approves with Run Plan, and only then you do the work.]"""


def task(text: str) -> str | None:
    trimmed = text.strip()
    prefix = "/" + COMMAND
    if not trimmed.lower().startswith(prefix):
        return None
    rest = trimmed[len(prefix):]
    if not rest or not rest[0].isspace():
        return None
    return rest.strip() or None


def prompt(text: str) -> str:
    return INSTRUCTIONS + "\n\n" + text
