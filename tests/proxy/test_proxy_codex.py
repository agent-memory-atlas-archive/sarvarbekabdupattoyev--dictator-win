from __future__ import annotations

import base64
import json
import time
from urllib.parse import parse_qs

import aiohttp
import pytest
from aiohttp import web

import dictator.proxy.codex as codex
from dictator.proxy import install
from dictator.proxy.chatgpt import ChatGPTError, Credentials
from dictator.proxy.codex import CLIENT_ID, CodexAccount, CodexForwarder, account_headers, codex_request


def jwt(claims: dict) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"e30.{part}.sig"


ACCESS = jwt({"exp": int(time.time()) + 3600, "https://api.openai.com/auth": {
    "chatgpt_account_id": "acct-1", "chatgpt_plan_type": "plus"}})
ID_TOKEN = jwt({"email": "me@example.com", "sub": "u1", "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"}})


@pytest.fixture
def auth_urls(upstream, monkeypatch):
    monkeypatch.setattr(codex, "USERCODE_URL", upstream.url + "/usercode")
    monkeypatch.setattr(codex, "DEVICE_TOKEN_URL", upstream.url + "/devicetoken")
    monkeypatch.setattr(codex, "TOKEN_URL", upstream.url + "/oauth/token")
    return upstream


async def test_device_sign_in_and_refresh(harness, auth_urls):
    polls = []

    async def handler(request, body):
        if request.path == "/usercode":
            assert json.loads(body) == {"client_id": CLIENT_ID}
            return web.json_response({"device_auth_id": "dev-1", "user_code": "ABCD-1234", "interval": "0"})
        if request.path == "/devicetoken":
            polls.append(json.loads(body))
            if len(polls) < 2:
                return web.json_response({"error": "pending"}, status=403)
            return web.json_response({"authorization_code": "code-1", "code_verifier": "ver-1"})
        form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
        assert form["client_id"] == CLIENT_ID
        if form["grant_type"] == "authorization_code":
            assert form["code"] == "code-1" and form["code_verifier"] == "ver-1"
            assert form["redirect_uri"] == "https://auth.openai.com/deviceauth/callback"
            return web.json_response({"access_token": ACCESS, "refresh_token": "rt1", "id_token": ID_TOKEN})
        assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "rt1"
        return web.json_response({"access_token": ACCESS + "x", "refresh_token": "rt2"})

    auth_urls.handler = handler
    account = CodexAccount(harness.secrets)
    shown, opened = [], []
    code = await account.start_sign_in()
    code.interval = 0.01
    shown.append(code.user_code)
    creds = await account.finish_sign_in(code, timeout=5)
    assert shown == ["ABCD-1234"] and polls[0] == {"device_auth_id": "dev-1", "user_code": "ABCD-1234"}
    assert creds.email == "me@example.com" and account.signed_in and not opened
    stored = json.loads(harness.secrets.get("codex-oauth"))
    assert stored["refreshToken"] == "rt1" and stored["clientId"] == CLIENT_ID
    assert harness.secrets.get("chatgpt-oauth") is None          # the plan sign-in is untouched
    assert account.describe() == {"signedIn": True, "email": "me@example.com", "plan": "plus"}
    assert await account.access_token() == ACCESS
    creds = account.load()
    creds.expiresAt = time.time() + 10
    account.save(creds)
    assert await account.access_token() == ACCESS + "x"
    assert json.loads(harness.secrets.get("codex-oauth"))["refreshToken"] == "rt2"


async def test_refresh_rejected_signs_out(harness, auth_urls):
    async def handler(request, body):
        return web.json_response({"error": {"code": "refresh_token_reused", "message": "used"}}, status=401)

    auth_urls.handler = handler
    account = CodexAccount(harness.secrets)
    account.save(Credentials(clientId=CLIENT_ID, accessToken="old", refreshToken="rt", expiresAt=time.time() - 5))
    with pytest.raises(ChatGPTError):
        await account.access_token()
    assert not account.signed_in


