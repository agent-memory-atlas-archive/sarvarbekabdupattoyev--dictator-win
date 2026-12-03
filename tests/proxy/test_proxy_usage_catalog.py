"""Model lists and plan usage for the Model page (catalog.py, usage.py, ProxyServer.model_catalog / plan_usage)."""
from __future__ import annotations

import base64
import json
import time

import aiohttp
from aiohttp import web

from dictator.proxy import catalog, install, usage
from dictator.proxy.chatgpt import Credentials
from dictator.proxy.codex import CLIENT_ID, CodexAccount, CodexForwarder


def _jwt(claims: dict) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"e30.{part}.sig"


ACCESS = _jwt({"exp": int(time.time()) + 3600, "https://api.openai.com/auth": {
    "chatgpt_account_id": "acct-1", "chatgpt_plan_type": "plus"}})


# --- usage.py ------------------------------------------------------------------------------------------------------

def test_codex_usage_names_windows_by_length_not_position():
    body = {"plan_type": "pro", "rate_limit": {"allowed": True, "limit_reached": False,
            "primary_window": {"used_percent": 42, "limit_window_seconds": 18000, "reset_after_seconds": 120,
                               "reset_at": 1900000000},
            "secondary_window": {"used_percent": 7, "limit_window_seconds": 604800, "reset_after_seconds": 9,
                                 "reset_at": 1900500000}},
            "credits": {"has_credits": True, "unlimited": False, "balance": "9.99"}}
    u = usage.parse_codex_usage(body)
    assert [(w.key, w.used_percent, w.window_minutes, w.resets_at) for w in u.windows] == [
        ("5h", 42.0, 300, 1900000000.0), ("week", 7.0, 10080, 1900500000.0)]
    assert u.plan == "pro" and u.credits == {"has_credits": True, "unlimited": False, "balance": "9.99"}
    assert not u.limit_reached
    # a weekly-only plan puts its weekly window first
    weekly = usage.parse_codex_usage({"plan_type": "plus", "rate_limit": {"allowed": False, "limit_reached": True,
                                      "primary_window": {"used_percent": 100, "limit_window_seconds": 604800,
                                                         "reset_after_seconds": 5, "reset_at": 5}}})
    assert [w.key for w in weekly.windows] == ["week"] and weekly.limit_reached


def test_codex_usage_extra_limits_and_spend_control():
    body = {"plan_type": "team", "rate_limit": None,
            "additional_rate_limits": [{"limit_name": "GPT-5.2 Codex Sonic", "metered_feature": "codex_sonic",
                                        "rate_limit": {"allowed": True, "limit_reached": False, "primary_window": {
                                            "used_percent": 12, "limit_window_seconds": 18000,
                                            "reset_after_seconds": 1, "reset_at": 10}}}],
            "spend_control": {"reached": False, "individual_limit": {
                "limit": "50", "used": "10", "remaining": "40", "used_percent": 20, "remaining_percent": 80,
                "reset_after_seconds": 1, "reset_at": 20, "unit": "usd"}},
            "rate_limit_reached_type": {"type": "rate_limit_reached"}}
    u = usage.parse_codex_usage(body)
    assert [(w.key, w.label) for w in u.windows] == [("extra:5h", "GPT-5.2 Codex Sonic"), ("spend", "")]
    assert u.windows[1].used == 10 and u.windows[1].limit == 50 and u.windows[1].unit == "usd"
    assert u.extra["reached_type"] == "rate_limit_reached"


def test_codex_headers():
    headers = {"x-codex-primary-used-percent": "55", "x-codex-primary-window-minutes": "300",
               "x-codex-primary-reset-at": "1900000000", "x-codex-secondary-used-percent": "30",
               "x-codex-secondary-window-minutes": "10080",
               "x-codex-bengalfox-primary-used-percent": "10", "x-codex-bengalfox-limit-name": "gpt-5.2-codex-sonic",
               "x-codex-credits-has-credits": "1", "x-codex-credits-unlimited": "false",
               "x-codex-credits-balance": "12.5"}
    u = usage.parse_codex_headers(headers)
    assert u is not None and u.source == "headers"
    assert [(w.key, w.label, w.used_percent) for w in u.windows] == [
        ("5h", "", 55.0), ("week", "", 30.0), ("extra:usage", "gpt-5.2-codex-sonic", 10.0)]
    assert u.credits == {"has_credits": True, "unlimited": False, "balance": "12.5"}
    # an all-zero window without a reset is "no data", not a 0 % bar
    assert usage.parse_codex_headers({"x-codex-primary-used-percent": "0"}) is None
    assert usage.parse_codex_headers({}) is None


