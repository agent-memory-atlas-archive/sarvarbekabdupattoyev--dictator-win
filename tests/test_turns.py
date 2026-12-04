"""Turn pipeline against a fake Hermes API server (SSE)."""
import asyncio
import json

import pytest
from aiohttp import web

from dictator.agent.link import HermesLink, parse_sse
from dictator.api.turns import Turns
from dictator.core.harness import Harness
from dictator.core.paths import Paths


def sse(event=None, data=None):
    out = ""
    if event:
        out += f"event: {event}\n"
    out += f"data: {data if isinstance(data, str) else json.dumps(data)}\n\n"
    return out.encode()


class FakeHermes:
    def __init__(self):
        self.requests = []
        self.sessions = {}
        self.stopped = set()
        self.reply = "Salom!"

    async def chat(self, request):
        assert request.headers["Authorization"] == "Bearer k" * 1
        body = await request.json()
        sid = request.headers.get("X-Hermes-Session-Id")
        self.requests.append({"headers": dict(request.headers), "body": body})
        if sid == "gone":
            return web.Response(status=404)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream",
                                           "X-Hermes-Session-Id": sid or "s-new"})
        await resp.prepare(request)
        await resp.write(sse("hermes.tool.progress", {"toolCallId": "c1", "status": "running", "tool": "terminal",
                                                      "emoji": "💻", "label": "ls"}))
        for part in [self.reply[:3], self.reply[3:]]:
            await resp.write(sse(data={"id": "chatcmpl-1", "choices": [{"delta": {"content": part}}]}))
            if "chatcmpl-1" in self.stopped:
                break
            await asyncio.sleep(0.05)
        await resp.write(sse(data="[DONE]"))
        return resp

    async def stop(self, request):
        self.stopped.add(request.match_info["rid"])
        return web.json_response({"ok": True})

    async def health(self, request):
        return web.json_response({"status": "ok"})


