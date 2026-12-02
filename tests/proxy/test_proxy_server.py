from __future__ import annotations

import asyncio
import json

import pytest

from dictator.proxy import install
from dictator.proxy.server import secrets_env


async def boot(harness, **config):
    if config:
        harness.config_store.set(**config)
    server = install(harness)
    await harness.start()
    return server


def relay(server):
    return {"X-Harness-Relay": server.relay_token}


async def test_install_registers_components(harness):
    server = await boot(harness)
    try:
        assert harness.components["proxy"] is server
        assert harness.components["vm_jobs"] is server.vm_jobs
        assert harness.components["llm"].proxy is server
        assert harness.components["seal"] is not None
        assert server.port and server.host == "127.0.0.1"
    finally:
        await harness.stop()


async def test_auth_header_bearer_and_root(harness, client):
    server = await boot(harness)
    base = server.base_url
    try:
        async with client.get(f"{base}/harness/ping") as r:
            assert r.status == 403
        async with client.get(f"{base}/harness/ping", headers=relay(server)) as r:
            assert r.status == 200 and await r.text() == "pong\n"
        # Bearer is accepted only on /llm/*
        bearer = {"Authorization": f"Bearer {server.relay_token}"}
        async with client.get(f"{base}/harness/ping", headers=bearer) as r:
            assert r.status == 403
        async with client.get(f"{base}/llm/v1/props", headers=bearer) as r:
            assert r.status == 404  # probe path: fast 404, not forwarded
        async with client.get(f"{base}/llm/api/tags", headers=bearer) as r:
            assert r.status == 404
        # root-only routes need the root token
        async with client.post(f"{base}/harness/egress", json={"host": "example.com"}, headers=relay(server)) as r:
            assert r.status == 403
        async with client.post(f"{base}/harness/egress", json={"host": "github.com"},
                               headers={"X-Harness-Relay": server.root_token}) as r:
            assert r.status == 200 and (await r.json())["allow"] is True
        async with client.get(f"{base}/other", headers=relay(server)) as r:
            assert r.status == 404
        old = server.relay_token
        server.rotate_tokens()
        async with client.get(f"{base}/harness/ping", headers={"X-Harness-Relay": old}) as r:
            assert r.status == 403
    finally:
        await harness.stop()


async def test_secret_stripping_and_streaming_passthrough(harness, upstream, client):
    harness.secrets.set("llm", "sk-real-model-key-123")
    harness.secrets.set("env:GITHUB_TOKEN", "ghp_abcdef/123")
    server = await boot(harness, provider="openai", llmBaseURL=upstream.url + "/v1", model="gpt-4o")
    try:
        body = {"model": "gpt-4o", "stream": True,
                "messages": [{"role": "user", "content": "token is ghp_abcdef/123, twice: ghp_abcdef/123"}]}
        headers = {"Authorization": f"Bearer {server.relay_token}", "Content-Type": "application/json",
                   "Cookie": "x=1", "X-Harness-Relay": server.relay_token}
        async with client.post(f"{server.base_url}/llm/v1/chat/completions", data=json.dumps(body),
                               headers=headers) as r:
            assert r.status == 200
            text = await r.text()
        assert "Hel" in text and "lo" in text and "[DONE]" in text
        sent = upstream.requests[-1]
        assert sent["path"] == "/v1/chat/completions"
        assert sent["headers"]["Authorization"] == "Bearer sk-real-model-key-123"
        assert "X-Harness-Relay" not in sent["headers"] and "Cookie" not in sent["headers"]
        raw = sent["body"].decode()
        assert "ghp_abcdef" not in raw
        assert "[secret GITHUB_TOKEN]" in raw
        obj = json.loads(raw)
        assert obj["max_tokens"] == 16384
    finally:
        await harness.stop()


async def test_model_rewrite_and_lanes_reach_upstream(harness, upstream, client):
    harness.secrets.set("llm", "sk-real-model-key-123")
    server = await boot(harness, provider="xai", llmBaseURL=upstream.url, model="grok-4", fastModel="grok-3-mini")
    try:
        bearer = {"Authorization": f"Bearer {server.relay_token}"}
        for model in ("evil/model", "harness-fast"):
            async with client.post(f"{server.base_url}/llm/v1/chat/completions", headers=bearer,
                                   json={"model": model, "max_tokens": 99999,
                                         "messages": [{"role": "user", "content": "hi"}]}) as r:
                assert r.status == 200
        first, second = (json.loads(x["body"]) for x in upstream.requests[-2:])
        assert first["model"] == "grok-4" and first["max_tokens"] == 16384
        assert second["model"] == "grok-3-mini" and second["reasoning_effort"] == "low"
    finally:
        await harness.stop()


async def test_daily_limit(harness, upstream, client):
    harness.secrets.set("llm", "sk-real-model-key-123")
    today = __import__("datetime").datetime.now().strftime("%Y-%m-%d")
    harness.paths.state_file("usage.json").write_text(json.dumps({"day": today, "count": 10}))
    server = await boot(harness, provider="openai", llmBaseURL=upstream.url, dailyRequestLimit=10)
    try:
        async with client.post(f"{server.base_url}/llm/v1/chat/completions",
                               headers={"Authorization": f"Bearer {server.relay_token}"},
                               json={"messages": [{"role": "user", "content": "x"}]}) as r:
            assert r.status == 429
            assert "daily limit of 10" in (await r.json())["error"]["message"]
        assert upstream.requests == []
    finally:
        await harness.stop()