def test_rate_limit_headers_anthropic_and_openai():
    now = 1_000_000.0
    a = usage.parse_rate_headers("anthropic", {
        "anthropic-ratelimit-requests-limit": "50", "anthropic-ratelimit-requests-remaining": "45",
        "anthropic-ratelimit-requests-reset": "2026-12-03T12:00:30Z",
        "anthropic-ratelimit-tokens-limit": "100000", "anthropic-ratelimit-tokens-remaining": "75000"}, now)
    assert [(w.key, w.used, w.limit, w.used_percent) for w in a.windows] == [
        ("rl:requests", 5.0, 50.0, 10.0), ("rl:tokens", 25000.0, 100000.0, 25.0)]
    assert a.windows[0].resets_at and a.windows[0].unit == "requests"
    o = usage.parse_rate_headers("openai", {"x-ratelimit-limit-requests": "500", "x-ratelimit-remaining-requests": "499",
                                            "x-ratelimit-reset-requests": "6m0s"}, now)
    assert o.windows[0].resets_at == now + 360
    assert usage.parse_rate_headers("openai", {}) is None


def test_openrouter_key():
    u = usage.parse_openrouter_key({"data": {"label": "dictator", "usage": 2.5, "limit": 10, "is_free_tier": False,
                                             "usage_daily": 0.5, "usage_weekly": 1, "usage_monthly": 2.5}})
    assert u.account == "dictator" and u.windows[0].key == "credit" and u.windows[0].used_percent == 25.0
    assert u.extra["spent_usd"]["usage_daily"] == 0.5
    assert usage.parse_openrouter_key({"error": "x"}) is None


# --- catalog.py ----------------------------------------------------------------------------------------------------

def test_codex_catalog_is_sorted_by_priority_and_hides_hidden():
    body = {"models": [
        {"slug": "gpt-6-luna", "display_name": "GPT-6 Luna", "priority": 5, "visibility": "list",
         "supported_reasoning_levels": [{"effort": "low", "description": ""}, {"effort": "high", "description": ""}],
         "default_reasoning_level": "low", "context_window": 272000},
        {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "priority": 1, "visibility": "list",
         "description": "Flagship"},
        {"slug": "internal", "display_name": "x", "priority": 0, "visibility": "hide"}]}
    models = catalog.parse_models("chatgpt", body)
    assert [m.id for m in models] == ["gpt-6.2-sol", "gpt-6-luna"]
    luna = models[1]
    assert luna.name == "GPT-6 Luna" and luna.efforts == ["low", "high"] and luna.default_effort == "low"
    assert luna.context == 272000
    assert models[0].to_json() == {"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol", "description": "Flagship"}


def test_listing_shapes():
    anthropic = catalog.parse_models("anthropic", {"data": [
        {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "max_input_tokens": 1000000, "max_tokens": 128000,
         "capabilities": {"effort": {"supported": True, "low": {"supported": True}, "high": {"supported": True}}}}]})
    assert anthropic[0].name == "Claude Opus 5.5" and anthropic[0].context == 1000000
    assert anthropic[0].output == 128000 and anthropic[0].efforts == ["low", "high"]
    router = catalog.parse_models("openrouter", {"data": [
        {"id": "anthropic/claude-sonnet-5.5", "name": "Claude Sonnet 5.5", "context_length": 1000000,
         "pricing": {"prompt": "0.000002", "completion": "0.00001"}, "top_provider": {"max_completion_tokens": 64000}}]})
    assert router[0].price_in == 2.0 and router[0].price_out == 10.0 and router[0].output == 64000
    openai = catalog.parse_models("openai", {"data": [{"id": "gpt-5.5"}, {"id": "text-embedding-3-large"},
                                                      {"id": "whisper-1"}, {"id": "gpt-5.5"}]})
    assert [m.id for m in openai] == ["gpt-5.5"]
    local = catalog.parse_models("ollama", {"data": [{"id": "qwen3"}, {"id": "nomic-embed-text"}]})
    assert [m.id for m in local] == ["qwen3"]


