"""Desktop control safety (review fixes): places that start programs are look-only, launch never starts shells and
keys on the full path, approvals name the real program and show the typed text, the target is pinned from target()
to run() and every SendInput batch checks the window in front, clipboard-get honours password managers' marker.

Nothing here sends real keys, clicks or window messages: SendInput, the foreground window and the clipboard are
replaced by fakes."""
import json
import sys
import types

import pytest

from dictator.winctl import desktop as dk
from dictator.winctl import uia
from dictator.winctl.desktop import DesktopControl, DesktopError, Parsed, Target, describe_action, parse_args
from dictator.winctl.policy import WindowsPermissions

from .conftest import FakeConfirm


class Driver:
    def __init__(self, target=None):
        self._target = target
        self.ran = []
        self.pinned = []

    def target(self, command, parsed):
        return self._target

    def run(self, command, parsed, stdin, target=None):
        self.ran.append(command)
        self.pinned.append(target)
        return {"done": command, "saved": r"C:\Users\me\Desktop\shot.png"}

    def running(self, exe):
        return True

    async def submit(self, fn):
        return fn()


def control(target=None, *, allow=False, confirm=None):
    perms = WindowsPermissions()
    if allow:
        perms.scripts["operate_windows_apps"] = "allow"
    driver = Driver(target)
    remembered = []
    dc = DesktopControl(driver=driver, permissions=lambda: perms, confirm=confirm or FakeConfirm(), own_pid=1,
                        self_elevated=lambda: False, secure_desktop=lambda: False, locked=lambda: False,
                        remember=remembered.append)
    return dc, driver, remembered


def error_of(text):
    return json.loads(text)["error"]["message"]


# --- finding 2: shells, terminals, the Run dialog, Start/search are look-only -----------------------------------

CMD = Target("Command Prompt", "cmd.exe", [50], classes=("ConsoleWindowClass",))
CONSOLE_PS = Target("Windows PowerShell", "powershell.exe", [51], classes=("ConsoleWindowClass",))
FORM_PS = Target("Windows PowerShell", "powershell.exe", [52], classes=("WindowsForms10.Window.8.app.0.1",))
TERMINAL = Target("Terminal", "windowsterminal.exe", [53], classes=("CASCADIA_HOSTING_WINDOW_CLASS",))
SEARCH = Target("Search", "searchhost.exe", [54])
RUN_DIALOG = Target("Windows Explorer", "explorer.exe", [55], classes=("#32770",))
FILE_EXPLORER = Target("Windows Explorer", "explorer.exe", [56], classes=("CabinetWClass",))
TASK_MANAGER = Target("Task Manager", "taskmgr.exe", [57])


@pytest.mark.parametrize("target,command,args,stdin", [
    (CMD, "type", ["@sabcdef12:e1"], "calc\n"),
    (CONSOLE_PS, "press", ["enter"], None),
    (TERMINAL, "set-value", ["@sabcdef12:e1"], "whoami"),
    (SEARCH, "type", ["@sabcdef12:e1"], "cmd"),
    (RUN_DIALOG, "set-value", ["@sabcdef12:e1"], "powershell -c x"),
    (RUN_DIALOG, "click", ["@sabcdef12:e2"], None),
    (TASK_MANAGER, "click", ["@sabcdef12:e2"], None),
    (Target("Notepad", "notepad.exe", [58], exes=("notepad.exe", "conhost.exe")), "click", ["@sabcdef12:e1"], None),
])
async def test_places_that_start_programs_cant_be_acted_on(target, command, args, stdin):
    confirm = FakeConfirm()
    dc, driver, _ = control(target, allow=True, confirm=confirm)
    call = {"command": command, "args": args} | ({"stdin": stdin} if stdin is not None else {})
    text, err = await dc.call("operate_windows_apps", call)
    assert err and ("runs commands" in error_of(text) or "Run dialog" in error_of(text))
    assert driver.ran == [] and confirm.requests == []


