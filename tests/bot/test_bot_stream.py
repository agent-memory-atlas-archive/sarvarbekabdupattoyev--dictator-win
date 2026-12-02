"""Study 04 §23 cases 26-39: streaming, edits, 429, halting, overflow, final replace, thinking drafts, rich."""
from typing import Any

from dictator.telegram.bot import fmt
from dictator.telegram.bot.api import APIError
from dictator.telegram.bot.stream import ReplyStream


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


class RecordingAPI:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.next_id = 101
        self.fail: dict[str, list[APIError]] = {}

    def _maybe_fail(self, method: str) -> None:
        q = self.fail.get(method)
        if q:
            raise q.pop(0)

    async def send_message(self, chat, formatted, **extra):
        self.calls.append(("sendMessage", {"text": formatted.text, "entities": formatted.entities}))
        self._maybe_fail("sendMessage")
        mid = self.next_id
        self.next_id += 1
        return mid

    async def edit_message_text(self, chat, message, formatted, **extra):
        self.calls.append(("editMessageText", {"id": message, "text": formatted.text, "entities": formatted.entities}))
        self._maybe_fail("editMessageText")

    async def delete_message(self, chat, message):
        self.calls.append(("deleteMessage", {"id": message}))
        self._maybe_fail("deleteMessage")

    async def send_message_draft(self, chat, draft, formatted):
        self.calls.append(("sendMessageDraft", {"chat_id": chat, "draft_id": draft, "text": formatted.text,
                                                "entities": formatted.entities}))
        self._maybe_fail("sendMessageDraft")

    async def send_rich_message_draft(self, chat, draft, blocks):
        self.calls.append(("sendRichMessageDraft", {"chat_id": chat, "draft_id": draft,
                                                    "rich_message": {"blocks": blocks}}))
        self._maybe_fail("sendRichMessageDraft")

    async def send_rich_message(self, chat, markdown):
        self.calls.append(("sendRichMessage", {"markdown": markdown}))
        self._maybe_fail("sendRichMessage")
        return 900

    def of(self, method):
        return [p for m, p in self.calls if m == method]

    def methods(self):
        return [m for m, _ in self.calls]


def refused(desc="Bad Request: nope", code=400):
    return APIError("refused", code, desc)


def make(**kw):
    clock = Clock()
    api = RecordingAPI()
    s = ReplyStream(api, 42, now=clock.now, sleep=clock.sleep, **kw)  # type: ignore[arg-type]
    return s, api, clock


async def test_whitespace_never_sends_and_first_message_timing():
    s, api, clock = make()
    await s.append("   \n ")
    assert api.calls == []
    await s.append("Sure")
    assert api.calls == []
    clock.t += 0.65
    await s.append(", one sec")
    assert api.of("sendMessage")[0]["text"] == "Sure, one sec"
    s2, api2, _ = make()
    await s2.append("x" * 45)
    assert api2.of("sendMessage")[0]["text"] == "x" * 45


async def test_edits_spaced_and_only_on_change():
    s, api, clock = make()
    await s.append("a" * 45)
    await s.append("b")
    assert len(api.calls) == 1
    clock.t += 1.2
    await s.pump()
    assert api.of("editMessageText")[0]["text"] == "a" * 45 + "b"
    clock.t += 1.3
    await s.pump()
    assert len(api.of("editMessageText")) == 1 and api.methods().count("sendMessage") == 1


async def test_429_holds_then_catches_up():
    s, api, clock = make()
    await s.append("a" * 45)
    api.fail["editMessageText"] = [APIError("rate_limited", 429, "slow", retry_after=5)]
    clock.t += 1.2
    await s.append("b")
    assert len(api.of("editMessageText")) == 1
    clock.t += 2
    await s.append("c")
    assert len(api.of("editMessageText")) == 1  # silent inside retry_after
    clock.t += 3.1
    await s.pump()
    assert api.of("editMessageText")[-1]["text"] == "a" * 45 + "bc"


