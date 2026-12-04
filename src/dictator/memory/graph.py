"""The memory as linked notes, like an Obsidian vault.

Every saved memory is a note. `[[Name]]` (or `[[Name|shown text]]`) links a note to a page: a person, project, place
or anything else that comes up again. A page exists as soon as one note links it, and it collects every note that
links it (backlinks) or names it in plain words (mentions, the "unlinked mentions" of Obsidian). A name keeps its
grammatical endings: "Annaning" and "Annaga" mention [[Anna]], "Анной" mentions [[Анна]], but "Olimjon" is another
name than [[Olim]] and "Иванов" a surname, not [[Иван]]: only real Uzbek endings in their grammatical order and single
Russian case endings count, never other letters that follow (English 's is a word of its own after normalizing).
`#tag` groups notes. Notes that say similar things are "related" (by meaning when the
embeddings index has their vectors, else by shared rare words). Deep memory adds the people and things it found in
conversations (Hindsight entities, how often they come up together) and what it learned about them (observations).

Pure Python, no Qt: the memory area uses it for recall (follow links from a hit to its neighbours) and the UI draws it.
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .store import FUNCTION_WORDS, STOPWORDS, MemoryItem, keywords, normalized

LINK = re.compile(r"\[\[([^\[\]|\n]{1,80}?)(?:\|([^\[\]\n]{1,80}?))?\]\]")
TAG = re.compile(r"(?<![\w&/#])#([^\W\d_][\w'/-]{0,39})")


def _uzbek_endings(plural: str, possessive: str, case: str, owner: str, particle: str) -> re.Pattern[str]:
    """What an Uzbek noun can carry, in grammar order, each slot at most once: plural, then a possessive (on a name
    only after the plural: "Annalarimiz"), then a case ending or -dagi/-niki (which may take a plural and a case
    again: "Annanikida"), then a particle. Arbitrary letters never fit: "Olimjon" is not [[Olim]], "Samsung" not
    [[Sam]], "Maxim" not [[Max]], "timing" not [[Tim]]."""
    return re.compile(rf"(?:{plural}(?:{possessive})?)?(?:{case}|(?:{owner})(?:{plural})?(?:{case})?)?(?:{particle})?")


# English possessive 's needs nothing here: normalized() splits "Anna's" into "anna" and "s".
LATIN_ENDINGS = _uzbek_endings("lar", "imiz|ingiz|im|ing|i", "ning|ni|gacha|ga|ka|qa|dan|tan|da|ta|cha|dek|day",
                               "dagi|tagi|niki", "mi|chi|ku|yu|gina|da")
CYRILLIC_ENDINGS = _uzbek_endings("лар", "имиз|ингиз|им|инг|и", "нинг|ни|гача|га|ка|қа|дан|тан|да|та|ча|дек|дай",
                                  "даги|таги|ники", "ми|чи|ку|ю|гина|да")
# Russian: exactly one case ending (they never stack). Names ending in a consonant (Иван -> Ивана, Ивану, Иваном,
# Иване); never -ов/-ев/-ин: "Иванов" is a surname, not [[Иван]].
RUSSIAN_ENDINGS = frozenset(("а", "у", "ом", "ем", "е"))
# a surname page (Иванов, Петрова's stem Петров, Ильин) declines like an adjective: Иванова, Иванову, Ивановым
SURNAME_TAILS = ("ов", "ев", "ёв", "ин", "ын")
SURNAME_ENDINGS = frozenset(("а", "у", "ым", "е", "ой", "ых"))
# Russian declension replaces the last letter of names in -а/-я/-ь/-й: Анна -> Анной, Игорь -> Игорем
STEM_LAST = frozenset("аяьй")
STEM_ENDINGS = frozenset(("ы", "и", "е", "у", "ю", "я", "ой", "ей", "ою", "ею", "ем", "ём", "ам", "ям", "ами",
                          "ями", "ах", "ях"))
RELATED_FLOOR = 0.62     # cosine between two notes' vectors to call them related
WORDS_FLOOR = 0.28       # shared-rare-words score (0..1) to call them related without vectors
NOTE_PREFIX, PAGE_PREFIX, TAG_PREFIX, DEEP_PREFIX = "n:", "p:", "t:", "d:"
# names deep memory finds in every conversation; as pages they would link everything to everything
GENERIC_NAMES = frozenset({"user", "the user", "assistant", "ai assistant", "the assistant", "foydalanuvchi",
                           "yordamchi", "пользователь", "ассистент", "telegram", "dictator"})


def links(text: str) -> list[str]:
    """Page names linked from `text`, in order, each once (by its normalized key)."""
    out: dict[str, str] = {}
    for m in LINK.finditer(text):
        name = " ".join(m.group(1).split())
        k = normalized(name)
        if k and k not in out:
            out[k] = name
    return list(out.values())


def tags(text: str) -> list[str]:
    out: dict[str, None] = {}
    for m in TAG.finditer(LINK.sub(" ", text)):
        tag = m.group(1).rstrip("'/-").lower()
        if tag:
            out[tag] = None
    return list(out)


def plain(text: str) -> str:
    """`text` as a reader sees it: [[Anna|my sister]] -> my sister, [[Anna]] -> Anna."""
    return LINK.sub(lambda m: (m.group(2) or m.group(1)).strip(), text)


def page_key(name: str) -> str:
    return normalized(name)


def _ending_ok(word: str, rest: str) -> bool:
    """`rest`, the letters after `word` in a text word, is a grammatical ending the name can take: Uzbek endings in
    their order (LATIN_ENDINGS / CYRILLIC_ENDINGS), or for a Cyrillic name one Russian case ending. A three-letter
    name takes no one-letter ending ("Ali" is not "Alim"); a shorter one takes none."""
    if not rest:
        return True
    if len(word) < 3 or (len(word) == 3 and len(rest) < 2):
        return False
    rest = rest.lower()
    if any("\u0400" <= c <= "\u04ff" for c in word):
        russian = SURNAME_ENDINGS if word.lower().endswith(SURNAME_TAILS) else RUSSIAN_ENDINGS
        return rest in russian or CYRILLIC_ENDINGS.fullmatch(rest) is not None
    return LATIN_ENDINGS.fullmatch(rest) is not None


def _stem(word: str) -> str:
    """A Cyrillic name's stem when Russian endings replace its last letter (Анна -> Анн), else the name."""
    return word[:-1] if len(word) >= 4 and word[-1] in STEM_LAST else word


