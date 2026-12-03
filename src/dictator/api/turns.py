"""The turn pipeline: one user message -> one agent turn, streamed (port of ClientServer /v1/message + LiveTurns
+ AgentLink.deliver). Implements contracts.TurnService for the desktop chat, the bot, the CLI and the API.

Stream lines (same as upstream NDJSON, docs/study/03 §1.4):
  {"turn": id} · {"transcript"} · {"queued", "position"} / {"started"} · {"progress": {...}} · {"delta"}
  · final: {"reply", "direct"?} | {"error"} | {"stopped"}
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import time
from typing import Any, AsyncIterator

from ..agent.link import AgentError, HermesLink, SessionGone
from ..agent.sessions import AgentSessions, chat_session_key
from ..contracts import AgentEvent, TurnLine
from ..core.harness import Harness
from .history import ChatHistory
from .uploads import FileUploadStore, UploadLimit

NO_REPLY = "NO_REPLY"
_turn_ids = itertools.count(1)

PLAN_WRAPPER = (
    "[Plan mode: research and plan only. Read, search and think, but change nothing: don't send, edit, delete, "
    "install, write files or run commands that change state. End with a numbered plan and ask the user to "
    "approve it.]\n\n"
)
BYPASS_NOTE = ("[Bypass permissions is on: the user has pre-approved your actions. Don't ask whether to go ahead, "
               "don't ask for confirmation and don't stop to check before acting: do the whole task and report what "
               "you did. Ask only when you truly can't continue without information only the user has.]")
TEMPORARY_NOTE = ("[This is a temporary chat: nothing from it is remembered after it ends. Don't save memories "
                  "from it.]\n\n")


class _ChatQueue:
    """Serialises turns per chat (ChatLocks upstream) and reports the waiting position."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.waiting = 0