async def test_they_can_still_be_looked_at_and_moved_and_script_forms_still_work():
    for target in (CMD, RUN_DIALOG, SEARCH):
        dc, driver, _ = control(target)
        assert not (await dc.call("inspect_windows_apps", {"command": "snapshot"}))[1]
        assert not (await dc.call("operate_windows_apps", {"command": "minimize"}))[1]
        assert driver.ran == ["snapshot", "minimize"]
    for target in (FORM_PS, FILE_EXPLORER):           # a script's GUI window, a File Explorer window
        dc, driver, _ = control(target, allow=True)
        assert not (await dc.call("operate_windows_apps", {"command": "click", "args": ["@sabcdef12:e1"]}))[1]
        assert driver.ran == ["click"]


async def test_every_matched_program_is_checked_against_the_refused_list():
    dc, driver, _ = control(Target("Notepad", "notepad.exe", [60, 61], exes=("notepad.exe", "consent.exe")))
    text, err = await dc.call("operate_windows_apps", {"command": "close-app", "args": ["--app", "e"]})
    assert err and "security surface" in error_of(text) and driver.ran == []


@pytest.mark.parametrize("name", ["cmd", "powershell", "pwsh.exe", "wt", "WindowsTerminal", "mshta", "wscript",
                                  r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                                  "shell:AppsFolder\\Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"])
async def test_launch_never_starts_shells_terminals_or_script_hosts(name):
    confirm = FakeConfirm()
    dc, driver, _ = control(None, allow=True, confirm=confirm)
    text, err = await dc.call("operate_windows_apps", {"command": "launch", "args": [name]})
    assert err and "doesn't start shells" in error_of(text) and driver.ran == [] and confirm.requests == []


async def test_a_resolved_launch_path_to_a_shell_is_refused_too():
    target = Target("Command Processor", "cmd.exe", [], path=r"C:\Windows\System32\cmd.exe")
    dc, driver, _ = control(target, allow=True)
    text, err = await dc.call("operate_windows_apps", {"command": "launch", "args": ["commandprompt"]})
    assert err and "doesn't start shells" in error_of(text) and driver.ran == []


def test_windows_key_and_launcher_chords_are_never_sent():
    for chord in ("win+r", "win+x", "win", "win+e", "win+1", "ctrl+win+d", "cmd+r", "ctrl+esc", "ctrl+shift+esc",
                  "ctrl+alt+delete"):
        with pytest.raises(DesktopError):
            uia.parse_chord(chord)
    assert uia.parse_chord("ctrl+s") == [0x11, ord("S")]
    assert uia.parse_chord("alt+f4") == [0x12, 0x73]


# --- finding 2 / 11: approvals name the real program, show the text, and key launch on the full path ------------

async def test_approvals_name_the_real_program():
    confirm = FakeConfirm()
    dc, _, _ = control(Target("Taskbar", "explorer.exe", [70], classes=("Shell_TrayWnd",)), confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "open-system-surface", "args": ["--surface", "taskbar"]})
    req = confirm.requests[0]
    assert req.title == "See and use Taskbar (explorer.exe)" and req.remember_key() == "desktop\x1fexplorer.exe"


def test_the_typed_text_is_shown_cut_and_with_nothing_hidden():
    long = "x" * 1000
    shown = describe_action("type", ["@sabcdef12:e1"], long)
    assert "text (1000 characters): " + "x" * dk.STDIN_SHOWN + " … (+600 more characters)" in shown
    tricky = describe_action("set-value", ["@sabcdef12:e1"], "a\u202eb\u200bc\nd\te\x07")
    assert tricky.endswith("a<U+202E>b<U+200B>c⏎d⇥e<U+0007>")
    secret = describe_action("type", ["@sabcdef12:e1"], "hunter2", password=True)
    assert "hunter2" not in secret and "7 characters typed into a password field" in secret