def test_preferred_first_and_fallback():
    from dictator.proxy.providers import provider

    p = provider("anthropic")
    ordered = catalog.preferred_first(p, [catalog.ModelInfo("claude-haiku-5-5"), catalog.ModelInfo("claude-opus-5-5"),
                                          catalog.ModelInfo("claude-sonnet-5-5")])
    assert [m.id for m in ordered] == ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
    assert [m.id for m in catalog.fallback(p, "my-model")][:2] == ["my-model", "claude-sonnet-5-5"]


# --- ProxyServer ---------------------------------------------------------------------------------------------------

async def test_model_catalog_uses_the_key_and_falls_back(harness, upstream):
    harness.config_store.set(provider="openai", llmBaseURL=upstream.url, model="gpt-5.5")
    server = install(harness)
    try:
        listed = await server.model_catalog("openai", upstream.url)          # no key yet: recommended models
        assert listed["source"] == "builtin" and "API key" in listed["error"]
        assert listed["models"][0]["id"] == "gpt-5.5" and listed["current"] == "gpt-5.5"
        assert not upstream.requests
        typed = await server.model_catalog("openai", upstream.url, key="sk-typed-not-saved")
        assert typed["source"] == "live" and [m["id"] for m in typed["models"]] == ["m1"]
        assert upstream.requests[-1]["headers"]["Authorization"] == "Bearer sk-typed-not-saved"
        harness.secrets.set("llm-openai", "sk-saved")
        saved = await server.model_catalog("openai", upstream.url)          # typed keys aren't cached
        assert saved["source"] == "live" and upstream.requests[-1]["headers"]["Authorization"] == "Bearer sk-saved"
        again = await server.model_catalog("openai", upstream.url)
        assert again["source"] == "cached" and len(upstream.requests) == 2

        async def broken(request, body):
            return web.json_response({"error": {"message": "bad key"}}, status=401)

        upstream.handler = broken
        failed = await server.model_catalog("openai", upstream.url, refresh=True)
        assert failed["source"] == "cached" and "HTTP 401" in failed["error"] and failed["models"][0]["id"] == "m1"
    finally:
        await server.stop()


async def test_rate_limit_headers_are_kept_per_provider(harness, upstream, client):
    harness.secrets.set("llm-anthropic", "sk-ant-key-12345")

    async def handler(request, body):
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": "hi"}}]}, headers={
            "anthropic-ratelimit-requests-limit": "50", "anthropic-ratelimit-requests-remaining": "49",
            "anthropic-ratelimit-requests-reset": "2026-12-03T12:00:30Z"})

    upstream.handler = handler
    harness.config_store.set(provider="anthropic", llmBaseURL=upstream.url, model="claude-opus-5-5",
                             providerConfigured=True)
    server = install(harness)
    await harness.start()
    try:
        async with client.post(f"{server.base_url}/llm/v1/chat/completions",
                               headers={"Authorization": f"Bearer {server.relay_token}"},
                               json={"model": "claude-opus-5-5", "messages": [{"role": "user", "content": "hi"}]}) as r:
            assert r.status == 200
        result = await server.plan_usage("anthropic")
        assert result["source"] == "headers" and result["windows"][0]["key"] == "rl:requests"
        assert result["windows"][0]["used"] == 1
        assert result["dictator"] == {"active": True, "requests": 1, "limit": harness.config.dailyRequestLimit}
        other = await server.plan_usage("xai")
        assert other["source"] == "none" and not other["windows"] and not other["dictator"]["active"]
    finally:
        await harness.stop()


