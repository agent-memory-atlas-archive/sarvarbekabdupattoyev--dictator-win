import asyncio
import datetime as dt

import pytest

from dictator.automation import goals as goals_mod
from dictator.automation import loops as loops_mod
from dictator.automation.common import AutomationError, parse_iso

# ---------------------------------------------------------------- /loop parsing

@pytest.mark.parametrize("text,action,prompt,interval", [
    ("", "list", "", None),
    ("list", "list", "", None),
    ("5m check the deploy", "start", "check the deploy", 300),
    ("check the deploy every 2 hours", "start", "check the deploy", 7200),
    ("check the inbox every hour", "start", "check the inbox", 3600),
    ("every 10m look at prices", "start", "look at prices", 600),
    ("check the deploy", "start", "check the deploy", None),
    ("stop all", "stop_all", "", None),
    ("stop #3", "stop", "", None),
])
def test_loop_parse(text, action, prompt, interval):
    cmd = loops_mod.parse(text)
    assert cmd.action == action
    if action == "start":
        assert cmd.prompt == prompt and cmd.interval == interval


def test_loop_parse_rounding_and_errors():
    cmd = loops_mod.parse("30s ping")
    assert cmd.interval == 60 and cmd.note == "minute|30 seconds"
    assert loops_mod.parse("stop now please").action == "invalid"
    assert loops_mod.parse("5m").error == "loop.what"
    assert loops_mod.parse("stop 4").id == 4
    assert loops_mod.describe(86400 * 2) == "2 days" and loops_mod.describe(90 * 60) == "90 min"


# ---------------------------------------------------------------- loops running

async def test_fixed_loop_runs_posts_and_reschedules(hub, harness):
    loop = hub.loops.start("local-1", "check the deploy", 300)
    harness.turns.reply = lambda chat, text: "Deploy finished ✅"
    hub.loops.tick()
    await hub.loops.wait_idle()
    msg = harness.turns.messages[0]
    assert msg["chat"] == "local-1" and msg["own"].startswith("🔁 /loop #")
    assert "[The user started a loop" in msg["text"] and "check the deploy" in msg["text"]
    assert harness.delivered[-1].text == "🔁 **check the deploy**\n\nDeploy finished ✅"
    stored = hub.loops.store.find(loop.id)
    assert stored.runs == 1 and parse_iso(stored.nextRun) > dt.datetime.now(dt.UTC) + dt.timedelta(seconds=290)


async def test_quiet_and_self_paced_decisions(hub, harness):
    loop = hub.loops.start("local-1", "watch prices", None)

    def reply(chat, text):
        result = hub.loops.next(chat="local-1", agent=None, session_key="", delay=10, reason="prices move slowly",
                                stop=False, quiet=False)
        assert result["next_in_seconds"] == 60  # clamped to 60..3600
        return "NO_REPLY"
    harness.turns.reply = reply
    hub.loops.tick()
    await hub.loops.wait_idle()
    stored = hub.loops.store.find(loop.id)
    assert stored.quiet == 1 and stored.reason == "prices move slowly" and not harness.delivered
    # no decision this time: one fallback run in 20 minutes, then the loop ends
    harness.turns.reply = lambda chat, text: "NO_REPLY"
    stored.nextRun = stored.scheduled = "2000-01-01T00:00:00Z"
    hub.loops.tick()
    await hub.loops.wait_idle()
    assert hub.loops.store.find(loop.id).fallback is True
    hub.loops.store.find(loop.id).nextRun = "2000-01-01T00:00:00Z"
    hub.loops.tick()
    await hub.loops.wait_idle()
    assert hub.loops.store.find(loop.id) is None
    assert "didn't choose" in harness.delivered[-1].text or "tanlamadi" in harness.delivered[-1].text


async def test_loop_stop_decision_and_failures(hub, harness):
    loop = hub.loops.start("c2", "job", 120)

    def stop_reply(chat, text):
        hub.loops.next(chat="c2", agent=None, session_key="", delay=None, reason="all done", stop=True, quiet=False)
        return "Finished."
    harness.turns.reply = stop_reply
    hub.loops.tick()
    await hub.loops.wait_idle()
    assert hub.loops.store.find(loop.id) is None and "all done" in harness.delivered[-1].text
    with pytest.raises(AutomationError):
        hub.loops.next(chat="c2", agent=None, session_key="", delay=60, reason=None, stop=False, quiet=False)

    broken = hub.loops.start("c3", "job", 120)

    def fail(chat, text):
        raise RuntimeError("model refused")
    harness.turns.reply = fail
    for _ in range(3):
        hub.loops.store.find(broken.id).nextRun = "2000-01-01T00:00:00Z"
        hub.loops.tick()
        await hub.loops.wait_idle()
    assert hub.loops.store.find(broken.id) is None


def test_loop_limits(hub):
    for i in range(loops_mod.MAX_PER_CHAT):
        hub.loops.start("c", f"job {i}", 600)
    with pytest.raises(AutomationError):
        hub.loops.start("c", "one more", 600)
    assert hub.loops.stop_all("c") == loops_mod.MAX_PER_CHAT


# ---------------------------------------------------------------- goals