def link_mention(text: str, name: str) -> str | None:
    """Turn the first plain mention of `name` in `text` into a link ("Annaning" -> "[[Anna]]ning"; another spelling
    keeps its look: "anna" -> "[[Anna|anna]]"; a declined form is linked whole: "Анной" -> "[[Анна|Анной]]").
    None when the text doesn't mention it outside a link."""
    tokens = page_key(name).split()
    if not tokens:
        return None
    last, stem = tokens[-1], _stem(tokens[-1])
    words = r"[\W_]+".join([re.escape(w) for w in tokens[:-1]] + [re.escape(stem)])
    pattern = re.compile(rf"(?<![\w\[])({words})(\w{{0,15}})(?!\w)", re.IGNORECASE)
    taken = [m.span() for m in LINK.finditer(text)]
    for m in pattern.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in taken):      # touches a link: never nest one in another
            continue
        whole = m.group(0)
        word = whole[len(whole) - len(stem) - len(m.group(2)):].lower()  # the last word as written
        if not _token_matches(last, word):
            continue
        cut = len(whole) - (len(word) - len(last)) if word.startswith(last) else len(whole)
        shown, rest = whole[:cut], whole[cut:]
        link = f"[[{name}]]" if shown == name else f"[[{name}|{shown}]]"
        return text[:m.start()] + link + rest + text[m.end():]
    return None