async def test_chatgpt_catalog_and_usage(harness, upstream):
    seen = []

    async def handler(request, body):
        seen.append((request.path, dict(request.headers)))
        if request.path.endswith("/codex/models"):
            return web.json_response({"models": [
                {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "priority": 1,
                 "supported_reasoning_levels": [{"effort": "medium", "description": ""}]},
                {"slug": "gpt-6-luna", "display_name": "GPT-6 Luna", "priority": 2}]})
        if request.path.endswith("/wham/usage"):
            return web.json_response({"plan_type": "plus", "rate_limit": {"allowed": True, "limit_reached": False,
                                      "primary_window": {"used_percent": 61, "limit_window_seconds": 18000,
                                                         "reset_after_seconds": 60, "reset_at": int(time.time()) + 60}}})
        return web.json_response({}, status=404)

    upstream.handler = handler
    server = install(harness)
    try:
        assert (await server.plan_usage("chatgpt"))["error"].startswith("Sign in")
        server.chatgpt.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r",
                                        expiresAt=time.time() + 3600))
        server.chatgpt_forwarder.base = upstream.url + "/backend-api/codex"
        assert server.chatgpt_forwarder.usage_url() == upstream.url + "/backend-api/wham/usage"
        listed = await server.model_catalog("chatgpt")
        assert listed["source"] == "live" and [m["id"] for m in listed["models"]] == ["gpt-6.2-sol", "gpt-6-luna"]
        assert listed["models"][0]["efforts"] == ["medium"]
        result = await server.plan_usage("chatgpt")
        assert result["source"] == "live" and result["plan"] == "plus"
        assert [(w["key"], w["used_percent"]) for w in result["windows"]] == [("5h", 61.0)]
        path, headers = seen[-1]
        assert path == "/backend-api/wham/usage" and headers["ChatGPT-Account-ID"] == "acct-1"
        assert headers["Authorization"] == f"Bearer {ACCESS}"
    finally:
        await server.stop()


async def test_codex_answer_headers_feed_usage_when_the_endpoint_fails(harness, upstream):
    async def handler(request, body):
        if request.path.endswith("/wham/usage"):
            return web.json_response({"detail": "nope"}, status=500)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream",
                                               "x-codex-primary-used-percent": "33",
                                               "x-codex-primary-window-minutes": "300"})
        await response.prepare(request)
        for e in ({"type": "response.output_text.delta", "delta": "ok"},
                  {"type": "response.completed", "response": {"usage": {"input_tokens": 1, "output_tokens": 1}}}):
            await response.write(b"data: " + json.dumps(e).encode() + b"\n\n")
        await response.write_eof()
        return response

    upstream.handler = handler
    account = CodexAccount(harness.secrets)
    account.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r", expiresAt=time.time() + 3600))
    async with aiohttp.ClientSession() as session:
        forwarder = CodexForwarder(account, lambda: session, lambda m: None, base=upstream.url + "/backend-api/codex")

        async def nothing(*_a):
            pass

        await forwarder.complete({"model": "gpt-6-sol", "stream": True,
                                  "messages": [{"role": "user", "content": "hi"}]}, {}, nothing, nothing)
        result = await forwarder.usage()
    assert result.source == "headers" and result.windows[0].used_percent == 33.0 and result.error == "HTTP 500"


def test_openrouter_credit_uses_the_current_period_and_old_windows_expire():
    u = usage.parse_openrouter_key({"data": {"usage": 80, "limit": 10, "limit_remaining": 7.5, "limit_reset": "daily"}})
    assert u.windows[0].used == 2.5 and u.windows[0].used_percent == 25.0
    windows = [usage.Window("5h", used_percent=90, resets_at=100), usage.Window("week", used_percent=10, resets_at=900),
               usage.Window("rl:tokens", used_percent=5)]
    assert [w.key for w in usage.drop_expired(windows, now=500)] == ["week", "rl:tokens"]


async def test_codex_refresh_keeps_the_last_good_list(harness, upstream):
    calls = []

    async def handler(request, body):
        calls.append(request.path)
        if len(calls) == 1:
            return web.json_response({"models": [{"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol"}]})
        return web.json_response({"detail": "down"}, status=503)

    upstream.handler = handler
    account = CodexAccount(harness.secrets)
    account.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r", expiresAt=time.time() + 3600))
    async with aiohttp.ClientSession() as session:
        forwarder = CodexForwarder(account, lambda: session, lambda m: None, base=upstream.url)
        first, live = await forwarder.catalog()
        again, _ = await forwarder.catalog(refresh=True)
    assert live and [m.id for m in first] == [m.id for m in again] == ["gpt-6.2-sol"]
    assert len(calls) == 3                                    # the refetch tried both client versions, then kept the list
