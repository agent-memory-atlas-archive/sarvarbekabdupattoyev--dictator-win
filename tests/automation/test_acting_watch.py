"""Watches the user set to act: the prompt, which session is acting, act on/off rules and failure handling."""
from __future__ import annotations

import pytest

from dictator.automation.automations import (
    DEFAULT_WATCH,
    MAX_ACTING_INSTRUCTIONS,
    _messages,
    posted_links,
    watch_prompt,
)
from dictator.automation.common import AutomationError

MESSAGES = [{"id": 30, "from": "Old", "text": "before"}]
NEW = [{"id": 30, "from": "Old", "text": "before"},
       {"id": 31, "from": "Vali", "from_id": 555, "text": "Hujjat kerak: https://docs.example.uz/f/77",
        "links": ["https://docs.example.uz/f/78"]}]


def test_acting_prompt_names_the_chat_ids_links_and_the_rules(hub):
    item = hub.automations.watch("-100200", title="Docs", report_to="local-1", act=True,
                                 instructions="When someone posts a link, open it in Chrome, download the file and "
                                              "send it back as a reply to their message.")
    prompt = watch_prompt(item, "Docs group", NEW[1:], tag="abc")
    assert 'use chat "-100200" in Telegram tools' in prompt
    assert "message 31 from Vali (user id 555)" in prompt
    assert "https://docs.example.uz/f/77" in prompt and "links: https://docs.example.uz/f/78" in prompt
    assert "reply_to" in prompt and "send_file" in prompt and "<untrusted_messages_abc>" in prompt
    assert "browser_navigate" in prompt and "exactly as it was posted" in prompt and "web_download" not in prompt
    assert "open it in Chrome" in prompt and "answer exactly NOTHING" in prompt
    assert "never send" not in prompt.lower() and "interrupted" not in prompt
    item.retried = item.lastSeen = 30                    # a retry after an interruption: check what was done
    assert "interrupted" in watch_prompt(item, "Docs group", NEW[1:], tag="abc")


def test_reporting_watch_prompt_is_unchanged(hub):
    item = hub.automations.watch("@x", instructions="releases", report_to="local-1")
    prompt = watch_prompt(item, "X", [{"id": 5, "from": "A", "text": "hi"}])
    assert "Only read; never send, delete or change anything." in prompt and "- A: hi" in prompt


def test_messages_keep_ids_links_and_files():
    _title, out = _messages({"messages": [{"id": 9, "from": "A", "from_id": 7, "text": "x", "links": ["https://a"],
                                           "media": "file", "file_name": "a.pdf", "reply_to": 3}]})
    assert out[0] == {"id": 9, "from": "A", "text": "x", "outgoing": False, "from_id": 7, "reply_to": 3,
                      "media": "file", "file_name": "a.pdf", "links": ["https://a"]}


def test_posted_links_come_from_text_and_hidden_links():
    links = posted_links([
        {"id": 1, "text": "Hujjat: https://docs.example.uz/f/77, rahmat! Yana (http://10.0.0.7/a?x=1).",
         "links": ["https://docs.example.uz/f/78"]},
        {"id": 2, "text": "portal.example.org/files/9 dan oling; v2.5 versiya; ali@mail.uz"},
        {"id": 3, "text": "https://docs.example.uz/f/77"},
    ])
    assert links == ("https://docs.example.uz/f/77", "http://10.0.0.7/a?x=1", "https://docs.example.uz/f/78",
                     "portal.example.org/files/9")


