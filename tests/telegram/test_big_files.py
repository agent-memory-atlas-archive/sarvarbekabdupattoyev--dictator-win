"""send_file by path: files on the PC (no 40 MB limit, Telegram's own cap), the checks a path goes through, and
big files that upload in the background and tell the chat how it went."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from tg_fakes import ME, Desk, make_executor, make_harness, user

from dictator.contracts import PCFile, TelegramActionError, ToolContext
from dictator.telegram import actions_core
from dictator.telegram import service as service_module
from dictator.telegram.activity import ActivityLog
from dictator.telegram.permissions import PermissionStore
from dictator.telegram.service import Gate, LocalFile, sent_file_key, size_text, upload_timeout


class PCFilesStub:
    """contracts.PCFiles: any existing file passes unless `refuse` is set; `mentioned` as the test says."""

    def __init__(self, mentioned: bool = False, refuse: str | None = None):
        self.mentioned = mentioned
        self.refuse = refuse
        self.calls: list[str] = []

    def check_send(self, raw: str) -> PCFile:
        self.calls.append(raw)
        if self.refuse:
            raise ValueError(self.refuse)
        p = Path(os.path.realpath(raw))
        if not p.is_file():
            raise ValueError(f"no file at {raw} on this PC")
        return PCFile(path=p, size=p.stat().st_size, mentioned=self.mentioned)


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


@pytest.fixture
def pc_file(tmp_path):
    folder = tmp_path / "Videos"
    folder.mkdir()
    f = folder / "kino.mp4"
    f.write_bytes(b"v" * 3000)
    return f


def ctx(**kw):
    return ToolContext(chat="local-1", session_key="local-1", **kw)


def full_access(store):
    store.change(lambda p: p.applied(["full-access", "on"]))


async def test_pc_file_the_agent_wasnt_shown_asks_even_with_full_access(setup, pc_file):
    harness, gate, client, desk, store, activity = setup
    full_access(store)
    harness.components["pc_files"] = PCFilesStub()
    result = await gate.run("send_file", {"chat": "@ali", "path": str(pc_file), "name": "kino.mp4"}, ctx=ctx())
    assert result["bytes"] == 3000 and result["name"] == "kino.mp4"
    assert client.sent[-1][0] == "send_file" and client.sent[-1][2] == "kino.mp4"   # streamed from the path
    request = desk.seen[0]
    assert request.kind == "send_file" and request.remote_ok
    assert f"path: {os.path.realpath(pc_file)}" in request.text and "(3 KB)" in request.text
    assert request.key.endswith("|" + os.path.normcase(os.path.realpath(pc_file)))      # "Always" covers this file only
    assert activity.read()["entries"][0]["outcome"] == "done"


async def test_pc_file_a_tool_showed_follows_the_rules(setup, pc_file):
    harness, gate, client, desk, store, activity = setup
    full_access(store)
    harness.components["pc_files"] = PCFilesStub(mentioned=True)
    await gate.run("send_file", {"chat": "@ali", "path": str(pc_file), "name": "kino.mp4"}, ctx=ctx())
    assert desk.seen == [] and len(client.sent) == 1
    store.change(lambda p: p.applied(["full-access", "off"]))
    await gate.run("send_file", {"chat": "Oilam", "path": str(pc_file), "name": "kino.mp4"}, ctx=ctx())
    assert [r.key for r in desk.seen] == ["telegram|send_file|oilam"]                    # the usual ask, no path key


async def test_refused_pc_file_sends_nothing(setup, pc_file):
    harness, gate, client, desk, store, activity = setup
    harness.components["pc_files"] = PCFilesStub(refuse="that is a Windows system folder; it can't be fetched")
    with pytest.raises(TelegramActionError, match="Can't send .*Windows system folder"):
        await gate.run("send_file", {"chat": "@ali", "path": str(pc_file), "name": "x"}, ctx=ctx())
    assert client.sent == [] and desk.seen == []
    assert activity.read()["entries"][0]["outcome"] == "blocked"


async def test_a_path_needs_the_pc_file_gate(setup, pc_file):
    harness, gate, client, desk, store, activity = setup
    with pytest.raises(TelegramActionError, match="files on the PC aren't available"):
        await gate.run("send_file", {"chat": "@ali", "path": str(pc_file), "name": "x"}, ctx=ctx())
    with pytest.raises(TelegramActionError, match="files on the PC aren't available"):   # every action's path
        await gate.run("set_photo", {"path": str(pc_file)}, ctx=ctx())
    assert client.sent == []


async def test_the_agents_own_files_skip_the_pc_gate(setup):
    harness, gate, client, desk, store, activity = setup
    full_access(store)
    stub = harness.components["pc_files"] = PCFilesStub()
    made = harness.paths.workspace / "out" / "chart.png"
    made.parent.mkdir(parents=True)
    made.write_bytes(b"png")
    await gate.run("send_file", {"chat": "@ali", "path": str(made), "name": "chart.png"}, ctx=ctx())
    assert stub.calls == [] and desk.seen == [] and client.sent[-1][2] == "chart.png"
    with pytest.raises(TelegramActionError, match="No file at"):
        await gate.run("send_file", {"chat": "@ali", "path": str(made.parent / "gone.png"), "name": "x"}, ctx=ctx())


async def test_inline_data_still_wins_over_path(setup, pc_file):
    harness, gate, client, desk, store, activity = setup
    import base64

    stub = harness.components["pc_files"] = PCFilesStub()
    params = {"chat": "@ali", "path": str(pc_file), "name": "a.txt", "data": base64.b64encode(b"hi").decode()}
    result = await gate.run("send_file", params, ctx=ctx())
    assert result["bytes"] == 2 and stub.calls == []


async def test_big_file_uploads_in_the_background_and_tells_the_chat(setup, pc_file, monkeypatch):
    harness, gate, client, desk, store, activity = setup
    monkeypatch.setattr(service_module, "BACKGROUND_FROM", 1000)
    full_access(store)
    harness.components["pc_files"] = PCFilesStub(mentioned=True)
    told: list = []

    async def deliver(message):
        told.append(message)
        return True

    harness.deliverers.append(deliver)
    notes: list = []
    harness.turns = SimpleNamespace(add_note=lambda chat, note: notes.append((chat, note)))
    client.hold = asyncio.Event()
    params = {"chat": "@ali", "path": str(pc_file), "name": "kino.mp4"}
    started = await gate.run("send_file", dict(params), ctx=ctx())
    assert started["uploading"] is True and started["bytes"] == 3000 and "background" in started["note"]
    again = await gate.run("send_file", dict(params), ctx=ctx())
    assert again["already_sent"] is True and "being sent" in again["note"]
    assert client.sent == [] and told == []
    uploads = list(gate._uploads)
    client.hold.set()
    await asyncio.wait_for(asyncio.gather(*uploads), 5)
    assert [s[2] for s in client.sent] == ["kino.mp4"]
    assert told[0].chat == "local-1" and told[0].text.startswith("✅") and "kino.mp4" in told[0].text
    assert notes and notes[0][0] == "local-1" and "was sent" in notes[0][1]
    assert activity.read()["entries"][0]["outcome"] == "done"
    after = await gate.run("send_file", dict(params), ctx=ctx())
    assert after["already_sent"] is True and "already sent" in after["note"]


async def test_big_file_failure_is_reported_and_may_be_retried(setup, pc_file, monkeypatch):
    harness, gate, client, desk, store, activity = setup
    monkeypatch.setattr(service_module, "BACKGROUND_FROM", 1000)
    full_access(store)
    harness.components["pc_files"] = PCFilesStub(mentioned=True)
    told: list = []

    async def deliver(message):
        told.append(message)
        return True

    harness.deliverers.append(deliver)
    client.raise_next = RuntimeError("network went away")
    params = {"chat": "@ali", "path": str(pc_file), "name": "kino.mp4"}
    assert (await gate.run("send_file", dict(params), ctx=ctx()))["uploading"] is True
    await asyncio.wait_for(asyncio.gather(*list(gate._uploads)), 5)
    assert told[0].text.startswith("⚠️") and "network went away" in told[0].text
    assert activity.read()["entries"][0]["outcome"] == "failed"
    assert (await gate.run("send_file", dict(params), ctx=ctx()))["uploading"] is True   # not taken for a duplicate
    await asyncio.wait_for(asyncio.gather(*list(gate._uploads)), 5)
    assert len(client.sent) == 1


async def test_upload_limit_is_telegrams_own(tmp_path, monkeypatch, pc_file):
    harness = make_harness(tmp_path, monkeypatch)
    executor, client = make_executor(harness=harness)
    monkeypatch.setattr(actions_core, "UPLOAD_LIMIT", 1000)
    monkeypatch.setattr(actions_core, "PREMIUM_UPLOAD_LIMIT", 5000)
    params = {"chat": "@ali", "path": str(pc_file), "name": "kino.mp4"}
    with pytest.raises(TelegramActionError, match=r"up to 2000 MB \(4000 MB with Telegram Premium\)"):
        await executor.execute("send_file", dict(params))
    client.me = user(ME.id, "Jasur", username="me_user", is_self=True, premium=True)
    assert (await executor.execute("send_file", dict(params)))["bytes"] == 3000
    monkeypatch.setattr(actions_core, "PREMIUM_UPLOAD_LIMIT", 2000)
    with pytest.raises(TelegramActionError, match=r"up to 4000 MB \(with Premium\)"):
        await executor.execute("send_file", dict(params))


async def test_a_renamed_path_file_keeps_the_given_name(tmp_path, monkeypatch, pc_file):
    harness = make_harness(tmp_path, monkeypatch)
    executor, client = make_executor(harness=harness)
    result = await executor.execute("send_file", {"chat": "@ali", "path": str(pc_file), "name": "Bayram.mp4"})
    assert result["name"] == "Bayram.mp4"
    (attribute,) = client.sent[-1][3]["attributes"]
    assert attribute.file_name == "Bayram.mp4"
    with pytest.raises(TelegramActionError, match="empty"):
        empty = pc_file.with_name("empty.bin")
        empty.write_bytes(b"")
        await executor.execute("send_file", {"chat": "@ali", "path": str(empty), "name": "x"})


def test_helpers(tmp_path, pc_file):
    assert size_text(3000) == "3 KB" and size_text(5 * 1024 * 1024) == "5.0 MB"
    assert size_text(3 * 1024**3) == "3.00 GB"
    assert upload_timeout(10) == pytest.approx(300, abs=1) and upload_timeout(2000 * 1024 * 1024) > 8 * 3600
    local = LocalFile(Path(os.path.realpath(pc_file)), 3000, pc=True)
    key = sent_file_key({"chat": "@Ali", "reply_to": 5}, local)
    assert key is not None and key[1] == "@ali>5"
    assert sent_file_key({"chat": "@ali"}) is None                     # no data and no checked file
    os.utime(pc_file, (1_000_000, 1_000_000))                          # changed on disk: another file
    assert sent_file_key({"chat": "@Ali", "reply_to": 5}, local) != key