def _significant(tokens: list[str]) -> bool:
    return any(len(t) >= 3 and t not in STOPWORDS and t not in FUNCTION_WORDS for t in tokens)


def _token_matches(word: str, token: str) -> bool:
    if token == word:
        return True
    if token.startswith(word) and _ending_ok(word, token[len(word):]):
        return True
    stem = _stem(word)
    return stem != word and token.startswith(stem) and token[len(stem):] in STEM_ENDINGS


def mentions(name_tokens: list[str], text_tokens: list[str]) -> bool:
    """The page name appears in the text as consecutive words (each may carry a suffix)."""
    n = len(name_tokens)
    if not n or not _significant(name_tokens):
        return False
    first = name_tokens[0]
    for i in range(len(text_tokens) - n + 1):
        if _token_matches(first, text_tokens[i]) and all(
                _token_matches(w, text_tokens[i + j]) for j, w in enumerate(name_tokens[1:], 1)):
            return True
    return False


@dataclass
class Node:
    id: str
    type: str                     # note | page | tag | deep
    label: str
    kind: str = ""                # a note's kind; "deep" for deep memory's own pages and observations
    text: str = ""
    ref: Any = None               # the memory id of a note
    meta: dict[str, Any] = field(default_factory=dict)

    def json(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type, "label": self.label, "kind": self.kind, "text": self.text,
                "ref": self.ref, "meta": self.meta}


@dataclass
class Edge:
    source: str
    target: str
    type: str                     # link | mention | tag | related | cooccur | deep
    weight: float = 1.0

    def json(self) -> dict[str, Any]:
        return {"source": self.source, "target": self.target, "type": self.type, "weight": round(self.weight, 3)}


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)

    def neighbors(self, node_id: str) -> list[tuple[str, Edge]]:
        out = []
        for e in self.edges:
            if e.source == node_id:
                out.append((e.target, e))
            elif e.target == node_id:
                out.append((e.source, e))
        return out

    def json(self) -> dict[str, Any]:
        counts = Counter(e.type for e in self.edges)
        return {"nodes": [n.json() for n in self.nodes.values()], "edges": [e.json() for e in self.edges],
                "stats": {"notes": sum(1 for n in self.nodes.values() if n.type == "note"),
                          "pages": sum(1 for n in self.nodes.values() if n.type == "page"),
                          "tags": sum(1 for n in self.nodes.values() if n.type == "tag"),
                          "deep": sum(1 for n in self.nodes.values() if n.type == "deep"),
                          "edges": dict(counts)}}


# --- pages of the notes (shared by recall and the graph) ---------------------------------------------------------
@dataclass
class Pages:
    """Which notes link or mention which page."""
    names: dict[str, str]                       # page key -> display name
    linked: dict[str, set[int]]                 # page key -> ids of notes that [[link]] it
    mentioned: dict[str, set[int]]              # page key -> ids of notes that name it in plain words
    by_note: dict[int, set[str]]                # note id -> page keys it links or mentions

    def notes_of(self, key: str) -> set[int]:
        return self.linked.get(key, set()) | self.mentioned.get(key, set())


