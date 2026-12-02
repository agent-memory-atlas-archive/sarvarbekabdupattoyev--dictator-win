"""Pure session reducer (port of DictationSessionMachine in DictationSession.swift).

`SessionMachine.handle(event) -> [effect]`. Events and effects are plain tuples so tests read like the
Swift ones:

events:  ("gesture", Action, at) ("menuStart", at) ("menuStop", at) ("menuCancel", at)
         ("timer", "reveal"|"intentional", session, at) ("audioOpened", session, at)
         ("audioFailed", session, reason) ("captured", session, ClipStats)
         ("recognized", job, engine, Result) ("transcript", session, TranscriptUpdate)
         ("inserted", job, InsertOutcome, at) ("plan", EnginePlan) ("options", SessionOptions)
effects: ("openMicrophone", s) ("closeMicrophone",) ("beginClip", s, from) ("captureTail", s, through, deadline)
         ("discardClip", s) ("schedule", timer, s, at) ("tone", name) ("retractStartTone",)
         ("indicator", event) ("beginActivity", s) ("endActivity", s) ("beginRecognizer", s, engine)
         ("cancelRecognizer", s) ("finishRecognizer", job) ("rerun", job, engine) ("releaseClip", job)
         ("snapshotTarget", s) ("insert", job, text) ("unavailable", reason) ("releaseGesture",)
         ("report", job, SessionOutcome) ("transcript", s, update)
indicator events: ("started",) ("submitted", job) ("discarded",) ("cancelled",) ("jobCompleted", job)
         ("jobFailed", job) ("failed",)
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .audio_core import ClipStats, nanoseconds_for
from .clock import MS, SECOND, saturating
from .engine_plan import EnginePlan, Fallback, Result, is_live
from .gesture import Gesture

Effect = tuple
Event = tuple

MAX_RECORDING = 15 * 60 * SECOND
MICROPHONE_STOPPED = "The microphone stopped."


@dataclass(frozen=True)
class SessionTiming:
    reveal_grace: int = 40 * MS
    minimum_hold: int = Gesture.MINIMUM_HOLD
    pre_roll: int = 450 * MS
    tail: int = 200 * MS
    tail_slack: int = 100 * MS
    done_tone_after_stop: int = 2 * SECOND
    silence_threshold: float = -50.0
    recognition_minimum: int = 20 * SECOND
    recognition_factor: float = 2.0
    whisper_slack: int = 25 * SECOND

    def recognition_watchdog(self, engine: str, samples: int) -> int:
        duration = nanoseconds_for(samples)
        if engine == "external":    # Whisper-in-VM formula: max(20 s, 0.5 × seconds) + slack
            return max(self.recognition_minimum, int(duration * 0.5)) + self.whisper_slack
        # Local faster-whisper: the Apple formula plus Whisper's slack (the model may still be loading).
        return max(self.recognition_minimum, int(duration * self.recognition_factor)) + self.whisper_slack


@dataclass(frozen=True)
class SessionOptions:
    warm: bool = True
    sounds: bool = True
    timing: SessionTiming = field(default_factory=SessionTiming)

    @staticmethod
    def from_settings(settings: Any) -> SessionOptions:
        timing = SessionTiming()
        timing = replace(timing, reveal_grace=timing.minimum_hold)
        return SessionOptions(warm=not settings.microphone_only_while_dictating, sounds=settings.sounds, timing=timing)


@dataclass(frozen=True)
class InsertOutcome:
    kind: str                     # pasted | typed | copied | skipped | failed
    message: str = ""


PASTED = InsertOutcome("pasted")
TYPED = InsertOutcome("typed")


@dataclass(frozen=True)
class SessionOutcome:
    kind: str                     # discarded | cancelled | silent | empty | inserted | failed
    insert: InsertOutcome | None = None
    message: str = ""


DISCARDED = SessionOutcome("discarded")
CANCELLED = SessionOutcome("cancelled")
SILENT = SessionOutcome("silent")
EMPTY = SessionOutcome("empty")


@dataclass
class Capture:
    id: int
    phase: str                    # armed | recording | finishing
    pressed_at: int
    engine: str
    audio_open: bool
    finished_at: int | None = None
    intentional: bool = False
    revealed: bool = False
    start_tone_played: bool = False
    recognizer_started: bool = False
    activity: bool = False
    reopened: bool = False
    unavailable: bool = False
    microphone_requested: bool = False
    cancelled: bool = False


@dataclass
class Job:
    id: int
    phase: str                    # transcribing | ready | inserting
    engine: str
    stopped_at: int
    loudest_dbfs: float
    voiced_seconds: float | None = None
    text: str = ""
    retried: bool = False


class SessionMachine:
    def __init__(self, options: SessionOptions | None = None, plan: EnginePlan | None = None):
        self.options = options or SessionOptions()
        self.plan = plan or EnginePlan()
        self.capture: Capture | None = None
        self.jobs: list[Job] = []
        self.deferred: list[Event] = []
        self._next_id = 1

    @property
    def is_capturing(self) -> bool:
        return self.capture is not None and self.capture.phase != "finishing"

    @property
    def is_idle(self) -> bool:
        return self.capture is None and not self.jobs

    def handle(self, event: Event) -> list[Effect]:
        effects: list[Effect] = []
        self._reduce(event, effects)
        return effects

    # --- reducer ---
    def _reduce(self, event: Event, fx: list[Effect]) -> None:
        kind = event[0]
        cap = self.capture
        if kind == "gesture":
            action, at = event[1], event[2]
            if cap is not None and cap.phase == "finishing" and (action.kind == "start" or self.deferred):
                self.deferred.append(event)
                return
            if cap is not None and cap.unavailable and action.kind != "start":
                if action.kind == "finish" and Gesture.keeps_clip(cap.pressed_at, at):
                    self._fail_unavailable(fx)
                else:
                    self.capture = None
                return
            if action.kind == "start":
                self._start(at, False, fx)
            elif action.kind == "finish":
                self._finish(at, fx)
            elif action.kind == "discard":
                self._discard(fx)
            elif action.kind == "cancel":
                self._cancel(False, fx)
            elif action.kind == "cancelShortcut":
                self._cancel(True, fx)
        elif kind == "menuStart":
            at = event[1]
            if cap is not None and cap.phase == "finishing":
                self.deferred.append(event)
                return
            if cap is not None and cap.unavailable:
                self._fail_unavailable(fx)
            elif cap is not None and cap.phase == "armed":
                self._promote(at, fx)
            elif cap is None:
                self._start(at, True, fx)
        elif kind == "menuStop":
            at = event[1]
            if cap is not None and cap.phase == "finishing" and self.deferred:
                self.deferred.append(event)
                return
            if cap is not None and cap.unavailable:
                self._fail_unavailable(fx)
                return
            self._finish(at, fx)
        elif kind == "menuCancel":
            if cap is not None and cap.phase == "finishing" and self.deferred:
                self.deferred.append(event)
                return
            if cap is not None and cap.unavailable:
                self.capture = None
                return
            self._cancel(True, fx)
        elif kind == "timer":
            timer, session, at = event[1], event[2], event[3]
            if cap is None or cap.id != session or cap.phase == "finishing":
                return
            if cap.unavailable:
                if timer == "intentional":
                    self._fail_unavailable(fx)
                return
            if timer == "reveal":
                self._reveal(at, fx)
            elif timer == "intentional" and cap.phase == "armed":
                self._promote(at, fx)
        elif kind == "audioOpened":
            session = event[1]
            if cap is None or cap.id != session or cap.audio_open or cap.unavailable:
                return
            cap.audio_open = True
            if cap.intentional:
                self._play_start_tone_if_owed(fx)
        elif kind == "audioFailed":
            self._audio_failed(event[1], event[2], fx)
        elif kind == "captured":
            self._captured(event[1], event[2], fx)
        elif kind == "recognized":
            self._recognized(event[1], event[2], event[3], fx)
        elif kind == "transcript":
            session, update = event[1], event[2]
            if cap is not None and cap.id == session and cap.recognizer_started and not cap.unavailable:
                fx.append(("transcript", session, update))
            else:
                job = next((j for j in self.jobs if j.id == session), None)
                if job is not None and job.phase == "transcribing" and not job.retried and is_live(job.engine):
                    fx.append(("transcript", session, update))
        elif kind == "inserted":
            self._inserted(event[1], event[2], event[3], fx)
        elif kind == "plan":
            self.plan = event[1]
        elif kind == "options":
            self.options = event[1]
        else:
            raise ValueError(f"unknown session event {kind!r}")

    def _start(self, at: int, intentional: bool, fx: list[Effect]) -> None:
        if self.capture is not None:
            return
        engine = self.plan.primary
        if engine is None:
            if intentional:
                self._fail_unavailable(fx)
                return
            id = self._take_id()
            self.capture = Capture(id, "armed", at, "whisper", audio_open=False, unavailable=True)
            fx.append(("schedule", "intentional", id, at + self.options.timing.minimum_hold))
            return
        id = self._take_id()
        timing = self.options.timing
        self.capture = Capture(id, "armed", at, engine, audio_open=self.options.warm)
        if not self.jobs:
            fx.append(("snapshotTarget", id))
        fx.append(("beginClip", id, saturating(at, timing.pre_roll)))
        if intentional:
            self._promote(at, fx)
            return
        fx.append(("schedule", "reveal", id, at + timing.reveal_grace))
        fx.append(("schedule", "intentional", id, at + timing.minimum_hold))

    def _take_id(self) -> int:
        id = self._next_id
        self._next_id += 1
        return id

    def _fail_unavailable(self, fx: list[Effect]) -> None:
        self.capture = None
        fx.append(("indicator", ("failed",)))
        if self.options.sounds:
            fx.append(("tone", "error"))
        fx.append(("unavailable", self.plan.unavailable_reason or EnginePlan.NO_ENGINE))
        fx.append(("releaseGesture",))

    def _reveal(self, at: int, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.revealed:
            return
        cap.revealed = True
        fx.append(("indicator", ("started",)))
        if cap.audio_open and (self.options.warm or cap.intentional):
            self._play_start_tone_if_owed(fx)

    def _play_start_tone_if_owed(self, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.start_tone_played:
            return
        cap.start_tone_played = True
        if self.options.sounds:
            fx.append(("tone", "start"))

    def _promote(self, at: int, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.phase != "armed":
            return
        cap.phase = "recording"
        cap.intentional = True
        cap.activity = True
        cap.recognizer_started = True
        opens = not self.options.warm and not cap.audio_open and not cap.microphone_requested
        if opens:
            cap.microphone_requested = True
            fx.append(("openMicrophone", cap.id))
        fx.append(("beginActivity", cap.id))
        if not cap.revealed:
            self._reveal(at, fx)
        if cap.audio_open:
            self._play_start_tone_if_owed(fx)
        fx.append(("beginRecognizer", cap.id, cap.engine))

    def _finish(self, at: int, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.phase == "finishing":
            return
        if cap.phase == "armed":
            if not (self.options.warm and Gesture.keeps_clip(cap.pressed_at, at)):
                self._discard(fx)
                return
            self._promote(at, fx)
        cap = self.capture
        if cap is None or not cap.audio_open:
            self._discard(fx)
            return
        cap.phase = "finishing"
        cap.finished_at = at
        cap.activity = False
        if self.options.sounds:
            fx.append(("tone", "stop"))
        t = self.options.timing
        fx.append(("captureTail", cap.id, at + t.tail, at + t.tail + t.tail_slack))
        fx.append(("endActivity", cap.id))

    def _discard(self, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.phase == "finishing":
            return
        self._end(cap, fx)
        fx.append(("indicator", ("discarded",)))
        fx.append(("report", cap.id, DISCARDED))
        self._close_idle_microphone(fx)

    def _cancel(self, tone: bool, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None:
            return
        if cap.phase == "finishing":
            if not cap.cancelled:
                cap.cancelled = True
                if tone and self.options.sounds:
                    fx.append(("tone", "cancel"))
            return
        self._end(cap, fx)
        if tone and self.options.sounds:
            fx.append(("tone", "cancel"))
        fx.append(("indicator", ("cancelled",)))
        fx.append(("report", cap.id, CANCELLED))
        self._close_idle_microphone(fx)

    def _end(self, cap: Capture, fx: list[Effect]) -> None:
        if cap.start_tone_played and self.options.sounds:
            fx.append(("retractStartTone",))
        if cap.recognizer_started:
            fx.append(("cancelRecognizer", cap.id))
        fx.append(("discardClip", cap.id))
        if cap.activity:
            fx.append(("endActivity", cap.id))
        self.capture = None

    def _audio_failed(self, session: int, reason: str, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.id != session or cap.unavailable:
            return
        if (cap.phase != "finishing" and not self.options.warm and cap.microphone_requested and not cap.reopened
                and not cap.audio_open):
            cap.reopened = True
            fx.append(("openMicrophone", session))
            return
        if cap.phase == "finishing":
            return
        self._end(cap, fx)
        if self.options.sounds:
            fx.append(("tone", "error"))
        fx.append(("indicator", ("failed",)))
        fx.append(("report", session, SessionOutcome("failed", message=reason or MICROPHONE_STOPPED)))
        fx.append(("releaseGesture",))
        self._close_idle_microphone(fx)

    def _captured(self, session: int, clip: ClipStats, fx: list[Effect]) -> None:
        cap = self.capture
        if cap is None or cap.id != session or cap.phase != "finishing":
            return
        self.capture = None
        if cap.cancelled:
            fx += [("cancelRecognizer", session), ("discardClip", session), ("indicator", ("cancelled",)),
                   ("report", session, CANCELLED)]
        elif clip.samples == 0 or clip.loudest_dbfs < self.options.timing.silence_threshold:
            fx += [("cancelRecognizer", session), ("discardClip", session), ("indicator", ("discarded",)),
                   ("report", session, SILENT)]
        else:
            self.jobs.append(Job(session, "transcribing", cap.engine,
                                 cap.finished_at if cap.finished_at is not None else cap.pressed_at,
                                 clip.loudest_dbfs, clip.voiced_seconds))
            fx += [("indicator", ("submitted", session)), ("finishRecognizer", session)]
        self._close_idle_microphone(fx)
        self._replay_deferred(fx)

    def _replay_deferred(self, fx: list[Effect]) -> None:
        while self.deferred and not (self.capture is not None and self.capture.phase == "finishing"):
            self._reduce(self.deferred.pop(0), fx)

    def _close_idle_microphone(self, fx: list[Effect]) -> None:
        if not self.options.warm and self.capture is None and not self.deferred:
            fx.append(("closeMicrophone",))

    def _recognized(self, id: int, engine: str, result: Result, fx: list[Effect]) -> None:
        index = next((i for i, j in enumerate(self.jobs) if j.id == id), None)
        if index is None:
            return
        job = self.jobs[index]
        if job.phase != "transcribing" or job.engine != engine:
            return
        decision = Fallback.decide(engine, result, job.loudest_dbfs, self.plan, job.retried, job.voiced_seconds)
        if decision.kind == "accept":
            job.phase, job.text = "ready", decision.text
            self._flush_inserts(fx)
        elif decision.kind == "discard":
            self.jobs.pop(index)
            fx += [("releaseClip", id), ("indicator", ("jobCompleted", id)), ("report", id, EMPTY)]
            self._flush_inserts(fx)
        elif decision.kind == "retry":
            job.engine = decision.engine
            job.retried = True
            fx.append(("rerun", id, decision.engine))
        else:
            self.jobs.pop(index)
            fx.append(("releaseClip", id))
            if self.options.sounds:
                fx.append(("tone", "error"))
            fx.append(("indicator", ("jobFailed", id)))
            err = decision.error
            fx.append(("report", id, SessionOutcome("failed", message=err.localized_message if err else "")))
            self._flush_inserts(fx)

    def _flush_inserts(self, fx: list[Effect]) -> None:
        for job in self.jobs:
            if job.phase == "inserting":
                continue
            if job.phase == "ready":
                job.phase = "inserting"
                fx.append(("releaseClip", job.id))
                fx.append(("insert", job.id, job.text))
                continue
            return

    def _inserted(self, id: int, outcome: InsertOutcome, at: int, fx: list[Effect]) -> None:
        index = next((i for i, j in enumerate(self.jobs) if j.id == id), None)
        if index is None or self.jobs[index].phase != "inserting":
            return
        job = self.jobs.pop(index)
        if outcome.kind in ("pasted", "typed", "copied"):
            fx.append(("indicator", ("jobCompleted", id)))
            if self.options.sounds and saturating(at, job.stopped_at) >= self.options.timing.done_tone_after_stop:
                fx.append(("tone", "done"))
        elif outcome.kind == "skipped":
            fx.append(("indicator", ("jobCompleted", id)))
        else:
            if self.options.sounds:
                fx.append(("tone", "error"))
            fx.append(("indicator", ("jobFailed", id)))
        fx.append(("report", id, SessionOutcome("inserted", insert=outcome)))
        self._flush_inserts(fx)
