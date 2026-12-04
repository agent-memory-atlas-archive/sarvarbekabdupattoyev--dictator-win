"""Microphone capture: WASAPI shared mode via sounddevice, downmixed and resampled to 16 kHz mono
(study 05 §3.3, §5.2). Opened only while dictating by default (cold mic).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .audio_core import SAMPLE_RATE, StreamResampler
from .clock import MS, SECOND

BLOCK_FRAMES = 1024
LOGGED_GAP = 50 * MS
GAP_LOG_INTERVAL = 2 * SECOND
BLUETOOTH_HINTS = ("hands-free", "handsfree", "bluetooth", "bthhfenum", "bthenum", "airpods", "headset")


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    channels: int
    rate: int
    is_default: bool = False

    @property
    def bluetooth(self) -> bool:
        lowered = self.name.lower()
        return any(h in lowered for h in BLUETOOTH_HINTS)


def _sd():
    import sounddevice as sd
    return sd


# --- PortAudio streams this area has open -------------------------------------------------------------------------
# Re-initializing PortAudio (to see a newly plugged microphone) closes every open stream underneath its owner, so
# it only happens while none of ours is open. Lock order: PORTAUDIO first, then a microphone's / player's own lock.
PORTAUDIO = threading.RLock()
_open_streams: dict[int, tuple[object, Callable[[], None] | None]] = {}


def stream_opened(stream: object, release: Callable[[], None] | None = None) -> None:
    """Record an open stream; `release` (optional) closes it when PortAudio has to be re-initialized."""
    with PORTAUDIO:
        _open_streams[id(stream)] = (stream, release)


def stream_closed(stream: object) -> None:
    with PORTAUDIO:
        _open_streams.pop(id(stream), None)


def open_streams() -> int:
    with PORTAUDIO:
        return len(_open_streams)


def refresh_devices(log: Callable[[str], None] | None = None) -> bool:
    """PortAudio caches the device list; re-initialize it to see new / changed devices. Streams that can be released
    (an idle tone stream) are closed first; while any other stream is open nothing is re-initialized."""
    log = log or (lambda _m: None)
    with PORTAUDIO:
        for _stream, release in list(_open_streams.values()):
            if release is not None:
                try:
                    release()
                except Exception as e:  # noqa: BLE001
                    log(f"dictation couldn't release an audio stream: {type(e).__name__}")
        if _open_streams:
            log(f"dictation kept PortAudio as is: {len(_open_streams)} audio stream(s) still open")
            return False
        sd = _sd()
        try:
            sd._terminate()
            sd._initialize()
        except Exception as e:  # noqa: BLE001
            log(f"dictation PortAudio re-initialization failed: {type(e).__name__}: {e}")
            return False
        return True


def wasapi_index() -> int | None:
    sd = _sd()
    for i, api in enumerate(sd.query_hostapis()):
        if "WASAPI" in api["name"]:
            return i
    return None


def input_devices() -> list[InputDevice]:
    sd = _sd()
    host = wasapi_index()
    devices = sd.query_devices()
    default = sd.query_hostapis(host)["default_input_device"] if host is not None else sd.default.device[0]
    out = []
    for i, d in enumerate(devices):
        if d["max_input_channels"] <= 0 or (host is not None and d["hostapi"] != host):
            continue
        out.append(InputDevice(i, d["name"], int(d["max_input_channels"]), int(d["default_samplerate"]), i == default))
    return out


def pick_device(devices: list[InputDevice], preferred: str | None, avoid_bluetooth: bool) -> tuple[InputDevice, str] | None:
    """DictationInputDevice.pick: preferred (by name or endpoint-id-mapped name) → system default → first input;
    a Bluetooth default is replaced by a wired input when `avoid_bluetooth` (HFP degrades playback)."""
    if not devices:
        return None
    if preferred:
        match = next((d for d in devices if d.name == preferred), None) or \
            next((d for d in devices if preferred.lower() in d.name.lower()), None)
        if match:
            return match, "picked"
    default = next((d for d in devices if d.is_default), devices[0])
    if avoid_bluetooth and default.bluetooth:
        wired = next((d for d in devices if not d.bluetooth), None)
        if wired:
            return wired, "avoids the Bluetooth headset microphone"
    return default, "system default" if default.is_default else "first input"


def endpoint_name(endpoint_id: str) -> str | None:
    """Friendly name of an MMDevice endpoint ID (what settings store), via pycaw."""
    try:
        from pycaw.pycaw import AudioUtilities
        for device in AudioUtilities.GetAllDevices():
            if device.id == endpoint_id:
                return device.FriendlyName
    except Exception:  # noqa: BLE001 - COM / pycaw version differences: fall back to the system default
        return None
    return None


def _close_quietly(stream: Any, log: Callable[[str], None] | None = None) -> None:
    try:
        stream.close()
    except Exception as e:  # noqa: BLE001
        if log is not None:
            log(f"dictation audio stream close failed: {type(e).__name__}")


class Microphone:
    def __init__(self, on_samples: Callable[[np.ndarray, int], None], on_failure: Callable[[str], None],
                 log: Callable[[str], None] | None = None):
        self.on_samples = on_samples
        self.on_failure = on_failure
        self.log = log or (lambda _m: None)
        self.meter_callback: Callable[[np.ndarray, int], None] | None = None
        self._stream = None
        self._lock = threading.Lock()           # open / close
        self._swap = threading.Lock()           # who owns self._stream: close() or the device-lost callback
        self._resampler: StreamResampler | None = None
        self._last_end: int | None = None
        self._last_gap_log = 0
        self.device: InputDevice | None = None
        self.zero_blocks = 0
        self.blocks = 0
        self.opened_at = 0

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self, preferred: str | None = None, avoid_bluetooth: bool = True) -> None:
        with PORTAUDIO, self._lock:
            if self._stream is not None:
                return
            sd = _sd()
            name = endpoint_name(preferred) if preferred and preferred.startswith("{") else preferred
            last_error: Exception | None = None
            for attempt in range(2):
                choice = pick_device(input_devices(), name, avoid_bluetooth)
                if choice is None:
                    raise OSError("The microphone isn't available.")
                device, reason = choice
                stream = None
                holder: list[Any] = []
                try:
                    channels = min(2, device.channels)
                    self._resampler = StreamResampler(device.rate)
                    extra = sd.WasapiSettings(exclusive=False) if wasapi_index() is not None else None
                    stream = sd.InputStream(device=device.index, samplerate=device.rate, channels=channels,
                                            dtype="float32", blocksize=BLOCK_FRAMES, latency="low",
                                            callback=self._callback,
                                            finished_callback=lambda holder=holder: self._finished(
                                                holder[0] if holder else None),
                                            extra_settings=extra)
                    holder.append(stream)
                    stream.start()
                except Exception as e:
                    last_error = e
                    if stream is not None:
                        _close_quietly(stream)
                    if attempt == 0:
                        refresh_devices(self.log)
                        continue
                    raise OSError(f"The microphone isn't available. ({e})") from e
                stream_opened(stream)
                with self._swap:
                    self._stream = stream
                self.device = device
                self._last_end = None
                self.zero_blocks = self.blocks = 0
                self.opened_at = time.perf_counter_ns()
                self.log(f"dictation microphone opened: {device.name} at {device.rate} Hz ({reason})")
                return
            raise OSError(f"The microphone isn't available. ({last_error})")

    def close(self) -> None:
        with self._lock, self._swap:
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # noqa: BLE001
                self.log(f"dictation microphone close failed: {e}")
            finally:
                stream_closed(stream)

    def _callback(self, indata, frames, _time_info, status) -> None:
        now = time.perf_counter_ns()
        mono = indata.mean(axis=1) if indata.ndim == 2 and indata.shape[1] > 1 else indata.reshape(-1)
        self.blocks += 1
        if not np.any(mono):
            self.zero_blocks += 1
        resampler = self._resampler
        samples = resampler.process(mono) if resampler else np.asarray(mono, dtype=np.float32)
        if samples.size == 0:
            return
        duration = int(samples.size * 1e9 / SAMPLE_RATE)
        start = now - duration
        if self._last_end is not None:
            gap = start - self._last_end
            if gap > LOGGED_GAP and now - self._last_gap_log > GAP_LOG_INTERVAL:
                self._last_gap_log = now
                self.log(f"dictation microphone gap of {gap // MS} ms")
            if abs(gap) < 20 * MS:              # jitter: keep the stream contiguous
                start = self._last_end
        self._last_end = start + duration
        if self.meter_callback is not None:
            self.meter_callback(samples, start + duration)
        self.on_samples(samples, start)

    def _finished(self, stream: Any) -> None:
        """PortAudio's finished callback (its own thread). After close() swapped the stream out it's ours to ignore;
        otherwise the device went away: the stream is closed (off this thread: PortAudio can't close a stream from
        its own callback) so it isn't left open, and the session is told."""
        with self._swap:
            lost = stream is not None and self._stream is stream
            if lost:
                self._stream = None
        if not lost:
            return

        def dispose() -> None:
            _close_quietly(stream, self.log)
            stream_closed(stream)
        threading.Thread(target=dispose, name="dictation-mic-close", daemon=True).start()
        self.on_failure("The microphone stopped.")

    @property
    def delivers_only_zeros(self) -> bool:
        """Privacy denial often yields a working stream of zeros (study 05 §5.2)."""
        return self.blocks >= 10 and self.zero_blocks == self.blocks


def test_capture(seconds: float = 1.0, preferred: str | None = None) -> tuple[bool, float, str]:
    """Open the mic for `seconds`; returns (all_zero, loudest dBFS, device name) for onboarding."""
    from .audio_core import Levels
    chunks: list[np.ndarray] = []
    failure: list[str] = []
    mic = Microphone(lambda s, _t: chunks.append(s), failure.append)
    mic.open(preferred)
    try:
        time.sleep(seconds)
    finally:
        mic.close()
    data = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    zero = data.size == 0 or not np.any(data)
    return zero, Levels.loudest_window_dbfs(data) if data.size else -120.0, mic.device.name if mic.device else ""