def pages_of(items: Iterable[MemoryItem], extra: Iterable[str] = ()) -> Pages:
    """Pages from every [[link]] in the notes (plus `extra` names, e.g. deep memory's entities), and which notes
    link or mention each."""
    items = list(items)
    spelled: dict[str, Counter[str]] = defaultdict(Counter)
    linked: dict[str, set[int]] = defaultdict(set)
    for item in items:
        for name in links(item.text):
            k = page_key(name)
            spelled[k][name] += 1
            linked[k].add(item.id)
    for name in extra:
        name = " ".join(str(name).split())
        k = page_key(name)
        if k and len(k) <= 80 and k not in GENERIC_NAMES:
            spelled[k][name] += 0
    names = {k: max(c.items(), key=lambda kv: (kv[1], kv[0]))[0] for k, c in spelled.items()}
    # a link's own words aren't a plain mention: [[Anna Karimova]] doesn't mention [[Anna]]
    tokens = {item.id: normalized(LINK.sub(" ", item.text)).split() for item in items}
    starts: dict[str, set[int]] = defaultdict(set)        # first letters of a word -> notes (only those can match)
    for i, words in tokens.items():
        for w in words:
            starts[w[:3]].add(i)
    mentioned: dict[str, set[int]] = defaultdict(set)
    for k in names:
        name_tokens = k.split()
        own = linked.get(k, set())
        if not _significant(name_tokens) or (k in GENERIC_NAMES and not own):
            continue
        for i in starts.get(name_tokens[0][:3], ()):
            if i not in own and mentions(name_tokens, tokens[i]):
                mentioned[k].add(i)
    by_note: dict[int, set[str]] = defaultdict(set)
    for source in (linked, mentioned):
        for k, ids in source.items():
            for i in ids:
                by_note[i].add(k)
    return Pages(names, dict(linked), dict(mentioned), dict(by_note))


_pages_cache: OrderedDict[int, Pages] = OrderedDict()
_pages_lock = threading.Lock()


def pages_cached(items: list[MemoryItem], extra: Iterable[str] = ()) -> Pages:
    """pages_of for the notes as they are now, reused until a note's text changes. Recall asks for it on every
    turn, and building it is all-pairs work over the notes and page names."""
    extra = tuple(extra)
    key = hash((tuple((i.id, i.text) for i in items), extra))
    with _pages_lock:
        hit = _pages_cache.get(key)
        if hit is not None:
            _pages_cache.move_to_end(key)
            return hit
    pages = pages_of(items, extra)
    with _pages_lock:
        _pages_cache[key] = pages
        while len(_pages_cache) > 4:
            _pages_cache.popitem(last=False)
    return pages


def linked_items(items: list[MemoryItem], hit_ids: Iterable[int], limit: int = 3,
                 pages: Pages | None = None) -> list[tuple[MemoryItem, str]]:
    """Notes connected to the hits through a shared page (strongest first), with the page they share."""
    hits = [i for i in dict.fromkeys(hit_ids)]
    if not hits or limit <= 0:
        return []
    pages = pages or pages_cached(items)
    by_id = {i.id: i for i in items}
    score: Counter[int] = Counter()
    via: dict[int, tuple[float, str]] = {}
    for hit in hits:
        for k in pages.by_note.get(hit, ()):
            group = pages.notes_of(k)
            if len(group) > 40:            # a page on everything ("the user") links nothing in particular
                continue
            weight = 1.0 / math.log2(len(group) + 1)
            for other in group:
                if other in hits or other not in by_id:
                    continue
                strength = weight * (2.0 if other in pages.linked.get(k, ()) else 1.0)
                score[other] += strength
                if strength > via.get(other, (0.0, ""))[0]:
                    via[other] = (strength, pages.names.get(k, k))
    ranked = sorted(score, key=lambda i: (score[i], by_id[i].updated_at), reverse=True)
    return [(by_id[i], via[i][1]) for i in ranked[:limit]]


def page_view(items: list[MemoryItem], name: str, pages: Pages | None = None) -> dict[str, Any] | None:
    """What the memory knows about one page: the notes that link it, the notes that only name it, and the pages
    that appear with it."""
    pages = pages or pages_cached(items)
    k = page_key(name)
    if k not in pages.names:
        # a near name: "Anna" finds "Anna Karimova" when nothing else starts with it
        close = [p for p in pages.names if p.startswith(k) or k.startswith(p)] if len(k) >= 3 else []
        if len(close) != 1:
            return None
        k = close[0]
    by_id = {i.id: i for i in items}
    together: Counter[str] = Counter()
    for i in pages.notes_of(k):
        for other in pages.by_note.get(i, ()):
            if other != k:
                together[other] += 1

    def notes(ids: Iterable[int]) -> list[dict[str, Any]]:
        found = sorted((by_id[i] for i in ids if i in by_id), key=lambda i: i.updated_at, reverse=True)
        return [i.json() for i in found]
    return {"page": pages.names[k], "links": notes(pages.linked.get(k, ())),
            "mentions": notes(pages.mentioned.get(k, ())),
            "with": [pages.names[p] for p, _n in together.most_common(12)]}