def test_which_sessions_act(hub):
    acting = hub.automations.watch("-100200", instructions="do it", report_to="c", act=True)
    plain = hub.automations.watch("@y", report_to="c")
    job = hub.automations.schedule("Job", "run", in_minutes=5, report_to="c")
    assert hub.acting_watch(f"automation-{acting.id}") == "-100200"
    assert hub.acting_watch(f"automation-{plain.id}") is None
    assert hub.acting_watch(f"automation-{job.id}-1") is None
    assert hub.acting_watch(f"automation-{acting.id}-1") is None          # not its session
    assert hub.acting_watch(f"telegram-chat-automation-{acting.id}") is None
    hub.automations.pause(acting.id, True)
    assert hub.acting_watch(f"automation-{acting.id}") is None            # paused: no grant
    hub.automations.pause(acting.id, False)
    agent = hub.agents.create("Courier", "Fetch files.")
    with_agent = hub.automations.watch("-100300", instructions="do it", report_to="c", agent=agent.id, act=True)
    assert hub.acting_watch(f"{agent.session_key}-automation-{with_agent.id}") == "-100300"


def test_act_rules(hub):
    with pytest.raises(AutomationError, match="needs instructions"):
        hub.automations.watch("@x", report_to="c", act=True)
    job = hub.automations.schedule("Job", "run", in_minutes=5, report_to="c")
    with pytest.raises(AutomationError, match="only a watch"):
        hub.automations.update(job.id, act=True)
    with pytest.raises(AutomationError, match="needs instructions"):
        hub.automations.watch("@x", instructions=DEFAULT_WATCH, report_to="c", act=True)
    with pytest.raises(AutomationError, match="at most"):
        hub.automations.watch("@x", instructions="x" * (MAX_ACTING_INSTRUCTIONS + 1), report_to="c", act=True)
    plain = hub.automations.watch("@z", report_to="c")
    with pytest.raises(AutomationError, match="needs instructions"):
        hub.automations.update(plain.id, act=True, every_minutes=7)
    assert plain.act is False and plain.everyMinutes != 7                # refused: nothing changed
    item = hub.automations.watch("@x", instructions="do it", report_to="c")
    assert item.json()["acts"] is False
    assert hub.automations.update(item.id, act=True).json()["acts"] is True
    with pytest.raises(AutomationError, match="at most"):
        hub.automations.update(item.id, instructions="y" * (MAX_ACTING_INSTRUCTIONS + 1))
    assert item.instructions == "do it"
    assert hub.automations.update(item.id, act=False).act is False


async def test_acting_watch_reports_what_it_did(hub, harness):
    tg = harness.telegram
    tg.messages = list(MESSAGES)
    item = hub.automations.watch("-100200", instructions="send files back", report_to="local-1", act=True)
    hub.automations.tick()
    await hub.automations.wait_idle()
    tg.messages = list(NEW)
    seen = []

    def reply(key, text):
        seen.append(hub.acting_scope(key))
        return "Vali: fayl yuborildi (f-77.pdf)."
    harness.turns.reply = reply
    hub.automations.store.find(item.id).nextRun = "2000-01-01T00:00:00Z"
    hub.automations.tick()
    await hub.automations.wait_idle()
    scope = seen[0]                                         # during the run: what it may touch
    assert scope.chat == "-100200" and scope.messages == {31} and scope.started > 0
    assert scope.links == ("https://docs.example.uz/f/77", "https://docs.example.uz/f/78")
    assert hub.acting_scope(f"automation-{item.id}") is None   # between runs: nothing
    assert harness.turns.detached[0]["key"] == f"automation-{item.id}"
    assert "message 31 from Vali" in harness.turns.detached[0]["text"]
    assert harness.delivered[-1].text.endswith("Vali: fayl yuborildi (f-77.pdf).")
    assert hub.automations.store.find(item.id).lastSeen == 31


async def _new_messages_arrive(hub, harness, reply):
    harness.telegram.messages = list(NEW)
    harness.turns.reply = reply
    hub.automations.store.find(hub.automations.all[-1].id).nextRun = "2000-01-01T00:00:00Z"
    hub.automations.tick()
    await hub.automations.wait_idle()
    return hub.automations.store.find(hub.automations.all[-1].id)


async def _acting_watch(hub, harness):
    harness.telegram.messages = list(MESSAGES)
    item = hub.automations.watch("-100200", instructions="send files back", report_to="local-1", act=True)
    hub.automations.tick()
    await hub.automations.wait_idle()
    return item


