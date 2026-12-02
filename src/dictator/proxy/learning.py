"""Tool learning and turn recipes (ToolLearning.swift, TurnRecipes.swift; study 02 §4).

Hooks (the turns code calls them; the proxy feeds the first two itself):
    learning.note(body)                       every chat/completions body the agent sends (proxy does this)
    learning.observe(service, tool, s, ok)    every /harness/<service>/<tool> call (proxy does this)
    hint = learning.hint(text, chat)          before sending a user message: a text block to prepend, or None
    learning.finish(chat, text)               after the answer: learns lessons, credits recipes, learns a recipe
    learning.report() / reset() / enabled     for /tools learned commands

GAP: upstream finds function words with Apple's NLTagger; here a fixed list of common English, Uzbek and
Russian function words stands in for it.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.jsonstore import atomic_write_json, load_json

EVAL_PREAMBLE = ("[Evaluation run. Answer in this chat with text only: don't send messages, files or widgets anywhere "
                 "and don't start background tasks.]")
EVAL_PREFIX = "-77777"

FUNCTION_WORDS = {
    "a", "an", "the", "and", "or", "but", "nor", "so", "yet", "if", "then", "than", "as", "at", "by", "for", "from",
    "in", "into", "of", "off", "on", "onto", "out", "over", "to", "up", "with", "without", "about", "above", "after",
    "against", "along", "among", "around", "before", "behind", "below", "beneath", "beside", "between", "beyond",
    "during", "except", "inside", "near", "since", "through", "toward", "under", "until", "upon", "within", "i", "me",
    "my", "we", "us", "our", "you", "your", "he", "him", "his", "she", "her", "it", "its", "they", "them", "their",
    "this", "that", "these", "those", "is", "are", "was", "were", "be", "been", "being", "am", "do", "does", "did",
    "have", "has", "had", "will", "would", "shall", "should", "can", "could", "may", "might", "must", "not", "no",
    "yes", "all", "any", "some", "each", "every", "both", "either", "neither", "one", "other", "such", "what",
    "which", "who", "whom", "whose", "when", "where", "why", "how", "there", "here", "va", "yoki", "lekin", "ammo",
    "bilan", "uchun", "haqida", "bu", "shu", "u", "ular", "biz", "siz", "men", "sen", "ham", "esa", "emas", "yo‘q",
    "bor", "kerak", "qanday", "qachon", "qayerda", "nima", "kim", "qaysi", "edi", "ekan", "dan", "ga", "da", "ni",
    "ning", "и", "или", "но", "а", "с", "со", "в", "во", "на", "за", "к", "ко", "от", "до", "по", "о", "об", "при",
    "для", "из", "у", "не", "ни", "да", "это", "то", "тот", "та", "те", "как", "что", "кто", "где", "когда", "почему",
    "мне", "меня", "мы", "вы", "ты", "он", "она", "они", "его", "ее", "их", "нас", "вас", "бы", "ли", "же", "уже",
    "еще"
}

STOP_WORDS = {"the", "and", "for", "you", "with", "this", "that", "from", "are", "can", "please", "what", "how", "about",
              "into"}
MEMORY_STOPWORDS = {"the", "and", "for", "you", "your", "are", "was", "what", "which", "who", "whom", "when", "where",
                    "why", "how", "did", "does", "can", "could", "should", "would", "will", "have", "has", "had", "not",
                    "but", "with", "about", "this", "that", "these", "those", "there", "from", "into", "set", "get",
                    "got", "any", "all", "some", "my", "me", "mine", "our", "its", "his", "her", "him", "they", "them",
                    "their", "please", "tell", "know", "remember"}
RECIPE_STOP_WORDS = MEMORY_STOPWORDS | STOP_WORDS | {"is", "in", "on", "at", "to", "of", "an", "it", "be", "do"}
COUNT_KEYS = {"limit", "count", "max", "max_results", "top", "n", "size", "page_size"}
BRIDGE_LOOKUPS = {"tool_search", "tool_describe", "skill_view", "skills_list"}
UNSAFE_WORDS = ["send", "delete", "remove", "forward", "pay", "buy", "purchase", "post", "publish", "invoice", "checkout",
                "transfer", "block", "ban", "kick", "leave", "operate", "click", "write", "update", "create", "add_",
                "set_secret", "approve", "accept", "join", "invite"]
ENVIRONMENTAL = ["declined", "the user must", "not connected", "switching accounts", "another telegram account",
                 "evaluation chat", "read-only", "is not allowed", "isn't allowed", "not approved", "isn't approved",
                 "permission", "daily limit", "blocked", "secret chat", "no longer available", "rejected the last"]
MISSING_TARGET = ["isn't in", "is not in", "doesn't exist", "does not exist", "no such", "not found", "was deleted"]
TRANSIENT = ["try again", "timed out", "timeout", "temporarily", "rate limit", "too many requests", "unavailable",
             "connection reset"]


def is_eval_chat(chat: str) -> bool:
    return chat.startswith(EVAL_PREFIX) and len(chat) >= 22


def function_words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if w in FUNCTION_WORDS}


def words(text: str) -> set[str]:
    """Lowercase runs of letters/digits split at letter/digit boundaries; all-digit tokens -> '#'; length > 1."""
    result: set[str] = set()
    for run in re.findall(r"[^\W_]+", text.lower()):
        for token in re.findall(r"\d+|[^\W\d_]+", run):
            if token.isdigit():
                result.add("#")
            elif len(token) > 1:
                result.add(token)
    return result


def stripped(text: str) -> str:
    rest = text.strip()
    if rest.startswith(EVAL_PREAMBLE):
        rest = rest[len(EVAL_PREAMBLE):].strip()
    while rest.startswith("["):
        close = rest.find("]\n\n")
        if close >= 0:
            rest = rest[close + 3:].strip()
        elif rest.endswith("]"):
            rest = ""
        else:
            break
    return rest


def normalized(text: str) -> str:
    return " ".join(sorted(words(text)))


def message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, dict):
                if isinstance(part.get("text"), str):
                    out.append(part["text"])
                elif "image" in str(part.get("type") or ""):
                    out.append("[image]")
        return "\n".join(out)
    return ""


def compact(arguments: str) -> str:
    try:
        obj = json.loads(arguments)
    except ValueError:
        return arguments.strip()
    if not isinstance(obj, dict):
        return arguments.strip()
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def unwrapped(output: str) -> str:
    trimmed = output.strip()
    if not trimmed.startswith("<untrusted_tool_result"):
        return trimmed
    open_at = trimmed.find(">")
    close_at = trimmed.rfind("</untrusted_tool_result>")
    if open_at < 0 or close_at < 0 or open_at + 1 > close_at:
        return trimmed
    inner = trimmed[open_at + 1:close_at].strip()
    if inner.startswith("The following content was retrieved") and "\n\n" in inner:
        inner = inner.split("\n\n", 1)[1].strip()
    return inner


def succeeded(output: str) -> bool:
    trimmed = unwrapped(output)
    lowered = trimmed.lower()
    if lowered.startswith("error") or any(s in lowered for s in ('"ok": false', '"ok":false', '"success": false',
                                                                  '"success":false')):
        return False
    try:
        obj = json.loads(trimmed)
    except ValueError:
        return True
    if isinstance(obj, dict):
        error = obj.get("error")
        if error is not None and str(error) != "":
            return False
        code = obj.get("exit_code")
        if isinstance(code, int) and code != 0:
            return False
    return True


def bridged(arguments: str) -> list[tuple[str, dict[str, Any]]]:
    try:
        obj = json.loads(arguments)
    except ValueError:
        return []
    if not isinstance(obj, dict):
        return []
    raw = obj.get("calls")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if isinstance(raw, list):
        calls = [c for c in raw if isinstance(c, dict)]
    elif isinstance(raw, dict):
        calls = [raw]
    elif raw is None and "name" in obj:
        calls = [obj]
    else:
        return []
    out = []
    for call in calls:
        name = call.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        inner = call.get("arguments")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                inner = None
        out.append((name.strip(), inner if isinstance(inner, dict) else {}))
    return out


def is_lookup(name: str) -> bool:
    lowered = name.lower()
    return lowered in BRIDGE_LOOKUPS or lowered.endswith("_guide") or bool(
        re.search(r"(^|__)list_[a-z_]*tools$", lowered))


def is_safe(name: str, arguments: str) -> bool:
    calls = bridged(arguments)
    if name != "tool_call" or not calls:
        return False
    for call_name, args in calls:
        nested = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        tool = args.get("tool") if isinstance(args.get("tool"), str) else None
        verbs = [call_name] + ([tool] if tool else [])
        for key in ("action", "command", "method"):
            verbs += [v for v in (args.get(key), nested.get(key)) if isinstance(v, str)]
        if is_lookup(call_name) or (tool and is_lookup(tool)):
            return False
        if any(w in v.lower() for v in verbs for w in UNSAFE_WORDS):
            return False
    return True


def tool_key(name: str, arguments: dict[str, Any] | None = None) -> str:
    key = name.lower().strip()
    while "__" in key:
        key = key.replace("__", "_")
    key = key.removeprefix("mcp_")
    inner = (arguments or {}).get("tool")
    if key.endswith("call_mac_tool") and isinstance(inner, str) and inner:
        key += "." + inner.lower()
    return key


def base(tool: str) -> str:
    return tool.split(".", 1)[0]


def _encode(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def schema_hash(schema: Any) -> str:
    return hashlib.sha256(_encode(schema).encode()).digest()[:6].hex()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(int(t), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return 0.0


# ---------------------------------------------------------------------------
# TurnRecipes
# ---------------------------------------------------------------------------

def recipe_tools(recipe: dict[str, Any]) -> set[str]:
    return {tool_key(n, a) for step in recipe["steps"] for n, a in bridged(step["arguments"])}


def step_label(step: dict[str, Any]) -> str:
    calls = bridged(step["arguments"])
    return "+".join(n for n, _ in calls) if calls else step["name"]


class TurnRecipes:
    MAXIMUM_RECIPES, MAXIMUM_STEPS, MAXIMUM_ARGUMENTS, MAXIMUM_REQUEST = 300, 4, 600, 300
    PENDING_LIMIT, THRESHOLD, RETIRE_AFTER, LIFETIME = 24, 0.6, 2, 30 * 86400.0

    def __init__(self, path: Path | None, log: Any = None):
        self.path = path
        self.log = log or (lambda _m: None)
        self._lock = threading.RLock()
        raw = load_json(path, list) if path else []
        self.items: list[dict[str, Any]] = [dict(r, date=_epoch(r.get("date"))) for r in raw if isinstance(r, dict)
                                            and isinstance(r.get("steps"), list)]
        self._pending: list[tuple[str, list[dict[str, str]]]] = []

    @staticmethod
    def scope(chat: str) -> str:
        return "eval" if is_eval_chat(chat) else "user"

    @staticmethod
    def parse(body: dict[str, Any]) -> tuple[str, list[dict[str, str]]] | None:
        messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        user_index = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None)
        if user_index is None:
            return None
        user = message_text(messages[user_index].get("content"))
        turn = messages[user_index + 1:]
        outputs = {m["tool_call_id"]: message_text(m.get("content")) for m in turn
                   if m.get("role") == "tool" and isinstance(m.get("tool_call_id"), str)}
        steps: list[dict[str, str]] = []
        for m in turn:
            if m.get("role") != "assistant":
                continue
            for call in m.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) else None
                if not isinstance(function, dict) or not isinstance(function.get("name"), str):
                    continue
                output = outputs.get(call.get("id"))
                if output is None:
                    continue
                arguments = compact(function.get("arguments") if isinstance(function.get("arguments"), str) else "")
                if len(arguments) > TurnRecipes.MAXIMUM_ARGUMENTS or not succeeded(output) \
                        or not is_safe(function["name"], arguments):
                    continue
                step = {"name": function["name"], "arguments": arguments}
                if step not in steps:
                    steps.append(step)
        return user, steps[:TurnRecipes.MAXIMUM_STEPS]

    def note(self, body: dict[str, Any]) -> None:
        parsed = self.parse(body)
        if not parsed or not parsed[1]:
            return
        with self._lock:
            self._pending = [p for p in self._pending if p[0] != parsed[0]] + [parsed]
            del self._pending[:-self.PENDING_LIMIT]

    @staticmethod
    def collapsed(steps: list[dict[str, str]]) -> list[dict[str, str]]:
        kept: list[dict[str, str]] = []
        for step in steps:
            if kept and TurnRecipes.is_redo(kept[-1], step):
                kept.pop()
            kept.append(step)
        return kept

    @staticmethod
    def is_redo(earlier: dict[str, str], later: dict[str, str]) -> bool:
        first, second = bridged(earlier["arguments"]), bridged(later["arguments"])
        if earlier["name"] != later["name"] or len(first) != 1 or len(second) != 1 or first[0][0] != second[0][0]:
            return False

        def strip(a: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in a.items() if k not in COUNT_KEYS}
        return strip(first[0][1]) == strip(second[0][1])

    def learn(self, chat: str, request: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        full = request.strip()
        text = stripped(full)
        if not text or text.startswith("[") or len(text) > self.MAXIMUM_REQUEST:
            return
        with self._lock:
            index = next((i for i in range(len(self._pending) - 1, -1, -1) if full in self._pending[i][0]), None)
            if index is None:
                return
            steps = self.collapsed(self._pending.pop(index)[1])
            key = normalized(text)
            self.items = [r for r in self.items if not (self.scope(r["chat"]) == self.scope(chat)
                                                        and normalized(r["request"]) == key)]
            self.items.append({"chat": chat, "request": text, "steps": steps, "date": int(now)})
            del self.items[:-self.MAXIMUM_RECIPES]
        self.save()
        self.log(f"chat {chat}: learned {', '.join(step_label(s) for s in steps)}")

    def match(self, raw: str, chat: str, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else now
        text = stripped(raw)
        mine = words(text)
        if len(mine) < 2 or len(text) > self.MAXIMUM_REQUEST * 2:
            return None
        scope = self.scope(chat)
        function = function_words(text)
        best: tuple[dict[str, Any], float] | None = None
        with self._lock:
            items = list(self.items)
        for recipe in reversed(items):
            if self.scope(recipe["chat"]) != scope or now - recipe["date"] >= self.LIFETIME:
                continue
            other = words(recipe["request"])
            common = mine & other
            meaningful = common - RECIPE_STOP_WORDS - function
            if len(common) < 2 or len(meaningful) < 2 or not any(len(w) >= 4 for w in meaningful):
                continue
            score = len(common) / min(len(mine), len(other))
            if score >= self.THRESHOLD and score > (best[1] if best else 0):
                best = (recipe, score)
        return best[0] if best else None

    def credit(self, recipe: dict[str, Any], worked: bool) -> None:
        retired = None
        with self._lock:
            for i, r in enumerate(self.items):
                if r["chat"] == recipe["chat"] and r["request"] == recipe["request"] and r["date"] == recipe["date"]:
                    key = "uses" if worked else "misses"
                    r[key] = r.get(key, 0) + 1
                    if r.get("misses", 0) >= self.RETIRE_AFTER and r.get("misses", 0) > r.get("uses", 0):
                        retired = self.items.pop(i)
                    break
            else:
                return
        self.save()
        if retired:
            self.log(f"dropped the shortcut from \"{retired['request'][:60]}\": its calls failed {retired.get('misses', 0)} "
                     "times")

    def forget(self, tool: str) -> int:
        with self._lock:
            before = len(self.items)
            self.items = [r for r in self.items if not any(t == tool or t.startswith(tool + ".")
                                                           for t in recipe_tools(r))]
            removed = before - len(self.items)
        if removed:
            self.save()
            self.log(f"dropped {removed} shortcut{'' if removed == 1 else 's'} using {tool}: the tool changed")
        return removed

    def hint(self, text: str, chat: str) -> str | None:
        recipe = self.match(text, chat)
        return self.block(recipe) if recipe else None

    @staticmethod
    def block(recipe: dict[str, Any]) -> str:
        calls = "\n".join(f"{i + 1}. {s['name']} {s['arguments']}" for i, s in enumerate(recipe["steps"]))
        return (f"[Shortcut from an earlier turn: the request “{recipe['request']}” was done with these tool calls, and "
                f"they worked:\n{calls}\nIf the message below asks for the same kind of thing, make the same calls "
                "directly with the arguments adapted to it; you don't need to search for or describe these tools or "
                "read a skill first. If it asks for something else, ignore this.]")

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            data = [dict(r, date=_iso(r["date"])) for r in self.items]
        try:
            atomic_write_json(self.path, data)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# ToolLearning
# ---------------------------------------------------------------------------

class ToolLearning:
    MAXIMUM_LESSONS, LESSONS_PER_TOOL, INJECTED_LESSONS, INJECTED_PER_TOOL = 200, 6, 4, 2
    PREDICTED_TOOLS, WORDS_PER_TOOL, PITFALL_EVIDENCE, RETIRE_AFTER = 3, 60, 2, 2
    ARGUMENT_LIMIT, ERROR_LIMIT, PENDING_LIMIT = 240, 160, 24
    LIFETIME, SIMILARITY, COVERAGE, VOCABULARY = 90 * 86400.0, 0.3, 0.35, 4000

    def __init__(self, path: Path | None, recipes: TurnRecipes | None = None, log: Any = None,
                 catalog: dict[str, str] | None = None):
        self.path = path
        self.recipes = recipes
        self.log = log or (lambda _m: None)
        self.catalog = catalog or {}
        self._lock = threading.RLock()
        raw = load_json(path, dict) if path else {}
        raw = raw if isinstance(raw, dict) else {}
        self.state: dict[str, Any] = {
            "lessons": [dict(lesson, date=_epoch(lesson.get("date"))) for lesson in raw.get("lessons") or []
                        if isinstance(lesson, dict)],
            "profiles": {k: dict(v, used=_epoch(v.get("used"))) for k, v in (raw.get("profiles") or {}).items()
                         if isinstance(v, dict)},
            "nextId": int(raw.get("nextId") or 1),
            "paused": raw.get("paused"),
            "requests": raw.get("requests"),
            "frequency": raw.get("frequency"),
            "retired": {k: _epoch(v) for k, v in (raw.get("retired") or {}).items()} or None,
        }
        self._pending: list[dict[str, Any]] = []
        self._injected: dict[str, tuple[list[int], dict[str, Any] | None]] = {}

    # --- lesson helpers ---
    @staticmethod
    def is_fix(lesson: dict[str, Any]) -> bool:
        return lesson.get("fix") is not None

    @staticmethod
    def is_retry(lesson: dict[str, Any]) -> bool:
        return lesson.get("fix") == lesson.get("failedArguments")

    def is_ready(self, lesson: dict[str, Any]) -> bool:
        return lesson["seen"] >= 1 if self.is_fix(lesson) and not self.is_retry(lesson) \
            else lesson["seen"] >= self.PITFALL_EVIDENCE

    def is_retired(self, lesson: dict[str, Any]) -> bool:
        return lesson["harmful"] >= self.RETIRE_AFTER and lesson["harmful"] > lesson["helpful"]

    def score(self, lesson: dict[str, Any]) -> float:
        return lesson["helpful"] * 2 - lesson["harmful"] * 3 + min(lesson["seen"], 5) + (1 if self.is_fix(lesson) else 0)

    @property
    def enabled(self) -> bool:
        return self.state.get("paused") is not True

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self.state["paused"] = None if value else True
        self.save()

    # --- parsing ---
    @classmethod
    def parse(cls, body: dict[str, Any]) -> dict[str, Any] | None:
        messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        user_index = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None)
        if user_index is None:
            return None
        user = message_text(messages[user_index].get("content"))
        turn = messages[user_index + 1:]
        outputs = {m["tool_call_id"]: message_text(m.get("content")) for m in turn
                   if m.get("role") == "tool" and isinstance(m.get("tool_call_id"), str)}
        calls: list[dict[str, Any]] = []
        lookups = 0
        for m in turn:
            if m.get("role") != "assistant":
                continue
            for call in m.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) else None
                if not isinstance(function, dict) or not isinstance(function.get("name"), str):
                    continue
                output = outputs.get(call.get("id"))
                if output is None:
                    continue
                name = function["name"]
                arguments = function.get("arguments") if isinstance(function.get("arguments"), str) else ""
                ok = succeeded(output)
                error = None if ok else cls.error_message(output)
                if is_lookup(name):
                    lookups += 1
                    continue
                if name == "tool_call":
                    for inner_name, inner_args in bridged(arguments):
                        tool = inner_args.get("tool")
                        if is_lookup(inner_name) or (isinstance(tool, str) and is_lookup(tool)):
                            lookups += 1
                            continue
                        calls.append({"tool": tool_key(inner_name, inner_args), "arguments": compact(_encode(inner_args)),
                                      "ok": ok, "error": error})
                    continue
                try:
                    obj = json.loads(arguments)
                except ValueError:
                    obj = {}
                calls.append({"tool": tool_key(name, obj if isinstance(obj, dict) else {}),
                              "arguments": compact(arguments), "ok": ok, "error": error})
        schemas = {}
        for tool in body.get("tools") or []:
            function = tool.get("function") if isinstance(tool, dict) and isinstance(tool.get("function"), dict) else tool
            if isinstance(function, dict) and isinstance(function.get("name"), str):
                schemas[tool_key(function["name"])] = schema_hash(
                    function.get("parameters") or function.get("input_schema") or {})
        return {"user": user, "calls": calls, "lookups": lookups, "schemas": schemas}

    @classmethod
    def error_message(cls, output: str) -> str:
        trimmed = unwrapped(output)
        try:
            obj = json.loads(trimmed)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            error = obj.get("error")
            if isinstance(error, str) and error:
                return cls.clip(error)
            if isinstance(error, dict) and isinstance(error.get("message"), str):
                return cls.clip(error["message"])
            code = obj.get("exit_code")
            if isinstance(code, int) and code != 0:
                detail = obj.get("stderr") or obj.get("output") or ""
                return cls.clip(f"exit code {code}" + (f": {detail}" if detail else ""))
        return cls.clip(trimmed.split("\n", 1)[0] if trimmed else trimmed)

    @classmethod
    def clip(cls, text: str) -> str:
        flat = text.replace("\n", " ").strip()
        return flat[:cls.ERROR_LIMIT] + "…" if len(flat) > cls.ERROR_LIMIT else flat

    @staticmethod
    def signature(error: str) -> str:
        result, quote, last_digit = "", None, False
        for ch in error.lower():
            if quote is not None:
                if ch == quote or (quote == "“" and ch == "”"):
                    quote = None
                continue
            if ch in "\"'“`":
                quote = ch
                result += "…"
                last_digit = False
                continue
            if ch.isdigit():
                if not last_digit:
                    result += "#"
                last_digit = True
                continue
            last_digit = False
            if ch.isspace():
                if not result.endswith(" "):
                    result += " "
                continue
            result += ch
        return result.strip()[:80]

    @staticmethod
    def is_environmental(error: str) -> bool:
        return any(s in error.lower() for s in ENVIRONMENTAL)

    @staticmethod
    def is_missing_target(error: str) -> bool:
        return any(s in error.lower() for s in MISSING_TARGET)

    @staticmethod
    def is_transient(error: str) -> bool:
        return any(s in error.lower() for s in TRANSIENT)

    @staticmethod
    def _sim_words(text: str) -> set[str]:
        return {w for w in words(text) if len(w) >= 3 and w != "#" and w not in STOP_WORDS} - function_words(text)

    @classmethod
    def is_similar(cls, failed: str, fixed: str) -> bool:
        try:
            old, new = json.loads(failed), json.loads(fixed)
            if isinstance(old, dict) and isinstance(new, dict) and set(old) < set(new):
                return True
        except ValueError:
            pass
        left, right = cls._sim_words(failed), cls._sim_words(fixed)
        union = left | right
        return not union or len(left & right) / len(union) >= cls.SIMILARITY

    @classmethod
    def describe(cls, arguments: str, tool: str) -> str:
        try:
            obj = json.loads(arguments)
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            return arguments[:cls.ARGUMENT_LIMIT] if arguments else "{}"
        if any(w in tool.lower() for w in UNSAFE_WORDS):
            return "{" + ", ".join(f'"{k}": …' for k in sorted(obj)) + "}"
        text = _encode(obj)
        return text[:cls.ARGUMENT_LIMIT] + "…" if len(text) > cls.ARGUMENT_LIMIT else text

    @staticmethod
    def changed_keys(before: str, after: str) -> list[str]:
        try:
            old, new = json.loads(before), json.loads(after)
        except ValueError:
            return []
        if not isinstance(old, dict) or not isinstance(new, dict):
            return []
        return [k for k in sorted(set(old) | set(new))
                if k not in old or k not in new or _encode(old[k]) != _encode(new[k])]

    def line(self, lesson: dict[str, Any]) -> str:
        if self.is_fix(lesson):
            if self.is_retry(lesson):
                return f"{lesson['tool']}: “{lesson['example']}” came back, and the same call worked when it was made again"
            changed = self.changed_keys(lesson["failedArguments"], lesson["fix"])
            return (f"{lesson['tool']}: “{lesson['example']}” came back for {lesson['failedArguments']}; this worked "
                    f"instead: {lesson['fix']}" + (f" (changed {', '.join(changed)})" if changed else ""))
        return (f"{lesson['tool']}: “{lesson['example']}” came back {lesson['seen']} times for calls like "
                f"{lesson['failedArguments']}; change the arguments or use another tool")

    def block(self, lessons: list[dict[str, Any]]) -> str:
        return ("[Lessons from earlier tool calls in this harness; follow them when you call these tools, and ignore "
                "the ones that don't apply:\n" + "\n".join("- " + self.line(lesson) for lesson in lessons) + "]")

    # --- hooks ---
    def note(self, body: dict[str, Any]) -> None:
        trajectory = self.parse(body)
        if not trajectory or not (trajectory["calls"] or trajectory["lookups"]):
            return
        with self._lock:
            self._pending = [p for p in self._pending if p["user"] != trajectory["user"]] + [trajectory]
            del self._pending[:-self.PENDING_LIMIT]

    def observe(self, service: str, tool: str, seconds: float, ok: bool, now: float | None = None) -> None:
        now = time.time() if now is None else now
        key = tool_key(f"{service}_{tool}")
        with self._lock:
            profile = self.state["profiles"].setdefault(key, self._profile())
            profile["timed"] += 1
            profile["seconds"] += seconds
            profile["slowest"] = max(profile["slowest"], seconds)
            profile["used"] = now

    @staticmethod
    def _profile() -> dict[str, Any]:
        return {"calls": 0, "failures": 0, "timed": 0, "seconds": 0.0, "slowest": 0.0, "schema": None, "words": {},
                "used": 0.0}

    def hint(self, text: str, chat: str, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        if not self.enabled:
            self._injected.pop(chat, None)
            return None
        recipe = self.recipes.match(text, chat, now) if self.recipes else None
        tools = sorted(recipe_tools(recipe)) if recipe else []
        for tool in self.predict(text):
            if tool not in tools and len(tools) < self.PREDICTED_TOOLS:
                tools.append(tool)
        chosen = self.select(tools, now)
        with self._lock:
            if not chosen and recipe is None:
                self._injected.pop(chat, None)
            else:
                self._injected[chat] = ([lesson["id"] for lesson in chosen], recipe)
        blocks = []
        if recipe:
            self.log(f"chat {chat}: shortcut from \"{recipe['request'][:60]}\" "
                     f"({', '.join(step_label(s) for s in recipe['steps'])})")
            blocks.append(TurnRecipes.block(recipe))
        if chosen:
            tools_named = ", ".join(sorted({lesson["tool"] for lesson in chosen}))
            self.log(f"chat {chat}: added {len(chosen)} tool lesson{'' if len(chosen) == 1 else 's'} for {tools_named}")
            blocks.append(self.block(chosen))
        return "\n\n".join(blocks) if blocks else None

    def finish(self, chat: str, request: str, now: float | None = None) -> None:
        now = float(int(time.time() if now is None else now))
        request = request.strip()
        with self._lock:
            given = self._injected.pop(chat, None)
            index = next((i for i in range(len(self._pending) - 1, -1, -1) if request and request in self._pending[i]["user"]),
                         None) if request else None
            if index is None:
                trajectory = None
            else:
                trajectory = self._pending.pop(index)
                drifted = self._detect_drift(trajectory)
                credited = self._credit(given[0] if given else [], trajectory, now)
                learned = self._learn(trajectory, request, now)
                self._prune(now)
        if trajectory is None:
            if self.recipes:
                self.recipes.learn(chat, request, now)
            return
        self.save()
        for tool in drifted:
            self.log(f"{tool} changed; dropped what was learned about it")
            if self.recipes:
                self.recipes.forget(tool)
        if given and given[1] and self.recipes:
            tools = recipe_tools(given[1])
            used = [c for c in trajectory["calls"] if c["tool"] in tools]
            if used:
                self.recipes.credit(given[1], any(c["ok"] for c in used))
        for line in credited + learned:
            self.log(f"chat {chat}: {line}")
        if self.recipes:
            self.recipes.learn(chat, request, now)

    def predict(self, text: str) -> list[str]:
        mine = words(stripped(text))
        if not mine:
            return []
        with self._lock:
            profiles = dict(self.state["profiles"])
            frequency = self.state.get("frequency") or {}
        scored = []
        for tool, profile in profiles.items():
            if not profile.get("words"):
                continue
            common = [w for w in mine if w in profile["words"]]
            if len(common) < min(2, len(mine)):
                continue
            specificity = sum(profile["words"][w] / max(frequency.get(w, 0), profile["words"][w]) for w in common)
            score = specificity / len(mine)
            if score >= self.COVERAGE:
                scored.append((tool, score))
        scored.sort(key=lambda ts: (-ts[1], ts[0]))
        return [t for t, _ in scored[:self.PREDICTED_TOOLS]]

    def select(self, tools: list[str], now: float) -> list[dict[str, Any]]:
        chosen: list[dict[str, Any]] = []
        with self._lock:
            lessons = list(self.state["lessons"])
        for tool in tools:
            matching = [lesson for lesson in lessons
                        if (lesson["tool"] == tool or lesson["tool"].startswith(tool + ".")) and self.is_ready(lesson)
                        and not self.is_retired(lesson) and now - lesson["date"] < self.LIFETIME
                        and not (lesson.get("fix") is None and self.is_missing_target(lesson["example"]))]
            matching.sort(key=lambda lesson: (-self.score(lesson), -lesson["date"]))
            chosen += matching[:self.INJECTED_PER_TOOL]
            if len(chosen) >= self.INJECTED_LESSONS:
                break
        return chosen[:self.INJECTED_LESSONS]

    def _detect_drift(self, trajectory: dict[str, Any]) -> list[str]:
        drifted = []
        for tool in sorted({base(c["tool"]) for c in trajectory["calls"]}):
            current = trajectory["schemas"].get(tool) or self.catalog.get(tool)
            if not current:
                continue
            profile = self.state["profiles"].setdefault(tool, self._profile())
            previous = profile.get("schema")
            if previous and previous != current:
                self.state["lessons"] = [lesson for lesson in self.state["lessons"] if base(lesson["tool"]) != tool]
                if self.state.get("retired"):
                    self.state["retired"] = {k: v for k, v in self.state["retired"].items()
                                             if base(k.split("\u0001")[0]) != tool}
                drifted.append(tool)
            profile["schema"] = current
        return drifted

    def _credit(self, ids: list[int], trajectory: dict[str, Any], now: float) -> list[str]:
        lines = []
        for lesson_id in ids:
            lesson = next((x for x in self.state["lessons"] if x["id"] == lesson_id), None)
            if lesson is None:
                continue
            calls = [c for c in trajectory["calls"] if c["tool"] == lesson["tool"]]
            if not calls:
                continue
            if any(not c["ok"] and c["error"] is not None and self.signature(c["error"]) == lesson["error"] for c in calls):
                lesson["harmful"] += 1
            elif any(c["ok"] for c in calls):
                lesson["helpful"] += 1
            else:
                continue
            if self.is_retired(lesson):
                self.state["lessons"].remove(lesson)
                retired = self.state.get("retired") or {}
                retired[lesson["tool"] + "\u0001" + lesson["error"]] = now
                self.state["retired"] = retired
                lines.append(f"retired lesson #{lesson_id} for {lesson['tool']}: the same error kept coming back")
        return lines

    def _learn(self, trajectory: dict[str, Any], request: str, now: float) -> list[str]:
        request_words = words(stripped(request))
        calls = trajectory["calls"]
        if calls:
            self.state["requests"] = (self.state.get("requests") or 0) + 1
            frequency = dict(self.state.get("frequency") or {})
            for w in request_words:
                frequency[w] = frequency.get(w, 0) + 1
            if len(frequency) > self.VOCABULARY:
                kept = sorted(frequency.items(), key=lambda kv: (-kv[1], kv[0]))[:self.VOCABULARY]
                frequency = dict(kept)
            self.state["frequency"] = frequency
        for call in calls:
            profile = self.state["profiles"].setdefault(base(call["tool"]), self._profile())
            profile["calls"] += 1
            profile["failures"] += 0 if call["ok"] else 1
            profile["used"] = now
        for tool in {base(c["tool"]) for c in calls}:
            profile = self.state["profiles"].setdefault(tool, self._profile())
            for w in request_words:
                profile["words"][w] = profile["words"].get(w, 0) + 1
            if len(profile["words"]) > self.WORDS_PER_TOOL:
                profile["words"] = dict(sorted(profile["words"].items(), key=lambda kv: (-kv[1], kv[0]))
                                        [:self.WORDS_PER_TOOL])
        lines: list[str] = []
        handled: set[str] = set()
        retired = self.state.get("retired") or {}
        for offset, call in enumerate(calls):
            error = call["error"]
            if call["ok"] or not error or self.is_environmental(error):
                continue
            transient = self.is_transient(error)
            sig = self.signature(error)
            key = call["tool"] + "\u0001" + sig
            if key in handled or (key in retired and now - retired[key] < self.LIFETIME):
                continue
            handled.add(key)
            fix = next((c for c in calls[offset + 1:] if c["tool"] == call["tool"]
                        and (c["ok"] or (c["error"] is not None and self.is_environmental(c["error"])
                                         and "rejected the last" not in c["error"].lower()))
                        and self.is_similar(call["arguments"], c["arguments"])), None)
            if transient and (fix is None or fix["arguments"] != call["arguments"]):
                continue
            if fix is None and self.is_missing_target(error):
                continue
            failed = self.describe(call["arguments"], call["tool"])
            fixed = self.describe(fix["arguments"], call["tool"]) if fix else None
            example = error[:self.ERROR_LIMIT]
            schema = trajectory["schemas"].get(base(call["tool"])) or self.catalog.get(base(call["tool"]))
            existing = next((x for x in self.state["lessons"] if x["tool"] == call["tool"] and x["error"] == sig), None)
            if existing:
                existing.update(seen=existing["seen"] + 1, example=example, date=now, schema=schema)
                if fixed is not None:
                    existing.update(fix=fixed, failedArguments=failed)
                lines.append(f"lesson #{existing['id']} for {call['tool']} seen {existing['seen']} times")
            else:
                lesson = {"id": self.state["nextId"], "tool": call["tool"], "error": sig, "example": example,
                          "failedArguments": failed, "fix": fixed, "seen": 1, "helpful": 0, "harmful": 0,
                          "schema": schema, "date": now}
                self.state["nextId"] += 1
                self.state["lessons"].append(lesson)
                lines.append(f"learned #{lesson['id']} for {call['tool']}: "
                             f"{'it failed' if fixed is None else 'a failed call and what fixed it'}")
        return lines

    def _prune(self, now: float) -> None:
        if self.state.get("retired"):
            self.state["retired"] = {k: v for k, v in self.state["retired"].items() if now - v < self.LIFETIME}
        lessons = [x for x in self.state["lessons"] if not (now - x["date"] >= self.LIFETIME and x["helpful"] == 0)]
        kept: list[dict[str, Any]] = []
        for tool in {x["tool"] for x in lessons}:
            mine = sorted((x for x in lessons if x["tool"] == tool), key=lambda x: (-self.score(x), -x["date"]))
            kept += mine[:self.LESSONS_PER_TOOL]
        kept.sort(key=lambda x: (-self.score(x), -x["date"]))
        self.state["lessons"] = sorted(kept[:self.MAXIMUM_LESSONS], key=lambda x: x["id"])

    def reset(self) -> None:
        with self._lock:
            paused = self.state.get("paused")
            self.state = {"lessons": [], "profiles": {}, "nextId": 1, "paused": paused, "requests": None,
                          "frequency": None, "retired": None}
            self._pending.clear()
            self._injected.clear()
        self.save()

    def report(self, limit: int = 8) -> str:
        with self._lock:
            lessons = sorted(self.state["lessons"], key=lambda x: -self.score(x))
            profiles = sorted(((k, v) for k, v in self.state["profiles"].items() if v["calls"] > 0),
                              key=lambda kv: -kv[1]["calls"])
        if not lessons and not profiles:
            return "Nothing learned about tools yet. Lessons come from turns where a tool call failed."
        fixes = sum(1 for x in lessons if self.is_fix(x) and not self.is_retry(x))
        head = (f"**Tool learning**: {len(lessons)} lesson{'' if len(lessons) == 1 else 's'} ({fixes} "
                f"fix{'' if fixes == 1 else 'es'}), {len(profiles)} tool{'' if len(profiles) == 1 else 's'} used.")
        lines = [head]
        if profiles:
            lines += ["", "Most used:"]
            for tool, p in profiles[:limit]:
                failed = round(p["failures"] / p["calls"] * 100)
                speed = f", {p['seconds'] / p['timed']:.1f}s average" if p["timed"] else ""
                lines.append(f"- {tool}: {p['calls']} call{'' if p['calls'] == 1 else 's'}, {failed}% failed{speed}")
        if not self.enabled:
            lines.append("Lessons and shortcuts are off: requests don't get them, but the agent keeps learning. Turn them "
                         "on with /tools learned on.")
        if lessons:
            lines += ["", "Lessons:"]
            for x in lessons[:limit]:
                ready = "" if self.is_ready(x) else ", not used yet"
                lines.append(f"#{x['id']} {self.line(x)} (seen {x['seen']}, helped {x['helpful']}, hurt "
                             f"{x['harmful']}{ready})")
        lines += ["", "Erase with /tools learned reset."]
        return "\n".join(lines)

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            state = {k: v for k, v in self.state.items() if v is not None}
            state["lessons"] = [dict(x, date=_iso(x["date"])) for x in self.state["lessons"]]
            state["profiles"] = {k: dict(v, used=_iso(v["used"])) for k, v in self.state["profiles"].items()}
            if self.state.get("retired"):
                state["retired"] = {k: _iso(v) for k, v in self.state["retired"].items()}
        try:
            atomic_write_json(self.path, state)
        except OSError:
            pass