# --- related notes -------------------------------------------------------------------------------------------------
def related_by_vectors(ids: list[int], vectors: list[list[float]], per_note: int,
                       floor: float = RELATED_FLOOR) -> list[tuple[int, int, float]]:
    """Each note's closest notes by cosine (numpy when present; pure Python only for small sets)."""
    if len(ids) < 2:
        return []
    try:
        import numpy as np
    except ImportError:
        np = None  # type: ignore[assignment]
    pairs: dict[tuple[int, int], float] = {}
    if np is not None:
        m = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        m = m / norms
        sims = m @ m.T
        np.fill_diagonal(sims, -1.0)
        k = min(per_note, len(ids) - 1)
        top = np.argpartition(-sims, k - 1, axis=1)[:, :k] if k > 0 else np.empty((len(ids), 0), dtype=int)
        for a in range(len(ids)):
            for b in top[a]:
                s = float(sims[a, b])
                if s >= floor:
                    key = (min(ids[a], ids[int(b)]), max(ids[a], ids[int(b)]))
                    pairs[key] = max(pairs.get(key, 0.0), s)
    elif len(ids) <= 150:
        from .index import cosine

        for a in range(len(ids)):
            best = sorted(((cosine(vectors[a], vectors[b]), b) for b in range(len(ids)) if b != a), reverse=True)
            for s, b in best[:per_note]:
                if s >= floor:
                    key = (min(ids[a], ids[b]), max(ids[a], ids[b]))
                    pairs[key] = max(pairs.get(key, 0.0), s)
    return [(a, b, s) for (a, b), s in pairs.items()]