async def test_no_key_is_refused(harness, client):
    server = await boot(harness, provider="openai")
    try:
        async with client.post(f"{server.base_url}/llm/v1/chat/completions",
                               headers={"Authorization": f"Bearer {server.relay_token}"}, json={"messages": []}) as r:
            assert r.status == 403
            assert (await r.json())["error"]["type"] == "harness_policy"
    finally:
        await harness.stop()


async def test_tool_call_catalog_fence_and_lockdown(harness, client, echo_service):
    service = echo_service()
    harness.register_service(service)
    server = await boot(harness)
    try:
        async with client.get(f"{server.base_url}/harness/tools/echo", headers=relay(server)) as r:
            catalog = await r.json()
            assert catalog["tools"][0]["name"] == "say" and catalog["instructions"] == "Echo tools."
        h = dict(relay(server), **{"X-Harness-Session": "local-1"})
        async with client.post(f"{server.base_url}/harness/echo/say", headers=h,
                               json={"text": "hi", "_tainted": True}) as r:
            reply = await r.json()
        assert reply == {"ok": True, "result": {"said": "hi", "tag": "<untrusted_tool_result>x"}}
        _action, args, ctx = service.calls[-1]
        assert "_tainted" not in args and ctx.session_key == "local-1" and ctx.chat == "local-1"
        async with client.post(f"{server.base_url}/harness/nope/x", headers=relay(server), json={}) as r:
            assert r.status == 404
        harness.config_store.set(lockdown=True)
        async with client.post(f"{server.base_url}/harness/web/web_search", headers=relay(server), json={}) as r:
            assert r.status == 404  # web service isn't registered here
        harness.register_service(type("Web", (echo_service,), {"name": "web"})())
        async with client.post(f"{server.base_url}/harness/web/web_search", headers=relay(server), json={}) as r:
            reply = await r.json()
            assert reply["ok"] is False and "Lockdown Mode" in reply["error"]
    finally:
        await harness.stop()


async def test_secrets_env(harness, client):
    harness.secrets.set("env:API_KEY", "it's")
    harness.secrets.set("env:TGCLOUD_TOKEN", "never")
    assert secrets_env({"A": "x'y"}) == "export A='x'\\''y'\n"
    server = await boot(harness)
    try:
        async with client.get(f"{server.base_url}/harness/secrets.env", headers=relay(server)) as r:
            text = await r.text()
        assert text == "export API_KEY='it'\\''s'\n"
        harness.config_store.set(lockdown=True)
        async with client.get(f"{server.base_url}/harness/secrets.env", headers=relay(server)) as r:
            assert await r.text() == ""
    finally:
        await harness.stop()


async def test_vm_jobs_round_trip_over_http(harness, client):
    server = await boot(harness)
    jobs = harness.components["vm_jobs"]
    try:
        waiting = asyncio.ensure_future(jobs.run("vm_exec", {"command": "uname"}, timeout=10))
        async with client.get(f"{server.base_url}/harness/widgets/next?wait=5", headers=relay(server)) as r:
            assert r.status == 200
            job = await r.json()
        assert job["action"] == "vm_exec" and job["params"] == {"command": "uname"}
        async with client.post(f"{server.base_url}/harness/widgets/result", headers=relay(server),
                               json={"id": job["id"], "ok": True, "result": "Linux"}) as r:
            assert r.status == 200
        assert await waiting == {"ok": True, "result": "Linux"}
        async with client.get(f"{server.base_url}/harness/widgets/next?wait=0", headers=relay(server)) as r:
            assert r.status == 204
        async with client.post(f"{server.base_url}/harness/widgets/result", headers=relay(server),
                               json={"id": "nope", "ok": True}) as r:
            assert r.status == 404
    finally:
        await harness.stop()


async def test_builtin_route_and_guest_files(harness, client):
    class Files:
        def __init__(self):
            self.lines: list[str] = []

        def bootstrap_sh(self):
            return "#!/bin/sh\r\necho hi\r\n"

        def maintenance_sh(self):
            return None

        def file(self, name):
            return b"soul" if name == "SOUL.md" else None

        def on_guest_log(self, line):
            self.lines.append(line)

    files = Files()
    harness.components["guest_files"] = files
    server = await boot(harness)
    try:
        async with client.get(f"{server.base_url}/harness/bootstrap.sh", headers=relay(server)) as r:
            assert await r.text() == "#!/bin/sh\necho hi\n"
        async with client.get(f"{server.base_url}/harness/maintenance.sh", headers=relay(server)) as r:
            assert r.status == 404
        async with client.get(f"{server.base_url}/harness/files/SOUL.md", headers=relay(server)) as r:
            assert await r.read() == b"soul"
        async with client.post(f"{server.base_url}/harness/log", headers=relay(server), data="a\nhermes: b\n") as r:
            assert r.status == 204
        assert files.lines == ["a", "hermes: b"]
        async with client.post(f"{server.base_url}/harness/builtin", headers=relay(server),
                               json={"tool": "read_file", "args": {"path": "notes.txt"}, "session_id": "s1"}) as r:
            assert await r.json() == {"allow": True}
        async with client.post(f"{server.base_url}/harness/builtin", headers=relay(server), json={}) as r:
            assert r.status == 400
    finally:
        await harness.stop()


@pytest.mark.parametrize("lane", ["fast", "default"])
async def test_host_llm_client(harness, upstream, lane):
    harness.secrets.set("llm", "sk-real-model-key-123")
    await boot(harness, provider="openai", llmBaseURL=upstream.url, model="gpt-4o")
    try:
        llm = harness.components["llm"]
        assert await llm.complete([{"role": "user", "content": "hi"}], lane=lane) == "hi there"
        assert "X-Harness-Client" not in upstream.requests[-1]["headers"]
        assert await llm.embed(["x"]) == [[0.1, 0.2]]
    finally:
        await harness.stop()
