"""Text rules (port of DictationText.swift, DictationShownText, DictationLiveWords)."""
from __future__ import annotations

import re

LOWERCASE_OPENERS = frozenset({"a", "an", "and", "as", "because", "but", "for", "if", "nor", "or", "so", "the",
                               "then", "though", "to", "when", "while", "yet"})
CLOSING = frozenset(",.?!;:)]}")
OPENING = frozenset("([{")
SPACED_AFTER = frozenset(".,;:!?…)]}”’»")
VISIBLE_CHARACTERS = 52          # DictationLiveWords.visibleCharacters


def clean(text: str) -> str:
    return text.strip()


def ends_sentence(text: str) -> bool:
    trimmed = text.rstrip()
    trimmed = trimmed.rstrip("'\")]}")
    return bool(trimmed) and trimmed[-1] in ".?!"


def _starts_with_opener(text: str) -> bool:
    m = re.match(r"[^\W\d_']*(?:'[^\W\d_]*)*", text)
    word = m.group(0) if m else ""
    return word.lower() in LOWERCASE_OPENERS


def set_initial_case(text: str, uppercase: bool) -> str:
    index = next((i for i, ch in enumerate(text) if ch.isalpha()), None)
    if index is None:
        return text
    ch = text[index]
    if uppercase and ch.islower():
        return text[:index] + ch.upper() + text[index + 1:]
    if not uppercase and ch.isupper() and _starts_with_opener(text[index:]):
        return text[:index] + ch.lower() + text[index + 1:]
    return text


def join(previous: str, next_text: str) -> str:
    """Text to insert after `previous` so consecutive dictations read as one: case + spacing."""
    joined = set_initial_case(next_text, ends_sentence(previous))
    needs_space = (bool(previous) and not previous[-1].isspace() and previous[-1] not in OPENING
                   and bool(joined) and not joined[0].isspace() and joined[0] not in CLOSING)
    return " " + joined if needs_space else joined


def needs_leading_space(previous: str, text: str) -> bool:
    if not text:
        return False
    first = text[0]
    if first.isspace() or first in CLOSING:
        return False
    return previous.isalpha() or previous.isdigit() or previous in SPACED_AFTER


def joined_after_caret(preceding: str | None, text: str) -> str:
    """Join with the characters before the caret (UIA preceding text) when no continuation exists."""
    if not preceding:
        return text
    head = preceding[-1]
    out = set_initial_case(text, ends_sentence(preceding)) if preceding.strip() else text
    if needs_leading_space(head, out):
        out = " " + out
    return out


def split_words(text: str) -> list[str]:
    return text.split()


def shown_text(committed: str, volatile: str) -> str:
    return " ".join(p for p in (committed.strip(), volatile.strip()) if p)


def visible_tail(text: str, limit: int = VISIBLE_CHARACTERS) -> str:
    """Newest words that fit in the live pill (DictationLiveWords.visibleCharacters)."""
    words = split_words(text)
    out: list[str] = []
    size = 0
    for word in reversed(words):
        extra = len(word) + (1 if out else 0)
        if out and size + extra > limit:
            break
        out.append(word)
        size += extra
    tail = " ".join(reversed(out))
    return ("… " + tail) if len(out) < len(words) else tail
