"""dictator.proxy: the host model proxy, /harness/* routes, ChatGPT plan bridge, injection guard, tool learning.

Registered components (see `install`):
    harness.components["proxy"]     ProxyServer   (.port, .relay_token, .root_token, .rotate_tokens(), .sessions,
                                                   .guard, .learning, .recipes, .chatgpt, .lockdown_status())
    harness.components["vm_jobs"]   VMJobQueue    (contracts.VMJobs)
    harness.components["llm"]       HostLLMClient (contracts.LLMClient)
    harness.components["seal"]      core.seal.Seals
"""
# ruff: noqa: BLE001 - a broken store, desk or hook must never take the proxy down
from __future__ import annotations

from typing import Any

from .llm_client import HostLLMClient
from .server import ProxyServer

__all__ = ["HostLLMClient", "ProxyServer", "install"]


def install(harness: Any) -> ProxyServer:
    from ..core.seal import Seals

    seals = harness.components.get("seal")
    if seals is None:
        seals = Seals(harness)
        harness.components["seal"] = seals
    server = ProxyServer(harness)
    harness.components["proxy"] = server
    harness.components["vm_jobs"] = server.vm_jobs
    harness.components["llm"] = HostLLMClient(server)

    def on_rejected(file: str, aside: str | None) -> None:
        harness.set_status(seal_rejected={"file": file, "aside": aside})

    seals.state.on_rejected = on_rejected

    async def startup() -> None:
        try:
            seals.migrate()
        except Exception as e:
            harness.log("seal", f"couldn't check the sealed settings: {e!r}")
        await server.start()

    async def shutdown() -> None:
        await server.stop()

    harness.on_startup(startup)
    harness.on_shutdown(shutdown)
    return server
