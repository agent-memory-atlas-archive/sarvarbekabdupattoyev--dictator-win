"""Review fixes in the Windows-facing parts, all with fakes (no real audio device, hook, key or COM call):
PortAudio is only re-initialized while none of our streams is open and a lost microphone stream is closed; a late
mute is undone; the hook leaves the desktop-control tools' keys alone; a UI Automation timeout means unknown."""
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from dictator.dictation import audio, silencer
from dictator.dictation.audio import InputDevice, Microphone
from dictator.dictation.paste_rules import PasteApp

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Win32 structures and pywin32")


# --- finding 9: PortAudio re-initialization and lost microphone streams ------------------------------------------

class FakeStream:
    def __init__(self, sd, **kw):
        self.sd, self.kw = sd, kw
        self.started = self.stopped = self.closed = False

    def start(self):
        if self.sd.fail_starts:
            self.sd.fail_starts -= 1
            raise OSError("device busy")
        self.started = True

    def stop(self):
        self.stopped = True
        finished = self.kw.get("finished_callback")
        if finished is not None:
            finished()                                    # PortAudio calls it when a stream stops

    def close(self):
        self.closed = True


class FakeSoundDevice:
    def __init__(self):
        self.fail_starts = 0
        self.terminated = 0
        self.streams = []

    def InputStream(self, **kw):  # noqa: N802 - sounddevice's name
        self.streams.append(FakeStream(self, **kw))
        return self.streams[-1]

    OutputStream = InputStream

    def _terminate(self):
        self.terminated += 1

    def _initialize(self):
        pass


@pytest.fixture
def sd(monkeypatch):
    fake = FakeSoundDevice()
    monkeypatch.setattr(audio, "_sd", lambda: fake)
    monkeypatch.setattr(audio, "_open_streams", {})
    monkeypatch.setattr(audio, "input_devices", lambda: [InputDevice(0, "Microphone", 1, 16_000, True)])
    monkeypatch.setattr(audio, "wasapi_index", lambda: None)
    return fake


def mic(failures=None):
    return Microphone(lambda _s, _t: None, (failures if failures is not None else []).append)


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def test_portaudio_is_not_reinitialized_under_an_open_stream(sd):
    from dictator.dictation.player import TonePlayer
    first = mic()
    first.open()
    tones = TonePlayer()
    tones._ensure_stream()
    tones._timer.cancel()
    assert audio.open_streams() == 2
    sd.fail_starts = 1                                    # the second microphone's first try fails: refresh devices
    second = mic()
    second.open()
    assert sd.terminated == 0                             # the first microphone is still recording
    assert tones._stream is None and sd.streams[1].closed  # the idle tone stream was released for it
    assert second.is_open and audio.open_streams() == 2
    first.close()
    second.close()
    assert audio.open_streams() == 0
    sd.fail_starts = 1
    third = mic()
    third.open()
    assert sd.terminated == 1 and third.is_open           # nothing else open: PortAudio sees new devices
    third.close()


def test_a_stream_that_fails_to_start_is_closed_and_not_counted(sd):
    sd.fail_starts = 2
    with pytest.raises(OSError, match="microphone isn't available"):
        mic().open()
    assert all(s.closed for s in sd.streams) and audio.open_streams() == 0


def test_a_lost_microphone_stream_is_closed_and_reported_once(sd):
    failures = []
    m = mic(failures)
    m.open()
    stream = sd.streams[-1]
    stream.kw["finished_callback"]()                      # the device went away
    assert wait_for(lambda: stream.closed)
    assert wait_for(lambda: audio.open_streams() == 0)
    assert failures == ["The microphone stopped."] and not m.is_open
    m.close()                                             # nothing left to close, nothing reported again
    assert failures == ["The microphone stopped."]


def test_closing_the_microphone_ourselves_is_not_a_failure(sd):
    failures = []
    m = mic(failures)
    m.open()
    stream = sd.streams[-1]
    m.close()                                             # stop() runs the finished callback
    assert stream.stopped and stream.closed and failures == [] and audio.open_streams() == 0


# --- finding 10: a mute that lands after restore() is undone ------------------------------------------------------

class Volume:
    def __init__(self, muted=0):
        self.muted = muted

    def GetMute(self):  # noqa: N802 - pycaw's name
        return self.muted

    def SetMute(self, value, _context):  # noqa: N802
        self.muted = value


def session(pid, muted=0):
    return SimpleNamespace(ProcessId=pid, Identifier=f"app{pid}", Process=object(), SimpleAudioVolume=Volume(muted))


@pytest.fixture
def no_com(monkeypatch):
    monkeypatch.setattr(silencer, "_com_init", lambda: None)


