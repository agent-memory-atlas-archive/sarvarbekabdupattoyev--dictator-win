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


def test_bypass_command_turns_off_anywhere_but_on_only_on_the_pc(harness):
    turns = harness.turns
    bot = asyncio.run(turns.command("/bypass on", "-268268"))
    assert bot["handled"] and harness.bypass_permissions() is False
    asyncio.run(turns.command("/bypass on", "local-1"))
    assert harness.bypass_permissions() is True
    asyncio.run(turns.command("/bypass off", "-268268"))
    assert harness.bypass_permissions() is False
