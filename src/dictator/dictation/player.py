"""Tone playback (DictationSoundPlayer): one shared output stream mixing short voices; a start tone can be
retracted with a 20 ms fade; the stream is released after 5 minutes idle."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np

from . import audio
from . import tones as tone_bank
from .tones import SAMPLE_RATE, TonePolicy


class _Voice:
    def __init__(self, name: str, data: np.ndarray):
        self.name = name
        self.data = data
        self.pos = 0
        self.fade_left: int | None = None


class TonePlayer:
    def __init__(self, log: Callable[[str], None] | None = None):
        self.log = log or (lambda _m: None)
        self.volume = 0.5
        self._voices: list[_Voice] = []
        self._lock = threading.Lock()
        self._stream = None
        self._last_use = 0.0
        self._timer: threading.Timer | None = None

    def play(self, name: str) -> None:
        data = (tone_bank.tones()[name] * min(max(self.volume, 0.0), 1.0)).astype(np.float32)
        with self._lock:
            self._voices.append(_Voice(name, data))
            self._last_use = time.monotonic()
        try:
            self._ensure_stream()
        except Exception as e:  # noqa: BLE001 - no output device: tones are optional
            self.log(f"dictation tone {name} not played: {e}")
            with self._lock:
                self._voices.clear()

    def retract(self, name: str = "start") -> None:
        fade = int(TonePolicy.RETRACT_FADE * SAMPLE_RATE)
        with self._lock:
            for voice in self._voices:
                if voice.name == name and voice.fade_left is None:
                    voice.fade_left = fade

    def close(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            self._voices.clear()
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # noqa: BLE001
                self.log(f"dictation tone stream close failed: {e}")
            finally:
                audio.stream_closed(stream)

    def _ensure_stream(self) -> None:
        # PortAudio's lock first (audio.PORTAUDIO): a re-initialization never runs while this stream is half made
        with audio.PORTAUDIO, self._lock:
            if self._stream is not None:
                return
            stream = audio._sd().OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", latency="low",
                                              callback=self._callback)
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            self._stream = stream
            audio.stream_opened(stream, release=self.close)     # only tones: may be cut to look for a new mic
        self._schedule_release()

    def _schedule_release(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(30.0, self._maybe_release)
        self._timer.daemon = True
        self._timer.start()

    def _maybe_release(self) -> None:
        with self._lock:
            idle = time.monotonic() - self._last_use
            busy = bool(self._voices)
        if not busy and idle >= TonePolicy.IDLE_RELEASE:
            self.close()
        else:
            self._schedule_release()

    def _callback(self, outdata, frames, _time, _status) -> None:
        out = np.zeros(frames, dtype=np.float32)
        with self._lock:
            alive = []
            for v in self._voices:
                chunk = v.data[v.pos:v.pos + frames]
                n = chunk.size
                if v.fade_left is not None:
                    total = int(TonePolicy.RETRACT_FADE * SAMPLE_RATE)
                    k = min(n, v.fade_left)
                    ramp = np.linspace(v.fade_left / total, max(v.fade_left - k, 0) / total, k, dtype=np.float32)
                    chunk = chunk[:k] * ramp
                    n = k
                    v.fade_left -= k
                out[:n] += chunk
                v.pos += n
                if v.pos < v.data.size and (v.fade_left is None or v.fade_left > 0):
                    alive.append(v)
            self._voices = alive
        outdata[:, 0] = out
