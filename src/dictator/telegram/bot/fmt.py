"""Markdown -> Telegram text + entities (UTF-16 offsets), splitting, thinking display.

Port of TelegramBotFormat.swift and TelegramBotReply (study 04 §9-§11). No HTML and no parse_mode: formatting is
always sent as `entities`. Offsets and lengths are UTF-16 code units, as the Bot API wants; splitting happens on
grapheme clusters (Swift `Character`) measured in UTF-16, so an emoji or a flag is never cut in half.
"""
from __future__ import annotations

import itertools
import re
import string
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

try:  # grapheme clusters (\X); the `bot` extra installs it
    import regex as _regex

    _GRAPHEME = _regex.compile(r"\X", _regex.DOTALL)

    def graphemes(text: str) -> list[str]:
        return _GRAPHEME.findall(text)
except ImportError:  # pragma: no cover - rough fallback: keep combining marks, ZWJ sequences and flags together
    import unicodedata

    def graphemes(text: str) -> list[str]:
        out: list[str] = []
        for ch in text:
            o = ord(ch)
            joins = out and (
                unicodedata.combining(ch) or 0xFE00 <= o <= 0xFE0F or 0x1F3FB <= o <= 0x1F3FF or o == 0x200D
                or out[-1].endswith("‍")
                or (0x1F1E6 <= o <= 0x1F1FF and len(out[-1]) == 1 and 0x1F1E6 <= ord(out[-1]) <= 0x1F1FF)
            )
            if joins:
                out[-1] += ch
            else:
                out.append(ch)
        return out

LIMIT = 4000  # TelegramBotReply.limit: margin under Telegram's 4096


