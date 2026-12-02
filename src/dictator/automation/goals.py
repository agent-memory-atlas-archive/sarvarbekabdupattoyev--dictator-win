"""/goal: keep working in a chat until an independent judge says the goal is met (port of ChatGoals.swift, §5.4).

After each agent turn a separate model call (`harness.components["llm"]`, the evaluator) reads the conversation
since the goal was set and answers {"verdict": "met|not_met|impossible", "reason"}.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..core.jsonstore import atomic_write_json, load_json
from .common import AutomationError, Runner, duration, from_dict, iso, now, parse_iso
from .text import tr

NAME = "goal"
MAX_CONDITION = 4000
DEFAULT_TURNS = 25
MAX_TURNS = 100
DEFAULT_SECONDS = 3 * 3600
MAX_SECONDS = 24 * 3600
MIN_SECONDS = 60
CLEAR_WORDS = {"clear", "stop", "off", "reset", "cancel", "none"}
LOG_LIMIT = 24
TURN_TEXT_LIMIT = 3000
QUIET_LIMIT = 3
RETRY_DELAYS = (10, 30, 90)
FIRST_CHECK_IN = 30 * 60
MAX_CHECK_IN_GAP = 2 * 3600
MAX_CHECK_INS = 3
EVALUATOR_LIMIT = 16000
CONTEXT_MARK = "\n\n["

EVALUATOR_SYSTEM = """You judge whether an AI agent has reached the user's goal, using only the conversation you are \
given. You can't run commands, open files or check anything yourself: judge what the conversation shows. Answer with \
one JSON object and nothing else:
{"verdict": "met" | "not_met" | "impossible", "reason": "<one or two sentences>"}
- met: the conversation shows clear evidence that the goal's end state is reached (for example command output, test \
results, a confirmation from a tool). The agent saying it's done without evidence is not enough.
- not_met: more work is needed. Say concretely what is missing or what to do next.
- impossible: the goal can't be reached at all (access only the user can give, a contradiction, something the agent \
can't do). Say why.
If the goal itself mentions a turn or time limit, the harness enforces it; judge only the end state."""

CHECK_IN_NOTE = ("[Goal check-in: background work you started for this goal is still running. Check its progress: keep "
                 "waiting if it's moving, and fix or stop it if it's stuck.]")

ERROR_REPLY_MARKS = ("retrying won't help", "your api key was rejected", "is out of credits, so i can't answer",
                     "rejected the model key", "is rate limiting requests", "usage limit for dictator is reached",
                     "didn't accept this sign-in")


# ---------------------------------------------------------------- parsing

@dataclass
class GoalCommand:
    action: str                     # set | status | clear | resume | invalid
    condition: str = ""
    turns: int = DEFAULT_TURNS
    seconds: int = DEFAULT_SECONDS
    error: str = ""                 # i18n key


def parse_duration(value: str) -> int | None:
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)d)?(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?:in)?)?(?:(\d+)s)?",
                     value.lower())
    if not m or not any(m.groups()):
        return None
    total = sum(float(g) * u for g, u in zip(m.groups(), (86400, 3600, 60, 1), strict=True) if g)
    return int(min(total, 1e12)) if total > 0 else None


def _option(name: str, text: str) -> tuple[str, tuple[int, int]] | None:
    m = re.search(rf"(?:^|\s)--?{name}(?:=|\s+)(\S+)", text, re.IGNORECASE)
    return (m.group(1), m.span()) if m else None


_LEAD = (r"(?:within|in at most|in under|in no more than|stop after|after at most|at most|for at most|"
         r"max(?:imum)?(?: of)?|no more than|up to)")


def _clauses(text: str) -> tuple[int | None, int | None]:
    turns = seconds = None
    m = re.search(rf"{_LEAD}\s+(\d+)\s+(?:turns?|rounds?|tries|attempts|iterations?)\b", text, re.IGNORECASE)
    if m:
        turns = int(m.group(1))
    m = re.search(rf"{_LEAD}\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b", text,
                  re.IGNORECASE)
    if m:
        unit = m.group(2).lower()
        factor = 1 if unit.startswith("s") else 60 if unit.startswith("m") else 3600 if unit.startswith("h") else 86400
        seconds = int(float(m.group(1)) * factor)
    return turns, seconds


def parse(text: str) -> GoalCommand | None:
    trimmed = text.strip()
    prefix = "/" + NAME
    if not trimmed.lower().startswith(prefix):
        return None
    rest = trimmed[len(prefix):]
    if rest and not rest[0].isspace():
        return None
    cut = rest.find(CONTEXT_MARK)
    argument = (rest[:cut] if cut >= 0 else rest).strip()
    lowered = argument.lower()
    if not argument or lowered == "status":
        return GoalCommand("status")
    if lowered in CLEAR_WORDS:
        return GoalCommand("clear")
    if lowered == "resume":
        return GoalCommand("resume")
    condition = argument
    turns = seconds = None
    found = _option("turns", condition)
    if found:
        turns = int(found[0]) if found[0].isdigit() else None
        condition = condition[: found[1][0]] + condition[found[1][1]:]
    found = _option("time", condition)
    if found:
        seconds = parse_duration(found[0])
        if seconds is None:
            return GoalCommand("invalid", error="goal.time.format")
        condition = condition[: found[1][0]] + condition[found[1][1]:]
    condition = condition.strip()
    if not condition:
        return GoalCommand("invalid", error="goal.empty")
    if len(condition) > MAX_CONDITION:
        return GoalCommand("invalid", error="goal.too.long")
    clause_turns, clause_seconds = _clauses(condition)
    return GoalCommand("set", condition=condition,
                       turns=max(1, min(MAX_TURNS, turns or clause_turns or DEFAULT_TURNS)),
                       seconds=max(MIN_SECONDS, min(MAX_SECONDS, seconds or clause_seconds or DEFAULT_SECONDS)))


def verdict_of(reply: str) -> tuple[str, str] | None:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(reply[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    word = str(obj.get("verdict") or obj.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_")
    synonyms = {"met": "met", "done": "met", "achieved": "met", "complete": "met", "completed": "met", "yes": "met",
                "not_met": "not_met", "notmet": "not_met", "unmet": "not_met", "no": "not_met",
                "in_progress": "not_met", "continue": "not_met", "impossible": "impossible",
                "cannot": "impossible", "blocked": "impossible", "unachievable": "impossible"}
    verdict = synonyms.get(word)
    return (verdict, str(obj.get("reason") or "").strip()) if verdict else None


def pause_reason(text: str, harness: Any = None) -> str | None:
    if len(text) >= 800:
        return None
    lowered = text.lower()
    if any(w in lowered for w in ("usage limit", "rate limit", "rate limiting", "out of credits", "insufficient_quota",
                                  "credits exhausted", "http 429", "quota")):
        return tr("goal.limit.reached", harness=harness)
    if any(w in lowered for w in ("rejected the model key", "api key was rejected", "http 401", "invalid api key",
                                  "unauthorized", "didn't accept this sign-in", "sign in again")):
        return tr("goal.key.refused", harness=harness)
    return None


# ---------------------------------------------------------------- state

@dataclass
class ChatGoal:
    id: str
    chat: str
    condition: str
    maxTurns: int
    maxSeconds: int
    startedAt: str
    agent: str | None = None
    status: str = "active"          # active | paused | achieved | impossible | exhausted | stopped | failed
    turns: int = 0
    quietTurns: int = 0
    lastReason: str | None = None
    pausedReason: str | None = None
    finishedAt: str | None = None
    retries: int = 0
    checkIns: int = 0
    waitingSince: str | None = None
    log: list[dict[str, Any]] = field(default_factory=list)
    resumedPast: float = 0.0

    def elapsed(self) -> float:
        start = parse_iso(self.startedAt) or now()
        return self.resumedPast + (now() - start).total_seconds()

    def json(self) -> dict[str, Any]:
        return {"id": self.id, "chat": self.chat, "condition": self.condition, "status": self.status,
                "turns": self.turns, "max_turns": self.maxTurns, "seconds": int(self.elapsed()),
                "max_seconds": self.maxSeconds, "reason": self.pausedReason or self.lastReason}


def directive(goal: ChatGoal) -> str:
    return (f"[Goal for this chat: {goal.condition}\nWork toward it on your own over as many turns as it takes. After "
            "each of your replies an independent check reads this conversation and decides whether the goal is met. "
            "It can't run commands or open files itself, so show the evidence in your replies: command output, test "
            f"results, links or what you checked. Budget: {goal.maxTurns} turns and {duration(goal.maxSeconds)}. If "
            "the goal can't be reached, say so plainly and why. Don't ask the user to confirm each step; ask only "
            "when you truly need their decision or access.]")


def continuation(goal: ChatGoal, reason: str) -> str:
    return (f"[Goal not met yet: {reason or 'the check found no proof yet'} Keep working toward: {goal.condition}\n"
            f"Turn {goal.turns + 1} of {goal.maxTurns}.]")


def evaluator_prompt(goal: ChatGoal) -> str:
    lines: list[str] = []
    total = 0
    for turn in reversed(goal.log):
        who = "User" if turn.get("role") == "user" else "Agent"
        tools = turn.get("tools") or []
        extra = f"\n({'tools used' if who == 'Agent' else 'attached'}: {', '.join(tools)})" if tools else ""
        line = f"{who}: {turn.get('text', '')}{extra}"
        if total + len(line) > EVALUATOR_LIMIT and lines:
            break
        total += len(line)
        lines.append(line[:EVALUATOR_LIMIT])
    return (f"Goal: {goal.condition}\nProgress: {goal.turns} of {goal.maxTurns} turns, {duration(goal.elapsed())} of "
            f"{duration(goal.maxSeconds)}.\n\nConversation since the goal was set (oldest first):\n"
            + "\n\n".join(reversed(lines)))


class ChatGoals:
    def __init__(self, path: Path | None, runner: Runner, *, busy: Callable[[str], bool] = lambda _c: False):
        self.path = path
        self.runner = runner
        self.busy = busy                    # chat -> background work started for it is still running
        self.goals: dict[str, ChatGoal] = {}
        self.finished: dict[str, ChatGoal] = {}
        self._drivers: dict[str, asyncio.Task] = {}
        self.sleep = asyncio.sleep          # tests replace it
        if path is not None:
            raw = load_json(path, dict)
            if isinstance(raw, dict):
                for entry in raw.get("goals") or []:
                    goal = from_dict(ChatGoal, entry)
                    self.goals[goal.chat] = goal
                for entry in raw.get("finished") or []:
                    goal = from_dict(ChatGoal, entry)
                    self.finished[goal.chat] = goal

    def save(self) -> None:
        if self.path is not None:
            atomic_write_json(self.path, {"goals": [asdict(g) for g in self.goals.values()],
                                          "finished": [asdict(g) for g in self.finished.values()]})

    def goal(self, chat: str) -> ChatGoal | None:
        return self.goals.get(chat)

    # --- commands ---
    def set(self, chat: str, condition: str, turns: int, seconds: int, agent: str | None = None) -> ChatGoal:
        old = self.clear(chat)
        if old is not None:
            self.runner.log("goals", f'chat {chat}: a new goal replaces "{old.condition[:60]}"')
        goal = ChatGoal(id=secrets.token_hex(4), chat=chat, condition=condition, maxTurns=turns, maxSeconds=seconds,
                        startedAt=iso(now()) or "", agent=agent)
        goal.log.append({"role": "user", "text": condition[:TURN_TEXT_LIMIT], "tools": []})
        self.goals[chat] = goal
        self.save()
        self.runner.log("goals", f"chat {chat}: goal set ({turns} turns, {duration(seconds)}): {condition[:120]}")
        self._drive(goal, directive(goal) + "\n\n" + condition)
        return goal

    def clear(self, chat: str) -> ChatGoal | None:
        goal = self.goals.pop(chat, None)
        task = self._drivers.pop(chat, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        if goal is not None:
            goal.status, goal.finishedAt = "stopped", iso(now())
            self.finished[chat] = goal
            self.save()
        return goal

    def resume(self, chat: str) -> ChatGoal:
        goal = self.goals.get(chat)
        if goal is None or goal.status != "paused":
            raise AutomationError(tr("goal.not.paused", harness=self.runner.h))
        goal.status, goal.pausedReason, goal.retries, goal.quietTurns = "active", None, 0, 0
        goal.startedAt = iso(now()) or goal.startedAt
        self.save()
        self._drive(goal, continuation(goal, goal.lastReason or ""))
        return goal

    def status_text(self, chat: str) -> str:
        h = self.runner.h
        goal = self.goals.get(chat)
        if goal is not None:
            parts = [tr("goal.status", goal.condition,
                        tr("goal.paused.word" if goal.status == "paused" else "goal.running", harness=h), goal.turns,
                        goal.maxTurns, duration(goal.elapsed()), duration(goal.maxSeconds), harness=h)]
            if goal.pausedReason:
                parts.append(goal.pausedReason)
            elif goal.lastReason:
                parts.append(tr("goal.last.check", goal.lastReason, harness=h))
            return "\n".join(parts)
        return tr("goal.none", harness=h)

    async def handle(self, chat: str, text: str, agent: str | None = None) -> str | None:
        """The /goal command; returns the reply or None when the text isn't /goal."""
        command = parse(text)
        if command is None:
            return None
        h = self.runner.h
        if command.action == "invalid":
            return tr(command.error, harness=h)
        if command.action == "status":
            return self.status_text(chat)
        if command.action == "clear":
            return tr("goal.cleared", harness=h) if self.clear(chat) else tr("goal.none", harness=h)
        if command.action == "resume":
            try:
                self.resume(chat)
            except AutomationError as e:
                return str(e)
            return tr("goal.resumed", harness=h)
        goal = self.set(chat, command.condition, command.turns, command.seconds, agent)
        return tr("goal.set", goal.condition, goal.maxTurns, duration(goal.maxSeconds), harness=h)

    # --- the driver ---
    def _drive(self, goal: ChatGoal, first_prompt: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        old = self._drivers.pop(goal.chat, None)
        if old is not None:
            old.cancel()
        self._drivers[goal.chat] = loop.create_task(self._run(goal, first_prompt))

    def start(self) -> None:
        """Pick up goals that were active when Dictator stopped."""
        for goal in list(self.goals.values()):
            if goal.status == "active" and goal.chat not in self._drivers:
                self._drive(goal, continuation(goal, goal.lastReason or ""))

    async def stop(self) -> None:
        tasks = list(self._drivers.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._drivers.clear()

    def _finish(self, goal: ChatGoal, status: str, reason: str) -> str:
        goal.status, goal.finishedAt, goal.lastReason = status, iso(now()), reason or goal.lastReason
        self.goals.pop(goal.chat, None)
        self.finished[goal.chat] = goal
        self._drivers.pop(goal.chat, None)
        self.save()
        self.runner.log("goals", f"chat {goal.chat}: goal {status} after {goal.turns} turns")
        return tr({"achieved": "goal.achieved", "impossible": "goal.impossible",
                   "exhausted": "goal.exhausted"}.get(status, "goal.failed"), goal.condition, reason or "",
                  harness=self.runner.h)

    def _pause(self, goal: ChatGoal, reason: str) -> str:
        goal.status, goal.pausedReason = "paused", reason
        goal.resumedPast = goal.elapsed()
        self._drivers.pop(goal.chat, None)
        self.save()
        return tr("goal.paused", reason, harness=self.runner.h)

    async def _run(self, goal: ChatGoal, prompt: str) -> None:
        h = self.runner.h
        notice: str | None = None
        while goal.status == "active" and self.goals.get(goal.chat) is goal:
            if getattr(h.config, "lockdown", False):
                notice = self._pause(goal, tr("goal.lockdown", harness=h))
                break
            if goal.turns >= goal.maxTurns or goal.elapsed() >= goal.maxSeconds:
                notice = self._finish(goal, "exhausted", goal.lastReason or "")
                break
            try:
                reply, tools = await self.runner.in_chat(goal.chat, prompt, agent=goal.agent,
                                                         own=f"🎯 /goal: {goal.condition[:80]}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                paused = pause_reason(str(e), h)
                if paused:
                    notice = self._pause(goal, paused)
                    break
                if goal.retries < len(RETRY_DELAYS):
                    await self.sleep(RETRY_DELAYS[goal.retries])
                    goal.retries += 1
                    self.save()
                    continue
                notice = self._finish(goal, "failed", str(e))
                break
            goal.retries = 0
            goal.turns += 1
            text = reply.strip()
            if text:
                await self.runner.post(goal.chat, text)
            if any(m in text.lower() for m in ERROR_REPLY_MARKS):
                paused = pause_reason(text, h)
                if paused:
                    notice = self._pause(goal, paused)
                    break
            goal.log.append({"role": "agent", "text": text[:TURN_TEXT_LIMIT], "tools": tools[:30]})
            goal.log = goal.log[-LOG_LIMIT:]
            goal.quietTurns = 0 if tools else goal.quietTurns + 1
            self.save()
            try:
                answer = await self.runner.complete(EVALUATOR_SYSTEM, evaluator_prompt(goal), lane="default",
                                                    max_tokens=300, timeout=60)
                verdict = verdict_of(answer)
            except Exception as e:
                self.runner.log("goals", f"chat {goal.chat}: the check failed: {e}")
                verdict = None
            if verdict is None:
                verdict = ("not_met", "")
            word, reason = verdict
            goal.lastReason = reason or goal.lastReason
            self.save()
            if word == "met":
                notice = self._finish(goal, "achieved", reason)
                break
            if word == "impossible":
                notice = self._finish(goal, "impossible", reason)
                break
            if goal.quietTurns >= QUIET_LIMIT and self.busy(goal.chat):
                if goal.checkIns >= MAX_CHECK_INS:
                    notice = self._finish(goal, "exhausted", reason)
                    break
                await self.sleep(min(MAX_CHECK_IN_GAP, FIRST_CHECK_IN * 2 ** goal.checkIns))
                goal.checkIns += 1
                prompt = CHECK_IN_NOTE
                continue
            if goal.quietTurns >= QUIET_LIMIT:
                notice = self._finish(goal, "exhausted", reason)
                break
            prompt = continuation(goal, reason)
        if notice:
            await self.runner.post(goal.chat, notice)
