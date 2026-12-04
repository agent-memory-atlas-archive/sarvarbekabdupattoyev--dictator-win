"""Bypass permissions: approvals answer themselves, but remembered "never", Lockdown and the seal still hold."""
from __future__ import annotations

import asyncio
import json

import pytest

from dictator.contracts import ConfirmRequest, ConfirmResult
from dictator.core.approvals import ApprovalCenter, RememberedAnswers


class _Desk:
    name = "ui"

    def __init__(self):
        self.asked = 0

    async def ask(self, request):
        self.asked += 1
        return ConfirmResult(answer="declined", answered_by="ui")

    async def resolved(self, request, result):
        return None


def _center(tmp_path, bypass=True, lockdown=False):
    center = ApprovalCenter(RememberedAnswers(tmp_path / "ra.json"), lockdown=lambda: lockdown,
                            bypass=lambda: bypass)
    desk = _Desk()
    center.add_desk(desk)
    return center, desk


def test_bypass_approves_without_asking(tmp_path):
    center, desk = _center(tmp_path)
    result = asyncio.run(center.confirm(ConfirmRequest(kind="powershell", title="Remove-Item x")))
    assert result.answer == "approved" and result.answered_by == "bypass" and desk.asked == 0


def test_remembered_never_still_wins(tmp_path):
    center, desk = _center(tmp_path)
    center.remembered.remember("powershell|Remove-Item x", "declined")
    result = asyncio.run(center.confirm(ConfirmRequest(kind="powershell", title="Remove-Item x")))
    assert result.answer == "declined"


def test_lockdown_turns_bypass_off(tmp_path):
    center, desk = _center(tmp_path, lockdown=True)
    result = asyncio.run(center.confirm(ConfirmRequest(kind="powershell", title="x", lifetime=1)))
    assert result.answer != "approved" and desk.asked == 1


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    from dictator.app.wiring import build_harness

    h = build_harness(headless=True)
    h.components["seal"].migrate()          # the app does this at start: creates the seal key
    return h


def test_app_switch_sticks_and_a_hand_edit_cannot_turn_it_on(harness):
    assert harness.bypass_permissions() is False
    harness.components["seal"].save_config(language="uz")     # config.json exists and is sealed
    path = harness.paths.config
    data = json.loads(path.read_text(encoding="utf-8"))
    data["bypassPermissions"] = True                      # e.g. the agent editing the file
    path.write_text(json.dumps(data), encoding="utf-8")
    assert harness.bypass_permissions() is False
    harness.set_bypass_permissions(True)                  # the app's own switch
    assert harness.bypass_permissions() is True
    harness.set_bypass_permissions(False)
    assert harness.bypass_permissions() is False


def test_bypass_command_works_per_chat_and_turns_on_only_on_the_pc(harness):
    turns = harness.turns
    bot = asyncio.run(turns.command("/bypass on", "-268268"))
    assert bot["handled"] and harness.bypass_permissions("-268268") is False
    asyncio.run(turns.command("/bypass on", "local-1"))
    assert harness.bypass_permissions("local-1") is True
    assert harness.bypass_permissions() is False and harness.bypass_permissions("local-2") is False
    asyncio.run(turns.command("/bypass all on", "-268268"))          # the global switch: on only from the PC
    assert harness.bypass_permissions() is False
    asyncio.run(turns.command("/bypass all on", "local-1"))
    assert harness.bypass_permissions() is True and harness.bypass_permissions("-268268") is True
    asyncio.run(turns.command("/bypass off", "-268268"))             # this chat only
    assert harness.bypass_permissions("-268268") is False and harness.bypass_permissions() is True
    asyncio.run(turns.command("/bypass all off", "-268268"))         # everything, from the phone
    assert harness.bypass_permissions() is False and harness.bypass_permissions("local-2") is False
    assert harness.bypass_permissions("local-1") is True             # its own "on" stays
    asyncio.run(turns.command("/bypass default", "local-1"))
    assert harness.bypass_permissions("local-1") is False
    shown = asyncio.run(turns.command("/bypass", "local-1"))["reply"]
    assert "o'chiq" in shown and "umumiy" in shown


def _ask(harness, chat):
    request = ConfirmRequest(kind="powershell", title="Remove-Item x", chat=chat, lifetime=0.2)
    return asyncio.run(harness.approvals.confirm(request))


def test_a_chat_of_its_own_wins_over_the_global_switch(harness):
    harness.set_chat_bypass("local-1", "on")
    assert _ask(harness, "local-1").answered_by == "bypass"
    assert _ask(harness, "local-2").answered_by != "bypass"
    assert _ask(harness, None).answered_by != "bypass"
    harness.set_bypass_permissions(True)
    harness.set_chat_bypass("local-2", "off")
    assert _ask(harness, "local-2").answered_by != "bypass"
    assert _ask(harness, "local-3").answered_by == "bypass"


def test_lockdown_turns_a_chats_bypass_off(harness):
    harness.set_chat_bypass("local-1", "on")
    harness.components["seal"].save_config(lockdown=True)
    assert harness.bypass_permissions("local-1") is False
    assert _ask(harness, "local-1").answered_by != "bypass"


def test_a_hand_edit_cannot_turn_a_chats_bypass_on(harness, monkeypatch):
    from dictator.app.wiring import build_harness

    harness.set_chat_bypass("local-1", "on")
    # the chat settings file is not where bypass lives when the seal is installed
    path = harness.paths.state_file("chat-settings.json")
    path.write_text(json.dumps({"chats": {}, "bypass": {"local-2": "on"}}), encoding="utf-8")
    assert harness.bypass_permissions("local-2") is False
    # an edit of the sealed snapshot breaks its check: after a restart no chat has bypass on
    snapshot = harness.paths.seals / "state-seal.json"
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    assert data["extras"]["chat-bypass"] == {"chats": {"local-1": "on"}}
    data["extras"]["chat-bypass"]["chats"]["local-2"] = "on"
    snapshot.write_text(json.dumps(data), encoding="utf-8")
    again = build_harness(headless=True)
    again.components["seal"].migrate()
    assert again.bypass_permissions("local-2") is False and again.bypass_permissions("local-1") is False


def test_a_chats_bypass_survives_a_restart(harness):
    from dictator.app.wiring import build_harness

    harness.set_chat_bypass("local-1", "on")
    harness.set_chat_bypass("local-2", "off")
    again = build_harness(headless=True)
    again.components["seal"].migrate()
    assert again.bypass_permissions("local-1") is True
    assert again.chat_settings.bypass_choice("local-2") == "off"


def test_deleting_a_chat_forgets_its_settings(harness):
    harness.set_chat_bypass("local-1", "on")
    harness.chat_settings.set_model("local-1", "openai/gpt-5.5", "openrouter")
    harness.chat_settings.forget("local-1")
    assert harness.chat_settings.bypass_choice("local-1") == "default"
    assert harness.chat_settings.model_for("local-1", "openrouter") == ""
