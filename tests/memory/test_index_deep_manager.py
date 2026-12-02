import asyncio
import json

import httpx
import pytest

import dictator.memory as memory_pkg
from dictator.memory.deep import DeepMemory, conversation_items, fact_item, facts_from, retains
from dictator.memory.index import MemoryIndex, cosine, key, prefixes, resolve_model
from dictator.memory.store import UserMemory


def test_model_resolution_and_prefixes():
    assert resolve_model("", "openrouter") == "nvidia/nemotron-3.5-embed-8b:free"
    assert resolve_model("off", "openai") is None
    assert resolve_model("", "custom") is None
    assert resolve_model("my-model", "custom") == "my-model"
    assert prefixes("nomic-embed-text") == ("search_query: ", "search_document: ")
    assert prefixes("nvidia/nemotron-3.5-embed-8b:free") == ("query: ", "passage: ")
    assert prefixes("Qwen/qwen3-embedding-8b")[0].startswith("Instruct:")
    assert len(key("x")) == 24
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0) and cosine([1], [1, 2]) == 0.0


async def test_index_semantic_context_and_persistence(tmp_path, harness):
    llm = harness.components["llm"]
    index = MemoryIndex(tmp_path / "v.json", llm=lambda: llm, model="text-embedding-3-small")
    store = UserMemory(tmp_path / "m.json")
    store.index = index
    store.remember("Their dog Rex is a golden retriever", "fact")
    store.remember("Works as a product manager at an auction company", "profile")
    await index.wait_for_warm_up()
    lines = await store.context_lines("how old is my golden retriever Rex now?", "c")
    assert lines and "Rex" in lines[0]
    index.flush()
    saved = json.loads((tmp_path / "v.json").read_text())
    assert saved["model"] == "text-embedding-3-small" and len(saved["vectors"]) >= 2
    reloaded = MemoryIndex(tmp_path / "v.json", llm=lambda: llm, model="text-embedding-3-small")
    assert reloaded.count == index.count
    reloaded.set_model("other-model")
    assert reloaded.count == 0


async def test_index_failure_falls_back_to_keywords(tmp_path, harness):
    llm = harness.components["llm"]
    llm.fail_embeddings = True
    logged = []
    index = MemoryIndex(None, llm=lambda: llm, model="m", log=logged.append)
    store = UserMemory(None)
    store.index = index
    store.remember("Samarkand trip is planned for May", "project")
    assert await index.similarities("trip", ["a"]) is None
    assert index.cooling_down and len(logged) == 1
    calls = len(llm.embed_calls)
    lines = await store.context_lines("tell me about the Samarkand trip plans", "c")
    assert lines and "Samarkand" in lines[0]
    assert len(llm.embed_calls) == calls  # cooling down: no new embedding calls


def test_deep_helpers():
    assert not retains("-777771234") and not retains("memory-review-1") and retains("local-1")
    first = {"text": "Lives in Tashkent", "type": "world", "occurred_start": "2026-11-02T10:00:00Z",
             "scores": {"reranker": 0.4}, "entities": [{"canonical_name": "Tashkent"}]}
    facts = facts_from({"results": [first, {"text": "  "}]})
    assert len(facts) == 1 and facts[0].date.isoformat() == "2026-11-02" and facts[0].entities == ["Tashkent"]
    store = UserMemory(None)
    item = store.remember("Likes plov", "preference")
    assert fact_item(item)["document_id"] == f"fact-{item.id}" and fact_item(item)["update_mode"] == "replace"
    for i in range(3):
        store.record("chat1", f"question {i}", "answer")
    items = conversation_items(store.turns, lambda s: s.replace("question", "q"))
    assert len(items) == 1 and items[0]["document_id"].startswith("chat-chat1-") and "q 0" in items[0]["content"]