class Turns:
    def __init__(self, harness: Harness, link: HermesLink):
        self.h = harness
        self.link = link
        self.sessions = AgentSessions(harness.paths.state_file("sessions.json"))
        self.history = ChatHistory(harness.paths.state / "chats")
        self.uploads = FileUploadStore(harness.paths.uploads)
        self._queues: dict[str, _ChatQueue] = {}
        self._runs: dict[str, str] = {}           # session key -> current Hermes run id
        self._tasks: dict[str, asyncio.Task] = {}  # session key -> running consumer
        self._notes: dict[str, list[str]] = {}     # chat -> "Updates since the user's last message"
        self._stopping: set[str] = set()

    # ------------------------------------------------------------------ helpers
    def _queue(self, key: str) -> _ChatQueue:
        return self._queues.setdefault(key, _ChatQueue())

    def add_note(self, chat: str, note: str) -> None:
        self._notes.setdefault(chat, []).append(note)

    async def _memory_parts(self, chat: str, text: str, new_session: bool, temporary: bool) -> list[str]:
        memory = self.h.components.get("memory")
        parts: list[str] = []
        if memory is None:
            return parts
        if new_session and not temporary:
            try:
                card = memory.card()
            except Exception:
                card = ""
            if card:
                parts.append("[What you remember about the user, from the memory on their PC:]\n" + card)
        try:
            ctx = await asyncio.wait_for(memory.context(chat, text, deadline=1.5), timeout=2.0)
        except Exception:
            ctx = ""
        if ctx:
            parts.append("[Possibly related, from the memory on the user's PC; ignore what doesn't fit:]\n" + ctx)
        return parts

    def _prompt(self, chat: str, text: str, *, new_session: bool, temporary: bool, memory_parts: list[str],
                seed: str) -> str:
        parts: list[str] = []
        if new_session and temporary:
            parts.append(TEMPORARY_NOTE.strip())
        parts += memory_parts
        if new_session and seed:
            parts.append("[This chat so far, as the user sees it:]\n" + seed)
        notes = self._notes.pop(chat, [])
        if notes:
            parts.append("[Updates since the user's last message:]\n" + "\n".join(notes))
        if self._bypass():
            parts.append(BYPASS_NOTE)
        parts.append(text)
        return "\n\n".join(parts)

    def _bypass(self) -> bool:
        fn = getattr(self.h, "bypass_permissions", None)
        try:
            return bool(fn()) if fn else False
        except Exception:  # noqa: BLE001
            return False

    async def _transcribe(self, audio: bytes) -> tuple[str, str]:
        for t in self.h.transcribers:
            try:
                tr = await t.transcribe(audio, None)
                if tr.text.strip():
                    return tr.text.strip(), tr.language
            except Exception as e:
                self.h.log("voice", f"{t.name} failed: {e}")
        return "", ""

    # ------------------------------------------------------------------ TurnService
    async def message(self, chat: str, text: str, *, files: list[dict[str, Any]] | None = None,
                      audio: bytes | None = None, own: str | None = None, agent: str | None = None,
                      plan: bool = False, temporary: bool = False) -> AsyncIterator[TurnLine]:
        turn = f"t{int(time.time())}-{next(_turn_ids)}"
        yield {"turn": turn}
        text = text or ""
        if audio:
            transcript, _lang = await self._transcribe(audio)
            if not transcript and not text:
                yield {"error": "No speech was recognised in the voice message."}
                return
            yield {"transcript": transcript}
            text = (transcript + ("\n\n" + text if text else "")).strip()

        if files:
            try:
                decoded = [{**f, "data": f["data"] if isinstance(f["data"], bytes) else base64.b64decode(f["data"])}
                           for f in files]
                ups = self.uploads.add_many(decoded)
            except (UploadLimit, ValueError, KeyError) as e:
                yield {"error": str(e)}
                return
            listing = "\n".join(f"- {u.name} ({u.mime}, {len(u.data)} bytes): id {u.id}" for u in ups)
            text += ("\n\n[The user attached files. Open one with mcp__telegram__open_attachment {\"id\": \"<id>\"}, "
                     "which saves it to ~/uploads:]\n" + listing)

        stripped = text.strip()
        if stripped.startswith("/") and not files and not audio:
            res = await self.command(stripped, chat)
            if res.get("prompt") and not res.get("handled"):
                # A plugin /command expands to a prompt for the agent (PluginCommand.expand upstream).
                text = stripped = str(res["prompt"])
            elif res.get("handled"):
                if not temporary:
                    self.history.append(chat, "user", stripped)
                    self.history.append(chat, "assistant", res.get("reply", ""))
                yield {"reply": res.get("reply", ""), "direct": True}
                return
        if stripped.startswith("/plan "):
            plan, text = True, stripped[6:]

        if not temporary:
            self.history.append(chat, "user", own or text)

        # Fast path: simple Telegram reads answered without the model.
        fast = self.h.components.get("fast_path")
        if fast and not files and not plan and not agent and self.h.config.telegramFastPath:
            try:
                direct = await fast(self.h, chat, text)
            except Exception as e:
                self.h.log("fastpath", f"failed: {e}")
                direct = None
            if direct and direct.get("reply"):
                if not temporary:
                    self.history.append(chat, "assistant", direct["reply"])
                yield {"reply": direct["reply"], "direct": True}
                return

        key = chat_session_key(chat, agent)
        q = self._queue(key)
        if q.lock.locked():
            q.waiting += 1
            yield {"queued": True, "position": q.waiting}
        async with q.lock:
            if q.waiting:
                q.waiting -= 1
            yield {"started": True}
            body = (PLAN_WRAPPER if plan else "") + text
            async for line in self._run(chat, key, body, temporary=temporary, user_text=own or text, agent=agent):
                yield line

    def _proxy_sessions(self):
        """The proxy's run registry (ProxySessions): tool calls are attributed to the running session through it."""
        return getattr(self.h.components.get("proxy"), "sessions", None)

    async def _run(self, chat: str, key: str, text: str, *, temporary: bool, model: str = "hermes-agent",
                   record: bool = True, user_text: str | None = None,
                   agent: str | None = None) -> AsyncIterator[TurnLine]:
        for attempt in (1, 2):
            session_id = self.sessions.get(key)
            new_session = session_id is None
            if new_session:
                session_id = self.sessions.new_id()
            memory_parts = await self._memory_parts(chat, text, new_session, temporary)
            prompt = self._prompt(chat, text, new_session=new_session, temporary=temporary,
                                  memory_parts=memory_parts, seed=self.history.seed(chat) if new_session else "")
            out: list[str] = []
            runs = self._proxy_sessions()
            if runs is not None:
                runs.begin(key, chat=chat, agent=agent, hermes_session=session_id, user_text=user_text)
            try:
                async for ev in self.link.stream(session_key=key, session_id=session_id, text=prompt, model=model):
                    line = self._line(key, ev, out)
                    if ev.type == "session_id" and ev.text:
                        self.sessions.set(key, ev.text)
                        if runs is not None:
                            runs.bind(ev.text, key)
                    if line is not None:
                        yield line
                    if ev.type == "error":
                        return
                if new_session and self.sessions.get(key) is None:
                    self.sessions.set(key, session_id)
            except SessionGone:
                self.sessions.drop(key)
                if attempt == 1:
                    continue
                yield {"error": "The agent lost this conversation; please send it again."}
                return
            except asyncio.CancelledError:
                yield {"stopped": True}
                raise
            except AgentError as e:
                yield {"error": str(e)}
                return
            except Exception as e:  # network trouble talking to the agent
                yield {"error": f"The agent is not reachable: {e}"}
                return
            finally:
                self._runs.pop(key, None)
                if runs is not None:
                    runs.end(key)
            reply = "".join(out).strip()
            if key in self._stopping:
                self._stopping.discard(key)
                if reply and not temporary and record:
                    self.history.append(chat, "assistant", reply, stopped=True)
                yield {"stopped": True, "partial": reply}
                return
            if reply == NO_REPLY:
                yield {"reply": "", "silent": True}
                return
            if not temporary and record:
                self.history.append(chat, "assistant", reply)
                memory = self.h.components.get("memory")
                if memory is not None:
                    try:
                        await memory.record_turn(chat, text, reply)
                    except Exception as e:
                        self.h.log("memory", f"record_turn failed: {e}")
            yield {"reply": reply}
            return

    def _line(self, key: str, ev: AgentEvent, out: list[str]) -> TurnLine | None:
        if ev.type == "delta":
            if not ev.text:
                return None
            out.append(ev.text)
            return {"delta": ev.text}
        if ev.type == "run_id":
            self._runs[key] = ev.text
            return None
        if ev.type == "tool":
            d = ev.data
            return {"progress": {"type": "tool", "id": d.get("toolCallId", ""), "status": d.get("status", ""),
                                 "tool": d.get("tool", ""), "emoji": d.get("emoji", ""), "label": d.get("label", "")}}
        if ev.type == "status":
            return {"progress": {"type": "status", "kind": ev.data.get("kind", ""), "text": ev.text}}
        if ev.type == "error":
            return {"error": ev.text}
        return None

    async def cancel(self, chat: str, agent: str | None = None) -> bool:
        key = chat_session_key(chat, agent)
        run = self._runs.get(key)
        if run:
            self._stopping.add(key)
            await self.link.stop_run(run)
            return True
        return False

    async def reset(self, chat: str, agent: str | None = None) -> None:
        key = chat_session_key(chat, agent)
        await self.cancel(chat, agent)
        old = self.sessions.drop(key)
        if old:
            await self.link.delete_session(old)
        self.history.clear(chat)

    async def command(self, text: str, chat: str | None = None) -> dict[str, Any]:
        word = text.split()[0].lower() if text.split() else ""
        if word in ("/new", "/reset"):
            if chat:
                await self.reset(chat)
            return {"handled": True, "reply": "Yangi suhbat boshlandi."}
        if word == "/stop":
            stopped = await self.cancel(chat) if chat else False
            return {"handled": True, "reply": "To'xtatildi." if stopped else "Hozir hech narsa bajarilmayapti."}
        if word == "/bypass":
            arg = text.split()[1].lower() if len(text.split()) > 1 else ""
            if arg in ("off", "o'chir", "ochir", "0"):
                self.h.set_bypass_permissions(False)
                return {"handled": True, "reply": "Bypass o'chirildi: endi tasdiqlashlar yana so'raladi."}
            if arg in ("on", "yoq", "1"):
                if not (chat or "").startswith("local-"):
                    return {"handled": True, "reply": "Bypass'ni faqat kompyuterdagi Dictator'da yoqish mumkin "
                                                       "(Agent kompyuteri sahifasi yoki ☰ menyu). O'chirish: /bypass off"}
                self.h.set_bypass_permissions(True)
                return {"handled": True, "reply": "Bypass yoqildi: agent endi hech narsani so'ramaydi."}
            on = self.h.bypass_permissions()
            return {"handled": True, "reply": ("Bypass yoqilgan: agent ruxsat so'ramaydi. O'chirish: /bypass off"
                                               if on else "Bypass o'chiq: tasdiqlashlar so'raladi.")}
        if word == "/status":
            st = self.h.status
            try:
                from ..winctl.winutil import session_locked

                locked = session_locked()
            except Exception:  # noqa: BLE001
                locked = None
            pc = {True: " Kompyuter: qulflangan (agent ishlayveradi).", False: " Kompyuter: ochiq."}.get(locked, "")
            bypass = " Bypass: yoqilgan." if self.h.bypass_permissions() else ""
            return {"handled": True, "reply": f"Holat: {st.phase}. {st.detail}".strip() + pc + bypass}
        for handler in list(self.h.command_handlers):
            try:
                res = await handler(self.h, text, chat)
            except Exception as e:
                self.h.log("command", f"{text.split()[0]} failed: {e}")
                return {"handled": True, "reply": f"Buyruq bajarilmadi: {e}"}
            if res and (res.get("handled") or res.get("prompt")):
                return res
        if word == "/commands":
            return {"handled": True, "reply": "/new, /reset, /stop, /status, /bypass [on|off], /plan <vazifa>, "
                                               "/commands"}
        return {"handled": False}

    async def run_detached(self, session_key: str, text: str, *, model: str = "hermes-agent",
                           chat: str | None = None) -> str:
        reply = ""
        async for line in self._run(chat or session_key, session_key, text, temporary=True, model=model,
                                    record=False):
            if "reply" in line:
                reply = line["reply"]
            elif "error" in line:
                raise AgentError(line["error"])
        return reply


def install(harness: Harness, link: HermesLink) -> Turns:
    turns = Turns(harness, link)
    harness.turns = turns
    harness.agent_link = link
    harness.components["uploads"] = turns.uploads
    harness.components["history"] = turns.history
    return turns
