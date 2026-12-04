"""While the PC is locked: keyboard commands are refused, UI Automation actions run and say the PC is locked."""
from __future__ import annotations

import asyncio

import pytest

from dictator.winctl import desktop as dk
from dictator.winctl.policy import WindowsPermissions


class _Driver:
    def __init__(self):
        self.ran: list[str] = []

    async def submit(self, fn):
        return fn()

    def target(self, command, parsed):
        return None

    def running(self, exe):
        return True

    def run(self, command, parsed, stdin, target=None):
        self.ran.append(command)
        return {"ok": command}


async def _allow(_request):
    from dictator.contracts import ConfirmResult
    return ConfirmResult(answer="approved", answered_by="test")


def _control(locked: bool, secure: bool = False) -> tuple[dk.DesktopControl, _Driver]:
    driver = _Driver()
    perms = WindowsPermissions()
    perms.enabled = True
    perms.scripts["operate_windows_apps"] = "allow"
    perms.scripts["inspect_windows_apps"] = "allow"
    ctl = dk.DesktopControl(driver=driver, permissions=lambda: perms, confirm=_allow)
    ctl.locked = lambda: locked
    ctl.secure_desktop = lambda: secure
    return ctl, driver


def test_keyboard_commands_are_refused_while_locked():
    ctl, driver = _control(locked=True, secure=True)
    with pytest.raises(dk.DesktopError, match="locked"):
        asyncio.run(ctl._call("operate_windows_apps", {"command": "press", "args": ["enter", "--app", "notepad"]},
                              chat=None, tainted=False))
    assert driver.ran == []


def test_pattern_actions_run_while_locked_and_say_so():
    ctl, driver = _control(locked=True, secure=True)
    result = asyncio.run(ctl._call("inspect_windows_apps", {"command": "list-apps"}, chat=None, tainted=False))
    assert driver.ran == ["list-apps"] and "pc_locked" in result


def test_a_secure_screen_on_an_unlocked_pc_still_refuses():
    ctl, driver = _control(locked=False, secure=True)
    with pytest.raises(dk.DesktopError, match="secure screen"):
        asyncio.run(ctl._call("inspect_windows_apps", {"command": "list-apps"}, chat=None, tainted=False))


def test_session_locked_answers_whatever_the_machine_state():
    from dictator.winctl.winutil import session_locked

    # the real WTS query runs and answers; the tests don't depend on whether this PC is locked right now
    assert session_locked() in (True, False, None)


def test_desktop_control_reads_the_lock_through_its_injected_check(monkeypatch):
    from dictator.winctl import winutil
    monkeypatch.setattr(winutil, "session_locked", lambda: True)    # a locked machine must not leak into this
    ctl, driver = _control(locked=False)
    result = asyncio.run(ctl._call("inspect_windows_apps", {"command": "list-apps"}, chat=None, tainted=False))
    assert driver.ran == ["list-apps"] and "pc_locked" not in result
