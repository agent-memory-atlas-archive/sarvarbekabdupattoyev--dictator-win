"""Custom agents: agents.json (port of CustomAgents.swift, study 06 §5.7).

A custom agent is a named persona with its own Hermes session (`sessionKey`) and its own chat (`chatKey`).
`ask` runs one synchronous turn on its session; delegation lives in tasks.py.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import AutomationError, ListStore, Runner, iso, now, parse_iso

MAXIMUM = 30
MAXIMUM_SCRATCH = 10
MAX_INSTRUCTIONS = 8000
ASK_TIMEOUT = 300.0
STOPPED_MEMORY = 60.0
MEMBER_SEPARATOR = "-in-"
MAX_ASK_DEPTH = 3
MAX_FAN_OUT = 5
MAX_OPEN_ASKS = 12
SPEEDS = ("auto", "fast", "deep")

ANIMALS = ["🦊", "🐼", "🦉", "🐙", "🦁", "🐯", "🐨", "🐸", "🦄", "🐝", "🐢", "🐬", "🦋", "🐧", "🦒", "🦔", "🐳", "🦜",
           "🐺", "🦝", "🐞", "🦩", "🐿️", "🦦"]

MAIN_ASSISTANT = "The user's main assistant"


def role(instructions: str) -> str:
    line = next((x for x in instructions.splitlines() if x.strip()), "")
    sentence = line.split(".", 1)[0].strip()
    return sentence if len(sentence) <= 90 else sentence[:89] + "…"


@dataclass
class CustomAgent:
    id: int
    name: str
    instructions: str
    created: str
    speed: str | None = None
    conversation: str | None = None
    scratch: bool | None = None
    avatar: dict[str, Any] | None = None

    @property
    def created_epoch(self) -> int:
        stamp = parse_iso(self.created)
        return int(stamp.timestamp()) if stamp else 0

    @property
    def session_key(self) -> str:
        return f"custom-agent-{self.id}-{self.created_epoch}"

    @property
    def chat_key(self) -> str:
        return f"agent-{self.id}-{self.created_epoch}"

    def member_key(self, chat: str) -> str:
        return self.chat_key + MEMBER_SEPARATOR + chat

    @property
    def side_key(self) -> str:
        return self.chat_key + "-side"

    def owns(self, key: str) -> bool:
        return key in (self.chat_key, self.session_key) or key.startswith((self.chat_key + "-",
                                                                            self.session_key + "-"))

    @property
    def work_folder(self) -> str:
        slug = re.sub(r"-+", "-", "".join(c if c.isalnum() else "-" for c in self.name.lower())).strip("-")
        return f"~/work/agents/{slug or f'agent-{self.id}'}"

    @property
    def shown_avatar(self) -> dict[str, Any]:
        a = self.avatar or {}
        if isinstance(a.get("emoji"), str) and a["emoji"] and 0 <= a.get("palette", -1) <= 11 \
                and 0 <= a.get("shape", -1) <= 5:
            return a
        return {"emoji": ANIMALS[(self.id * 7) % len(ANIMALS)], "palette": self.id % 12, "shape": (self.id // 3) % 6}

    @property
    def lane(self) -> str | None:
        return self.speed if self.speed in ("fast", "deep") else None

    def json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "instructions": self.instructions, "speed": self.speed or "auto",
                "folder": self.work_folder, "created": self.created, "avatar": self.shown_avatar,
                "role": role(self.instructions)}

    def prompt(self, text: str, caller: str | None = None, team: list[CustomAgent] | None = None) -> str:
        who = f"{caller} asks you" if caller else "The user writes to you"
        others = [f"{a.name} ({role(a.instructions)})" for a in (team or []) if a.id != self.id][:12]
        team_line = ""
        if others:
            team_line = ("\nYour teammates, other agents you can ask with ask_agent (quick questions) or "
                         f"delegate_to_agent (whole jobs): {'; '.join(others)}. Put your name, \"{self.name}\", in "
                         "from.\n")
        return (f'You are "{self.name}", a custom agent the user created in Dictator. Your own work folder is '
                f"{self.work_folder}: create it if needed and keep your files there, apart from other agents. Stay in "
                f"this role and follow its instructions:\n{self.instructions}\n{team_line}\n{who}:\n{text}")

    EVERYONE_LINE = ("The user's message goes to everyone at once, and everyone answers at the same time without "
                     "seeing the others' answers. Answer only from your own role and keep it short; leave what "
                     "belongs to another agent to them. If you have nothing useful to add, reply NO_REPLY and "
                     "nothing else.")
    NAMED_LINE = "The user wrote this to you by name, so answer it."

    def group_prompt(self, text: str, members: list[CustomAgent], named: bool) -> str:
        others = [f"{a.name} ({role(a.instructions)})" for a in members if a.id != self.id]
        return (f'You are "{self.name}" in a group chat with the user and these AI agents: '
                f"{'; '.join(others) if others else 'none'}.\n"
                f"{self.NAMED_LINE if named else self.EVERYONE_LINE}\n"
                f"Your work folder is {self.work_folder}. Your role and instructions:\n{self.instructions}\n"
                f"The user writes to the group:\n{text}")


@dataclass
class _Ask:
    depth: int
    started: float = field(default_factory=time.monotonic)


class CustomAgents:
    def __init__(self, path: Path | None, runner: Runner):
        self.store = ListStore(path, CustomAgent)
        self.runner = runner
        self._open: dict[str, _Ask] = {}       # agent session key -> ask in flight
        self._stopped: dict[str, float] = {}   # session key -> when an ask was stopped
        self.on_removed: list[Any] = []        # callbacks(agent_id) to drop its automations, loops, hooks, goals

    # --- store ---
    @property
    def all(self) -> list[CustomAgent]:
        return list(self.store.items)

    def visible(self) -> list[CustomAgent]:
        return [a for a in self.store.items if not a.scratch]

    def find(self, ref: Any) -> CustomAgent | None:
        if ref is None:
            return None
        if isinstance(ref, int) and not isinstance(ref, bool):
            return self.store.find(ref)
        text = str(ref).strip().lstrip("#")
        if text.isdigit():
            return self.store.find(int(text))
        lowered = text.lower()
        return next((a for a in self.store.items if a.name.lower() == lowered), None) or next(
            (a for a in self.store.items if a.name.lower().startswith(lowered) and lowered), None)

    def for_session(self, key: str) -> CustomAgent | None:
        return next((a for a in self.store.items if a.owns(key)), None)

    def create(self, name: str, instructions: str, speed: str | None = None, *, scratch: bool = False) -> CustomAgent:
        name, instructions = name.strip()[:60], instructions.strip()
        if not name or not instructions:
            raise AutomationError("name and instructions are required")
        if len(instructions) > MAX_INSTRUCTIONS:
            raise AutomationError(f"keep instructions under {MAX_INSTRUCTIONS} characters")
        speed = (speed or "auto").strip().lower()
        if speed not in SPEEDS:
            raise AutomationError("speed must be auto, fast or deep")
        with self.store.lock:
            if any(a.name.lower() == name.lower() for a in self.store.items):
                raise AutomationError(f"there is already an agent named {name}")
            count = sum(1 for a in self.store.items if bool(a.scratch) == scratch)
            if count >= (MAXIMUM_SCRATCH if scratch else MAXIMUM):
                raise AutomationError(f"there are already {MAXIMUM} custom agents; remove one first")
            agent = CustomAgent(id=self.store.next_id(), name=name, instructions=instructions, created=iso(now()) or "",
                                speed=None if speed == "auto" else speed, scratch=True if scratch else None)
            self.store.items.append(agent)
            self.store.save()
        self.runner.log("agents", f"#{agent.id} created: {name}")
        return agent

    def update(self, ref: Any, *, name: str | None = None, instructions: str | None = None,
               speed: str | None = None) -> CustomAgent:
        agent = self.find(ref)
        if agent is None:
            raise AutomationError(f"no custom agent {ref}; see list_agents")
        with self.store.lock:
            if name is not None and name.strip():
                if any(a.id != agent.id and a.name.lower() == name.strip().lower() for a in self.store.items):
                    raise AutomationError(f"there is already an agent named {name.strip()}")
                agent.name = name.strip()[:60]
            if instructions is not None and instructions.strip():
                if len(instructions) > MAX_INSTRUCTIONS:
                    raise AutomationError(f"keep instructions under {MAX_INSTRUCTIONS} characters")
                agent.instructions = instructions.strip()
            if speed is not None and speed.strip():
                value = speed.strip().lower()
                if value not in SPEEDS:
                    raise AutomationError("speed must be auto, fast or deep")
                agent.speed = None if value == "auto" else value
            self.store.save()
        return agent

    def remove(self, ref: Any) -> CustomAgent:
        agent = self.find(ref)
        if agent is None:
            raise AutomationError(f"no custom agent {ref}; see list_agents")
        self.store.remove(agent.id)
        for fn in list(self.on_removed):
            try:
                fn(agent.id)
            except Exception as e:
                self.runner.log("agents", f"cleanup after removing #{agent.id} failed: {e}")
        self.runner.log("agents", f"#{agent.id} removed")
        return agent

    # --- asking ---
    def depth_of(self, session_key: str) -> int:
        """How deep in an ask chain a call from this session is (0 = the user's own chat)."""
        for key, ask in self._open.items():
            if session_key == key or session_key.startswith(key + "-"):
                return ask.depth
        return 0

    def caller_name(self, ctx_agent: str | None, session_key: str, explicit: str | None) -> str:
        if explicit and explicit.strip():
            return explicit.strip()[:60]
        agent = self.find(ctx_agent) if ctx_agent else self.for_session(session_key)
        return agent.name if agent else MAIN_ASSISTANT

    async def ask(self, ref: Any, message: str, *, caller: str | None = None, session_key: str = "",
                  chat: str | None = None) -> dict[str, Any]:
        agent = self.find(ref)
        if agent is None:
            raise AutomationError(f"no custom agent {ref}; see list_agents")
        if not message.strip():
            raise AutomationError("message is required")
        caller_agent = self.for_session(session_key) if session_key else None
        if caller_agent is not None and caller_agent.id == agent.id:
            raise AutomationError("an agent can't ask itself")
        depth = self.depth_of(session_key) + 1
        if depth > MAX_ASK_DEPTH:
            raise AutomationError(f"asks can go {MAX_ASK_DEPTH} agents deep at most; answer with what you have")
        if len(self._open) >= MAX_OPEN_ASKS:
            raise AutomationError("too many agents are being asked at once; try again in a moment")
        key = agent.session_key
        if key in self._open:  # the agent is busy answering someone else: use its side session
            key = agent.side_key
            if key in self._open:
                raise AutomationError(f"{agent.name} is busy answering; try again in a moment")
        self._open[key] = _Ask(depth)
        self.runner.log("agents", f"{caller or MAIN_ASSISTANT} asks #{agent.id}")
        try:
            reply = await self.runner.detached(key, agent.prompt(message, caller or MAIN_ASSISTANT, self.visible()),
                                               chat=chat, timeout=ASK_TIMEOUT)
        except TimeoutError as e:
            self._stopped[key] = time.monotonic()
            turns = self.runner.h.turns
            if turns is not None:
                try:
                    await turns.cancel(key)
                except Exception:
                    pass
            raise AutomationError(f"{agent.name} didn't answer within {int(ASK_TIMEOUT / 60)} minutes") from e
        finally:
            self._open.pop(key, None)
        return {"agent": agent.name, "id": agent.id, "answer": reply.strip()}

    async def ask_many(self, questions: list[dict[str, Any]], *, caller: str | None = None, session_key: str = "",
                       chat: str | None = None) -> list[dict[str, Any]]:
        if not questions:
            raise AutomationError("questions is required")
        if len(questions) > MAX_FAN_OUT:
            raise AutomationError(f"ask at most {MAX_FAN_OUT} agents at once")

        async def one(q: dict[str, Any]) -> dict[str, Any]:
            try:
                return await self.ask(q.get("agent"), str(q.get("message") or ""), caller=caller,
                                      session_key=session_key, chat=chat)
            except AutomationError as e:
                return {"agent": str(q.get("agent")), "error": str(e)}

        return list(await asyncio.gather(*(one(q) for q in questions)))