async def test_refused_edit_halts_and_final_comes_as_new_message():
    s, api, clock = make()
    await s.append("a" * 45)
    api.fail["editMessageText"] = [refused(), refused()]
    clock.t += 1.2
    await s.append("more")
    assert s.phase == "halted"
    clock.t += 1.2
    await s.append(" text")
    assert len(api.of("editMessageText")) == 1
    await s.finish("final answer")
    assert api.of("sendMessage")[-1]["text"] == "final answer"


async def test_overflow_seals_at_paragraph_and_identical_finish_writes_nothing():
    s, api, clock = make(limit=60)
    first = "First paragraph that is long enough to stream."
    await s.append(first + "\n\nSecond paragraph words here and more")
    clock.t += 1.3
    await s.pump()
    clock.t += 1.3
    await s.pump()
    sends = api.of("sendMessage")
    assert sends[0]["text"] == first
    assert sends[1]["text"] == "Second paragraph words here and more"
    assert all(fmt.u16(p["text"]) <= 60 for _, p in api.calls if "text" in p)
    before = len(api.calls)
    await s.finish(first + "\n\nSecond paragraph words here and more")
    assert len(api.calls) == before


async def test_final_text_wins_and_extra_streamed_message_deleted():
    s, api, clock = make(limit=60)
    await s.append("Word " * 20)
    for _ in range(4):
        clock.t += 1.3
        await s.pump()
    assert len(api.of("sendMessage")) >= 2
    await s.finish("Short final.")
    assert api.of("editMessageText")[-1]["text"] == "Short final."
    assert api.of("deleteMessage")
    s2, api2, _ = make()
    await s2.finish("   ")
    assert api2.of("sendMessage")[0]["text"] == "(no reply)"


async def test_final_429_sleeps_and_retries():
    s, api, clock = make()
    await s.append("a" * 45)
    api.fail["editMessageText"] = [APIError("rate_limited", 429, "x", retry_after=3)]
    await s.finish("done")
    assert clock.slept == [3] and api.of("editMessageText")[-1]["text"] == "done"


async def test_stop_keeps_text_and_nothing_after_done():
    s, api, _clock = make()
    await s.append("Half of the summary is here already")
    await s.stop("⏹ Stopped.")
    assert api.of("sendMessage")[-1]["text"] == "Half of the summary is here already\n\n⏹ Stopped."
    n = len(api.calls)
    await s.append("late delta")
    await s.finish("late")
    assert len(api.calls) == n


async def test_failure_with_nothing_streamed_is_one_message():
    s, api, _ = make()
    await s.stop("⚠️ boom")
    assert [p["text"] for p in api.of("sendMessage")] == ["⚠️ boom"]


async def test_only_closed_spans_carry_entities():
    s, api, _clock = make()
    await s.append("**bold** and **open " + "x" * 40)
    sent = api.of("sendMessage")[0]
    assert [e.type for e in sent["entities"]] == ["bold"]


async def test_final_split_keeps_entities_in_range():
    s, api, _ = make(limit=200)
    code = "\n".join(f"let v{i} = {i}" for i in range(60))
    await s.finish("Intro\n```swift\n" + code + "\n```")
    parts = api.of("sendMessage")
    assert len(parts) > 1
    for p in parts:
        for e in p["entities"]:
            assert e.end <= fmt.u16(p["text"])
    assert all(any(e.language == "swift" for e in p["entities"]) for p in parts[1:])