def test_goal_parse():
    assert goals_mod.parse("/goals x") is None and goals_mod.parse("hello") is None
    assert goals_mod.parse("/goal").action == "status"
    assert goals_mod.parse("/goal clear").action == "clear"
    assert goals_mod.parse("/goal resume").action == "resume"
    cmd = goals_mod.parse("/goal all tests pass --turns=5 --time=90m")
    assert (cmd.action, cmd.condition, cmd.turns, cmd.seconds) == ("set", "all tests pass", 5, 5400)
    cmd = goals_mod.parse("/goal fix the build within 3 turns")
    assert cmd.turns == 3 and cmd.seconds == goals_mod.DEFAULT_SECONDS
    assert goals_mod.parse("/goal x --time=soon").error == "goal.time.format"
    assert goals_mod.parse("/goal --turns=2").error == "goal.empty"
    cmd = goals_mod.parse("/goal ship it --turns=500 --time=30s")
    assert cmd.turns == goals_mod.MAX_TURNS and cmd.seconds == goals_mod.MIN_SECONDS
    assert goals_mod.parse_duration("1h30m") == 5400 and goals_mod.parse_duration("2d") == 172800


def test_verdict_and_pause_reasons():
    assert goals_mod.verdict_of('sure: {"verdict": "Met", "reason": "tests pass"}') == ("met", "tests pass")
    assert goals_mod.verdict_of('{"verdict": "in progress"}') == ("not_met", "")
    assert goals_mod.verdict_of("nope") is None
    assert goals_mod.pause_reason("HTTP 429 rate limit") is not None
    assert goals_mod.pause_reason("invalid api key") is not None
    assert goals_mod.pause_reason("something else") is None


async def _drive(hub, chat):
    task = hub.goals._drivers.get(chat)
    if task is not None:
        await asyncio.gather(task, return_exceptions=True)


async def test_goal_runs_until_the_judge_says_met(hub, harness):
    verdicts = iter(['{"verdict":"not_met","reason":"tests still fail"}', '{"verdict":"met","reason":"12 passed"}'])
    harness.components["llm"].answer = lambda m: next(verdicts)
    harness.turns.tools = ["terminal"]
    replies = iter(["Ran tests: 2 failed", "Fixed. 12 passed"])
    harness.turns.reply = lambda chat, text: next(replies)
    reply = await hub.goals.handle("local-1", "/goal all tests pass --turns=5")
    assert "🎯" in reply
    await _drive(hub, "local-1")
    texts = [m.text for m in harness.delivered]
    assert texts[:2] == ["Ran tests: 2 failed", "Fixed. 12 passed"]
    assert "12 passed" in texts[-1] and hub.goals.goal("local-1") is None
    assert hub.goals.finished["local-1"].status == "achieved"
    second_prompt = harness.turns.messages[1]["text"]
    assert second_prompt.startswith("[Goal not met yet: tests still fail")
    judge = harness.components["llm"].calls[0]["messages"]
    assert judge[0]["content"] == goals_mod.EVALUATOR_SYSTEM and "Ran tests: 2 failed" in judge[1]["content"]


async def test_goal_budget_and_impossible(hub, harness):
    harness.components["llm"].answer = lambda m: '{"verdict":"not_met","reason":"more"}'
    harness.turns.tools = ["terminal"]
    await hub.goals.handle("c1", "/goal do it --turns=2")
    await _drive(hub, "c1")
    assert hub.goals.finished["c1"].status == "exhausted" and hub.goals.finished["c1"].turns == 2
    harness.components["llm"].answer = lambda m: '{"verdict":"impossible","reason":"needs the user\'s password"}'
    await hub.goals.handle("c2", "/goal log in")
    await _drive(hub, "c2")
    assert hub.goals.finished["c2"].status == "impossible"


async def test_goal_pauses_on_limits_and_resumes(hub, harness):
    def limited(chat, text):
        raise RuntimeError("usage limit reached (HTTP 429)")
    harness.turns.reply = limited
    await hub.goals.handle("c1", "/goal finish report")
    await _drive(hub, "c1")
    goal = hub.goals.goal("c1")
    assert goal.status == "paused" and goal.pausedReason
    assert "/goal resume" in harness.delivered[-1].text
    harness.turns.reply = lambda chat, text: "done"
    harness.components["llm"].answer = lambda m: '{"verdict":"met","reason":"ok"}'
    assert await hub.goals.handle("c1", "/goal resume")
    await _drive(hub, "c1")
    assert hub.goals.finished["c1"].status == "achieved"
    assert "Goal" in hub.goals.status_text("c1") or "Maqsad" in hub.goals.status_text("c1")


async def test_goal_clear(hub, harness):
    harness.turns.delay = 0.2
    await hub.goals.handle("c1", "/goal something slow")
    reply = await hub.goals.handle("c1", "/goal clear")
    assert hub.goals.goal("c1") is None and reply
    await _drive(hub, "c1")


# ---------------------------------------------------------------- timers

async def test_timer_rings_and_can_be_cancelled(hub, harness):
    timer = hub.timers.set("local-1", 1, "⏰ 1 second is up")
    keep = hub.timers.set("local-1", 3600, "later")
    assert [t.id for t in hub.timers.pending("local-1")] == [timer.id, keep.id]
    await asyncio.sleep(1.2)
    assert harness.delivered[-1].text == "⏰ 1 second is up" and harness.delivered[-1].chat == "local-1"
    assert hub.timers.cancel(keep.id, "local-1") and hub.timers.pending() == []
    with pytest.raises(AutomationError):
        hub.timers.set("local-1", 0, "x")
    with pytest.raises(AutomationError):
        hub.timers.set(None, 5, "x")


async def test_timer_counts_from_the_users_message(hub):
    started = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=10)
    hub.timers.note_user_message("c", started)
    timer = hub.timers.set("c", 60, "x")
    assert abs((timer.due_at - (started + dt.timedelta(seconds=60))).total_seconds()) < 1
    hub.timers.stop()