class Hindsight:
    """A tiny fake Hindsight API for httpx.MockTransport."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict]] = []
        self.bank = False
        self.delay = 0.0

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.requests.append((request.method, request.url.path, body))
        path = request.url.path
        if self.delay:
            await asyncio.sleep(self.delay)
        if path.endswith("/telegram-user") and request.method == "PUT":
            self.bank = True
            return httpx.Response(200, json={"ok": True})
        if not self.bank:
            return httpx.Response(404, json={"detail": "no bank"})
        if path.endswith("/memories/recall"):
            return httpx.Response(200, json={"results": [{"text": "The user plans a trip to Samarkand",
                                                          "mentioned_at": "2026-11-20", "scores": {"final": 0.6}},
                                                         {"text": "Unrelated low", "scores": {"final": 0.01}}]})
        if path.endswith("/reflect"):
            return httpx.Response(200, json={"text": "They travel in spring."})
        if path.endswith("/stats"):
            return httpx.Response(200, json={"nodes_by_fact_type": {"world": 3, "experience": 1},
                                             "total_documents": 2})
        return httpx.Response(200, json={"operations": []})


async def test_deep_inactive_without_endpoint(tmp_path):
    deep = DeepMemory(tmp_path / "d.json", endpoint=lambda: None)
    assert not deep.active and not deep.configured
    assert await deep.context_lines("a long enough question here") == []
    status = await deep.status(UserMemory(None))
    assert status["configured"] is False and status["running"] is False


async def test_deep_sync_recall_and_rebuild(tmp_path):
    api = Hindsight()
    deep = DeepMemory(tmp_path / "d.json", endpoint=lambda: "http://hindsight", transport=httpx.MockTransport(api))
    store = UserMemory(None)
    store.remember("Lives in Tashkent", "profile")
    for i in range(4):
        store.record("local-1", f"message number {i}", "reply")
    assert await deep.sync(store) is True
    retained = [b for m, p, b in api.requests if m == "POST" and p.endswith("/memories")]
    contents = [i["document_id"] for b in retained for i in b["items"]]
    assert any(d.startswith("chat-local-1-") for d in contents) and "fact-1" in contents
    assert deep.state.bankReady and deep.state.turnsThrough is not None
    api.requests.clear()
    assert await deep.sync(store) is False  # nothing new
    store.forget(1)
    assert await deep.sync(store) is True
    assert any(m == "DELETE" and p.endswith("/documents/fact-1") for m, p, _ in api.requests)
    lines = await deep.context_lines("what about my Samarkand trip?")
    assert lines == ["- (2026-11-20) The user plans a trip to Samarkand"]
    assert await deep.reflect("when do I travel?") == "They travel in spring."
    # the bank disappears (container reset): the next sync rebuilds it from the host memory
    api.bank = False
    deep._checked_bank = False
    store.record("local-1", "after reset", "ok")
    await deep.sync(store, force=True)
    assert api.bank and any(m == "PUT" for m, _p, _b in api.requests)


async def test_deep_pauses_after_failures(tmp_path):
    deep = DeepMemory(tmp_path / "d.json", endpoint=lambda: "http://x",
                      transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom")))
    deep.state.bankReady = True
    for _ in range(3):
        assert await deep.context_lines("question that is long enough") == []
    assert deep.recall_paused_until is not None


async def test_manager_provider_contract(harness):
    manager = memory_pkg.install(harness)
    assert harness.components["memory"] is manager
    assert manager.card() == ""
    manager.remember("Name is Sarvar", "profile")
    assert manager.card() == "- [profile] Name is Sarvar"
    assert manager.card_note().startswith("[What you remember about the user")
    manager.remember("Planning a Samarkand trip in May", "project")
    ctx = await manager.context("local-1", "any news about the Samarkand trip?", deadline=1.5)
    assert "Samarkand" in ctx and not ctx.startswith("[")
    await manager.record_turn("local-1", "hello there, how are you?", "fine")
    assert manager.store.turns[-1].user == "hello there, how are you?"
    assert manager.settings()["items"] == 2


async def test_manager_context_respects_deadline_with_slow_deep(harness, tmp_path):
    api = Hindsight()
    api.bank = True
    api.delay = 1.0
    harness.components["deep_memory_url"] = "http://hindsight"
    manager = memory_pkg.MemoryManager(harness)
    manager.deep._transport = httpx.MockTransport(api)
    manager.deep.state.bankReady = True
    manager.remember("Planning a Samarkand trip in May", "project")
    loop = asyncio.get_running_loop()
    started = loop.time()
    ctx = await manager.context("local-1", "news about the Samarkand trip?", deadline=0.3)
    assert loop.time() - started < 0.6
    assert "Samarkand" in ctx


async def test_manager_review_runs_detached_turn(harness):
    manager = memory_pkg.MemoryManager(harness)
    harness.turns.reply = lambda key, text: '[{"op":"add","kind":"routine","text":"Runs every morning"}]'
    assert await manager.review() == 1
    key, text, _chat = harness.turns.detached[-1]
    assert key.startswith("memory-review-") and "daily memory review" in text
    assert manager.list()[0]["text"] == "Runs every morning"
    await manager.clear(deep=False)
    assert manager.list() == []
