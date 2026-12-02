"""End-to-end smoke test of the docker runtime with a fake proxy + fake model (no API key needed).

  uv run python scripts/smoke_docker.py

Starts the real Hermes gateway installed in %LOCALAPPDATA%\\Dictator\\hermes, sends one message through the
turn pipeline, prints the streamed lines, and stops. The fake model answers every request with a fixed text;
the fake proxy enforces the relay token exactly like the real one must.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from pathlib import Path

from fake_proxy import REPLY, FakeProxy

from dictator.agent.docker_runtime import DockerRuntime
from dictator.agent.link import HermesLink
from dictator.api.turns import Turns
from dictator.core.harness import Harness


async def main() -> int:
    import os

    from dictator.core.paths import Paths

    h = Harness(Paths(Path(os.environ["LOCALAPPDATA"]) / "Dictator-docker-smoke"))
    h.config_store.set(runMode="docker", internet=False)
    h.on_status(lambda s: print(f"[status] {s.phase}: {s.detail}", flush=True))
    proxy = FakeProxy()
    await proxy.start()
    h.components["proxy"] = proxy
    runtime = DockerRuntime(h)
    h.components["runtime"] = runtime
    proxy.guest_files = runtime.guest_files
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