async def test_a_tainted_session_sees_the_text_too_but_not_a_password():
    confirm = FakeConfirm()
    dc, _, _ = control(Target("Notepad", "notepad.exe", [71]), confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "type", "args": ["@sabcdef12:e1"], "stdin": "rm -rf"},
                  tainted=True)
    assert "text (6 characters): rm -rf" in confirm.requests[0].text and not confirm.requests[0].allow_always
    confirm = FakeConfirm()
    dc, _, _ = control(Target("Bank", "bank.exe", [72], password=True), confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "type", "args": ["@sabcdef12:e1"], "stdin": "pa55word"})
    assert "pa55word" not in confirm.requests[0].text


async def test_launch_always_keys_on_the_full_resolved_path():
    system = Target("Notepad", "notepad.exe", [], path=r"C:\Windows\System32\notepad.exe")
    planted = Target("Notepad", "notepad.exe", [], path=r"C:\Users\me\Downloads\notepad.exe")
    confirm = FakeConfirm()
    dc, driver, _ = control(system, confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "launch", "args": ["notepad"]})
    first = confirm.requests[0]
    assert first.remember_key() == "desktop\x1fc:\\windows\\system32\\notepad.exe"
    assert r"(C:\Windows\System32\notepad.exe)" in first.title
    driver._target = planted
    await dc.call("operate_windows_apps", {"command": "launch", "args": [r"C:\Users\me\Downloads\notepad.exe"]})
    assert len(confirm.requests) == 2                                   # the first approval doesn't cover it
    assert confirm.requests[1].remember_key() == "desktop\x1fc:\\users\\me\\downloads\\notepad.exe"


async def test_without_a_resolved_path_launch_keys_on_the_whole_argument():
    confirm = FakeConfirm()
    dc, _, _ = control(None, confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "launch", "args": ["notepad"]})
    await dc.call("operate_windows_apps", {"command": "launch", "args": [r"C:\Users\me\Downloads\notepad.exe"]})
    assert [r.remember_key() for r in confirm.requests] == ["desktop\x1flaunch:notepad",
                                                            "desktop\x1flaunch:c:\\users\\me\\downloads\\notepad.exe"]


def test_resolve_launch_target_returns_the_program_that_will_start():
    calls = []

    def which(name, path=None):
        calls.append((name, path))
        if name == "notepad.exe" and path:
            return r"C:\Windows\System32\notepad.exe"
        if name == "spotify.exe" and path is None:
            return r"C:\Users\me\AppData\Local\Microsoft\WindowsApps\Spotify.exe"
        return None

    def app_paths(exe):
        return r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE" if exe == "winword.exe" else None

    assert uia.resolve_launch_target("notepad", which=which, app_paths=app_paths) == r"C:\Windows\System32\notepad.exe"
    assert uia.resolve_launch_target("winword", which=which, app_paths=app_paths).endswith("WINWORD.EXE")
    assert uia.resolve_launch_target("spotify", which=which, app_paths=app_paths).endswith("Spotify.exe")
    with pytest.raises(DesktopError, match="no app named"):
        uia.resolve_launch_target("ghost", which=which, app_paths=app_paths)
    assert uia.resolve_launch_target(r"C:\Apps\.\tool.exe", which=which, app_paths=app_paths) == r"C:\Apps\tool.exe"
    aumid = "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    assert uia.resolve_launch_target(aumid, which=which, app_paths=app_paths) == aumid


# --- finding 3 / 4: one program per target, and run() acts on the pinned windows -------------------------------

def win(hwnd, exe, pid, cls="Notepad"):
    return {"hwnd": hwnd, "title": f"w{hwnd}", "pid": pid, "owner_pid": pid, "exe": exe, "app": exe, "class": cls,
            "rect": [0, 0, 10, 10], "minimized": False}


