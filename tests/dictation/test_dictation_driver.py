"""Port of DictationSessionDriverTests: a press runs through a fallback to a paste."""
import threading
from concurrent.futures import Future

import numpy as np

from dictator.dictation.clock import MS, SECOND
from dictator.dictation.driver import BufferedRecognizer, DriverDeps, SessionDriver
from dictator.dictation.engine_plan import EnginePlan, failed, failure, success
from dictator.dictation.gesture import FINISH, START
from dictator.dictation.session import PASTED, SessionMachine


def done(result):
    f = Future()
    f.set_result(result)
    return f


def test_the_driver_runs_a_press_through_a_fallback_to_a_paste():
    t0 = 20 * SECOND
    timers, indicator, tones, recognizers, text = [], [], [], [], []
    pasted = threading.Event()

    def make(kind, _id):
        reply = success("hello from the backup") if kind == "external" else failure(failed("model"))
        r = BufferedRecognizer(kind, lambda _clip: done(reply))
        recognizers.append(r)
        return r

    def insert(_id, value, finish):
        text.append(value)
        finish(PASTED, t0 + 4 * SECOND)
        pasted.set()

    deps = DriverDeps(make_recognizer=make, insert=insert, now=lambda: t0 + 3 * SECOND,
                      schedule=lambda at, fn: timers.append((at, fn)), tone=tones.append, indicator=indicator.append)
    driver = SessionDriver(SessionMachine(plan=EnginePlan("automatic", "whisper", "external")), deps)
    tone = (0.2 * np.sin(2 * np.pi * 220 * np.arange(16_000) / 16_000)).astype(np.float32)
    driver.ingest(tone, t0 - SECOND)
    driver.gesture(START, t0)
    driver.sync()
    assert [at for at, _ in timers] == [t0 + 40 * MS, t0 + 300 * MS]
    for _, fn in timers:
        fn()
    driver.sync()
    driver.ingest(tone[:16_000], t0)
    driver.gesture(FINISH, t0 + SECOND)
    driver.ingest(tone[:4800], t0 + SECOND)
    assert pasted.wait(5)
    driver.sync()
    assert text == ["hello from the backup"]
    assert [r.kind for r in recognizers] == ["whisper", "external"]
    assert recognizers[1].samples.size == (450 + 1000 + 200) * 16
    assert indicator[0] == ("started",)
    assert ("submitted", 1) in indicator
    driver.sync()
    assert indicator[-1] == ("jobCompleted", 1)
    assert tones == ["start", "stop", "done"]
    assert driver.call(lambda: driver.machine.is_idle)
    driver.close()


def test_previews_fill_the_live_text_while_recording():
    t0 = 5 * SECOND
    timers, updates = [], []

    def make(kind, _id):
        return BufferedRecognizer(kind, lambda clip: done(success("final")))

    from dictator.dictation.engine_plan import TranscriptUpdate
    previews = []

    def preview(_id, samples):
        previews.append(samples.size)
        return done(TranscriptUpdate(volatile=f"heard {samples.size}"))

    deps = DriverDeps(make_recognizer=make, insert=lambda i, t, f: f(PASTED, t0), now=lambda: t0,
                      schedule=lambda at, fn: timers.append((at, fn)), preview=preview,
                      transcript=lambda _id, u: updates.append(u))
    driver = SessionDriver(SessionMachine(plan=EnginePlan("whisper", "whisper")), deps)
    driver.ingest(np.full(16_000, 0.1, np.float32), t0 - SECOND)
    driver.send(("menuStart", t0))
    driver.ingest(np.full(16_000, 0.1, np.float32), t0)
    driver.sync()
    preview_timers = [fn for at, fn in timers if at == t0 + 1000 * MS]
    assert preview_timers
    preview_timers[0]()
    driver.sync()
    driver.sync()
    assert previews and updates and updates[-1].volatile.startswith("heard")
    driver.close()