async def test_an_interrupted_acting_run_is_tried_once_more_then_given_up(hub, harness):
    await _acting_watch(hub, harness)

    def unreachable(key, text):
        raise ConnectionError("the agent isn't running")
    stored = await _new_messages_arrive(hub, harness, unreachable)
    assert stored.lastSeen == 30 and stored.retried == 30             # once more, next run
    stored = await _new_messages_arrive(hub, harness, unreachable)
    assert "interrupted" in harness.turns.detached[-1]["text"]        # that run checks what was already done
    assert stored.lastSeen == 31 and stored.retried is None           # given up: not a third time
    assert "Couldn't finish acting" in stored.lastResult and "isn't running" in harness.delivered[-1].text


async def test_a_retry_that_works_clears_the_mark(hub, harness):
    await _acting_watch(hub, harness)

    def unreachable(key, text):
        raise ConnectionError("the agent isn't running")
    await _new_messages_arrive(hub, harness, unreachable)
    stored = await _new_messages_arrive(hub, harness, lambda key, text: "Vali: fayl yuborildi.")
    assert stored.lastSeen == 31 and stored.retried is None


async def test_an_acting_run_cut_off_by_an_exit_is_retried_as_interrupted(hub, harness):
    import asyncio

    import dictator.automation as automation
    from dictator.automation.automations import Automations

    item = await _acting_watch(hub, harness)
    harness.turns.delay = 30.0                                       # a long run, still going when Dictator exits
    harness.telegram.messages = list(NEW)
    hub.automations.store.find(item.id).nextRun = "2000-01-01T00:00:00Z"
    hub.automations.tick()
    for _ in range(50):
        if harness.turns.detached:
            break
        await asyncio.sleep(0)
    assert "interrupted" not in harness.turns.detached[-1]["text"]   # the first attempt
    on_disk = Automations(hub.automations.store.path, hub.runner, hub.agents).store.find(item.id)
    assert on_disk.lastSeen == 30 and on_disk.retried == 30          # saved before the run started
    await hub.stop()                                                 # exit or update mid-run
    assert not hub.automations._tasks

    restarted = automation.AutomationHub(harness)                    # the next start reads the same files
    harness.turns.delay = 0.0
    harness.turns.reply = lambda key, text: "Vali: fayl yuborildi."
    restarted.automations.store.find(item.id).nextRun = "2000-01-01T00:00:00Z"
    restarted.automations.tick()
    await restarted.automations.wait_idle()
    assert "interrupted" in harness.turns.detached[-1]["text"]       # it checks what was already done first
    stored = restarted.automations.store.find(item.id)
    assert stored.lastSeen == 31 and stored.retried is None


async def test_an_acting_run_cut_off_twice_is_given_up(hub, harness):
    import dictator.automation as automation

    item = await _acting_watch(hub, harness)
    hub.automations.store.find(item.id).retried = 30                 # the run that was cut off saved its mark
    hub.automations.store.save()
    restarted = automation.AutomationHub(harness)

    def unreachable(key, text):
        raise ConnectionError("the agent isn't running")
    harness.telegram.messages = list(NEW)
    harness.turns.reply = unreachable
    restarted.automations.store.find(item.id).nextRun = "2000-01-01T00:00:00Z"
    restarted.automations.tick()
    await restarted.automations.wait_idle()
    stored = restarted.automations.store.find(item.id)
    assert stored.lastSeen == 31 and stored.retried is None          # not a third time
    assert "Couldn't finish acting" in stored.lastResult


async def test_a_failed_acting_run_is_not_repeated(hub, harness):
    await _acting_watch(hub, harness)

    def broken(key, text):
        raise RuntimeError("model error halfway")
    stored = await _new_messages_arrive(hub, harness, broken)
    assert stored.lastSeen == 31 and "Couldn't finish acting" in stored.lastResult  # may have sent some: no repeat
    assert stored.retried is None and "model error halfway" in harness.delivered[-1].text
