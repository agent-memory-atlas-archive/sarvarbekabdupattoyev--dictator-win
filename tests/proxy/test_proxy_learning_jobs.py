from __future__ import annotations

import asyncio
import json

from dictator.proxy.jobs import VMJobQueue
from dictator.proxy.learning import ToolLearning, TurnRecipes, words


def call(cid: str, name: str, args: dict) -> dict:
    return {"id": cid, "function": {"name": name, "arguments": json.dumps(args)}}


def body(user: str, steps: list[tuple[dict, str]]) -> dict:
    messages = [{"role": "user", "content": user}]
    for c, output in steps:
        messages.append({"role": "assistant", "tool_calls": [c]})
        messages.append({"role": "tool", "tool_call_id": c["id"], "content": output})
    return {"messages": messages, "tools": [{"function": {"name": "mcp_web_web_search", "parameters": {"q": 1}}}]}


def test_words():
    assert words("Find 3 cats in Paris2026") == {"find", "#", "cats", "in", "paris"}


def test_lesson_learned_from_failure_and_fix(tmp_path):
    recipes = TurnRecipes(tmp_path / "recipes.json")
    learning = ToolLearning(tmp_path / "tool-learning.json", recipes)
    request = "search the weather forecast in tashkent"
    learning.note(body(request, [
        (call("1", "mcp_web_web_search", {"q": "weather"}), '{"ok": false, "error": "missing argument \'query\'"}'),
        (call("2", "mcp_web_web_search", {"q": "weather", "query": "weather tashkent"}), '{"ok": true}'),
    ]))
    learning.finish("local-1", request)
    lessons = learning.state["lessons"]
    assert len(lessons) == 1 and lessons[0]["tool"] == "web_web_search" and lessons[0]["fix"]
    assert lessons[0]["error"] == "missing argument …"
    hint = learning.hint("search the weather forecast in samarkand", "local-1")
    assert hint and "Lessons from earlier tool calls" in hint
    again = ToolLearning(tmp_path / "tool-learning.json", recipes)
    assert again.state["lessons"][0]["id"] == lessons[0]["id"]
    assert "Tool learning" in again.report()


def test_environmental_errors_are_not_lessons(tmp_path):
    learning = ToolLearning(None)
    learning.note(body("send it", [(call("1", "mcp_telegram_send", {"x": 1}), "error: the user declined it")]))
    learning.finish("c", "send it")
    assert learning.state["lessons"] == []


def test_recipe_learned_and_matched(tmp_path):
    recipes = TurnRecipes(tmp_path / "recipes.json")
    request = "show unread telegram messages from family"
    inner = {"calls": [{"name": "telegram_unread_chats", "arguments": {"limit": 5}}]}
    recipes.note(body(request, [(call("1", "tool_call", inner), '{"ok": true}')]))
    recipes.learn("local-1", request)
    assert len(recipes.items) == 1
    match = recipes.match("show unread telegram messages from work", "local-1")
    assert match and match["request"] == request
    assert "Shortcut from an earlier turn" in TurnRecipes.block(match)
    assert recipes.match("show unread telegram messages from work", "-77777123456789012345678") is None
    recipes.credit(match, False)
    recipes.credit(match, False)
    assert recipes.items == []


def test_unsafe_steps_are_not_recipes():
    inner = {"calls": [{"name": "telegram_send_message", "arguments": {"text": "x"}}]}
    parsed = TurnRecipes.parse(body("send hi to mom", [(call("1", "tool_call", inner), '{"ok": true}')]))
    assert parsed is not None and parsed[1] == []


async def test_vm_jobs_queue():
    jobs = VMJobQueue()
    task = asyncio.ensure_future(jobs.run("vm_stats", {}, timeout=5))
    job = await jobs.next(1)
    assert job["action"] == "vm_stats" and jobs.polling
    assert jobs.complete({"id": job["id"], "ok": False, "error": "boom"})
    assert await task == {"ok": False, "error": "boom"}
    assert await jobs.next(0) is None
    assert (await jobs.run("x", {}, timeout=0.05))["ok"] is False
