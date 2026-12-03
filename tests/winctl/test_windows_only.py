"""Tests that touch real Windows APIs. They leave nothing behind: a private WinForms window, a test registry key under
HKCU\\Software\\DictatorTests (deleted), a power request released on stop, a uniquely named mutex."""
import asyncio
import json
import os
import subprocess
import sys
import textwrap
import time
import uuid

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

FORM_APP = textwrap.dedent("""
    Add-Type -AssemblyName System.Windows.Forms
    $f = New-Object Windows.Forms.Form
    $f.Text = $args[0]; $f.Width = 360; $f.Height = 200; $f.StartPosition = 'Manual'; $f.Left = 40; $f.Top = 40
    $t = New-Object Windows.Forms.TextBox
    $t.AccessibleName = 'Entry'; $t.Top = 10; $t.Left = 10; $t.Width = 200
    $b = New-Object Windows.Forms.Button
    $b.Text = 'Press me'; $b.Top = 40; $b.Left = 10; $b.Width = 120
    $b.Add_Click({ [Console]::Out.WriteLine('pressed:' + $t.Text); [Console]::Out.Flush() })
    $c = New-Object Windows.Forms.CheckBox
    $c.Text = 'Remember'; $c.Top = 75; $c.Left = 10
    $f.Controls.AddRange(@($t, $b, $c))
    [Windows.Forms.Application]::Run($f)
""")


@pytest.fixture
def form_window(tmp_path):
    """A private WinForms window (standard controls expose full UI Automation).

    Opt-in (DICTATOR_LIVE_UI=1): the window takes keyboard focus, so whatever the person at the PC types
    while it is open lands in it and breaks the test (and their typing)."""
    if os.environ.get("DICTATOR_LIVE_UI") != "1":
        pytest.skip("live UI test: set DICTATOR_LIVE_UI=1 to run")
    script = tmp_path / "form.ps1"
    script.write_text(FORM_APP, encoding="utf-8")
    title = f"DictatorTest-{uuid.uuid4().hex[:8]}"
    proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             "-File", str(script), title], stdout=subprocess.PIPE, text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    from dictator.winctl.uia import UIADriver
    driver = UIADriver()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if any(w["title"] == title for w in asyncio.run(driver.submit(driver.windows))):
            break
        time.sleep(0.2)
    else:
        proc.kill()
        pytest.skip("the WinForms test window didn't appear")
    yield driver, title, proc
    proc.kill()
    proc.wait(5)
    driver.close()


def test_uia_snapshot_set_value_and_click(form_window):
    from dictator.winctl.desktop import DesktopControl
    from dictator.winctl.policy import WindowsPermissions

    from .conftest import FakeConfirm

    driver, title, proc = form_window
    confirm = FakeConfirm()
    dc = DesktopControl(driver=driver, permissions=WindowsPermissions, confirm=confirm)

    async def scenario():
        text, err = await dc.call("inspect_windows_apps", {"command": "snapshot",
                                                           "args": ["--app", title, "-i", "--compact"]})
        assert not err, text
        data = json.loads(text)["data"]
        lines = data["tree"].splitlines()
        assert lines[0].startswith(f'window "{title}"')
        button = next(line.split()[0] for line in lines if '"Press me"' in line)
        edit = next(line.split()[0] for line in lines if '"Entry"' in line)
        assert data["snapshot"] in button
        text, err = await dc.call("operate_windows_apps", {"command": "set-value", "args": [edit], "stdin": "salom"})
        assert not err, text
        text, err = await dc.call("operate_windows_apps", {"command": "click", "args": [button]})
        assert not err and json.loads(text)["data"]["via"] in ("invoke", "default-action"), text
        text, err = await dc.call("inspect_windows_apps", {"command": "get", "args": [edit, "value"]})
        assert json.loads(text)["data"] == {"value": "salom"}
        text, err = await dc.call("inspect_windows_apps", {"command": "find",
                                                           "args": ["--app", title, "--role", "CheckBox"]})
        assert json.loads(text)["data"]["matches"][0]["name"] == "Remember"
        # the first action on the app asked once, with the app's name
        assert len(confirm.requests) == 1 and "powershell" in confirm.requests[0].title.lower()
        text, err = await dc.call("inspect_windows_apps", {"command": "list-windows", "args": ["--app", title]})
        assert json.loads(text)["data"]["windows"][0]["title"] == title

    asyncio.run(scenario())
    assert proc.stdout.readline().strip() == "pressed:salom"


def test_uia_screenshot(form_window, tmp_path):
    from dictator.winctl.desktop import parse_args
    driver, title, _ = form_window
    driver.screenshot_dir = tmp_path
    data = asyncio.run(driver.submit(lambda: driver.run("screenshot", parse_args(["--app", title]), None)))
    with open(data["path"], "rb") as f:
        assert data["width"] > 100 and f.read(8) == b"\x89PNG\r\n\x1a\n"


