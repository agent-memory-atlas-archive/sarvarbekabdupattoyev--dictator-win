"""HUD phase model (simplified port of DictationIndicatorModel): which look the HUD shows and for how long.

Phases: hidden → recording → transcribing → completed | failed | cancelled. The processing look stays at least
`PROCESSING_MINIMUM`; "completed" lingers `COMPLETED_VISIBLE`, "failed" `FAILED_VISIBLE`; cancelled hides at once.
Several pending jobs keep it processing; a new recording while jobs are pending shows the recording look.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PROCESSING_MINIMUM = 0.2
COMPLETED_VISIBLE = 0.1
FAILED_VISIBLE = 0.6
NOTICE_DURATION = 2.8


@dataclass
class IndicatorModel:
    phase: str = "hidden"                 # hidden | recording | transcribing | completed | failed
    recording: bool = False
    jobs: set[int] = field(default_factory=set)
    processing_since: float | None = None
    hide_at: float | None = None
    level_dbfs: float = -120.0

    def handle(self, event: tuple, now: float) -> None:
        kind = event[0]
        if kind == "started":
            self.recording = True
            self._set("recording", now)
        elif kind == "meter":
            self.level_dbfs = float(event[1])
        elif kind == "submitted":
            self.recording = False
            self.jobs.add(event[1])
            self._set("transcribing", now)
        elif kind in ("discarded", "cancelled"):
            self.recording = False
            if self.jobs:
                self._set("transcribing", now)
            else:
                self._set("hidden", now)
        elif kind == "jobCompleted":
            self.jobs.discard(event[1])
            if not self.jobs and not self.recording:
                start = self.processing_since or now
                self.phase = "completed"
                self.hide_at = max(now, start + PROCESSING_MINIMUM) + COMPLETED_VISIBLE
        elif kind in ("jobFailed", "failed"):
            if kind == "jobFailed":
                self.jobs.discard(event[1])
            else:
                self.recording = False
            if not self.recording:
                self.phase = "failed"
                self.hide_at = now + FAILED_VISIBLE
        elif kind == "reset":
            self.recording = False
            self.jobs.clear()
            self._set("hidden", now)

    def _set(self, phase: str, now: float) -> None:
        if phase == "transcribing" and self.phase != "transcribing":
            self.processing_since = now
        self.phase = phase
        self.hide_at = None

    def tick(self, now: float) -> bool:
        """Advance timers; True when the phase changed."""
        if self.hide_at is not None and now >= self.hide_at:
            self.hide_at = None
            if self.recording:
                self.phase = "recording"
            elif self.jobs:
                self.phase = "transcribing"
            else:
                self.phase = "hidden"
            return True
        return False

    @property
    def visible(self) -> bool:
        return self.phase != "hidden"
