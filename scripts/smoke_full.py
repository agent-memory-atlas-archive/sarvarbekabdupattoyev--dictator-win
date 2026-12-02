"""Full-stack smoke test: the REAL proxy, tool services and native Hermes, with a fake OpenAI-compatible upstream.

  uv run python scripts/smoke_full.py

The fake model first answers with a tool call to the memory service's `remember`, then with text. Passing means:
Hermes -> proxy (/llm, real key injected) -> fake upstream -> Hermes -> harness_mcp.py (native auth patch)
-> proxy /harness/memory/remember -> MemoryManager, and the reply streams back through the turn pipeline.
The real config.json is backed up and restored; the test key lives under a throwaway secret name.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time

from aiohttp import web

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FACT = "Foydalanuvchi ko'k choyni yaxshi ko'radi"
FINAL = "Eslab qoldim: siz ko'k choyni yaxshi ko'rasiz."
TEST_KEY = "sk-test-dictator-smoke-0001"


class FakeUpstream:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.auth: list[str] = []
        self.port = 0

    async def chat(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        self.auth.append(request.headers.get("Authorization", ""))
        msgs = body.get("messages", [])
        tools = [t.get("function", {}).get("name", "") for t in body.get("tools") or []]
        print("[upstream tools]", tools, flush=True)
        for t in body.get("tools") or []:
            if t.get("function", {}).get("name") == "tool_call":
                print("[tool_call schema]", json.dumps(t["function"].get("parameters"))[:600], flush=True)
        self.calls.append({"tools": len(tools), "roles": [m.get("role") for m in msgs], "model": body.get("model")})
        remember = next((t for t in tools if t.endswith("remember") and "memory" in t), None)
        bridge = "tool_call" in tools and not remember   # deferred tools are called through tool_call
        used_tool = any(m.get("role") == "tool" for m in msgs)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)

        def chunk(delta: dict, finish=None) -> bytes:
            return ("data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()),
                                           "model": body.get("model"),
                                           "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
                    + "\n\n").encode()

        if (remember or bridge) and not used_tool and any(m.get("role") == "user" and "choy" in str(m.get("content")) for m in msgs):
            args = {"text": FACT, "kind": "preference"}
            name, arguments = (remember, args) if remember else (
                "tool_call", {"calls": [{"name": "mcp__memory__remember", "arguments": args}]})
            await resp.write(chunk({"role": "assistant", "tool_calls": [{
                "index": 0, "id": "call_1", "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)}}]}))
            await resp.write(chunk({}, "tool_calls"))
        else:
            await resp.write(chunk({"role": "assistant", "content": FINAL if used_tool else "OK"}))
            await resp.write(chunk({}, "stop"))
        await resp.write(b"data: [DONE]\n\n")
        return resp

    async def start(self) -> None:
        app = web.Application()
        app.router.add_post("/v1/chat/completions", self.chat)
        app.router.add_get("/v1/models", lambda r: web.json_response({"data": [{"id": "fake/model"}]}))
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]


async def main() -> int:
    from dictator.app.wiring import build_harness
    from dictator.core.harness import Harness

    up = FakeUpstream()
    await up.start()
    h = Harness()
    cfg_path = h.paths.config
    backup = cfg_path.with_suffix(".smoke-backup") if cfg_path.exists() else None
    if backup:
        shutil.copy2(cfg_path, backup)
    h.config_store.load()
    h.config_store.set(runMode="native", provider="custom", llmBaseURL=f"http://127.0.0.1:{up.port}/v1",
                       model="fake/model", providerConfigured=True)
    h.secrets.set("llm-custom", TEST_KEY)
    code = 1
    try:
        build_harness(harness=h, headless=True)
        h.on_status(lambda s: print(f"[status] {s.phase}: {s.detail}", flush=True))
        await h.start()
        runtime = h.components["runtime"]
        t0 = time.time()
        ok = await runtime.start()
        print(f"[boot] ok={ok} in {time.time() - t0:.1f}s", flush=True)
        if ok:
            await h.turns.reset("smoke-full")   # a fresh Hermes session every run
            t1 = time.time()
            reply = ""
            async for line in h.turns.message("smoke-full", "Men ko'k choyni yaxshi ko'raman, eslab qol.",
                                              temporary=False):
                print("[turn]", json.dumps(line, ensure_ascii=False)[:200], flush=True)
                reply = line.get("reply", reply)
            mem = h.components["memory"]
            facts = [m for m in mem.list() if "choy" in json.dumps(m, ensure_ascii=False)]
            print(f"[turn] {time.time() - t1:.1f}s; upstream calls: {len(up.calls)}; tools offered: "
                  f"{up.calls[0]['tools'] if up.calls else 0}")
            print("[upstream] real key injected:", all(a == f"Bearer {TEST_KEY}" for a in up.auth))
            print("[memory]", facts[:1])
            if reply == FINAL and facts and all(a == f"Bearer {TEST_KEY}" for a in up.auth):
                code = 0
            for f in facts:
                mem.forget(f["id"])
        await runtime.stop()
        await h.stop()
    finally:
        h.secrets.delete("llm-custom")
        if backup:
            shutil.move(backup, cfg_path)
        else:
            cfg_path.unlink(missing_ok=True)
        hist = h.paths.state / "chats" / "smoke-full.json"
        hist.unlink(missing_ok=True)
        h.turns and h.turns.sessions.drop("telegram-chat-smoke-full")
    print("[result]", "PASS" if code == 0 else "FAIL")
    return code


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
