"""The memory as linked notes: [[links]], #tags, mentions (with Uzbek suffixes), related notes, deep memory's part,
link-following recall and the manager's graph/page/activity API."""
from __future__ import annotations

import datetime as dt

import pytest

from dictator import memory as memory_pkg
from dictator.memory import graph as g
from dictator.memory.deep import DeepFact, facts_from
from dictator.memory.store import MemoryItem, UserMemory


@pytest.fixture
def memory(tmp_path):
    return UserMemory(tmp_path / "memory.json")


@pytest.fixture
def manager(harness):
    harness.components.pop("llm", None)             # words only: the test doesn't depend on fake embeddings
    return memory_pkg.install(harness)


def item(i: int, text: str, kind: str = "fact", day: int = 1) -> MemoryItem:
    stamp = f"2026-11-{day:02d}T10:00:00Z"
    return MemoryItem(id=i, text=text, kind=kind, created=stamp, updated=stamp)


def test_links_tags_and_plain_text():
    text = "[[Anna]] is their sister, lives in [[Berlin|the capital]] #family #berlin-trip; [[anna]] again"
    assert g.links(text) == ["Anna", "Berlin"]
    assert g.tags(text) == ["family", "berlin-trip"]
    assert g.plain(text).startswith("Anna is their sister, lives in the capital")
    assert g.tags("price #1, url http://x.org/#frag, [[Page#Head]] and #ok") == ["ok"]


def test_mentions_follow_uzbek_suffixes_but_not_other_words():
    assert g.mentions(["anna"], "annaning ukasi toshkentda".split())
    assert g.mentions(["anna", "karimova"], "with anna karimova today".split())
    assert not g.mentions(["anna"], "annabellerina came".split())
    assert not g.mentions(["ali"], "alisher came".split())          # short names match whole words only
    assert not g.mentions(["the"], "the user".split())               # names of stop words never match
    assert g.mentions(["olim"], "olimga aytdim".split())
    assert g.mentions(["anna"], "annalarimizning uyi".split())       # up to three endings in a row
    assert not g.mentions(["olim"], "olimjon keldi".split())         # another name, not an ending
    assert not g.mentions(["aziz"], "azizbek keldi".split())
    assert not g.mentions(["project1"], "project12 done".split())
    assert g.mentions(["ali"], "alining kitobi".split())             # a short name takes real endings
    assert not g.mentions(["ali"], "alim keldi".split())             # but no one-letter ones
    assert g.mentions(["анна"], "с анной".split())                   # Russian case endings for Cyrillic names
    assert not g.mentions(["анна"], "аннабелла".split())


def test_link_mention_keeps_the_suffix_and_spelling():
    assert g.link_mention("Annaning ukasi bor", "Anna") == "[[Anna]]ning ukasi bor"
    assert g.link_mention("met anna yesterday", "Anna") == "met [[Anna|anna]] yesterday"
    assert g.link_mention("[[Anna]] and Anna", "Anna") == "[[Anna]] and [[Anna]]"
    assert g.link_mention("nothing here", "Anna") is None
    assert g.link_mention("Annabellerina", "Anna") is None
    assert g.link_mention("Olimjon keldi", "Olim") is None
    assert g.link_mention("Olimga aytdim", "Olim") == "[[Olim]]ga aytdim"
    assert g.link_mention("Anna [[Karimova]] called", "Anna Karimova") is None     # never a link inside a link
    assert g.link_mention("[[Anna Karimova]] called", "Anna") is None
    assert g.link_mention("говорил с Анной вчера", "Анна") == "говорил с [[Анна|Анной]] вчера"
    assert g.link_mention("Ивану позвонил", "Иван") == "[[Иван]]у позвонил"
    assert g.link_mention("Anna Karimovaning uyi", "Anna Karimova") == "[[Anna Karimova]]ning uyi"


def test_names_take_only_grammatical_endings_not_other_words():
    for name, word in (("sam", "samsung"), ("max", "maxim"), ("mark", "markus"), ("tim", "timing"),
                       ("den", "denim"), ("max", "maximning"), ("will", "willing"), ("aziz", "aziza"),
                       ("иван", "иванов"), ("иван", "иванова"), ("иван", "иванович"), ("петр", "петров"),
                       ("олим", "олимжон")):
        assert not g.mentions([name], [word]), (name, word)
    for name, word in (("anna", "annaning"), ("anna", "annalar"), ("anna", "annanikida"), ("anna", "annachi"),
                       ("toshkent", "toshkentdagilar"), ("sam", "samni"), ("иван", "ивана"),
                       ("иван", "иваном"), ("игорь", "игорем"), ("андрей", "андрея"), ("анна", "аннанинг"),
                       ("олим", "олимга"), ("иванов", "ивановым"), ("иванов", "иванову")):
        assert g.mentions([name], [word]), (name, word)
    assert g.mentions(["sam"], "sam s phone".split())                 # English 's is a word of its own


def test_link_mention_leaves_other_words_alone():
    assert g.link_mention("Bought a Samsung phone", "Sam") is None
    assert g.link_mention("Maxim called", "Max") is None
    assert g.link_mention("Markus called", "Mark") is None
    assert g.link_mention("bad timing", "Tim") is None
    assert g.link_mention("Иванов позвонил", "Иван") is None
    assert g.link_mention("Sam's phone broke", "Sam") == "[[Sam]]'s phone broke"
    assert g.link_mention("Samni ko'rdim", "Sam") == "[[Sam]]ni ko'rdim"


