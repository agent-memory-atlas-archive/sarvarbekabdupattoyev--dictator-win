"""System-wide dictation (study 05): hold a shortcut, speak, the text is pasted where the cursor is.

Public API for the app / UI:
    from dictator.dictation import DictationService, install
    service = harness.components["dictation"]           # after install(harness)
    service.attach_hud(DictationHUD())                  # dictator.dictation.hud, on the Qt main thread
    service.start() / service.stop() / service.settings / service.update_settings(...) / service.status
    service.check_microphone()                          # onboarding: privacy switch + all-zero capture

`install(harness)` registers the service and the `whisper-local` Transcriber (voice notes from the bot / chat use
the same faster-whisper engine). Dictation starts with the harness when `enabled` is set in state/dictation.json.
"""
from __future__ import annotations

import asyncio
from typing import Any

__all__ = ["DictationService", "install"]


def __getattr__(name: str) -> Any:
    if name == "DictationService":
        from .service import DictationService
        return DictationService
    raise AttributeError(name)


def install(harness: Any) -> Any:
    from .service import DictationService
    service = DictationService(harness)
    harness.components["dictation"] = service
    if service.transcriber not in harness.transcribers:
        harness.transcribers.insert(0, service.transcriber)

    # start() opens the microphone, installs the keyboard hook and spawns the Whisper worker; stop() joins threads
    # and the worker: both block for a while, so they run off the event loop
    async def startup() -> None:
        if service.settings.enabled:
            await asyncio.to_thread(service.start)

    async def shutdown() -> None:
        await asyncio.to_thread(service.stop)

    harness.on_startup(startup)
    harness.on_shutdown(shutdown)
    return service
