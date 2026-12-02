"""The Gate and the tool service: approvals flow, exact values, Lockdown, dedup, batch, activity, install()."""

from __future__ import annotations

import base64

import pytest
from tg_fakes import Desk, make_executor, make_harness

from dictator.contracts import TelegramActionError, ToolContext, Upload
from dictator.telegram import install
from dictator.telegram.activity import ActivityLog
from dictator.telegram.permissions import PermissionStore
from dictator.telegram.service import Gate, TelegramToolService


@pytest.fixture
def setup(tmp_path, monkeypatch):
    harness = make_harness(tmp_path, monkeypatch)
    store = PermissionStore(harness.paths.state_file("telegram-permissions.json"))
    activity = ActivityLog(harness.paths.state_file("telegram-activity.json"))
    executor, client = make_executor(permissions=store.load, harness=harness)
    gate = Gate(harness, executor, store, activity)
    executor.gate = gate
    desk = Desk("approved")
    harness.approvals.add_desk(desk)
    return harness, gate, client, desk, store, activity


def ctx(**kw):
    return ToolContext(chat="1000-1", session_key="telegram-chat-1000-1", **kw)


async def test_read_runs_without_asking(setup):
    harness, gate, client, desk, store, activity = setup
    result = await gate.run("read_messages", {"chat": "@ali", "limit": 3}, ctx=ctx())
    assert [m["id"] for m in result["messages"]] == [40, 39, 38]
    assert desk.seen == []
    assert activity.read()["entries"][0]["action"] == "read_messages"


async def test_send_asks_with_exact_values_and_user_words(setup):
    harness, gate, client, desk, store, activity = setup
    result = await gate.run(
        "send_message",
        {"chat": "@ali", "text": "Ertaga 10 da"},
        ctx=ctx(said="Aliga ertaga 10 da deb yoz", tainted=True),
    )
    assert result["message_id"] and client.sent[0][2] == "Ertaga 10 da"
    request = desk.seen[0]
    assert request.kind == "send_message" and request.remote_ok is True
    assert "text: Ertaga 10 da" in request.text and "chat: @ali" in request.text
    assert "Aliga ertaga 10 da deb yoz" in request.text
    assert request.allow_always is False  # tainted session: no "always"
    entry = activity.read()["entries"][0]
    assert entry["outcome"] == "done" and entry["chat"] == "@ali"


async def test_declined_does_nothing_and_is_logged(setup):
    harness, gate, client, desk, store, activity = setup
    desk.answer = "declined"
    with pytest.raises(TelegramActionError, match="The user declined send_message"):
        await gate.run("send_message", {"chat": "@ali", "text": "hi"}, ctx=ctx())
    assert client.sent == []
    assert activity.read()["entries"][0]["outcome"] == "declined"


async def test_no_desk_means_declined(setup):
    harness, gate, client, desk, store, activity = setup
    harness.approvals.remove_desk(desk)
    with pytest.raises(TelegramActionError):
        await gate.run("send_message", {"chat": "@ali", "text": "hi"}, ctx=ctx())
    assert client.sent == []


async def test_edit_is_not_remote_ok_for_delete(setup):
    harness, gate, client, desk, store, activity = setup
    await gate.run("delete_messages", {"chat": "@ali", "message_ids": [3]}, ctx=ctx())
    assert desk.seen[0].remote_ok is False and desk.seen[0].allow_always is False


async def test_full_access_sends_without_asking_but_edit_asks(setup):
    harness, gate, client, desk, store, activity = setup
    store.change(lambda p: p.applied(["full-access", "on"]))
    await gate.run("send_message", {"chat": "@ali", "text": "hi"}, ctx=ctx())
    assert desk.seen == []
    await gate.run("edit_message", {"chat": "@ali", "message_id": 2, "text": "fixed"}, ctx=ctx())
    assert [r.kind for r in desk.seen] == ["edit_message"]
    await gate.run("send_message", {"chat": "@ali", "text": "from hook"}, ctx=ctx(source="hook"))
    assert desk.seen[-1].kind == "send_message" and "(hook)" in desk.seen[-1].text


async def test_hard_rules_beat_full_access(setup):
    harness, gate, client, desk, store, activity = setup
    store.change(lambda p: p.applied(["full-access", "on"]).applied(["block", "Secret plans"]))
    with pytest.raises(TelegramActionError, match="777000"):
        await gate.run("read_messages", {"chat": 777000}, ctx=ctx())
    with pytest.raises(TelegramActionError, match="blocked"):
        await gate.run("send_message", {"chat": "Secret plans", "text": "x"}, ctx=ctx())
    entries = activity.read()["entries"]
    assert entries[0]["outcome"] == "blocked" and entries[1]["outcome"] == "blocked"


async def test_lockdown_refuses_writes(setup):
    harness, gate, client, desk, store, activity = setup
    harness.config_store.set(lockdown=True)
    with pytest.raises(TelegramActionError, match="Lockdown"):
        await gate.run("send_message", {"chat": "@ali", "text": "x"}, ctx=ctx())
    assert desk.seen == []
    assert await gate.run("list_chats", {}, ctx=ctx())


