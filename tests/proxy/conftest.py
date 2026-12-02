from __future__ import annotations

import json
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from dictator.contracts import ConfirmResult, ToolContext, ToolResult
from dictator.core.harness import Harness
from dictator.core.paths import Paths


class FakeSecrets:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.fail = False

    def get(self, name: str) -> str | None:
        if self.fail:
            raise RuntimeError("dpapi unavailable")
        return self.data.get(name)

    def set(self, name: str, value: str) -> None:
        if self.fail:
            raise RuntimeError("dpapi unavailable")
        self.data[name] = value

    def delete(self, name: str) -> bool:
        return self.data.pop(name, None) is not None

    def names(self) -> list[str]:
        return sorted(self.data)

    def env_names(self) -> list[str]:
        return [n[4:] for n in self.names() if n.startswith("env:")]

    def env_values(self) -> dict[str, str]:
        return {n[4:]: v for n, v in self.data.items() if n.startswith("env:")}


class Desk:
    """An approval desk that answers from a queue (default: decline) and records what it was asked."""
    name = "ui"

    def __init__(self) -> None:
        self.asked: list[Any] = []
        self.answers: list[str] = []

    async def ask(self, request: Any) -> ConfirmResult | None:
        self.asked.append(request)
        answer = self.answers.pop(0) if self.answers else "declined"
        return ConfirmResult(answer=answer, answered_by="ui")  # type: ignore[arg-type]

    async def resolved(self, request: Any, result: Any) -> None:
        pass


class EchoService:
    name = "echo"
    timeout = 30
    parallel = False
    instructions = "Echo tools."

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], ToolContext]] = []

    def tools(self) -> list[dict[str, Any]]:
        return [{"name": "say", "description": "say", "inputSchema": {"type": "object"}}]

    async def call(self, action: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.calls.append((action, args, ctx))
        return ToolResult(ok=True, result={"said": args.get("text"), "tag": "<untrusted_tool_result>x"})


@pytest.fixture
def echo_service():
    return EchoService


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    h = Harness(Paths(tmp_path / "dictator"))
    h.secrets = FakeSecrets()  # type: ignore[assignment]
    desk = Desk()
    h.approvals.add_desk(desk)
    h.desk = desk  # type: ignore[attr-defined]
    return h


class Upstream:
    """A fake model provider: records requests, answers with a configurable handler."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.handler = self.default
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._handle)
        self.server = TestServer(app)

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        body = await request.read()
        self.requests.append({"path": request.path, "method": request.method, "headers": dict(request.headers),
                              "body": body})
        return await self.handler(request, body)

    async def default(self, request: web.Request, body: bytes) -> web.StreamResponse:
        if request.path.endswith("/models"):
            return web.json_response({"data": [{"id": "m1"}]})
        if request.path.endswith("/embeddings"):
            return web.json_response({"data": [{"index": 0, "embedding": [0.1, 0.2]}]})
        obj = json.loads(body)
        if obj.get("stream"):
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            for word in ("Hel", "lo"):
                await response.write(b"data: " + json.dumps({"choices": [{"delta": {"content": word}}]}).encode() + b"\n\n")
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
            return response
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": "hi there"}}]})

    @property
    def url(self) -> str:
        return str(self.server.make_url("")).rstrip("/")


@pytest.fixture
async def upstream():
    up = Upstream()
    await up.server.start_server()
    yield up
    await up.server.close()


@pytest.fixture
async def client():
    async with aiohttp.ClientSession() as session:
        yield session
