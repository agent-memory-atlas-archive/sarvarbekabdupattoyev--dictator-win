"""dictator.update: new versions from GitHub Releases, verified and installed without touching the user's data.

Registered components (see `install`):
    harness.components["updater"]   Updater (.check(), .download(), .install(), .status(), .on_change(), .skip())

The app wires `release_mutex` / `hold_mutex` (the Setup AppMutex) and `quit_app`; see dictator.app.main.
"""
from __future__ import annotations

import asyncio
from typing import Any

from .updater import Release, UpdateError, Updater, newer, parse_version

__all__ = ["Release", "UpdateError", "Updater", "install", "newer", "parse_version"]


def install(harness: Any) -> Updater:
    updater = Updater(harness)
    harness.components["updater"] = updater
    task: dict[str, asyncio.Task] = {}

    async def startup() -> None:
        task["run"] = asyncio.ensure_future(updater.run())

    async def shutdown() -> None:
        running = task.pop("run", None)
        if running is not None:
            running.cancel()

    harness.on_startup(startup)
    harness.on_shutdown(shutdown)
    return updater