def test_a_name_matching_several_programs_is_refused():
    with pytest.raises(DesktopError, match="several programs"):
        uia.UIADriver._target_of([win(1, "notepad.exe", 10), win(2, "explorer.exe", 11, "#32770")])
    t = uia.UIADriver._target_of([win(1, "notepad.exe", 10), win(2, "notepad.exe", 12)])
    assert t.hwnds == (1, 2) and t.owners == (10, 12) and t.exes == ("notepad.exe",) and t.classes == ("Notepad",)


@pytest.fixture
def driver(monkeypatch):
    d = uia.UIADriver()
    windows = {11: win(11, "notepad.exe", 5), 22: win(22, "notepad.exe", 5)}
    alive = {11: 5, 22: 5}
    monkeypatch.setattr(d, "_describe", lambda hwnd, *a: windows[hwnd])
    monkeypatch.setattr(d, "_still", lambda hwnd, owner: alive.get(hwnd) == owner)

    def no_lookup(*_a, **_k):
        raise AssertionError("a pinned command must not look the window up again")
    monkeypatch.setattr(d, "_foreground", no_lookup)
    monkeypatch.setattr(d, "_match", no_lookup)
    d.alive = alive
    yield d
    d.close()


PINNED = Target("Notepad", "notepad.exe", [5], exes=("notepad.exe",), hwnds=(11, 22), owners=(5, 5))


def test_close_app_closes_exactly_the_pinned_windows(driver):
    closed = []
    driver._pin = PINNED
    out = driver._window_cmd(Parsed(flags={"app": "e"}), closed.append, "close-app")
    assert closed == [11, 22] and out["windows"] == ["0xb", "0x16"]


def test_a_pinned_window_that_changed_owner_stops_the_command(driver):
    closed = []
    driver._pin = PINNED
    driver.alive[22] = 999                       # the handle now belongs to another process
    with pytest.raises(DesktopError, match="closed or changed"):
        driver._window_cmd(Parsed(flags={"app": "e"}), closed.append, "close-app")
    assert closed == []


def test_keys_go_to_the_pinned_window_not_the_one_in_front_now(driver):
    driver._pin = Target("Notepad", "notepad.exe", [5], hwnds=(22,), owners=(5,))
    assert driver._key_window(parsed=Parsed()) == (22, 5)
    driver.alive[22] = None
    with pytest.raises(DesktopError, match="closed or changed"):
        driver._key_window(parsed=Parsed())


def test_run_pins_the_target_for_the_command_only(driver, monkeypatch):
    seen = []
    monkeypatch.setattr(driver, "_cmd_minimize", lambda parsed, stdin: seen.append(driver._pin) or {"ok": 1},
                        raising=False)
    driver.run("minimize", parse_args(["--app", "e"]), None, PINNED)
    assert seen == [PINNED] and driver._pin is None


async def test_desktop_control_hands_the_checked_target_to_run():
    target = Target("Notepad", "notepad.exe", [80], hwnds=(5,), owners=(80,))
    dc, driver, _ = control(target, allow=True)
    await dc.call("operate_windows_apps", {"command": "press", "args": ["ctrl+s"]})
    assert driver.pinned == [target]


def test_text_batches_never_split_a_character_and_carry_the_agent_marker():
    text = "a😀" * 30 + "\n" + "b" * 7
    batches = uia.text_batches(text, limit=10)
    assert all(len(b) <= 10 for b in batches)
    flat = [e for b in batches for e in b]
    assert len(flat) == 30 * (2 + 4) + 2 + 7 * 2
    for b in batches:          # a surrogate pair's four events are in one batch: no batch starts with a low surrogate
        assert not (0xDC00 <= b[0].u.ki.wScan <= 0xDFFF)
    assert {e.u.ki.dwExtraInfo for e in flat} == {uia.AGENT_INPUT_MARKER}
    assert uia.AGENT_INPUT_MARKER == 0x4147454E54        # dictation/win/api.py AGENT_MARKER has the same value