def test_restore_during_a_running_mute_undoes_it(tmp_path, monkeypatch, no_com):
    monkeypatch.setattr(silencer, "START_DELAY", 0.0)
    s = silencer.Silencer(tmp_path / "silenced.json")
    sessions = [session(1), session(2), session(3, muted=1)]       # the third was muted by the user
    entered, release = threading.Event(), threading.Event()

    def slow():
        yield sessions[0]
        entered.set()
        release.wait(5)
        yield from sessions[1:]
    s._sessions = slow
    s.silence_soon()
    timer = s._timer
    assert entered.wait(5)                                # the first app is muted, the pass is still running
    s.restore()                                           # dictation ended meanwhile
    release.set()
    timer.join(5)
    assert [x.SimpleAudioVolume.muted for x in sessions] == [0, 0, 1]
    assert s._active == [] and not (tmp_path / "silenced.json").exists()


def test_a_mute_whose_generation_ended_does_nothing(tmp_path, no_com):
    s = silencer.Silencer(tmp_path / "silenced.json")
    sessions = [session(1)]
    s._sessions = lambda: iter(sessions)
    s.silence_soon()
    stale = s._generation
    s.restore()
    s._silence(stale)                                     # the timer fired just before restore() cancelled it
    assert sessions[0].SimpleAudioVolume.muted == 0 and s._active == []


def test_a_second_mute_pass_keeps_what_the_first_one_muted(tmp_path, no_com):
    s = silencer.Silencer(tmp_path / "silenced.json")
    sessions = [session(1)]
    s._sessions = lambda: iter(list(sessions))
    s._silence()
    sessions.append(session(2))
    s._silence()
    assert [p.device for p in s._active] == ["1:app1", "2:app2"]
    s.restore()
    assert [x.SimpleAudioVolume.muted for x in sessions] == [0, 0]


# --- finding 12: the desktop-control tools' keys pass the dictation hook untouched --------------------------------

@windows_only
def test_agent_keys_never_drive_the_shortcut_or_get_swallowed(monkeypatch):
    import ctypes

    from dictator.dictation.win import api, hook
    assert api.AGENT_MARKER == 0x4147454E54             # winctl/uia.py AGENT_INPUT_MARKER has the same value
    assert api.AGENT_MARKER != api.MARKER
    passed = []
    monkeypatch.setattr(api, "CallNextHookEx", lambda *a: passed.append(a[1:3]) or 0)
    events = []
    h = hook.KeyboardHook(on_input=events.append)

    def key(vk, down, extra):
        info = api.KBDLLHOOKSTRUCT(vk, 0, 0, 0, extra)
        return h._keyboard_proc(api.HC_ACTION, api.WM_KEYDOWN if down else api.WM_KEYUP, ctypes.addressof(info))

    for vk in (0xA2, 0x5B, 0x41):                        # left Ctrl, left Win, A: from the agent
        assert key(vk, True, api.AGENT_MARKER) == 0
        assert key(vk, False, api.AGENT_MARKER) == 0
    assert events == [] and h._down_modifiers == set() and len(passed) == 6
    assert h.input_revision == 3                          # the text changed: no joining with the last dictation
    key(0x41, True, 0)                                    # the user's own key still reaches the gesture machine
    assert [e.kind for e in events] == ["key"]


@windows_only
def test_agent_clicks_count_as_input_but_not_as_a_gesture(monkeypatch):
    import ctypes

    from dictator.dictation.win import api, hook
    monkeypatch.setattr(api, "CallNextHookEx", lambda *a: 0)
    events = []
    h = hook.KeyboardHook(on_input=events.append)
    info = api.MSLLHOOKSTRUCT(api.wintypes.POINT(0, 0), 0, 0, 0, api.AGENT_MARKER)
    h._mouse_proc_fn(api.HC_ACTION, api.WM_LBUTTONDOWN, ctypes.addressof(info))
    assert events == [] and h.input_revision == 1


# --- finding 7: a UI Automation timeout is "unknown", not "no element" ---------------------------------------------

@windows_only
def test_a_timed_out_focus_probe_reports_unknown(monkeypatch):
    from dictator.dictation.paste import WindowsPastePlatform
    from dictator.dictation.win import focus
    app = PasteApp(5, "notepad.exe", hwnd=1)
    monkeypatch.setattr(focus, "foreground_app", lambda: (app, 11, 5))

    class Hung:
        uia = mod = object()

        def call(self, fn, timeout):
            raise TimeoutError("UI Automation didn't answer")

    class Empty(Hung):
        def call(self, fn, timeout):
            return None
    probe = focus.FocusProbe()
    probe._worker = Hung()
    hung = probe.target()
    assert hung.unknown and hung.element is None and not hung.secure
    probe._worker = Empty()
    empty = probe.target()
    assert not empty.unknown and empty.element is None
    platform = WindowsPastePlatform(SimpleNamespace(target=lambda: hung), lambda: 0, lambda *_a: None)
    assert platform.target().unknown
