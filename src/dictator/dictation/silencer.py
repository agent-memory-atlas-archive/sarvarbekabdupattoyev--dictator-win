"""Mute other apps' audio while dictating (DictationSilencer, setting `muteOtherAudio`, default off).

Gentler than the Mac (which mutes the whole output device): every audio session on the default render
endpoint whose process isn't ours and isn't already muted is muted after `startDelay = 0.35 s`. The list is
persisted (`dictation-silenced.json`) for crash recovery and restored only for sessions still muted — a change
the user made during dictation wins (`stillOurs`).
"""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

START_DELAY = 0.35


def _com_init() -> None:
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass


@dataclass(frozen=True)
class Silence:
    """DictationSilence: what we changed on one target and how to tell it is still ours."""
    device: str
    kind: str                     # mute | volume
    volume: float = 0.0

    @staticmethod
    def plan(muted: bool | None, volume: float | None, device: str) -> Silence | None:
        if muted is not None:
            return None if muted else Silence(device, "mute")
        if volume is not None and volume > 0:
            return Silence(device, "volume", volume)
        return None

    def still_ours(self, muted: bool | None, volume: float | None) -> bool:
        if self.kind == "mute":
            return muted is True
        return volume is not None and volume <= 0.001

    def to_json(self) -> dict:
        return {"device": self.device, "kind": self.kind, "volume": self.volume}

    @classmethod
    def from_json(cls, d: dict) -> Silence:
        return cls(str(d["device"]), str(d["kind"]), float(d.get("volume", 0)))


class Silencer:
    """Each silence_soon() starts a generation and restore() ends it. A mute that was still running when restore()
    came (the timer had already fired) sees its generation is over and undoes what it muted itself."""

    def __init__(self, path: Path, log: Callable[[str], None] | None = None):
        self.path = path
        self.log = log or (lambda _m: None)
        self._timer: threading.Timer | None = None
        self._active: list[Silence] = []
        self._lock = threading.Lock()
        self._mute_lock = threading.Lock()      # one mute pass at a time
        self._generation = 0

    def silence_soon(self) -> None:
        self.cancel_pending()
        with self._lock:
            self._generation += 1
            generation = self._generation
        self._timer = threading.Timer(START_DELAY, self._silence, args=(generation,))
        self._timer.daemon = True
        self._timer.start()

    def cancel_pending(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _sessions(self):
        from pycaw.pycaw import AudioUtilities
        own = os.getpid()
        for session in AudioUtilities.GetAllSessions():
            if session.Process is None or session.ProcessId == own:
                continue
            yield session

    @staticmethod
    def _key(session) -> str:
        return f"{session.ProcessId}:{session.Identifier if hasattr(session, 'Identifier') else ''}"

    def _current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._generation

    def _silence(self, generation: int | None = None) -> None:
        with self._mute_lock:
            if generation is not None and not self._current(generation):
                return                                   # restored before the delay ran out
            plans: list[Silence] = []
            try:
                _com_init()
                for session in self._sessions():
                    volume = session.SimpleAudioVolume
                    plan = Silence.plan(bool(volume.GetMute()), None, self._key(session))
                    if plan is not None:
                        volume.SetMute(1, None)
                        plans.append(plan)
            except Exception as e:  # noqa: BLE001 - audio sessions are best-effort
                self.log(f"dictation couldn't mute other audio: {type(e).__name__}: {e}")
            with self._lock:
                current = generation is None or generation == self._generation
                if current:
                    known = {p.device for p in self._active}
                    self._active.extend(p for p in plans if p.device not in known)
            if current:
                self._persist()
            elif plans:
                self._unmute(plans)                      # restore() came while this was muting: undo it here

    def restore(self) -> None:
        self.cancel_pending()
        with self._lock:
            self._generation += 1                        # a mute still running undoes itself
            plans, self._active = self._active, []
        if not plans and not self.path.exists():
            return
        if not plans:
            plans = self._load()
        self._unmute(plans)
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

    def _unmute(self, plans: list[Silence]) -> None:
        try:
            _com_init()
            wanted = {p.device: p for p in plans}
            for session in self._sessions():
                plan = wanted.get(self._key(session))
                if plan is None:
                    continue
                volume = session.SimpleAudioVolume
                if plan.still_ours(bool(volume.GetMute()), None):
                    volume.SetMute(0, None)
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation couldn't restore other audio: {type(e).__name__}: {e}")

    recover = restore     # at launch: undo a silence a crash left behind

    def _persist(self) -> None:
        with self._lock:
            data = [p.to_json() for p in self._active]
            if not data:
                return
            try:
                self.path.write_text(json.dumps(data))
            except OSError:
                pass

    def _load(self) -> list[Silence]:
        try:
            return [Silence.from_json(d) for d in json.loads(self.path.read_text())]
        except (OSError, ValueError, KeyError, TypeError):
            return []