async def test_thinking_rich_draft_then_steps_and_refresh():
    s, api, clock = make(thinking=True)
    await s.pump()
    d = api.of("sendRichMessageDraft")[0]
    assert set(d) == {"chat_id", "draft_id", "rich_message"}
    assert d["rich_message"]["blocks"][0]["text"] == "Thinking"
    await s.note("step 1")
    assert len(api.of("sendRichMessageDraft")) == 1  # within 1.2 s
    clock.t += 1.2
    for i in range(2, 6):
        await s.note(f"step {i}")
    assert api.of("sendRichMessageDraft")[-1]["rich_message"]["blocks"][0]["text"] == "step 1\nstep 2"
    clock.t += 1.2
    await s.pump()
    assert api.of("sendRichMessageDraft")[-1]["rich_message"]["blocks"][0]["text"] == "step 3\nstep 4\nstep 5"
    n = len(api.of("sendRichMessageDraft"))
    clock.t += 5
    await s.pump()
    assert len(api.of("sendRichMessageDraft")) == n  # unchanged steps wait 20 s
    clock.t += 20
    await s.pump()
    assert len(api.of("sendRichMessageDraft")) == n + 1
    api.fail["sendRichMessageDraft"] = [APIError("rate_limited", 429, "x", retry_after=10)]
    clock.t += 21
    await s.pump()
    clock.t += 5
    await s.note("step 6")
    assert len(api.of("sendRichMessageDraft")) == n + 2  # the 429 attempt only
    await s.append("x" * 50)
    assert api.of("sendMessage")[0]["text"] == "x" * 50
    clock.t += 30
    await s.note("later")
    assert len(api.of("sendRichMessageDraft")) == n + 2  # answer ends drafts
    for _, p in api.calls:
        if "rich_message" in p:
            assert "…" not in p["rich_message"]["blocks"][0]["text"]


async def test_rich_draft_404_degrades_to_plain_in_same_pump():
    s, api, clock = make(thinking=True)
    api.fail["sendRichMessageDraft"] = [refused("Not Found: method not found", 404)]
    await s.pump()
    plain = api.of("sendMessageDraft")
    assert len(plain) == 1 and plain[0]["text"] == "Thinking" and plain[0]["entities"][0].type == "italic"
    clock.t += 1.2
    await s.note("look")
    last = api.of("sendMessageDraft")[-1]
    assert last["text"] == "Thinking\nlook" and [e.type for e in last["entities"]] == ["italic", "blockquote"]
    clock.t += 30
    await s.pump()
    assert len(api.of("sendRichMessageDraft")) == 1  # never rich again
    s2, api2, clock2 = make(thinking=True)
    api2.fail["sendRichMessageDraft"] = [APIError("network", 0, "down")]
    await s2.pump()
    clock2.t += 21
    await s2.pump()
    assert len(api2.of("sendRichMessageDraft")) == 2 and not api2.of("sendMessageDraft")


async def test_both_drafts_refused_thinking_message_becomes_answer():
    s, api, clock = make(thinking=True)
    api.fail["sendRichMessageDraft"] = [refused()]
    api.fail["sendMessageDraft"] = [refused("Bad Request: available only for private chats")]
    await s.pump()
    assert api.of("sendMessage")[0]["text"] == "Thinking…"
    clock.t += 1.3
    await s.finish("The answer")
    assert api.of("editMessageText")[-1]["text"] == "The answer" and len(api.of("sendMessage")) == 1
    s2, api2, _ = make(thinking=True)
    api2.fail["sendRichMessageDraft"] = [refused()]
    api2.fail["sendMessageDraft"] = [refused()]
    await s2.pump()
    await s2.stop("⏹ Stopped.")
    assert api2.of("editMessageText")[-1]["text"] == "⏹ Stopped."


async def test_rich_final_for_tables():
    s, api, _clock = make(rich=True)
    await s.append("Here is <script> the table coming " + "x" * 20)
    table = "Here is <script>\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    await s.finish(table)
    assert "&lt;script>" in api.of("sendRichMessage")[0]["markdown"]
    assert api.of("deleteMessage") == [{"id": 101}]
    s2, api2, _ = make(rich=True)
    api2.fail["sendRichMessage"] = [refused("Bad Request: rich message is not supported")]
    await s2.finish(table)
    sent = api2.of("sendMessage")[-1]
    assert any(e.type == "pre" for e in sent["entities"])
    s3, api3, _ = make(rich=True)
    await s3.finish("short answer")
    assert not api3.of("sendRichMessage")
