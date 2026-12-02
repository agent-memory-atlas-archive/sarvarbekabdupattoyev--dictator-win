"""memory.json: facts about the user and recent conversation turns (port of UserMemory.swift).

The file is the authoritative memory: user-editable, shown in the UI, and the source that the optional
embeddings index (index.py) and Deep Memory (deep.py) are derived from. Constants are upstream's.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..core.jsonstore import atomic_write_json, load_json

if TYPE_CHECKING:
    from .index import MemoryIndex

KINDS = ("profile", "preference", "person", "project", "routine", "fact")

MAX_ITEMS = 400
MAX_TEXT_LENGTH = 500
CARD_LIMIT = 1200
MAX_TURNS = 1500
REFLECT_EVERY = 20 * 3600.0
REFLECT_AFTER_TURNS = 6
SAVE_DELAY = 2.0

SEMANTIC_FLOOR = 0.12
SEMANTIC_MARGIN = 0.1
CONTEXT_FLOOR = 0.35
CONTEXT_TIMEOUT = 3.0
QUICK_CONTEXT_TIMEOUT = 0.25
RECALL_QUERY_LIMIT = 240
CONTEXT_LINES = 3
CONTEXT_BYTES = 1200
SESSIONS_REMEMBERED = 100
LATE_RECALL_LIFETIME = 10 * 60.0
FOLLOW_UP_LENGTH = 60
REFLECTION_OPS = 60

STOPWORDS = frozenset(
    "the and for you your are was what which who whom when where why how did does can could should would will have "
    "has had not but with about this that these those there from into set get got any all some my me mine our its his "
    "her him they them their please tell know remember".split()
)

# Function words of the UI languages (upstream TextLanguage.functionWords): never count as keyword hits.
FUNCTION_WORDS = frozenset(
    # Uzbek
    "va bilan uchun men sen biz siz ular menga senga bizga sizga mening sening bizning sizning nima qanday qachon "
    "qayerda qaysi kim bu shu u ham emas edi bor yoq yo'q kerak mumkin endi hali ammo lekin agar chunki "
    # Russian
    "что как где когда кто это тот эта эти мне меня мой моя мои твой ваш наш для при про над под без или если "
    "уже ещё еще было быть есть нет так там тут вот".split()
)


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def iso(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)


def normalized(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def keywords(text: str) -> list[str]:
    return [w for w in normalized(text).split(" ") if len(w) > 2 and w not in STOPWORDS]


def recall_query(text: str) -> str:
    """The user's own words (outside [...] notes); short ones get some quoted context. ≤240 chars."""
    own: list[str] = []
    quoted: list[str] = []
    depth = 0
    for ch in text:
        if ch == "[":
            depth += 1
            own.append(" ")
        elif ch == "]" and depth > 0:
            depth -= 1
            quoted.append(" ")
        elif depth > 0:
            quoted.append(ch)
        else:
            own.append(ch)
    query = " ".join("".join(own).split())
    if len(query) < 30:
        context = " ".join("".join(quoted).split())
        if context:
            query = (query + " " + context[:150]).strip()
    if len(query) <= RECALL_QUERY_LIMIT:
        return query
    half = RECALL_QUERY_LIMIT // 2
    head, tail = query[:half], query[-half:]
    head_words = " ".join(head.split(" ")[:-1])
    tail_words = " ".join(tail.split(" ")[1:])
    return (head_words or head) + " … " + (tail_words or tail)


def problem(text: str) -> str | None:
    trimmed = text.strip()
    if not trimmed:
        return "text is required"
    if len(trimmed) > MAX_TEXT_LENGTH:
        return f"keep one memory under {MAX_TEXT_LENGTH} characters; split it into several"
    run = 0
    for ch in trimmed:
        run = run + 1 if ch.isdigit() else (run if ch in " -" else 0)
        if run >= 12:
            return "this looks like a card, account or code number; never store secrets in memory"
    return None


def without_harness_notes(text: str) -> str:
    text = text.strip()
    if text.startswith("[Agent Harness"):
        return ""
    while text.startswith("[You ") or text.startswith("[The user is "):
        end = text.find("]\n")
        if end < 0:
            return text
        text = text[end + 2:].strip()
    return text


