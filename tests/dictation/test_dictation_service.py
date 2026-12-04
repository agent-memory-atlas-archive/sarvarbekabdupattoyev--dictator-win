"""install(harness), settings API, status lines, language candidates, HUD indicator model; blocking work off the
event loop and the clean-up privacy check."""
import asyncio
import json
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from dictator.core.harness import Harness
from dictator.core.paths import Paths
from dictator.dictation import install, l10n
from dictator.dictation.indicator import COMPLETED_VISIBLE, FAILED_VISIBLE, PROCESSING_MINIMUM, IndicatorModel
from dictator.dictation.paste import Target
from dictator.dictation.paste_rules import PasteApp
from dictator.dictation.service import DictationService, candidate_languages, status_line
from dictator.dictation.settings import DictationSettings
from dictator.dictation.whisper_engine import WhisperTranscriber


@pytest.fixture(autouse=True)
def english():
    l10n.set_language("en")
    yield
    l10n.set_language("uz")


def test_install_registers_the_service_and_the_local_transcriber(tmp_path):
    harness = Harness(Paths(tmp_path))
    service = install(harness)
    assert harness.components["dictation"] is service
    assert harness.transcribers[0].name == "whisper-local"
    assert service.settings_path == harness.paths.state / "dictation.json"
    install_again = DictationService(harness)
    assert install_again.settings == DictationSettings()


def test_update_settings_persists_and_reports(tmp_path):
    service = DictationService(state_dir=tmp_path / "state", cache_dir=tmp_path / "cache")
    statuses = []
    service.on_status(statuses.append)
    new = service.update_settings(mode="tap", soundVolume=0.25, hud_position="bottom")
    assert new.mode == "tap" and new.sound_volume == 0.25 and new.hud_position == "bottom"
    data = json.loads((tmp_path / "state" / "dictation.json").read_text())
    assert data["mode"] == "tap" and data["soundVolume"] == 0.25
    assert DictationService(state_dir=tmp_path / "state").settings.mode == "tap"
    assert statuses and statuses[-1].state == "off" and statuses[-1].line == "Dictation: off"


def test_status_lines_in_three_languages():
    s = DictationSettings()
    assert status_line("ready", s) == "Dictation: hold Ctrl+Win to talk"
    assert status_line("ready", s.updated(mode="tap")) == "Dictation: tap Ctrl+Win to talk"
    assert status_line("ready", s, "loading") == "Dictation: loading the speech model…"
    l10n.set_language("uz")
    assert status_line("ready", s) == "Diktovka: gapirish uchun Ctrl+Win ni bosib turing"
    assert status_line("off", s) == "Diktovka: o‘chiq"
    l10n.set_language("ru")
    assert status_line("listening", s) == "Диктовка: слушаю"


def test_every_string_has_uzbek_english_and_russian():
    for key, entry in l10n.STRINGS.items():
        assert set(entry) >= {"uz", "en", "ru"}, key


def test_candidate_languages():
    s = DictationSettings()
    l10n.set_language("uz")
    assert candidate_languages(s, keyboard=["en", "ru"]) == ["uz", "en", "ru"]
    assert candidate_languages(s.updated(last_detected_language="ru"), keyboard=["en", "ru", "de"]) == ["ru", "uz", "en"]
    assert candidate_languages(s.updated(locale="uz-Latn-UZ"), keyboard=["en"]) == ["uz"]
    assert candidate_languages(s.updated(whisper_languages=["kk"]), keyboard=["en", "ru"]) == ["uz", "en", "ru", "kk"]


def test_indicator_model_timings():
    m = IndicatorModel()
    m.handle(("started",), 0.0)
    assert m.phase == "recording"
    m.handle(("submitted", 1), 1.0)
    assert m.phase == "transcribing"
    m.handle(("jobCompleted", 1), 1.05)
    assert m.phase == "completed"
    assert not m.tick(1.0 + PROCESSING_MINIMUM + COMPLETED_VISIBLE - 0.01)
    assert m.tick(1.0 + PROCESSING_MINIMUM + COMPLETED_VISIBLE)
    assert m.phase == "hidden"
    m.handle(("started",), 2.0)
    m.handle(("cancelled",), 2.5)
    assert m.phase == "hidden"
    m.handle(("submitted", 2), 3.0)
    m.handle(("started",), 3.2)                 # a new press while transcribing
    assert m.phase == "recording"
    m.handle(("discarded",), 3.3)
    assert m.phase == "transcribing"
    m.handle(("jobFailed", 2), 4.0)
    assert m.phase == "failed"
    assert m.tick(4.0 + FAILED_VISIBLE) and m.phase == "hidden"


