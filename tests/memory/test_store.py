import datetime as dt
import json

import pytest

from dictator.memory.store import (
    CARD_LIMIT,
    MAX_ITEMS,
    MAX_TURNS,
    MemoryError_,
    UserMemory,
    keywords,
    normalized,
    problem,
    recall_query,
    without_harness_notes,
)


class Clock:
    def __init__(self) -> None:
        self.now = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.now

    def tick(self, **kw) -> None:
        self.now += dt.timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def memory(tmp_path, clock):
    return UserMemory(tmp_path / "memory.json", now=clock)


def test_text_helpers():
    assert normalized("Anna's  sister, LIVES in Berlin!") == "anna s sister lives in berlin"
    assert "the" not in keywords("the trip to Samarkand") and "samarkand" in keywords("the trip to Samarkand")
    assert problem("") == "text is required"
    assert "card" in problem("my card 4111 1111 1111 1111")
    assert problem("x" * 501).startswith("keep one memory")
    assert problem("call at 12-30 tomorrow") is None


def test_recall_query_uses_own_words_and_caps_length():
    assert recall_query("[You are in chat X] hi") == "hi You are in chat X"
    long = "word " * 100
    q = recall_query(long)
    assert len(q) <= 245 and " … " in q
    assert recall_query("what did we decide about the trip [quoted: Lisbon hotel booking]").startswith("what did we")


def test_without_harness_notes():
    assert without_harness_notes("[Agent Harness: review] text") == ""
    assert without_harness_notes("[You are in Telegram]\n[The user is busy]\nreal question") == "real question"


def test_remember_dedupes_and_updates(memory, clock):
    a = memory.remember("Prefers answers in Uzbek", "preference", "chat")
    clock.tick(minutes=1)
    b = memory.remember("prefers answers in uzbek!", "preference")
    assert a.id == b.id and len(memory.items) == 1
    c = memory.remember("Prefers answers in Uzbek and short", "preference")
    assert c.id == a.id and memory.items[0].text.endswith("short")
    with pytest.raises(MemoryError_):
        memory.remember("code 123456789012")


def test_eviction_keeps_profile(memory, clock):
    memory.remember("Name is Sarvar", "profile")
    for i in range(MAX_ITEMS):
        clock.tick(seconds=1)
        memory.remember(f"fact number {i} about things {i * 7}", "fact")
    assert len(memory.items) == MAX_ITEMS
    assert any(i.kind == "profile" for i in memory.items)
    assert not any(i.text.startswith("fact number 0 ") for i in memory.items)


def test_persistence_and_ids_never_reused(tmp_path, clock):
    m = UserMemory(tmp_path / "memory.json", now=clock)
    first = m.remember("Lives in Tashkent", "profile")
    m.forget(first.id)
    second = m.remember("Works at an auction company", "project")
    assert second.id == first.id + 1
    data = json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))
    assert data["nextId"] == second.id + 1 and data["items"][0]["kind"] == "project"
    again = UserMemory(tmp_path / "memory.json", now=clock)
    assert [i.text for i in again.items] == ["Works at an auction company"]


def test_card_orders_by_kind_and_fits_limit(memory, clock):
    memory.remember("Likes tea", "preference")
    memory.remember("Name is Sarvar", "profile")
    for i in range(80):
        memory.remember(f"Long project description number {i} with plenty of words to fill", "project")
    card = memory.card()
    assert card.splitlines()[0] == "- [profile] Name is Sarvar"
    assert card.splitlines()[1] == "- [preference] Likes tea"
    assert len(card.encode()) <= CARD_LIMIT


async def test_record_trims_and_caps(memory):
    assert memory.record("c1", "[Agent Harness: x] hi", "r") is None
    turn = memory.record("c1", "[You are in chat]\nquestion " + "q" * 3000, "a" * 3000)
    assert len(turn.user) == 2000 and turn.user.startswith("question")
    for i in range(MAX_TURNS + 5):
        memory.record("c1", f"msg {i}", "ok")
    assert len(memory.turns) == MAX_TURNS
    memory.flush()


async def test_keyword_search_counts_uses(memory):
    memory.remember("Anna is their sister and lives in Berlin", "person")
    memory.remember("Prefers green tea in the morning", "preference")
    found = await memory.search("where does Anna live?")
    assert [i.text for i in found][:1] == ["Anna is their sister and lives in Berlin"]
    assert memory.items[0].uses == 1
    assert len(await memory.search("")) == 2


async def test_context_keyword_lines_once_per_chat(memory):
    memory.remember("Samarkand trip is planned for May with Anna", "project")
    note = await memory.context("What about the Samarkand trip planning?", "chat-1")
    assert note and "Samarkand trip" in note and note.startswith("[Possibly related")
    assert await memory.context("And the Samarkand trip planning again?", "chat-1") is None
    assert await memory.context("Samarkand trip planning details?", "chat-2") is not None
    assert await memory.context("short", "chat-3") is None
    assert await memory.context("/loop 5m check samarkand trip", "chat-3") is None


async def test_context_at_most_three_lines(memory):
    for i in range(6):
        memory.remember(f"Deployment pipeline note {i} about kubernetes clusters", "project")
    lines = await memory.context_lines("tell me about the kubernetes deployment pipeline", "c")
    assert 1 <= len(lines) <= 3


async def test_late_deep_recall_is_kept_for_the_follow_up(memory):
    import asyncio

    async def slow_deep(query):
        await asyncio.sleep(0.05)
        return ["- (2026-11-01) The user booked a hotel in Lisbon"]
    first = await memory.context_lines("anything about my hotel booking plans?", "c", deep=slow_deep, deep_wait=0.0)
    assert first == []
    await asyncio.sleep(0.1)
    later = await memory.context_lines("and which one was it?", "c", deep=slow_deep, deep_wait=0.0)
    assert later == ["- (2026-11-01) The user booked a hotel in Lisbon"]


def test_reflection(memory, clock):
    memory.remember("Old fact to drop", "fact")
    assert not memory.due_for_reflection
    for i in range(6):
        memory.record("c", f"I started learning Python lesson {i}", "nice")
    assert memory.due_for_reflection
    prompt = memory.reflection_prompt()
    assert "#1 [fact] Old fact to drop" in prompt and "learning Python lesson 5" in prompt
    ops = ('Here you go: [{"op":"add","kind":"routine","text":"Learns Python every day"},'
           '{"op":"remove","id":1},{"op":"update","id":99,"text":"x"},{"op":"bogus"}]')
    assert memory.apply_reflection(ops) == 2
    assert [i.text for i in memory.items] == ["Learns Python every day"]
    assert memory.items[0].source == "daily review"
    assert not memory.due_for_reflection
    assert memory.apply_reflection("no json") == 0