class MemoryError_(Exception):
    """A model-readable failure (upstream HarnessFailure)."""


@dataclass
class MemoryItem:
    id: int
    text: str
    kind: str = "fact"
    source: str = "chat"
    created: str = ""
    updated: str = ""
    uses: int = 0

    @property
    def updated_at(self) -> dt.datetime:
        return parse_iso(self.updated) or dt.datetime.min.replace(tzinfo=dt.UTC)

    def json(self) -> dict[str, Any]:
        source = "Dictator" if self.source == "Teleharness" else self.source
        return {"id": self.id, "text": self.text, "kind": self.kind, "source": source, "updated": self.updated}


@dataclass
class ConversationTurn:
    chat: str
    user: str
    reply: str
    date: str

    @property
    def at(self) -> dt.datetime:
        return parse_iso(self.date) or dt.datetime.min.replace(tzinfo=dt.UTC)


def turn_text(turn: ConversationTurn) -> str:
    return f"User: {turn.user[:600]}\nAssistant: {turn.reply[:600]}"


@dataclass
class _Late:
    lines: list[str]
    query: str
    at: float


@dataclass
class Ranked:
    offset: int
    keyword: int
    semantic: float | None = None


@dataclass
class _Stored:
    items: list[MemoryItem] = field(default_factory=list)
    turns: list[ConversationTurn] = field(default_factory=list)
    lastReflection: str | None = None
    nextId: int = 1