def test_text_inside_a_link_is_not_a_mention_and_pages_are_cached():
    items = [item(1, "[[Anna Karimova]] visited"), item(2, "[[Anna]] is their sister", day=2)]
    pages = g.pages_cached(items)
    assert 1 not in pages.mentioned.get("anna", set())
    assert g.pages_cached(list(items)) is pages                         # same notes: the same answer, no rebuild
    changed = [item(1, "Anna visited"), items[1]]
    assert 1 in g.pages_cached(changed).mentioned["anna"]


def test_pages_backlinks_and_mentions():
    items = [item(1, "[[Anna]] is their sister"), item(2, "Annaning tug'ilgan kuni 3-mart", day=2),
             item(3, "Works on [[Dictator]] with [[Anna]]", day=3), item(4, "Likes green tea")]
    pages = g.pages_of(items)
    assert pages.names == {"anna": "Anna", "dictator": "Dictator"}
    assert pages.linked["anna"] == {1, 3}
    assert pages.mentioned["anna"] == {2}
    assert pages.by_note[3] == {"anna", "dictator"}
    view = g.page_view(items, "anna", pages)
    assert [n["id"] for n in view["links"]] == [3, 1] and [n["id"] for n in view["mentions"]] == [2]
    assert view["with"] == ["Dictator"]
    assert g.page_view(items, "nobody") is None


def test_linked_items_follow_shared_pages():
    items = [item(1, "[[Anna]] is their sister"), item(2, "[[Anna]] lives in [[Berlin]]", day=2),
             item(3, "Flies to [[Berlin]] in May", day=3), item(4, "Likes green tea")]
    found = g.linked_items(items, [1], 3)
    assert [(i.id, via) for i, via in found][0] == (2, "Anna")
    assert 4 not in [i.id for i, _ in found]


def test_build_graph_with_related_tags_and_deep_part():
    items = [item(1, "[[Anna]] is their sister #family", "person"), item(2, "Anna likes hiking in mountains"),
             item(3, "Hiking in the mountains every summer", "routine"), item(4, "Prefers short answers")]
    deep = g.DeepPart(entities=[("Anna", 9), ("Berlin", 4), ("user", 50)], together=[("Anna", "Berlin", 3)],
                      facts=[DeepFact("Anna moved to Berlin", entities=["Anna", "Berlin"], date=dt.date(2026, 5, 1))])
    built = g.build(items, deep=deep)
    data = built.json()
    ids = {n["id"] for n in data["nodes"]}
    assert {"n:1", "n:2", "n:3", "n:4", "p:anna", "p:berlin", "t:family", "d:0"} <= ids
    assert "p:user" not in ids                                     # generic deep entities stay out
    kinds = {(e["source"], e["target"], e["type"]) for e in data["edges"]}
    assert ("n:1", "p:anna", "link") in kinds and ("n:2", "p:anna", "mention") in kinds
    assert ("n:1", "t:family", "tag") in kinds
    assert ("p:anna", "p:berlin", "cooccur") in kinds
    assert ("d:0", "p:berlin", "deep") in kinds
    assert any(t == "related" for _s, _t2, t in kinds)            # notes 2 and 3 share rare words
    assert built.nodes["p:berlin"].kind == "deep" and built.nodes["p:anna"].kind == "page"
    assert built.nodes["p:anna"].meta["deep_mentions"] == 9 and built.nodes["p:anna"].meta["degree"] >= 3


def test_related_by_vectors_uses_the_closest_notes():
    pairs = g.related_by_vectors([1, 2, 3], [[1.0, 0.0], [0.99, 0.1], [0.0, 1.0]], per_note=1)
    assert (1, 2) in {(a, b) for a, b, _s in pairs}
    assert all({a, b} != {1, 3} for a, b, _s in pairs)


def test_listed_deep_memories_keep_their_entities():
    facts = facts_from({"results": [{"text": "Anna moved", "entities": "Anna, Berlin"}]})
    assert facts[0].entities == ["Anna", "Berlin"]


async def test_context_follows_links_after_direct_hits(memory):
    memory.remember("[[Jasur]] is their brother, an engineer")
    memory.remember("[[Jasur]] lives in [[Samarqand]] with his family")
    memory.remember("Likes green tea")
    lines = await memory.context_lines("what should I buy my brother engineer?", "local-9")
    assert lines[0].startswith("- #1 ")
    assert any("#2" in line and "linked through [[Jasur]]" in line for line in lines)


async def test_manager_graph_page_link_and_activity(manager):
    manager.remember("[[Anna]] is their sister", "person")
    manager.remember("Anna likes hiking")
    data = await manager.graph()
    assert data["stats"]["notes"] == 2 and data["stats"]["pages"] == 1 and data["deep_included"] is False
    assert manager.graph_local()["stats"] == data["stats"]
    view = await manager.page("[[Anna]]".strip("[]"))
    assert [n["id"] for n in view["mentions"]] == [2]
    linked = manager.link_mention(2, "Anna")
    assert linked.text == "[[Anna]] likes hiking"
    assert manager.linked([1])[0]["via"] == "Anna"
    kinds = [a["kind"] for a in manager.activity()]
    assert "save" in kinds
    await manager.context("local-3", "tell me about my sister anna please")
    recall = next(a for a in manager.activity() if a["kind"] == "recall")
    assert recall["chat"] == "local-3" and isinstance(recall["lines"], list) and recall["ms"] >= 0
    assert manager.recalls["count"] == 1
