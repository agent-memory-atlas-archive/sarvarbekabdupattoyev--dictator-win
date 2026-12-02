"""Fakes for the bot tests: a Bot API server (aiohttp test server) and a TurnService."""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from dictator.core.harness import Harness
from dictator.core.paths import Paths

TOKEN = "123456789:AAbbccddeeffgghhiijjkkllmmnnoopp11"
TOKEN2 = "987654321:ZZyyxxwwvvuuttssrrqqppoonnmmllkk22"
OWNER_ID = 42


class FakeBotAPI:
    """Scripted Bot API: records calls, parks getUpdates until pushed, message ids from 101."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.valid_tokens = {TOKEN, TOKEN2}
        self.scripted: dict[str, list[Any]] = {}
        self.updates: asyncio.Queue[list[dict[str, Any]]] = asyncio.Queue()
        self.next_id = 101
        self.next_update = 1
        self.files: dict[str, tuple[str, bytes]] = {}
        self.active_polls = 0
        self.max_active_polls = 0
        self.server: TestServer | None = None
        self.bot = {"id": 777, "is_bot": True, "first_name": "Dict", "username": "dict_bot",
                    "supports_inline_queries": True}

    # --- scripting ---
    def script(self, method: str, *responses: Any) -> None:
        """Queue responses for a method: dict -> JSON body with status 200, (status, body) tuple, or callable."""
        self.scripted.setdefault(method, []).extend(responses)

    def push(self, *updates: dict[str, Any]) -> None:
        batch = []
        for u in updates:
            u = dict(u)
            u.setdefault("update_id", self.next_update)
            self.next_update = max(self.next_update, u["update_id"]) + 1
            batch.append(u)
        self.updates.put_nowait(batch)

    def methods(self, token: str | None = None) -> list[str]:
        return [m for t, m, _ in self.calls if token is None or t == token]

    def sent(self, method: str = "sendMessage") -> list[dict[str, Any]]:
        return [p for _, m, p in self.calls if m == method]

    def texts(self) -> list[str]:
        return [p.get("text", "") for p in self.sent("sendMessage")]

    @property
    def base(self) -> str:
        assert self.server is not None
        return str(self.server.make_url("")).rstrip("/")

    # --- server ---
    def app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_post("/bot{token}/{method}", self._handle)
        app.router.add_get("/file/bot{token}/{path:.*}", self._download)
        return app

    async def _handle(self, request: web.Request) -> web.Response:
        token = request.match_info["token"]
        method = request.match_info["method"]
        ctype = request.headers.get("Content-Type", "")
        if ctype.startswith("multipart/"):
            raw = await request.read()
            params: dict[str, Any] = {"_multipart": raw, "_content_type": ctype}
            form = await _parse_multipart(raw, ctype)
            params.update(form)
        else:
            body = await request.read()
            params = json.loads(body) if body else {}
        self.calls.append((token, method, params))
        if token not in self.valid_tokens:
            return web.json_response({"ok": False, "error_code": 401, "description": "Unauthorized"}, status=401)
        queue = self.scripted.get(method)
        if queue:
            response = queue.pop(0)
            if callable(response):
                response = await response(params) if asyncio.iscoroutinefunction(response) else response(params)
            if response is not None:
                if isinstance(response, tuple):
                    status, body = response
                    return web.json_response(body, status=status)
                return web.json_response(response)
        return await self._default(method, params)

    async def _default(self, method: str, params: dict[str, Any]) -> web.Response:
        ok = lambda result: web.json_response({"ok": True, "result": result})
        if method == "getMe":
            return ok(self.bot)
        if method == "getUpdates":
            self.active_polls += 1
            self.max_active_polls = max(self.max_active_polls, self.active_polls)
            try:
                batch = await asyncio.wait_for(self.updates.get(), float(params.get("timeout", 25)))
            except TimeoutError:
                batch = []
            finally:
                self.active_polls -= 1
            return ok(batch)
        if method in ("sendMessage", "sendPhoto", "sendDocument", "sendVoice", "sendAudio", "sendVideo",
                      "sendAnimation", "sendRichMessage"):
            mid = self.next_id
            self.next_id += 1
            result: dict[str, Any] = {"message_id": mid, "chat": {"id": params.get("chat_id")}}
            if "ephemeral_message_parameters" in params:
                result["ephemeral_message_id"] = 5000 + mid
            return ok(result)
        if method == "getFile":
            fid = params.get("file_id")
            if fid not in self.files:
                return web.json_response({"ok": False, "error_code": 400, "description": "Bad Request: invalid "
                                          "file_id"}, status=400)
            path, data = self.files[fid]
            return ok({"file_id": fid, "file_path": path, "file_size": len(data)})
        if method == "getWebhookInfo":
            return ok({"url": "", "pending_update_count": 0})
        return ok(True)

    async def _download(self, request: web.Request) -> web.StreamResponse:
        path = request.match_info["path"]
        self.calls.append((request.match_info["token"], "download", {"path": path}))
        for p, data in self.files.values():
            if p == path:
                return web.Response(body=data)
        return web.Response(status=404)


async def _parse_multipart(raw: bytes, ctype: str) -> dict[str, Any]:
    boundary = ctype.split("boundary=", 1)[1].encode()
    out: dict[str, Any] = {}
    for part in raw.split(b"--" + boundary):
        if not part or part.startswith(b"--"):
            continue
        head, _, body = part.strip(b"\r\n").partition(b"\r\n\r\n")
        disp = head.decode("utf-8", "replace")
        name = disp.split('name="', 1)[1].split('"', 1)[0]
        if "filename=" in disp:
            out[name] = {"filename": disp.split('filename="', 1)[1].split('"', 1)[0], "bytes": body}
        else:
            out[name] = body.decode("utf-8")
    return out


class FakeTurns:
    """contracts.TurnService stand-in. `script` is a list of lines (or a callable returning an async iterator)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.cancels: list[str] = []
        self.script: list[Any] | Callable[..., AsyncIterator[dict[str, Any]]] = [{"reply": "ok"}]
        self.gate: asyncio.Event | None = None      # wait on it before the reply
        self.stopped = asyncio.Event()
        self.commands: list[str] = []

    async def message(self, chat: str, text: str, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({"chat": chat, "text": text, **kwargs})
        if callable(self.script):
            async for line in self.script(chat, text, **kwargs):
                yield line
            return
        for line in self.script:
            if line == "gate":
                assert self.gate is not None
                gate = asyncio.ensure_future(self.gate.wait())
                stop = asyncio.ensure_future(self.stopped.wait())
                await asyncio.wait({gate, stop}, return_when=asyncio.FIRST_COMPLETED)
                gate.cancel()
                stop.cancel()
                if self.stopped.is_set():
                    yield {"stopped": True}
                    return
                continue
            if isinstance(line, (int, float)):
                await asyncio.sleep(line)
                continue
            yield line

    async def cancel(self, chat: str, agent: str | None = None) -> bool:
        self.cancels.append(chat)
        self.stopped.set()
        return True

    async def reset(self, chat: str, agent: str | None = None) -> None:
        self.cancels.append("reset:" + chat)

    async def command(self, text: str, chat: str | None = None) -> dict[str, Any]:
        self.commands.append(text)
        if text.split()[0] in ("/model", "/status"):
            return {"handled": True, "reply": f"handled {text}"}
        return {"handled": False}

    async def run_detached(self, session_key: str, text: str, **kwargs: Any) -> str:
        return ""


async def wait_until(predicate: Callable[[], Any], timeout: float = 5.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    raise AssertionError("condition not met in time")


@pytest.fixture
async def fake_api():
    fake = FakeBotAPI()
    server = TestServer(fake.app())
    await server.start_server()
    fake.server = server
    yield fake
    await server.close()


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    h = Harness(Paths(tmp_path / "home"))
    h.config_store.set(language="en")
    h.turns = FakeTurns()
    return h


@pytest.fixture
async def make_runner(harness, fake_api):
    from dictator.telegram.bot import install

    runners = []
    clients = []

    async def make(**options: Any):
        client = httpx.AsyncClient()
        clients.append(client)
        runner = install(harness, base=fake_api.base, client=client, poll_timeout=1, album_poll=0.3, **options)
        runner.machine.backoff.base = 0.05
        runner.machine.backoff.cap = 0.2
        runners.append(runner)
        return runner

    yield make
    for r in runners:
        await r.shutdown()
    for c in clients:
        await c.aclose()


def private_message(text: str | None = "hi", *, user: int = OWNER_ID, date: float | None = None,
                    **extra: Any) -> dict[str, Any]:
    msg: dict[str, Any] = {"message_id": 1, "date": int(date if date is not None else time.time()),
                           "chat": {"id": user, "type": "private"},
                           "from": {"id": user, "is_bot": False, "first_name": "Ann", "username": "ann"}}
    if text is not None:
        msg["text"] = text
    msg.update(extra)
    return {"message": msg}


async def paired_runner(make_runner, harness, fake_api):
    """A running runner paired with OWNER_ID."""
    harness.secrets.set("telegram-bot-token", TOKEN)
    runner = await make_runner()
    await runner.enable(True)
    await wait_until(lambda: runner.machine.state == "polling")
    code = runner.start_pairing()
    fake_api.push(private_message(f"/pair {code}"))
    await wait_until(lambda: runner.owner is not None)
    await wait_until(lambda: len(fake_api.texts()) >= 1)
    fake_api.calls.clear()
    return runner