class UserMemory:
    def __init__(self, path: Path | None, *, log: Callable[[str], None] = lambda _m: None,
                 now: Callable[[], dt.datetime] = utcnow):
        self.path = path
        self._log = log
        self._now = now
        self._lock = threading.RLock()
        self._save_handle: asyncio.TimerHandle | None = None
        self._dirty = False
        self.writes = 0
        self.index: MemoryIndex | None = None
        self.on_change: list[Callable[[], None]] = []
        self._shown: dict[str, set[str]] = {}
        self._late: dict[str, _Late] = {}
        self._stored = self._load()

    # --- persistence ---
    def _load(self) -> _Stored:
        if self.path is None:
            return _Stored()
        raw = load_json(self.path, dict)
        if not isinstance(raw, dict):
            return _Stored()
        items = []
        for entry in raw.get("items") or []:
            try:
                kind = entry.get("kind") if entry.get("kind") in KINDS else "fact"
                items.append(MemoryItem(id=int(entry["id"]), text=str(entry["text"]), kind=kind,
                                        source=str(entry.get("source", "chat")), created=str(entry.get("created", "")),
                                        updated=str(entry.get("updated", "")), uses=int(entry.get("uses", 0))))
            except (KeyError, TypeError, ValueError):
                continue
        turns = []
        for entry in raw.get("turns") or []:
            try:
                turns.append(ConversationTurn(chat=str(entry["chat"]), user=str(entry["user"]),
                                              reply=str(entry.get("reply", "")), date=str(entry["date"])))
            except (KeyError, TypeError):
                continue
        next_id = raw.get("nextId")
        if not isinstance(next_id, int):
            next_id = max((i.id for i in items), default=0) + 1
        last = raw.get("lastReflection")
        return _Stored(items=items, turns=turns, lastReflection=last if isinstance(last, str) else None,
                       nextId=next_id)

    def _save_locked(self) -> None:
        self._dirty = False
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
        if self.path is None:
            return
        self.writes += 1
        data = {"items": [asdict(i) for i in self._stored.items], "turns": [asdict(t) for t in self._stored.turns],
                "lastReflection": self._stored.lastReflection, "nextId": self._stored.nextId}
        atomic_write_json(self.path, data, sort_keys=False)

    def _schedule_save_locked(self) -> None:
        if self.path is None or self._dirty:
            return
        self._dirty = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._save_locked()
            return
        self._save_handle = loop.call_later(SAVE_DELAY, self.flush)

    def flush(self) -> None:
        with self._lock:
            if self._dirty:
                self._save_locked()

    def _changed(self) -> None:
        for fn in list(self.on_change):
            try:
                fn()
            except Exception:
                pass

    # --- reading ---
    @property
    def items(self) -> list[MemoryItem]:
        with self._lock:
            return list(self._stored.items)

    @property
    def turns(self) -> list[ConversationTurn]:
        with self._lock:
            return list(self._stored.turns)

    @property
    def last_reflection(self) -> dt.datetime | None:
        with self._lock:
            return parse_iso(self._stored.lastReflection)

    def find(self, item_id: int) -> MemoryItem | None:
        with self._lock:
            return next((i for i in self._stored.items if i.id == item_id), None)

    # --- writing ---
    def remember(self, raw_text: str, kind: str = "fact", source: str = "chat") -> MemoryItem:
        issue = problem(raw_text)
        if issue:
            raise MemoryError_(issue)
        kind = kind if kind in KINDS else "fact"
        text = raw_text.strip()
        key = normalized(text)
        stamp = iso(self._now())
        with self._lock:
            for item in self._stored.items:
                existing = normalized(item.text)
                if existing == key or (len(existing) > 12 and existing in key):
                    item.text, item.kind, item.updated = text, kind, stamp
                    self._save_locked()
                    found = item
                    break
            else:
                found = MemoryItem(id=self._stored.nextId, text=text, kind=kind, source=source[:60], created=stamp,
                                   updated=stamp, uses=0)
                self._stored.nextId += 1
                self._stored.items.append(found)
                if len(self._stored.items) > MAX_ITEMS:
                    victims = [i for i in self._stored.items if i.kind != "profile"]
                    if victims:
                        victim = min(victims, key=lambda i: (i.uses, i.updated_at))
                        self._stored.items.remove(victim)
                self._save_locked()
                self._log(f"remembered #{found.id} ({kind}) from {found.source}")
        self._warm([found.text])
        self._changed()
        return found

    def update(self, item_id: int, text: str | None = None, kind: str | None = None) -> MemoryItem:
        if text is not None:
            issue = problem(text)
            if issue:
                raise MemoryError_(issue)
        with self._lock:
            item = next((i for i in self._stored.items if i.id == item_id), None)
            if item is None:
                raise MemoryError_(f"no memory #{item_id}; call recall or list_memory")
            if text is not None:
                item.text = text.strip()
            if kind in KINDS:
                item.kind = kind  # type: ignore[assignment]
            item.updated = iso(self._now())
            self._save_locked()
        self._warm([item.text])
        self._changed()
        return item

    def forget(self, item_id: int) -> bool:
        with self._lock:
            before = len(self._stored.items)
            self._stored.items = [i for i in self._stored.items if i.id != item_id]
            removed = len(self._stored.items) != before
            if removed:
                self._save_locked()
        if removed:
            self._log(f"forgot #{item_id}")
            self._changed()
        return removed

    def clear(self) -> None:
        with self._lock:
            self._stored.items = []
            self._stored.turns = []
            self._shown.clear()
            self._late.clear()
            self._save_locked()
        self._log("cleared")
        self._changed()

    def record(self, chat: str, user: str, reply: str) -> ConversationTurn | None:
        user_text = without_harness_notes(user)
        if not user_text or user_text.startswith("[Agent Harness"):
            return None
        turn = ConversationTurn(chat=chat, user=user_text[:2000], reply=reply[:2000], date=iso(self._now()))
        with self._lock:
            self._stored.turns.append(turn)
            if len(self._stored.turns) > MAX_TURNS:
                del self._stored.turns[: len(self._stored.turns) - MAX_TURNS]
            self._schedule_save_locked()
        self._warm([turn_text(turn)])
        return turn

    def _warm(self, texts: list[str]) -> None:
        if self.index is not None:
            self.index.warm(texts)

    # --- ranking and search ---
    async def rank(self, query: str, texts: list[str], dates: list[dt.datetime]) -> list[Ranked]:
        words = set(keywords(query)) - FUNCTION_WORDS
        scores = []
        for text in texts:
            tokens = keywords(text)
            total = 0
            for word in words:
                if any(t == word or (t.startswith(word) and len(word) > 3) for t in tokens):
                    total += 3 if len(word) > 5 else 2
            scores.append(total)
        semantic = await self.index.similarities(query, texts) if (self.index and texts) else None
        best = max(semantic) if semantic else 0.0
        hits = []
        for offset in range(len(texts)):
            sim = semantic[offset] if semantic else None
            close = sim is not None and sim >= SEMANTIC_FLOOR and sim >= best - SEMANTIC_MARGIN
            if scores[offset] > 0 or close:
                hits.append(Ranked(offset, scores[offset], sim))
        hits.sort(key=lambda h: ((h.semantic or 0) + h.keyword * 0.05, dates[h.offset]), reverse=True)
        return hits

    async def search_scored(self, query: str, limit: int = 10) -> list[tuple[MemoryItem, float | None]]:
        items = self.items
        if not query.strip():
            scored = [(i, None) for i in sorted(items, key=lambda i: i.updated_at, reverse=True)[:limit]]
        else:
            ranked = await self.rank(query, [i.text for i in items], [i.updated_at for i in items])
            scored = [(items[r.offset], r.semantic) for r in ranked[:limit]]
        if not scored:
            return []
        ids = {i.id for i, _ in scored}
        with self._lock:
            for item in self._stored.items:
                if item.id in ids:
                    item.uses += 1
            self._schedule_save_locked()
        return scored

    async def search(self, query: str, limit: int = 10) -> list[MemoryItem]:
        return [i for i, _ in await self.search_scored(query, limit)]

    async def search_conversations(self, query: str, limit: int = 3,
                                   excluding: str | None = None) -> list[ConversationTurn]:
        if not query.strip():
            return []
        turns = [t for t in self.turns if excluding is None or t.chat != excluding]
        ranked = await self.rank(query, [turn_text(t) for t in turns], [t.at for t in turns])
        return [turns[r.offset] for r in ranked[:limit]]

    # --- the memory card (start of every new session) ---
    def card_items(self, limit: int = CARD_LIMIT) -> list[MemoryItem]:
        items = self.items
        chosen: list[MemoryItem] = []
        total = 0
        for kind in KINDS:
            group = sorted((i for i in items if i.kind == kind), key=lambda i: (i.uses, i.updated_at), reverse=True)
            for item in group:
                length = len(f"- [{kind}] {item.text}".encode()) + (0 if not chosen else 1)
                if total + length > limit:
                    continue
                total += length
                chosen.append(item)
        return chosen

    def card(self, limit: int = CARD_LIMIT) -> str | None:
        lines = [f"- [{i.kind}] {i.text}" for i in self.card_items(limit)]
        return "\n".join(lines) if lines else None

    # --- per-turn context ---
    def forget_shown(self, chat: str) -> None:
        with self._lock:
            self._shown.pop(chat, None)

    def mark_card_shown(self, chat: str) -> None:
        """A new session got the card: its items needn't be offered again as context lines."""
        card = {normalized(f"- #{i.id} {i.text}") for i in self.card_items()}
        with self._lock:
            self._shown[chat] = card

    def keep_late_recall(self, lines: list[str], query: str, chat: str, now: float | None = None) -> None:
        if not lines:
            return
        import time
        with self._lock:
            self._late[chat] = _Late(lines, query, now if now is not None else time.time())
            if len(self._late) > 50:
                oldest = min(self._late, key=lambda k: self._late[k].at)
                self._late.pop(oldest, None)

    def take_late_recall(self, chat: str, text: str = "", now: float | None = None) -> list[str]:
        import time
        with self._lock:
            late = self._late.pop(chat, None)
        current = now if now is not None else time.time()
        if late is None or current - late.at >= LATE_RECALL_LIFETIME:
            return []
        asked = recall_query(text)
        if len(asked) < FOLLOW_UP_LENGTH:
            return late.lines
        wanted = {w[:5] for w in keywords(asked)}
        earlier = {w[:5] for w in keywords(late.query + " " + " ".join(late.lines))}
        return late.lines if wanted & earlier else []

    def keyword_context_lines(self, text: str, ranked: list[Ranked], items: list[MemoryItem]) -> list[str]:
        good = sorted((r for r in ranked if r.keyword >= 4), key=lambda r: r.keyword, reverse=True)[:3]
        return [f"- #{items[r.offset].id} {items[r.offset].text}" for r in good]

    async def _keyword_lines(self, text: str) -> list[str]:
        items = self.items
        if not items:
            return []
        words = set(keywords(text)) - FUNCTION_WORDS
        ranked = []
        for offset, item in enumerate(items):
            tokens = keywords(item.text)
            score = sum((3 if len(w) > 5 else 2) for w in words
                        if any(t == w or (t.startswith(w) and len(w) > 3) for t in tokens))
            if score:
                ranked.append(Ranked(offset, score))
        return self.keyword_context_lines(text, ranked, items)

    async def local_context_lines(self, text: str, chat: str, wait: float = CONTEXT_TIMEOUT) -> list[str]:
        if self.index is None or not self.index.enabled:
            return await self._keyword_lines(text)
        items = self.items
        turns = [t for t in self.turns if t.chat != chat]
        texts = [i.text for i in items] + [turn_text(t) for t in turns]
        if not texts:
            return []
        try:
            scores = await asyncio.wait_for(self.index.similarities(text, texts), timeout=wait)
        except asyncio.TimeoutError:
            scores = None
        if scores is None:  # timed out, cooling down after a failure, or no embeddings: words only
            return await self._keyword_lines(text)
        n = len(items)
        memory_offsets = sorted((o for o in range(n) if scores[o] >= CONTEXT_FLOOR), key=lambda o: -scores[o])[:5]
        turn_offsets = sorted((o for o in range(len(turns)) if scores[n + o] >= CONTEXT_FLOOR),
                              key=lambda o: -scores[n + o])[:2]
        lines = [f"- #{items[o].id} {items[o].text}" for o in memory_offsets]
        for o in turn_offsets:
            t = turns[o]
            lines.append(f"- {t.at.date().isoformat()}, another chat: the user said “{t.user[:300]}”; "
                         f"you replied “{t.reply[:300]}”")
        return lines

    async def context(self, text: str, chat: str, **kwargs: Any) -> str | None:
        """'Possibly related' bracket note for this message, or None (≤3 lines, ≤1200 bytes)."""
        lines = await self.context_lines(text, chat, **kwargs)
        if not lines:
            return None
        return ("[Possibly related, from the memory on the user's PC; ignore what doesn't fit:\n"
                + "\n".join(lines) + "\n]")

    async def context_lines(self, text: str, chat: str, *, include_memories: bool = True,
                            deep: Callable[[str], Any] | None = None, deep_wait: float = 1.5,
                            quick: bool = False, local_wait: float | None = None) -> list[str]:
        """Up to 3 lines (≤1200 bytes) related to this message that this chat hasn't been shown yet."""
        if not include_memories:
            self.mark_card_shown(chat)
        if len(text) < 12 or text.startswith(("/", "[Agent Harness")):
            return []
        earlier = self.take_late_recall(chat, text) if deep is not None else []
        if quick:
            deep = None
        query = recall_query(text)
        deep_task: asyncio.Task | None = None
        started = asyncio.get_running_loop().time()
        if deep is not None:
            deep_task = asyncio.ensure_future(deep(query))
        if local_wait is None:
            local_wait = QUICK_CONTEXT_TIMEOUT if quick else CONTEXT_TIMEOUT
        lines = await self.local_context_lines(text, chat, local_wait)
        if deep_task is not None:
            remaining = deep_wait - (asyncio.get_running_loop().time() - started)
            done, _ = await asyncio.wait({deep_task}, timeout=max(0.0, remaining))
            if deep_task in done and not deep_task.cancelled() and deep_task.exception() is None:
                lines += list(deep_task.result() or [])
            else:
                def late(task: asyncio.Task, q: str = query) -> None:
                    if not task.cancelled() and task.exception() is None and task.result():
                        self.keep_late_recall(list(task.result()), q, chat)
                deep_task.add_done_callback(late)
        lines += earlier
        with self._lock:
            shown = self._shown.setdefault(chat, set())
            selected: list[str] = []
            total = 0
            for line in lines:
                if len(selected) >= CONTEXT_LINES:
                    break
                length = len(line.encode()) + 1
                key = normalized(line)
                if total + length > CONTEXT_BYTES or key in shown:
                    continue
                shown.add(key)
                selected.append(line)
                total += length
            if len(self._shown) > SESSIONS_REMEMBERED:
                other = next((k for k in self._shown if k != chat), None)
                if other is not None:
                    self._shown.pop(other, None)
        return selected

    # --- daily review ---
    @property
    def due_for_reflection(self) -> bool:
        with self._lock:
            since = parse_iso(self._stored.lastReflection) or dt.datetime.min.replace(tzinfo=dt.UTC)
            if (self._now() - since).total_seconds() < REFLECT_EVERY:
                return False
            return sum(1 for t in self._stored.turns if t.at > since) >= REFLECT_AFTER_TURNS

    def reflection_prompt(self, max_characters: int = 30_000, usage: str | None = None) -> str:
        with self._lock:
            since = parse_iso(self._stored.lastReflection) or dt.datetime.min.replace(tzinfo=dt.UTC)
            recent = [t for t in self._stored.turns if t.at > since]
            items = list(self._stored.items)
        transcript: list[str] = []
        total = 0
        for turn in reversed(recent):
            block = f"[{turn.date} chat {turn.chat}]\nUser: {turn.user}\nYou: {turn.reply}"
            if total + len(block) > max_characters:
                break
            total += len(block)
            transcript.append(block)
        known = "\n".join(f"#{i.id} [{i.kind}] {i.text}" for i in items) if items else "(nothing yet)"
        conversations = "\n\n".join(reversed(transcript))
        prompt = (
            "[Agent Harness: daily memory review] You keep a long-term memory about the user on their PC, shared by "
            "every chat, custom agent and automation. Below is what it holds and the user's conversations since the "
            "last review. Update it so tomorrow you know them a little better.\n\n"
            "Add small durable details: who they are, people in their life and how they relate, preferences and "
            "dislikes, routines and patterns (when they work, how they like answers), projects and goals, tools and "
            "accounts they use. Update items that changed, remove ones that turned out wrong or no longer matter. "
            "Skip one-off requests, anything temporary, and never store passwords, codes, keys, card or account "
            "numbers.\n\n"
            "Reply with only a JSON array of operations, no other text:\n"
            '{"op":"add","kind":"profile|preference|person|project|routine|fact","text":"..."}\n'
            '{"op":"update","id":3,"text":"...","kind":"..."}\n'
            '{"op":"remove","id":5}\n'
            "Reply [] if nothing should change.\n\n"
            f"Memory now:\n{known}\n\nConversations:\n{conversations}"
        )
        if usage:
            prompt += ("\n\nHow they used Telegram lately (chat and feature names they opened, no message text); "
                       "learn routines and who matters to them from it, as routine or person memories:\n" + usage)
        return prompt

    def apply_reflection(self, reply: str) -> int:
        with self._lock:
            self._stored.lastReflection = iso(self._now())
            self._save_locked()
        start, end = reply.find("["), reply.rfind("]")
        operations: Any = None
        if 0 <= start < end:
            try:
                operations = json.loads(reply[start:end + 1])
            except json.JSONDecodeError:
                operations = None
        if not isinstance(operations, list):
            self._log("the review returned no operations")
            return 0
        applied = 0
        for op in operations[:REFLECTION_OPS]:
            if not isinstance(op, dict):
                continue
            kind = op.get("kind") if op.get("kind") in KINDS else None
            item_id = op.get("id") if isinstance(op.get("id"), int) and not isinstance(op.get("id"), bool) else None
            text = op.get("text") if isinstance(op.get("text"), str) else None
            try:
                if op.get("op") == "add" and text is not None:
                    self.remember(text, kind or "fact", "daily review")
                    applied += 1
                elif op.get("op") == "update" and item_id is not None:
                    self.update(item_id, text, kind)
                    applied += 1
                elif op.get("op") == "remove" and item_id is not None and self.forget(item_id):
                    applied += 1
            except MemoryError_:
                continue
        self._log(f"daily review applied {applied} of {len(operations)} changes")
        return applied