def u16(text: str) -> int:
    """Length in UTF-16 code units."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def _cp_index(text: str, units: int) -> int:
    """Code point index for a UTF-16 offset (clamped)."""
    if units <= 0:
        return 0
    used = 0
    for i, c in enumerate(text):
        if used >= units:
            return i
        used += 2 if ord(c) > 0xFFFF else 1
    return len(text)


def char_count(text: str) -> int:
    """Swift `String.count` (grapheme clusters)."""
    return len(graphemes(text))


# ---------------------------------------------------------------------------
# Entities and formatted text
# ---------------------------------------------------------------------------

_EMPHASIS = {"bold", "italic", "strikethrough", "underline", "spoiler"}


@dataclass
class Entity:
    type: str
    offset: int
    length: int
    url: str | None = None
    language: str | None = None

    @property
    def end(self) -> int:
        return self.offset + self.length

    def json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "offset": self.offset, "length": self.length}
        if self.url:
            out["url"] = self.url
        if self.language:
            out["language"] = self.language
        return out

    @property
    def is_emphasis(self) -> bool:
        return self.type in _EMPHASIS

    @property
    def is_code(self) -> bool:
        return self.type in ("code", "pre")


@dataclass
class Formatted:
    text: str
    entities: list[Entity] = field(default_factory=list)

    @property
    def plain(self) -> Formatted:
        return Formatted(self.text)

    def entities_json(self) -> list[dict[str, Any]]:
        return [e.json() for e in self.entities]

    def slice(self, lower: int, upper: int) -> Formatted:
        total = u16(self.text)
        low = max(0, min(lower, total))
        high = max(low, min(upper, total))
        piece = self.text[_cp_index(self.text, low):_cp_index(self.text, high)]
        kept = []
        for e in self.entities:
            start, end = max(e.offset, low), min(e.end, high)
            if end > start:
                kept.append(replace(e, offset=start - low, length=end - start))
        return Formatted(piece, kept)

    def trimmed(self) -> Formatted:
        stripped = self.text.lstrip()
        if not stripped:
            return Formatted("")
        lead = u16(self.text) - u16(stripped)
        trail = u16(stripped) - u16(stripped.rstrip())
        if lead == 0 and trail == 0:
            return self
        return self.slice(lead, u16(self.text) - trail)

    def split(self, limit: int = LIMIT) -> list[Formatted]:
        parts: list[Formatted] = []
        rest = self.trimmed()
        while u16(rest.text) > limit:
            head_end, rest_start = cut_point(rest.text, limit)
            head = rest.slice(0, head_end).trimmed()
            if head.text:
                parts.append(head)
            rest = rest.slice(rest_start, u16(rest.text)).trimmed()
        if rest.text:
            parts.append(rest)
        return parts


class Builder:
    def __init__(self) -> None:
        self._parts: list[str] = []
        self.length = 0
        self.entities: list[Entity] = []

    def append(self, value: str | Formatted) -> None:
        if isinstance(value, Formatted):
            base = self.length
            self.entities.extend(replace(e, offset=e.offset + base) for e in value.entities)
            value = value.text
        self._parts.append(value)
        self.length += u16(value)

    def mark(self, kind: str, start: int, url: str | None = None, language: str | None = None) -> None:
        if self.length > start:
            self.entities.append(Entity(kind, start, self.length - start, url=url, language=language))

    @property
    def text(self) -> str:
        return "".join(self._parts)

    @property
    def formatted(self) -> Formatted:
        return Formatted(self.text, list(self.entities))


# ---------------------------------------------------------------------------
# Splitting (TelegramBotReply.cut / split, Formatted.cutPoint)
# ---------------------------------------------------------------------------

def _window(text: str, limit: int) -> tuple[list[str], int]:
    """Longest prefix of whole characters with utf16 <= limit (at least one): (clusters, count)."""
    clusters = graphemes(text)
    used = 0
    count = 0
    for g in clusters:
        size = u16(g)
        if used + size > limit:
            break
        used += size
        count += 1
    return clusters, max(count, 1)


def _break_in(window: str) -> tuple[int, int] | None:
    """(start, end) code point indexes of the last qualifying break in the window."""
    half = char_count(window) // 2
    for sep in ("\n\n", "\n", " "):
        at = window.rfind(sep)
        if at >= 0 and char_count(window[:at]) >= half:
            return at, at + len(sep)
    return None


def cut_point(text: str, limit: int) -> tuple[int, int]:
    """(head end, rest start) in UTF-16 units."""
    clusters, count = _window(text, limit)
    window = "".join(clusters[:count])
    point = _break_in(window)
    if point is None:
        return u16(window), u16(window)
    return u16(window[:point[0]]), u16(window[:point[1]])


def reply_cut(text: str, limit: int) -> tuple[str, str] | None:
    if u16(text) <= limit:
        return None
    clusters, count = _window(text, limit)
    window = "".join(clusters[:count])
    point = _break_in(window)
    if point is None:
        head, rest = window, text[len(window):]
    else:
        head, rest = text[:point[0]], text[point[1]:]
    return head.strip(), rest.lstrip()


def reply_split(text: str, limit: int = LIMIT) -> list[str]:
    parts: list[str] = []
    rest = text.strip()
    while (piece := reply_cut(rest, limit)) is not None:
        if piece[0]:
            parts.append(piece[0])
        rest = piece[1]
    last = rest.strip()
    if last:
        parts.append(last)
    return parts


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------

FOLD_LINES = 6
FOLD_LENGTH = 700
RICH_BYTES = 30000
RICH_LINES = 400


@dataclass(frozen=True)
class Fence:
    marker: str
    count: int
    language: str


def _lead_spaces(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def fence(line: str) -> Fence | None:
    lead = _lead_spaces(line)
    if lead > 3:
        return None
    rest = line[lead:]
    if not rest or rest[0] not in "`~":
        return None
    marker = rest[0]
    run = len(rest) - len(rest.lstrip(marker))
    if run < 3:
        return None
    info = rest[run:].strip(" \t")
    if marker == "`" and "`" in info:
        return None
    word = info.split()[0] if info.split() else ""
    language = "".join(c for c in word if c.isascii() and (c.isalnum() or c in "+#.-_"))[:32]
    return Fence(marker, run, language)


def closes(line: str, f: Fence) -> bool:
    trimmed = line.strip(" \t")
    run = len(trimmed) - len(trimmed.lstrip(f.marker))
    return run >= f.count and run == len(trimmed)


def heading(line: str) -> str | None:
    hashes = len(line) - len(line.lstrip("#"))
    if not 1 <= hashes <= 6:
        return None
    rest = line[hashes:]
    if rest and rest[0] != " ":
        return None
    content = rest.strip(" \t")
    closing = len(content) - len(content.rstrip("#"))
    if 0 < closing < len(content) and content[:-closing].endswith(" "):
        content = content[:-closing].strip(" \t")
    elif closing == len(content):
        content = ""
    return content


def is_rule(line: str) -> bool:
    marks = line.replace(" ", "")
    return len(marks) >= 3 and marks[0] in "-*_" and all(c == marks[0] for c in marks)


def quoted(line: str) -> str | None:
    lead = _lead_spaces(line)
    if lead > 3:
        return None
    rest = line[lead:]
    if not rest.startswith(">"):
        return None
    content = rest[1:]
    return content.removeprefix(" ")


def cells(line: str) -> list[str] | None:
    trimmed = line.strip(" \t")
    if "|" not in trimmed:
        return None
    trimmed = trimmed.removeprefix("|")
    if trimmed.endswith("|") and not trimmed.endswith("\\|"):
        trimmed = trimmed[:-1]
    out: list[str] = []
    cell = ""
    escaped = False
    for c in trimmed:
        if escaped:
            cell += c
            escaped = False
        elif c == "\\":
            escaped = True
        elif c == "|":
            out.append(cell.strip(" \t"))
            cell = ""
        else:
            cell += c
    out.append(cell.strip(" \t"))
    return out


def is_delimiter(line: str) -> bool:
    if "-" not in line:
        return False
    row = cells(line)
    if not row:
        return False
    for cell in row:
        core = cell.lstrip(":").rstrip(":")
        if not core or any(c != "-" for c in core):
            return False
    return True


def table(rows: list[list[str]]) -> str:
    plain = [[inline(c).text for c in row] for row in rows]
    columns = max((len(r) for r in plain), default=0)
    widths = [0] * columns
    for row in plain:
        for i, c in enumerate(row):
            widths[i] = max(widths[i], char_count(c))

    def line(row: list[str]) -> str:
        padded = []
        for i in range(columns):
            c = row[i] if i < len(row) else ""
            padded.append(c + " " * (widths[i] - char_count(c)))
        return re.sub(r"\s+$", "", " | ".join(padded))

    lines = [line(plain[0]), "-+-".join("-" * max(w, 1) for w in widths)]
    lines += [line(r) for r in plain[1:]]
    return "\n".join(lines)


def render(source: str) -> Formatted:
    lines = source.replace("\r\n", "\n").split("\n")
    out = Builder()
    first = True

    def block(f: Formatted) -> None:
        nonlocal first
        if not first:
            out.append("\n")
        first = False
        out.append(f)

    i = 0
    while i < len(lines):
        line = lines[i]
        f = fence(line)
        if f is not None:
            body: list[str] = []
            i += 1
            while i < len(lines) and not closes(lines[i], f):
                body.append(lines[i])
                i += 1
            i += 1
            code = Builder()
            code.append("\n".join(body))
            code.mark("pre", 0, language=f.language)
            block(code.formatted)
            continue
        if i + 1 < len(lines) and "|" in line and (header := cells(line)) is not None and is_delimiter(lines[i + 1]):
            rows = [header]
            i += 2
            while i < len(lines) and "|" in lines[i] and (row := cells(lines[i])) is not None:
                rows.append(row)
                i += 1
            t = Builder()
            t.append(table(rows))
            t.mark("pre", 0)
            block(t.formatted)
            continue
        if quoted(line) is not None:
            q = Builder()
            count = 0
            while i < len(lines) and (content := quoted(lines[i])) is not None:
                if count:
                    q.append("\n")
                q.append(inline(content))
                count += 1
                i += 1
            kind = "expandable_blockquote" if count > FOLD_LINES or q.length > FOLD_LENGTH else "blockquote"
            q.mark(kind, 0)
            block(q.formatted)
            continue
        block(paragraph(line))
        i += 1
    return normalized(out.formatted)


def paragraph(line: str) -> Formatted:
    trimmed = line.strip(" \t")
    h = heading(trimmed)
    if h is not None:
        out = Builder()
        out.append(inline(h))
        out.mark("bold", 0)
        return out.formatted
    if is_rule(trimmed):
        return Formatted("———")
    indent = line[:len(line) - len(line.lstrip(" \t"))]
    body = line[len(indent):]
    if len(body) >= 2 and body[0] in "-*+" and body[1] == " ":
        item = body[2:].lstrip(" ")
        bullet = "•"
        if item.startswith("[ ] "):
            bullet, item = "☐", item[4:]
        elif item.startswith(("[x] ", "[X] ")):
            bullet, item = "☑", item[4:]
        out = Builder()
        out.append(indent + bullet + " ")
        out.append(inline(item))
        return out.formatted
    digits = re.match(r"[0-9]*", body).group(0)  # type: ignore[union-attr]
    if digits and len(digits) <= 9 and body[len(digits):len(digits) + 2] in (". ", ") "):
        out = Builder()
        out.append(indent + digits + ". ")
        out.append(inline(body[len(digits) + 2:].lstrip(" ")))
        return out.formatted
    return inline(line)


_DELIMS: list[tuple[str, tuple[str, ...]]] = [
    ("***", ("bold", "italic")), ("___", ("bold", "italic")), ("**", ("bold",)), ("__", ("bold",)),
    ("~~", ("strikethrough",)), ("*", ("italic",)), ("_", ("italic",)),
]


def _run(chars: str, i: int, c: str) -> int:
    n = 0
    while i + n < len(chars) and chars[i + n] == c:
        n += 1
    return n


def _closing_ticks(chars: str, run: int, start: int) -> int | None:
    i = start
    while i < len(chars):
        if chars[i] == "`":
            n = _run(chars, i, "`")
            if n == run:
                return i
            i += n
        else:
            i += 1
    return None


def _matches(chars: str, i: int, d: str) -> bool:
    return i >= 0 and chars.startswith(d, i)


def _alnum(c: str | None) -> bool:
    return c is not None and c.isalnum()


def _opens(chars: str, i: int, d: str) -> bool:
    if not _matches(chars, i, d):
        return False
    after = i + len(d)
    if after >= len(chars) or chars[after].isspace() or chars[after] == d[0]:
        return False
    if d[0] == "_" and i > 0 and _alnum(chars[i - 1]):
        return False
    return i == 0 or chars[i - 1] != d[0]


def _closing(chars: str, d: str, start: int) -> int | None:
    i = start + 1
    while i + len(d) <= len(chars):
        if chars[i] == "`":
            n = _run(chars, i, "`")
            close = _closing_ticks(chars, n, i + n)
            if close is not None:
                i = close + _run(chars, close, "`")
                continue
        if _matches(chars, i, d) and not chars[i - 1].isspace() and chars[i - 1] != d[0]:
            after = i + len(d)
            followed = chars[after] if after < len(chars) else None
            if followed != d[0] and not (d[0] == "_" and _alnum(followed)):
                return i
        i += 1
    return None


def safe_url(text: str) -> str | None:
    lower = text.lower()
    if not (lower.startswith(("https://", "http://", "mailto:"))):
        return None
    if len(text) > 2048 or any(c.isspace() or ord(c) < 0x20 for c in text):
        return None
    try:
        urlsplit(text)
    except ValueError:
        return None
    return text


def _link(chars: str, i: int) -> tuple[tuple[int, int], str, int] | None:
    if chars[i] != "[":
        return None
    depth = 0
    close = None
    cur = i
    while cur < len(chars):
        if chars[cur] == "\\":
            cur += 2
            continue
        if chars[cur] == "[":
            depth += 1
        elif chars[cur] == "]":
            depth -= 1
            if depth == 0:
                close = cur
                break
        cur += 1
    if close is None or close + 1 >= len(chars) or chars[close + 1] != "(":
        return None
    parens = 0
    cur = close + 1
    finish = None
    while cur < len(chars):
        if chars[cur] == "(":
            parens += 1
        elif chars[cur] == ")":
            parens -= 1
            if parens == 0:
                finish = cur
                break
        cur += 1
    if finish is None:
        return None
    target = chars[close + 2:finish].strip(" \t")
    address = target.split(" ", 1)[0] if target else ""
    bare = address[1:-1] if address.startswith("<") and address.endswith(">") and len(address) >= 2 else address
    url = safe_url(bare)
    if url is None:
        return None
    return (i + 1, close), url, finish + 1


def inline(chars: str) -> Formatted:
    out = Builder()
    i = 0
    end = len(chars)
    while i < end:
        c = chars[i]
        if c == "\\" and i + 1 < end and chars[i + 1] in string.punctuation:
            out.append(chars[i + 1])
            i += 2
            continue
        if c == "`":
            run = _run(chars, i, "`")
            close = _closing_ticks(chars, run, i + run)
            if close is not None:
                code = chars[i + run:close]
                if len(code) >= 2 and code[0] == " " and code[-1] == " " and code.strip(" "):
                    code = code[1:-1]
                start = out.length
                out.append(code)
                out.mark("code", start)
                i = close + run
            else:
                out.append("`" * run)
                i += run
            continue
        if c == "!" and i + 1 < end and chars[i + 1] == "[" and (link := _link(chars, i + 1)) is not None:
            (lo, hi), url, after = link
            start = out.length
            label = chars[lo:hi]
            out.append(label or url)
            out.mark("text_link", start, url=url)
            i = after
            continue
        if c == "[" and (link := _link(chars, i)) is not None:
            (lo, hi), url, after = link
            start = out.length
            out.append(inline(chars[lo:hi]))
            out.mark("text_link", start, url=url)
            i = after
            continue
        if c == "<":
            close = chars.find(">", i)
            if close > i + 1:
                inside = chars[i + 1:close]
                if safe_url(inside) is not None and " " not in inside:
                    out.append(inside)
                    i = close + 1
                    continue
        matched = False
        for d, types in _DELIMS:
            if _opens(chars, i, d):
                close = _closing(chars, d, i + len(d))
                if close is not None:
                    start = out.length
                    out.append(inline(chars[i + len(d):close]))
                    for t in types:
                        out.mark(t, start)
                    i = close + len(d)
                    matched = True
                    break
        if matched:
            continue
        out.append(c)
        i += 1
    return out.formatted


def normalized(f: Formatted) -> Formatted:
    entities = [e for e in f.entities if e.length > 0]
    links = [e for e in entities if e.type == "text_link"]
    entities = [e for e in entities
                if not (e.type == "code" and any(lk.offset <= e.offset and e.end <= lk.end for lk in links))]
    code = sorted((e for e in entities if e.is_code), key=lambda e: e.offset)
    out: list[Entity] = []
    for e in entities:
        if not e.is_emphasis:
            out.append(e)
            continue
        start = e.offset
        for b in code:
            if b.end > start and b.offset < e.end:
                if b.offset > start:
                    out.append(Entity(e.type, start, b.offset - start))
                start = max(start, b.end)
        if e.end > start:
            out.append(Entity(e.type, start, e.end - start))
    out.sort(key=lambda e: (e.offset, -e.length))
    return Formatted(f.text, out)


def open_fence(text: str) -> Fence | None:
    current: Fence | None = None
    for line in text.split("\n"):
        if current is not None:
            if closes(line, current):
                current = None
        else:
            current = fence(line)
    return current


def markdown_cut(text: str, limit: int) -> tuple[str, str] | None:
    """Reply cut on raw markdown that closes an open fence in the head and reopens it in the rest."""
    piece = reply_cut(text, limit)
    if piece is None:
        return None
    if open_fence(piece[0]) is None:
        return piece
    marker_len = open_fence(piece[0]).count  # type: ignore[union-attr]
    shorter = reply_cut(text, max(limit - marker_len - 1, 1))
    if shorter is None:
        return piece
    still = open_fence(shorter[0])
    if still is None:
        return shorter
    closing = still.marker * still.count
    return shorter[0] + "\n" + closing, closing + still.language + "\n" + shorter[1]


def wants_rich(source: str, limit: int = LIMIT) -> bool:
    lines = source.split("\n")
    for a, b in itertools.pairwise(lines):
        if "|" in a and cells(a) is not None and is_delimiter(b):
            return True
    structured = False
    for line in lines:
        t = line.strip(" \t")
        if heading(t) is not None or fence(line) is not None or quoted(line) is not None or t.startswith(
                ("- ", "* ", "+ ")):
            structured = True
            break
    return structured and len(render(source).split(limit)) > 1


def _neutralized(line: str) -> str:
    out: list[str] = []
    ticks = 0
    i = 0
    while i < len(line):
        c = line[i]
        if c == "`":
            run = _run(line, i, "`")
            ticks = run if ticks == 0 else (0 if ticks == run else ticks)
            out.append("`" * run)
            i += run
            continue
        i += 1
        if ticks > 0:
            out.append(c)
        elif c == "<":
            out.append("&lt;")
        elif c == "!" and i < len(line) and line[i] == "[":
            continue
        else:
            out.append(c)
    return "".join(out)


def rich_markdown(source: str) -> str | None:
    lines = source.replace("\r\n", "\n").split("\n")
    if len(lines) > RICH_LINES:
        return None
    out: list[str] = []
    current: Fence | None = None
    for line in lines:
        if current is not None:
            if closes(line, current):
                current = None
            out.append(line)
            continue
        f = fence(line)
        if f is not None:
            current = f
            out.append(line)
            continue
        out.append(_neutralized(line))
    markdown = "\n".join(out).strip()
    if not markdown or len(markdown.encode("utf-8")) > RICH_BYTES:
        return None
    return markdown


# ---------------------------------------------------------------------------
# Thinking display (§11)
# ---------------------------------------------------------------------------

SHOWN_STEPS = 6
RICH_STEPS = 3


def thinking_blocks(steps: list[str], draft_title: str) -> list[dict[str, Any]]:
    shown = steps[-RICH_STEPS:]
    return [{"type": "thinking", "text": "\n".join(shown) if shown else draft_title}]


def thinking_message(steps: list[str], title: str) -> Formatted:
    out = Builder()
    out.append(title)
    out.mark("italic", 0)
    shown = steps[-SHOWN_STEPS:]
    if not shown:
        return out.formatted
    out.append("\n")
    start = out.length
    out.append("\n".join(shown))
    out.mark("expandable_blockquote" if len(shown) > 3 else "blockquote", start)
    return out.formatted


def bold_quote(title: str, body: str, *, fold: int = 600) -> Builder:
    """A bold title, optionally followed by a quote (used by confirmation cards)."""
    b = Builder()
    start = b.length
    b.append(title)
    b.mark("bold", start)
    if body:
        b.append("\n")
        qs = b.length
        b.append(body)
        b.mark("expandable_blockquote" if u16(body) > fold else "blockquote", qs)
    return b
