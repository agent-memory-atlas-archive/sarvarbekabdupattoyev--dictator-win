"""Interfaces between Dictator's parts.

Every area (proxy, agent runtime, Telegram, bot, dictation, UI, Windows control) is built against
these types only, so the areas can be developed and tested apart. Do not change a signature here
without updating every implementation; add new optional members instead.

Async code runs on one asyncio loop owned by `dictator.core.harness.Harness` (a background thread
when the Qt UI runs). UI code must hop onto that loop with `Harness.submit()`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# Approvals ("Ask me" rules, Mac-side confirmations, bot ✅/✖️ buttons)
# ---------------------------------------------------------------------------

ConfirmAnswer = Literal["approved", "declined", "expired"]

# Kinds that may be answered remotely from the paired Telegram bot (04-telegram-bot.md §confirmations).
REMOTE_KINDS = frozenset({"send_message", "edit_message", "send_file", "gmail-send", "macfile"})


@dataclass
class ConfirmRequest:
    kind: str                     # e.g. "send_message", "script", "mcp-tool", "egress", "loosen"
    title: str                    # one line, shown bold
    text: str = ""                # details; exact values the agent supplied
    key: str = ""                 # RememberedAnswers key (defaults to f"{kind}|{title}")
    allow_always: bool = True     # show the "Always" checkbox
    remote_ok: bool = False       # may also be answered from the paired bot
    lifetime: float = 170.0       # seconds before it expires as declined
    chat: str | None = None       # chat that caused it, if any
    id: str = ""                  # filled by ApprovalCenter

    def remember_key(self) -> str:
        return self.key or f"{self.kind}|{self.title}"


@dataclass
class ConfirmResult:
    answer: ConfirmAnswer
    always: bool = False
    answered_by: str = ""         # "ui", "bot", "remembered", "timeout"


class ApprovalDesk(Protocol):
    """Somewhere a person can answer a confirmation (the app window, the Telegram bot)."""

    name: str

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        """Return the person's answer, or None if this desk can't show it. Cancelled when another desk wins."""
        ...

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        """Another desk (or the timeout) answered; update what this desk shows."""
        ...


# ---------------------------------------------------------------------------
# Telegram (executor of the agent's Telegram actions; Telethon on Windows)
# ---------------------------------------------------------------------------

class TelegramActionError(Exception):
    """A model-readable failure (e.g. 'The user declined sending this message.')."""


@runtime_checkable
class TelegramExecutor(Protocol):
    @property
    def connected(self) -> bool: ...

    def available_actions(self) -> set[str]:
        """Action names this executor implements (the equivalent of /v1/telegram-tools)."""
        ...

    async def call(self, action: str, params: dict[str, Any], *, account: str | None = None) -> Any:
        """Run one action under the Telegram policy. Raises TelegramActionError for model-readable failures."""
        ...


# ---------------------------------------------------------------------------
# Harness tool services (served to the agent as MCP servers through harness_mcp.py)
# ---------------------------------------------------------------------------

@dataclass
class ToolContext:
    chat: str | None = None           # chat whose turn made the call (from the session key)
    session_key: str = ""
    agent: str | None = None          # custom agent id
    tainted: bool = False             # injection guard: session read others' text + private data
    said: str = ""                    # the user's own words this turn
    source: str = "chat"              # chat | hook | watch | schedule | task


@dataclass
class ToolResult:
    ok: bool
    result: Any = None
    error: str = ""
    fence: str | None = None          # wrap result in <data_<fence>> (untrusted text)
    env: str | None = None            # new secrets.env contents for the guest

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": self.ok}
        if self.ok:
            out["result"] = self.result
        else:
            out["error"] = self.error
        if self.fence:
            out["fence"] = self.fence
        if self.env is not None:
            out["env"] = self.env
        return out


class ToolService(Protocol):
    name: str                         # MCP server id in the guest, e.g. "telegram", "mac", "memory"
    timeout: int                      # seconds (harness_mcp.py waits this long)
    parallel: bool | list[str]        # supports_parallel_tool_calls / which tools may run in parallel
    instructions: str

    def tools(self) -> list[dict[str, Any]]:
        """MCP tool descriptors: {name, description, inputSchema}."""
        ...

    async def call(self, action: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult: ...


# ---------------------------------------------------------------------------
# The agent (Hermes API server inside the container)
# ---------------------------------------------------------------------------

@dataclass
class AgentEvent:
    """One parsed SSE event from Hermes /v1/chat/completions."""
    type: Literal["delta", "tool", "status", "error", "done", "run_id", "session_id"]
    data: dict[str, Any] = field(default_factory=dict)
    text: str = ""


class AgentLink(Protocol):
    async def ready(self) -> bool: ...

    def stream(self, *, session_key: str, session_id: str | None, text: str,
               model: str = "hermes-agent") -> AsyncIterator[AgentEvent]: ...

    async def stop_run(self, run_id: str) -> None: ...


# ---------------------------------------------------------------------------
# Turns (the /v1/message pipeline; used by the UI chat, the bot, the CLI)
# ---------------------------------------------------------------------------

TurnLine = dict[str, Any]   # one NDJSON line: {"delta":..}, {"progress":..}, {"reply":..}, {"error":..}, ...


class TurnService(Protocol):
    def message(self, chat: str, text: str, *, files: list[dict[str, Any]] | None = None,
                audio: bytes | None = None, own: str | None = None, agent: str | None = None,
                plan: bool = False, temporary: bool = False) -> AsyncIterator[TurnLine]: ...

    async def cancel(self, chat: str, agent: str | None = None) -> bool: ...

    async def reset(self, chat: str, agent: str | None = None) -> None: ...

    async def command(self, text: str, chat: str | None = None) -> dict[str, Any]:
        """{handled: True, reply} or {handled: False}."""
        ...


# ---------------------------------------------------------------------------
# Speech to text (dictation and voice notes)
# ---------------------------------------------------------------------------

@dataclass
class Transcript:
    text: str
    language: str = ""
    confidence: float = 0.0


class Transcriber(Protocol):
    name: str

    async def transcribe(self, wav: bytes, languages: list[str] | None = None) -> Transcript: ...


# ---------------------------------------------------------------------------
# Out-of-band delivery (background tasks, automations, timers -> a chat)
# ---------------------------------------------------------------------------

@dataclass
class AssistantMessage:
    chat: str
    text: str = ""
    file: dict[str, Any] | None = None    # {name, mime, data(base64), voice?}
    agent: str | None = None
    agent_name: str | None = None


Deliverer = Callable[[AssistantMessage], Awaitable[bool]]
"""Returns True when it delivered (e.g. the bot for chat -268268, the UI chat window for local chats)."""

BOT_CHAT = "-268268"          # remote-control bot chat id (TelegramBotRunner.chat)
BOT_INLINE_CHAT = "-268269"   # bot inline queries
LOCAL_CHAT = "local-1"        # the desktop app's own AI Assistant chat