# --- review fixes: blocking work off the event loop; clean-up decided from the finished press snapshot ------------

class FakeHarness:
    def __init__(self, root):
        self.paths = SimpleNamespace(state=root / "state", cache=root / "cache")
        self.config = SimpleNamespace(language=None)
        self.components, self.transcribers, self.startup, self.shutdown = {}, [], [], []

    def log(self, _area, _message):
        pass

    def on_startup(self, fn):
        self.startup.append(fn)

    def on_shutdown(self, fn):
        self.shutdown.append(fn)

    def submit(self, coro):
        out = Future()
        try:
            out.set_result(asyncio.run(coro))
        except Exception as e:  # noqa: BLE001
            out.set_exception(e)
        return out


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def complete(self, messages, **_kw):
        self.calls.append(messages)
        return "So, the meeting is at noon."


def test_voice_notes_reach_the_whisper_worker_off_the_event_loop():
    class Worker:
        thread = None

        def submit(self, **kw):
            self.thread = threading.current_thread()
            done = Future()
            done.set_result({"text": "hello", "language": "en", "confidence": 0.9})
            return done
    worker = Worker()

    async def go():
        out = await WhisperTranscriber(worker, lambda: ["en"]).transcribe(b"RIFF....")
        return out, threading.current_thread()
    out, loop_thread = asyncio.run(go())
    assert out.text == "hello" and worker.thread is not None and worker.thread is not loop_thread


def test_dictation_starts_and_stops_off_the_event_loop(tmp_path):
    harness = FakeHarness(tmp_path)
    service = install(harness)
    threads = []
    service.start = lambda: threads.append(("start", threading.current_thread()))
    service.stop = lambda: threads.append(("stop", threading.current_thread()))
    service._settings = service.settings.updated(enabled=True)

    async def lifecycle():
        for fn in harness.startup:
            await fn()
        for fn in harness.shutdown:
            await fn()
        return threading.current_thread()
    loop_thread = asyncio.run(lifecycle())
    assert [name for name, _ in threads] == ["start", "stop"]
    assert all(thread is not loop_thread for _, thread in threads)


NOTEPAD = PasteApp(100, "notepad.exe", hwnd=1)


class FakePaster:
    def __init__(self, press, gate=None):
        self.answer, self.gate, self.press = press, gate, None
        self._executor = ThreadPoolExecutor(max_workers=1)

    def snapshot(self):
        if self.gate is not None:
            self.gate.wait(5)
        self.press = self.answer


def cleaning_service(tmp_path, press, gate=None):
    llm = FakeLLM()
    service = DictationService(FakeHarness(tmp_path), llm=llm)
    service._settings = service.settings.updated(clean_up=True)
    service._paster = FakePaster(press, gate)
    return service, llm


def cleaned(service, text="so um the meeting is at noon"):
    out = Future()
    service._clean_then(text, out)
    return out.result(5).text


@pytest.mark.parametrize("press,sent", [
    (Target(NOTEPAD, 11, 100), True),
    (Target(NOTEPAD, 11, 100, secure=True), False),            # a password field at press
    (Target(NOTEPAD, 11, 100, unknown=True), False),           # UI Automation didn't answer at press
    (Target(None), False),                                     # nothing known about the focused app
])
def test_clean_up_only_sends_text_typed_into_a_known_ordinary_field(tmp_path, press, sent):
    service, llm = cleaning_service(tmp_path, press)
    service._snapshot(1)
    service._press_probe.result(5)
    result = cleaned(service)
    assert bool(llm.calls) is sent
    assert result == ("So, the meeting is at noon." if sent else "so um the meeting is at noon")


def test_clean_up_waits_for_nothing_and_sends_nothing_while_the_press_snapshot_is_unfinished(tmp_path):
    gate = threading.Event()
    service, llm = cleaning_service(tmp_path, Target(NOTEPAD, 11, 100, secure=True), gate)
    service._snapshot(1)                                       # still reading the focused element
    assert cleaned(service, "my password is hunter2") == "my password is hunter2" and llm.calls == []
    gate.set()
    service._press_probe.result(5)
    assert cleaned(service, "my password is hunter2") == "my password is hunter2" and llm.calls == []


def test_a_newer_unfinished_snapshot_makes_the_press_unknown_again(tmp_path):
    service, llm = cleaning_service(tmp_path, Target(NOTEPAD, 11, 100))
    service._snapshot(1)
    service._press_probe.result(5)
    gate = threading.Event()
    service._paster.gate = gate
    service._snapshot(2)
    assert cleaned(service, "text") == "text" and llm.calls == []
    gate.set()