def related_by_words(items: list[MemoryItem], per_note: int, floor: float = WORDS_FLOOR) -> list[tuple[int, int, float]]:
    """Notes that share rare words (inverse document frequency weighted overlap, 0..1)."""
    words = {i.id: {w[:6] for w in keywords(plain(i.text)) if w not in FUNCTION_WORDS} for i in items}
    df: Counter[str] = Counter(w for ws in words.values() for w in ws)
    n = max(1, len(items))
    idf = {w: math.log((n + 1) / (c + 0.5)) for w, c in df.items()}
    postings: dict[str, list[int]] = defaultdict(list)
    for i, ws in words.items():
        for w in ws:
            if df[w] <= max(3, n // 8):         # words in every other note connect nothing
                postings[w].append(i)
    weight = {i: sum(idf[w] for w in ws) or 1.0 for i, ws in words.items()}
    shared: dict[tuple[int, int], float] = defaultdict(float)
    for w, ids in postings.items():
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                shared[(min(ids[x], ids[y]), max(ids[x], ids[y]))] += idf[w]
    best: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for (a, b), s in shared.items():
        score = s / math.sqrt(weight[a] * weight[b])
        if score >= floor:
            best[a].append((score, b))
            best[b].append((score, a))
    pairs: dict[tuple[int, int], float] = {}
    for a, found in best.items():
        for score, b in sorted(found, reverse=True)[:per_note]:
            pairs[(min(a, b), max(a, b))] = score
    return [(a, b, s) for (a, b), s in pairs.items()]


# --- the whole graph ----------------------------------------------------------------------------------------------
@dataclass
class DeepPart:
    """What deep memory adds: its entities (name, mentions), co-occurrences (name, name, count) and observations."""
    entities: list[tuple[str, int]] = field(default_factory=list)
    together: list[tuple[str, str, int]] = field(default_factory=list)
    facts: list[Any] = field(default_factory=list)           # deep.DeepFact


def build(items: list[MemoryItem], *, deep: DeepPart | None = None,
          vectors: Callable[[list[MemoryItem]], dict[int, list[float]]] | None = None,
          related_per_note: int = 2) -> Graph:
    deep = deep or DeepPart()
    g = Graph()
    deep_names = [name for name, _n in deep.entities]
    for fact in deep.facts:
        deep_names.extend(getattr(fact, "entities", []) or [])
    pages = pages_cached(items, deep_names)
    mention_counts = {page_key(name): count for name, count in deep.entities}
    for item in items:
        g.nodes[f"{NOTE_PREFIX}{item.id}"] = Node(
            f"{NOTE_PREFIX}{item.id}", "note", plain(item.text), item.kind, item.text, item.id,
            {"source": item.source, "updated": item.updated, "uses": item.uses})
    for k, name in pages.names.items():
        own = bool(pages.notes_of(k))          # a page of the notes; else only deep memory knows it
        g.nodes[f"{PAGE_PREFIX}{k}"] = Node(
            f"{PAGE_PREFIX}{k}", "page", name, "page" if own else "deep",
            meta={"links": len(pages.linked.get(k, ())), "mentions": len(pages.mentioned.get(k, ())),
                  "deep_mentions": mention_counts.get(k, 0)})
    for k, ids in pages.linked.items():
        for i in ids:
            g.edges.append(Edge(f"{NOTE_PREFIX}{i}", f"{PAGE_PREFIX}{k}", "link", 1.0))
    for k, ids in pages.mentioned.items():
        for i in ids:
            g.edges.append(Edge(f"{NOTE_PREFIX}{i}", f"{PAGE_PREFIX}{k}", "mention", 0.6))
    for item in items:
        for tag in tags(item.text):
            tid = f"{TAG_PREFIX}{tag}"
            if tid not in g.nodes:
                g.nodes[tid] = Node(tid, "tag", "#" + tag, "tag")
            g.edges.append(Edge(f"{NOTE_PREFIX}{item.id}", tid, "tag", 0.8))
    # related notes: by meaning when vectors are known for most notes, else by shared rare words
    known = vectors(items) if vectors is not None else {}
    with_vectors = [i for i in items if i.id in known]
    if items and len(with_vectors) >= max(2, int(len(items) * 0.6)):
        pairs = related_by_vectors([i.id for i in with_vectors], [known[i.id] for i in with_vectors],
                                   related_per_note)
    else:
        pairs = related_by_words(items, related_per_note)
    linked_pairs = {(e.source, e.target) for e in g.edges}
    for a, b, score in pairs:
        if (f"{NOTE_PREFIX}{a}", f"{NOTE_PREFIX}{b}") not in linked_pairs:
            g.edges.append(Edge(f"{NOTE_PREFIX}{a}", f"{NOTE_PREFIX}{b}", "related", score))
    # deep memory: pages appearing together in conversations, and its observations about them
    for a, b, count in deep.together:
        ka, kb = page_key(a), page_key(b)
        if ka != kb and f"{PAGE_PREFIX}{ka}" in g.nodes and f"{PAGE_PREFIX}{kb}" in g.nodes:
            g.edges.append(Edge(f"{PAGE_PREFIX}{ka}", f"{PAGE_PREFIX}{kb}", "cooccur", float(count)))
    for n, fact in enumerate(deep.facts):
        did = f"{DEEP_PREFIX}{n}"
        date = getattr(fact, "date", None)
        g.nodes[did] = Node(did, "deep", fact.text, "deep", fact.text,
                            meta={"date": date.isoformat() if date else "", "type": getattr(fact, "type", "")})
        for name in dict.fromkeys(getattr(fact, "entities", []) or []):
            pid = f"{PAGE_PREFIX}{page_key(name)}"
            if pid in g.nodes:
                g.edges.append(Edge(did, pid, "deep", 0.7))
    degree: Counter[str] = Counter()
    for e in g.edges:
        degree[e.source] += 1
        degree[e.target] += 1
    for node_id, node in g.nodes.items():
        node.meta["degree"] = degree.get(node_id, 0)
    return g