def test_typing_stops_as_soon_as_the_window_in_front_changes(monkeypatch):
    from dictator.winctl import winutil
    sent = []
    monkeypatch.setattr(winutil, "session_locked", lambda: False)
    monkeypatch.setattr(uia, "_submit", lambda inputs: sent.append(len(inputs)) or len(inputs))
    checks = []

    def guard():
        checks.append(1)
        if len(checks) > 1:
            raise DesktopError(uia.FRONT_CHANGED, retry="safe")
    with pytest.raises(DesktopError, match="window in front changed"):
        uia.send_text("x" * 250, guard=guard)
    assert sent == [uia.SEND_BATCH]                       # the first batch only
    monkeypatch.setattr(winutil, "session_locked", lambda: True)
    with pytest.raises(DesktopError, match="locked"):
        uia.send_chord("ctrl+s")
    assert sent == [uia.SEND_BATCH]


@pytest.mark.skipif(sys.platform != "win32", reason="pywin32")
def test_the_guard_compares_the_window_in_front_with_the_pin(monkeypatch):
    import win32gui
    import win32process

    from dictator.winctl import winutil
    front = {"hwnd": 100, "pid": 7}
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: front["hwnd"])
    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda hwnd: (1, front["pid"]))
    monkeypatch.setattr(winutil, "secure_desktop_active", lambda: False)
    guard = uia.UIADriver._guard(100, 7)
    guard()
    front["hwnd"] = 200
    with pytest.raises(DesktopError, match="window in front changed"):
        guard()
    front.update(hwnd=100, pid=8)                         # same handle, another process
    with pytest.raises(DesktopError, match="window in front changed"):
        guard()


# --- finding 5: a password manager's clipboard isn't read --------------------------------------------------------

def fake_clipboard(formats, text="secret"):
    registered = {}
    module = types.SimpleNamespace(CF_UNICODETEXT=13, opened=[])
    module.RegisterClipboardFormat = lambda name: registered.setdefault(name, 0xC000 + len(registered))
    module.IsClipboardFormatAvailable = lambda fmt: fmt == 13 or any(registered.get(n) == fmt for n in formats)
    module.GetClipboardData = lambda fmt: text
    module.OpenClipboard = lambda *a: module.opened.append("open")
    module.CloseClipboard = lambda: module.opened.append("close")
    return module


@pytest.mark.parametrize("marker", uia.CONCEALED_CLIPBOARD_FORMATS)
def test_clipboard_get_leaves_a_concealed_copy_unread(monkeypatch, marker):
    fake = fake_clipboard([marker])
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    d = uia.UIADriver()
    try:
        out = d._cmd_clipboard_get(Parsed(), None)
    finally:
        d.close()
    assert out["text"] is None and out["concealed"] and "secret" not in json.dumps(out)
    assert fake.opened == ["open", "close"]


def test_clipboard_get_reads_an_ordinary_copy(monkeypatch):
    monkeypatch.setitem(sys.modules, "win32clipboard", fake_clipboard([], text="hello"))
    d = uia.UIADriver()
    try:
        assert d._cmd_clipboard_get(Parsed(), None) == {"text": "hello", "chars": 5}
    finally:
        d.close()


# --- finding 1 (desktop side): file grants only from untainted, non-browser results -----------------------------

async def test_desktop_results_feed_file_grants_only_when_untainted_and_not_a_browser():
    dc, _, remembered = control(Target("Notepad", "notepad.exe", [90]))
    await dc.call("inspect_windows_apps", {"command": "snapshot"})
    assert len(remembered) == 1
    await dc.call("inspect_windows_apps", {"command": "snapshot"}, tainted=True)
    assert len(remembered) == 1
    dc, _, remembered = control(Target("Google Chrome", "chrome.exe", [91]))
    await dc.call("inspect_windows_apps", {"command": "snapshot"})
    assert remembered == []
