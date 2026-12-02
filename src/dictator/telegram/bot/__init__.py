"""Remote-control Telegram bot (study 04). Raw httpx Bot API client; no framework.

`install(harness)` registers the runner as `harness.components["bot"]`, appends its deliverer to
`harness.deliverers` (messages for the bot chats go to the owner's DM), and starts/stops it with the harness. The
approval desks ("bot" with ✅/✖️ buttons, and "bot-notice") are added to `harness.approvals` while a person is paired.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .runner import TelegramBotRunner

if TYPE_CHECKING:
    from ...core.harness import Harness

__all__ = ["TelegramBotRunner", "install"]


def install(harness: Harness, **options: Any) -> TelegramBotRunner:
    runner = TelegramBotRunner(harness, **options)
    harness.components["bot"] = runner

    async def deliver_to_bot(message: Any) -> bool:
        return await runner.deliver(message)

    harness.deliverers.append(deliver_to_bot)
    harness.on_startup(runner.start)
    harness.on_shutdown(runner.shutdown)
    return runner