def test_uia_refuses_stale_refs_and_bad_chords():
    from dictator.winctl.desktop import DesktopError, parse_args
    from dictator.winctl.uia import UIADriver, parse_chord, validate_launch_target
    driver = UIADriver()
    try:
        with pytest.raises(DesktopError, match="old snapshot"):
            asyncio.run(driver.submit(lambda: driver.run("click", parse_args(["@sdeadbeef:e1"]), None)))
    finally:
        driver.close()
    assert parse_chord("ctrl+shift+s") == [0x11, 0x10, ord("S")]
    for bad in ("ctrl+alt+delete", "win+l", "s+ctrl", "ctrl+", "hyper+x"):
        with pytest.raises(DesktopError):
            parse_chord(bad)
    assert validate_launch_target("notepad") == "notepad"
    assert validate_launch_target("shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App").endswith("!App")
    for bad in ("evil.bat", "C:\\x\\run.ps1", "https://x.com", "..\\x.exe", "a & b", "setup.msi", "ms-settings:x"):
        with pytest.raises(DesktopError):
            validate_launch_target(bad)


def test_login_item_roundtrip_on_a_test_key():
    import winreg

    from dictator.winctl import login
    base = rf"Software\DictatorTests\{uuid.uuid4().hex[:8]}"
    run_key, approved_key = base + r"\Run", base + r"\Approved"
    try:
        assert not login.state(run_key, approved_key).registered
        login.enable('"C:\\Dictator\\Dictator.exe" --login', run_key=run_key)
        state = login.state(run_key, approved_key)
        assert state.registered and state.effective and state.command.endswith("--login")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, approved_key, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, login.VALUE, 0, winreg.REG_BINARY, bytes([3] + [0] * 11))
        assert login.state(run_key, approved_key).needs_approval
        login.disable(run_key=run_key)
        assert not login.state(run_key, approved_key).registered
    finally:
        for sub in (run_key, approved_key, base):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\DictatorTests")
        except OSError:
            pass


def test_keep_awake_shows_in_power_requests():
    from dictator.winctl.keepawake import KeepAwake
    lines = []
    ka = KeepAwake(reason="Dictator: test request", log=lines.append, interval=0.2)
    ka.start()
    try:
        deadline = time.monotonic() + 5
        while not ka.active and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ka.active
    finally:
        ka.stop()
    assert not ka.active and lines == ["keep awake on", "keep awake off"]


def test_single_instance(tmp_path):
    import threading

    from dictator.winctl.instance import SingleInstance
    name = f"Local\\DictatorTest.{uuid.uuid4().hex}"
    first = SingleInstance(name, pid_file=tmp_path / "harness.lock")
    assert first.acquire()
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("second", SingleInstance(name).acquire(wait=0.2)))
    t.start()
    t.join()
    assert result["second"] is False and first.other_pid() is not None
    first.release()
    assert not (tmp_path / "harness.lock").exists()


def test_set_volume_dry_run_changes_nothing():
    from dictator.winctl.backends import WindowsScriptBackend, current_volume
    try:
        before = current_volume()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no audio device: {e}")
    text = asyncio.run(WindowsScriptBackend(dry_run_volume=True).run("set_volume", {"level": (before + 37) % 101}))
    assert text.startswith(f"volume {(before + 37) % 101} (dry run") and current_volume() == before


def test_elevation_helpers():
    import os

    from dictator.winctl.winutil import is_elevated, process_elevated, process_name, secure_desktop_active
    assert process_elevated(os.getpid()) == is_elevated()
    assert process_name(os.getpid()).startswith("python")
    assert secure_desktop_active() is False


def test_failed_com_call_releases_its_objects_before_couninitialize(monkeypatch):
    """A COM pointer released after CoUninitialize crashes the process later (seen at exit on a PC without
    audio devices): the wrapper must drop what the failed call left in its frames first."""
    import weakref

    import pythoncom

    from dictator.winctl import backends

    class Pointer:   # stands in for a comtypes interface pointer
        pass

    alive_at_uninit = []
    ref = None

    def failing():
        nonlocal ref
        pointer = Pointer()
        ref = weakref.ref(pointer)
        raise OSError("no audio endpoint")

    real_uninit = pythoncom.CoUninitialize
    monkeypatch.setattr(pythoncom, "CoUninitialize", lambda: (alive_at_uninit.append(ref() is not None), real_uninit()))
    with pytest.raises(OSError, match="no audio endpoint"):
        backends._with_com(failing)
    assert alive_at_uninit == [False]