async def test_unavailable_action_is_explained(setup):
    harness, gate, client, desk, store, activity = setup
    with pytest.raises(TelegramActionError, match="Telegram for macOS"):
        await gate.run("ui_press", {"target": "x"}, ctx=ctx())
    assert desk.seen == []


async def test_duplicate_send_file_within_window(setup):
    harness, gate, client, desk, store, activity = setup
    data = base64.b64encode(b"hello file").decode()
    first = await gate.run("send_file", {"chat": "@ali", "name": "a.txt", "data": data}, ctx=ctx())
    assert first["bytes"] == 10
    second = await gate.run("send_file", {"chat": "@ali", "name": "a.txt", "data": data}, ctx=ctx())
    assert second["already_sent"] is True and "Nothing was sent again" in second["note"]
    assert len([s for s in client.sent if s[0] == "send_file"]) == 1
    gate.sent_files.clock = lambda: 10_000_000.0  # 600 s later
    await gate.run("send_file", {"chat": "@ali", "name": "a.txt", "data": data}, ctx=ctx())
    assert len([s for s in client.sent if s[0] == "send_file"]) == 2


async def test_batch_applies_each_rule(setup):
    harness, gate, client, desk, store, activity = setup
    desk.answer = "declined"
    result = await gate.run(
        "batch",
        {
            "calls": [
                {"name": "read_messages", "arguments": {"chat": "@ali", "limit": 1}},
                {"name": "send_message", "arguments": {"chat": "@ali", "text": "x"}},
                {"name": "batch", "arguments": {}},
            ]
        },
        ctx=ctx(),
    )
    oks = [r["ok"] for r in result["results"]]
    assert oks == [True, False, False]
    assert "declined" in result["results"][1]["error"]


async def test_mass_action_asks_even_when_allowed(setup):
    harness, gate, client, desk, store, activity = setup
    store.change(lambda p: p.applied(["set", "delete_messages", "allow"]))
    await gate.run("delete_messages", {"chat": "@ali", "message_ids": [1, 2]}, ctx=ctx())
    assert desk.seen == []
    await gate.run("delete_messages", {"chat": "@ali", "message_ids": list(range(1, 20))}, ctx=ctx())
    assert len(desk.seen) == 1 and "19" in desk.seen[0].text


async def test_executor_call_goes_through_the_gate(setup):
    harness, gate, client, desk, store, activity = setup
    desk.answer = "declined"
    with pytest.raises(TelegramActionError):
        await gate.executor.call("send_message", {"chat": "@ali", "text": "x"})
    assert desk.seen and client.sent == []


async def test_caller_cannot_smuggle_private_params(setup):
    harness, gate, client, desk, store, activity = setup
    store.change(lambda p: p.applied(["full-access", "on"]))
    await gate.run(
        "send_message", {"chat": "@ali", "text": "x", "_hook": False, "_account": "999"}, ctx=ctx(source="hook")
    )
    assert desk.seen  # still treated as a hook write


async def test_service_tools_and_results(setup):
    harness, gate, client, desk, store, activity = setup
    service = TelegramToolService(harness, gate)
    assert service.name == "telegram" and service.timeout == 240 and "read_messages" in service.parallel
    names = {t["name"] for t in service.tools()}
    assert {"send_message", "read_messages", "open_attachment"} <= names
    assert "addon_apply" not in names and "ui_snapshot" not in names
    store.change(lambda p: p.applied(["set", "send_message", "deny"]))
    assert "send_message" not in {t["name"] for t in service.tools()}
    harness.config_store.set(lockdown=True)
    locked = {t["name"] for t in service.tools()}
    assert "read_messages" in locked and "forward_messages" not in locked
    ok = await service.call("list_chats", {}, ctx())
    assert ok.ok and isinstance(ok.result, list)
    bad = await service.call("send_message", {"chat": "@ali", "text": "x"}, ctx())
    assert not bad.ok and bad.error


async def test_open_attachment_reads_upload_store(setup):
    harness, gate, client, desk, store, activity = setup

    class Uploads:
        def get(self, upload_id):
            return (
                Upload(id=upload_id, name="a.pdf", mime="application/pdf", data=b"%PDF", created=0)
                if upload_id == "up_1a2b"
                else None
            )

    harness.components["uploads"] = Uploads()
    service = TelegramToolService(harness, gate)
    r = await service.call("open_attachment", {"id": "up_1a2b"}, ctx())
    assert r.ok and r.result["name"] == "a.pdf" and base64.b64decode(r.result["data"]) == b"%PDF"
    missing = await service.call("open_attachment", {"id": "up_ffff"}, ctx())
    assert not missing.ok and "No attachment" in missing.error


def test_install_registers_everything(tmp_path, monkeypatch):
    harness = make_harness(tmp_path, monkeypatch)
    executor = install(harness)
    assert harness.telegram is executor
    assert "telegram" in harness.tool_services
    for key in ("telegram_account", "telegram_permissions", "telegram_activity", "telegram_gate", "fast_path"):
        assert key in harness.components
    assert len(harness.command_handlers) == 1
    assert executor.connected is False
    assert harness.components["telegram_account"].status()["state"] == "no_api"
