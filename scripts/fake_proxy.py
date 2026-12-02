"""A fake host proxy + fake model for smoke tests (no API key). Enforces the relay token like the real proxy."""
from __future__ import annotations

import json
import secrets
import time

from aiohttp import web

REPLY = "Salom! Men Windows'dagi Dictator agentiman."


class FakeProxy:
    def __init__(self) -> None:
        self.port = 0
        self.relay_token = self.root_token = ""
        self.rotate_tokens()
        self.seen: list[str] = []
        self.denied = 0
        self._runner: web.AppRunner | None = None

    guest_files = None   # contracts.GuestFiles, set for docker mode
    logs: list = []

    async def bootstrap(self, request):
        return web.Response(text=self.guest_files.bootstrap_sh())

    async def files(self, request):
        data = self.guest_files.file(request.match_info["name"])
        return web.Response(body=data) if data is not None else web.Response(status=404)

    async def no_jobs(self, request):
        import asyncio
        await asyncio.sleep(25)
        return web.Response(status=204)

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

    async def log(self, request):
        for line in (await request.text()).splitlines():
            self.logs.append(line)
            print("[guest]", line[:200], flush=True)
        return web.json_response({"ok": True})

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
        app.router.add_post("/harness/log", self.log)
        app.router.add_get("/harness/tools/{svc}", lambda r: web.json_response({"tools": [], "instructions": ""}))
        app.router.add_get("/harness/bootstrap.sh", self.bootstrap)
        app.router.add_get("/harness/maintenance.sh", lambda r: web.Response(status=404))
        app.router.add_get("/harness/files/{name:.*}", self.files)
        app.router.add_get("/harness/secrets.env", lambda r: web.Response(text=""))
        app.router.add_get("/harness/widgets/names", lambda r: web.Response(text=""))
        app.router.add_get("/harness/widgets/next", self.no_jobs)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]


