"""End-to-end smoke test of the native runtime with a fake proxy + fake model (no API key needed).

  uv run python scripts/smoke_native.py

Starts the real Hermes gateway installed in %LOCALAPPDATA%\\Dictator\\hermes, sends one message through the
turn pipeline, prints the streamed lines, and stops. The fake model answers every request with a fixed text;
the fake proxy enforces the relay token exactly like the real one must.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import sys
import time

from aiohttp import web

from dictator.agent.link import HermesLink
from dictator.agent.native import NativeRuntime
from dictator.api.turns import Turns
from dictator.core.harness import Harness

REPLY = "Salom! Men Windows'dagi Dictator agentiman."


class FakeProxy:
    def __init__(self) -> None:
        self.port = 0
        self.relay_token = self.root_token = ""
        self.rotate_tokens()
        self.seen: list[str] = []
        self.denied = 0
        self._runner: web.AppRunner | None = None

    def rotate_tokens(self) -> tuple[str, str]:
        self.relay_token, self.root_token = secrets.token_hex(24), secrets.token_hex(24)
        return self.relay_token, self.root_token

    @web.middleware
    async def auth(self, request, handler):
        tok = request.headers.get("X-Harness-Relay", "")
        bearer = request.headers.get("Authorization", "")[7:]
        if tok != self.relay_token and not (request.path.startswith("/llm/") and bearer == self.relay_token):
            self.denied += 1
            return web.json_response({"error": "forbidden"}, status=403)
        self.seen.append(f"{request.method} {request.path}")
        return await handler(request)

    async def chat(self, request):
        body = await request.json()
        model = body.get("model", "m")
        if not body.get("stream"):
            return web.json_response({"id": "x", "object": "chat.completion", "created": int(time.time()),
                                      "model": model,
                                      "choices": [{"index": 0, "message": {"role": "assistant", "content": REPLY},
                                                   "finish_reason": "stop"}],
                                      "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}})
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        for i, word in enumerate(REPLY.split(" ")):
            chunk = {"id": "x", "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
                     "choices": [{"index": 0, "delta": {"role": "assistant", "content": (" " if i else "") + word},
                                  "finish_reason": None}]}
            await resp.write(f"data: {json.dumps(chunk)}\n\n".encode())
        end = {"id": "x", "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
               "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}}
        await resp.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())
        return resp

    async def start(self) -> None:
        app = web.Application(middlewares=[self.auth])
        app.router.add_post("/llm/v1/chat/completions", self.chat)
        app.router.add_get("/llm/v1/models", lambda r: web.json_response({"data": [{"id": "fake/model"}]}))
        app.router.add_get("/harness/ping", lambda r: web.Response(text="pong"))
        app.router.add_post("/harness/builtin", lambda r: web.json_response({"allow": True}))
        app.router.add_post("/harness/log", lambda r: web.json_response({"ok": True}))
        app.router.add_get("/harness/tools/{svc}", lambda r: web.json_response({"tools": [], "instructions": ""}))
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]


async def main() -> int:
    h = Harness()
    h.on_status(lambda s: print(f"[status] {s.phase}: {s.detail}", flush=True))
    proxy = FakeProxy()
    await proxy.start()
    h.components["proxy"] = proxy
    runtime = NativeRuntime(h)
    h.components["runtime"] = runtime
    link = HermesLink(runtime.endpoint)
    h.agent_link = link
    turns = Turns(h, link)
    t0 = time.time()
    ok = await runtime.start()
    print(f"[boot] ok={ok} in {time.time() - t0:.1f}s, port {runtime.api_port}", flush=True)
    code = 1
    if ok:
        t1 = time.time()
        async for line in turns.message("smoke", "Salom, kimsan?", temporary=True):
            print("[turn]", json.dumps(line, ensure_ascii=False), flush=True)
            if line.get("reply") == REPLY:
                code = 0
        print(f"[turn] {time.time() - t1:.1f}s; proxy saw {len(proxy.seen)} requests, denied {proxy.denied}")
        print("[proxy]", sorted(set(proxy.seen)))
    await runtime.stop()
    await link.aclose()
    print("[result]", "PASS" if code == 0 else "FAIL")
    return code


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
