import sys

import pytest

from dictator.winctl.policy import WindowsPermissions
from dictator.winctl.powershell import PowerShellError, PowerShellTool, run_script, script_key, validate

from .conftest import FakeConfirm


class Runner:
    def __init__(self):
        self.calls = []

    async def __call__(self, script, timeout):
        self.calls.append((script, timeout))
        return {"exit_code": 0, "stdout": "ok"}


def tool(rule="confirm", confirm=None, elevated=False, enabled=True):
    perms = WindowsPermissions(enabled=enabled)
    perms.scripts["run_powershell"] = rule
    runner = Runner()
    return PowerShellTool(permissions=lambda: perms, confirm=confirm or FakeConfirm(), runner=runner,
                          elevated=lambda: elevated), runner


def test_validate():
    assert validate({"script": "Get-Date"}) == ("Get-Date", 60)
    assert validate({"script": "x", "timeout_seconds": "600"}) == ("x", 600)
    for bad in ({}, {"script": "  "}, {"script": 5}, {"script": "x" * 20_001}, {"script": "a\x00b"},
                {"script": "x", "timeout_seconds": 0}, {"script": "x", "timeout_seconds": 601},
                {"script": "x", "timeout_seconds": 1.5}, {"script": "x", "timeout_seconds": True}):
        with pytest.raises(PowerShellError):
            validate(bad)


async def test_ask_shows_exact_script_and_remembers_only_that_script():
    confirm = FakeConfirm()
    t, runner = tool(confirm=confirm)
    result = await t.call({"script": "Get-Process | Select -First 3", "timeout_seconds": 30}, chat="local-1")
    assert result["exit_code"] == 0
    req = confirm.requests[0]
    assert req.kind == "powershell" and "Get-Process | Select -First 3" in req.text and "30 s" in req.text
    assert req.remember_key() == script_key("Get-Process | Select -First 3") != script_key("Get-Process")
    assert runner.calls == [("Get-Process | Select -First 3", 30)]


async def test_declined_never_runs():
    t, runner = tool(confirm=FakeConfirm("declined"))
    with pytest.raises(PowerShellError, match="declined"):
        await t.call({"script": "Remove-Item x"})
    assert runner.calls == []


async def test_deny_disabled_and_elevated():
    t, runner = tool(rule="deny")
    with pytest.raises(PowerShellError, match="does not allow"):
        await t.call({"script": "x"})
    t, runner = tool(enabled=False)
    with pytest.raises(PowerShellError, match="turned off"):
        await t.call({"script": "x"})
    t, runner = tool(rule="allow", elevated=True)
    with pytest.raises(PowerShellError, match="administrator"):
        await t.call({"script": "x"})
    assert runner.calls == []


async def test_allow_runs_but_tainted_sessions_are_asked_without_always():
    confirm = FakeConfirm()
    t, runner = tool(rule="allow", confirm=confirm)
    await t.call({"script": "a"})
    assert confirm.requests == []
    await t.call({"script": "b"}, tainted=True)
    assert len(confirm.requests) == 1 and confirm.requests[0].allow_always is False
    assert [c[0] for c in runner.calls] == ["a", "b"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
async def test_real_run_utf8_exit_code_and_timeout():
    result = await run_script("Write-Output 'Привет, oʻzbek'; [Console]::Error.WriteLine('warn'); exit 3", 60)
    assert result["exit_code"] == 3 and result["stdout"] == "Привет, oʻzbek" and result["stderr"] == "warn"
    with pytest.raises(PowerShellError, match="didn't finish in 2 s"):
        await run_script("Start-Sleep -Seconds 30", 2)