@pytest.fixture
async def setup(tmp_path, aiohttp_server, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    fake = FakeHermes()
    app = web.Application()
    app.router.add_post("/v1/chat/completions", fake.chat)
    app.router.add_post("/v1/runs/{rid}/stop", fake.stop)
    app.router.add_get("/health", fake.health)
    server = await aiohttp_server(app)
    h = Harness(Paths(tmp_path))
    link = HermesLink(lambda: (str(server.make_url("")), "k"))
    turns = Turns(h, link)
    h.turns = turns
    yield h, turns, fake
    await link.aclose()


async def collect(it):
    return [x async for x in it]


async def test_turn_streams_and_stores_session(setup):
    h, turns, fake = setup
    lines = await collect(turns.message("local-1", "salom"))
    assert lines[0]["turn"]
    assert {"started": True} in lines
    assert any(x.get("progress", {}).get("tool") == "terminal" for x in lines)
    assert "".join(x["delta"] for x in lines if "delta" in x) == "Salom!"
    assert lines[-1] == {"reply": "Salom!"}
    assert turns.sessions.get("telegram-chat-local-1") == fake.requests[0]["headers"]["X-Hermes-Session-Id"]
    assert [m["role"] for m in turns.history.messages("local-1")] == ["user", "assistant"]
    hdr = fake.requests[0]["headers"]
    assert hdr["X-Hermes-Session-Key"] == "telegram-chat-local-1"


async def test_second_turn_reuses_session_and_seeds_only_first(setup):
    h, turns, fake = setup
    await collect(turns.message("c", "birinchi"))
    await collect(turns.message("c", "ikkinchi"))
    first, second = (r["body"]["messages"][0]["content"] for r in fake.requests)
    assert second == "ikkinchi"
    assert fake.requests[1]["headers"]["X-Hermes-Session-Id"] == fake.requests[0]["headers"]["X-Hermes-Session-Id"]


async def test_memory_card_and_context_injected(setup):
    h, turns, fake = setup

    class Mem:
        def card(self):
            return "Ismi Jasur."

        async def context(self, chat, text, *, deadline=1.5):
            return "- yoqtiradi: choy"

        recorded = []

        async def record_turn(self, chat, user_text, reply):
            self.recorded.append((chat, reply))

    mem = Mem()
    h.components["memory"] = mem
    await collect(turns.message("c", "nima ichay?"))
    prompt = fake.requests[0]["body"]["messages"][0]["content"]
    assert "Ismi Jasur." in prompt and "choy" in prompt and prompt.endswith("nima ichay?")
    assert mem.recorded == [("c", "Salom!")]


async def test_session_gone_is_retried_fresh(setup):
    h, turns, fake = setup
    turns.sessions.set("telegram-chat-c", "gone")
    lines = await collect(turns.message("c", "hi"))
    assert lines[-1] == {"reply": "Salom!"}
    assert turns.sessions.get("telegram-chat-c") != "gone"


async def test_commands_and_handlers(setup):
    h, turns, fake = setup

    async def handler(harness, text, chat):
        return {"handled": True, "reply": "eslab qoldim"} if text.startswith("/remember") else None

    h.command_handlers.append(handler)
    lines = await collect(turns.message("c", "/remember choy"))
    assert lines[-1] == {"reply": "eslab qoldim", "direct": True}
    assert not fake.requests
    assert (await turns.command("/unknown"))["handled"] is False


async def test_fast_path_answers_without_agent(setup):
    h, turns, fake = setup

    async def fast(harness, chat, text):
        return {"reply": "3 ta o'qilmagan", "direct": True} if "o'qilmagan" in text else None

    h.components["fast_path"] = fast
    lines = await collect(turns.message("c", "nechta o'qilmagan bor?"))
    assert lines[-1]["reply"] == "3 ta o'qilmagan" and not fake.requests


async def test_cancel_stops_run(setup):
    h, turns, fake = setup
    fake.reply = "a" * 3 + "b" * 3
    agen = turns.message("c", "uzun ish")
    lines = []
    async for line in agen:
        lines.append(line)
        if "delta" in line:
            assert await turns.cancel("c")
    assert lines[-1]["stopped"] is True


async def test_files_become_uploads(setup):
    h, turns, fake = setup
    await collect(turns.message("c", "qara", files=[{"name": "a.txt", "mime_type": "text/plain", "data": b"hello"}]))
    prompt = fake.requests[0]["body"]["messages"][0]["content"]
    uid = prompt.split("id ")[-1].strip()
    assert turns.uploads.get(uid).data == b"hello"


async def test_run_detached(setup):
    h, turns, fake = setup
    assert await turns.run_detached("background-task-1", "ish") == "Salom!"
    assert turns.history.messages("background-task-1") == []


def test_parse_sse_variants():
    assert parse_sse(["data: [DONE]"]).type == "done"
    assert parse_sse(["event: hermes.status", 'data: {"text": "retrying", "kind": "retry"}']).text == "retrying"
    assert parse_sse(['data: {"error": {"message": "boom"}}']).text == "boom"
    assert parse_sse(["event: other", "data: {}"]) is None
    assert parse_sse([": keepalive"]) is None


async def test_plugin_command_prompt_goes_to_agent(setup):
    h, turns, fake = setup

    async def plugin(harness, text, chat):
        return {"handled": False, "prompt": "Summarise my unread chats"} if text.startswith("/brief") else None

    h.command_handlers.append(plugin)
    lines = await collect(turns.message("c", "/brief"))
    assert lines[-1] == {"reply": "Salom!"}
    assert fake.requests[0]["body"]["messages"][0]["content"].endswith("Summarise my unread chats")


async def test_a_chat_runs_on_its_own_model(setup):
    h, turns, fake = setup
    h.config_store.set(provider="openrouter", model="anthropic/claude-sonnet-5.5")
    h.chat_settings.set_model("local-2", "openai/gpt-5.5", "openrouter")
    await collect(turns.message("local-2", "salom"))
    await collect(turns.message("local-1", "salom"))
    own, default = (r["body"] for r in fake.requests)
    assert own["model"] == "openai/gpt-5.5" and own["provider"] == "custom"
    assert default["model"] == "hermes-agent" and "provider" not in default
    # picked for another provider: the default model, never an id the provider doesn't know
    h.config_store.set(provider="anthropic")
    await collect(turns.message("local-2", "salom"))
    assert fake.requests[-1]["body"]["model"] == "hermes-agent"


async def test_model_command_picks_shows_and_resets(setup):
    h, turns, fake = setup
    h.config_store.set(provider="openrouter", model="anthropic/claude-sonnet-5.5")

    class Proxy:
        async def model_catalog(self, provider, base_url="", key=None, refresh=False):
            return {"source": "live", "models": [{"id": "openai/gpt-5.5"}, {"id": "openai/gpt-5.5-mini"},
                                                 {"id": "google/gemini-3-pro"}]}

    h.components["proxy"] = Proxy()
    assert "standart" in (await turns.command("/model", "local-1"))["reply"]
    reply = (await turns.command("/model gemini", "local-1"))["reply"]
    assert "google/gemini-3-pro" in reply
    assert h.chat_settings.model_for("local-1", "openrouter") == "google/gemini-3-pro"
    assert "Bir nechta" in (await turns.command("/model gpt", "local-1"))["reply"]
    assert "topilmadi" in (await turns.command("/model llama", "local-1"))["reply"]
    assert h.chat_settings.model_for("local-1", "openrouter") == "google/gemini-3-pro"
    await turns.command("/model default", "local-1")
    assert h.chat_settings.model_for("local-1", "openrouter") == ""
    assert h.chat_settings.model_for("local-2", "openrouter") == ""