def test_codex_request_shape():
    from dictator.proxy import responses

    chat = {"model": "gpt-6-sol", "messages": [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hi"},
        {"role": "system", "content": "later note"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "remember", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"}],
        "tools": [{"type": "function", "function": {"name": "remember", "parameters": {"type": "object"}}}],
        "max_tokens": 100}
    out = codex_request(responses.request_from_chat(chat))
    assert out["instructions"] == "be brief" and out["store"] is False and out["stream"] is True
    assert out["tools"] == [{"type": "function", "name": "remember", "parameters": {"type": "object"}}]
    assert out["tool_choice"] == "auto" and "max_output_tokens" not in out
    roles = [i.get("role") for i in out["input"] if i["type"] == "message"]
    assert roles == ["user", "developer"]
    call = next(i for i in out["input"] if i["type"] == "function_call")
    assert "namespace" not in call and call["name"] == "remember"
    bare = codex_request(responses.request_from_chat({"model": "m", "messages": [{"role": "user", "content": "x"}]}))
    assert bare["instructions"] and "tools" not in bare


def test_account_headers():
    assert account_headers(ACCESS) == {"ChatGPT-Account-ID": "acct-1"}
    assert account_headers("not-a-jwt") == {}


async def test_forwarder_talks_codex(harness, upstream):
    events = [{"type": "response.created", "response": {"id": "r1"}},
              {"type": "response.output_text.delta", "delta": "Salom"},
              {"type": "response.completed", "response": {"usage": {"input_tokens": 3, "output_tokens": 1}}}]

    async def handler(request, body):
        if request.path == "/models":
            assert request.query["client_version"] == "99.0.0"
            return web.json_response({"models": [{"slug": "gpt-6-sol"}, {"slug": "hidden", "visibility": "hide"}]})
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for e in events:
            await response.write(b"data: " + json.dumps(e).encode() + b"\n\n")
        await response.write_eof()
        return response

    upstream.handler = handler
    account = CodexAccount(harness.secrets)
    account.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r", expiresAt=time.time() + 3600))
    async with aiohttp.ClientSession() as session:
        forwarder = CodexForwarder(account, lambda: session, lambda m: None, base=upstream.url)
        status, listed = await forwarder.models()
        assert status == 200 and [m["id"] for m in listed["data"]] == ["gpt-6-sol"]
        chunks: list[bytes] = []

        async def start(status, headers):
            pass

        async def write(data):
            chunks.append(data)

        chat = {"model": "gpt-6-sol", "stream": True, "prompt_cache_key": "conv1",
                "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]}
        assert await forwarder.complete(chat, {}, start, write) is None
        assert "Salom" in b"".join(chunks).decode()
        sent = upstream.requests[-1]
        assert sent["path"] == "/responses"
        h = sent["headers"]
        assert h["Authorization"] == f"Bearer {ACCESS}" and h["ChatGPT-Account-ID"] == "acct-1"
        assert h["originator"] == "hermes-agent" and h["session_id"] == "conv1"
        assert json.loads(sent["body"])["instructions"] == "sys"


async def test_models_fall_back_to_defaults(harness, upstream):
    async def handler(request, body):
        return web.json_response({"detail": "nope"}, status=500)

    upstream.handler = handler
    account = CodexAccount(harness.secrets)
    account.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r", expiresAt=time.time() + 3600))
    async with aiohttp.ClientSession() as session:
        forwarder = CodexForwarder(account, lambda: session, lambda m: None, base=upstream.url)
        status, listed = await forwarder.models()
    assert status == 200 and listed["data"][0]["id"] == "gpt-6-sol"


async def test_usage_limit_message(harness, upstream):
    async def handler(request, body):
        return web.json_response({"error": {"type": "usage_limit_reached", "message": "limit"}}, status=429)

    upstream.handler = handler
    account = CodexAccount(harness.secrets)
    account.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r", expiresAt=time.time() + 3600))
    async with aiohttp.ClientSession() as session:
        forwarder = CodexForwarder(account, lambda: session, lambda m: None, base=upstream.url)

        async def nothing(*_a):
            pass

        status, body = await forwarder.complete({"model": "gpt-6-sol", "stream": True, "messages": [
            {"role": "user", "content": "hi"}]}, {}, nothing, nothing)
    error = json.loads(body)["error"]
    assert status == 429 and error["code"] == "usage_limit_reached" and "Codex usage limit" in error["message"]


async def test_server_uses_codex_and_switches_provider(harness, upstream):
    server = install(harness)
    assert isinstance(server.chatgpt, CodexAccount) and isinstance(server.chatgpt_forwarder, CodexForwarder)
    assert server.llm_key() is None or harness.config.provider != "chatgpt"
    server.chatgpt.save(Credentials(clientId=CLIENT_ID, accessToken=ACCESS, refreshToken="r",
                                    expiresAt=time.time() + 3600))

    async def handler(request, body):
        return web.json_response({"models": [{"slug": "gpt-5.6-sol"}, {"slug": "gpt-6-sol"}]})

    upstream.handler = handler
    server.chatgpt_forwarder.base = upstream.url
    try:
        model = await server.use_chatgpt()
    finally:
        await server.stop()
    assert model == "gpt-6-sol" and harness.config.provider == "chatgpt" and harness.config.providerConfigured
    assert server.llm_key() == "chatgpt"


async def test_plan_backend_still_available(harness):
    from dictator.proxy.chatgpt import ChatGPTAccount

    harness.config_store.set(chatGPTBackend="plan")
    server = install(harness)
    assert type(server.chatgpt) is ChatGPTAccount
