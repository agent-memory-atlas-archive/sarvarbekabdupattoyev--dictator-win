"""Keep the PC awake while Dictator runs (port of KeepMacAwake, study 07 §2.5 and §5.5).

A power request (PowerCreateRequest + PowerSetRequest(PowerRequestSystemRequired)) with a readable reason that
shows in `powercfg /requests`; re-asserted every 10 s on its own thread (recreated if lost), released on stop.
The display may still sleep (no display request). Lid close and Modern Standby policy still win.
"""
from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

INTERVAL = 10.0
POWER_REQUEST_CONTEXT_VERSION = 0
POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x1
POWER_REQUEST_SYSTEM_REQUIRED = 1
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _Detailed(ctypes.Structure):
    _fields_ = [("LocalizedReasonModule", wintypes.HMODULE), ("LocalizedReasonId", wintypes.ULONG),
                ("ReasonStringCount", wintypes.ULONG), ("ReasonStrings", ctypes.POINTER(wintypes.LPWSTR))]


class _Reason(ctypes.Union):
    _fields_ = [("Detailed", _Detailed), ("SimpleReasonString", wintypes.LPWSTR)]


class REASON_CONTEXT(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("Flags", wintypes.DWORD), ("Reason", _Reason)]


class KeepAwake:
    def __init__(self, reason: str | Callable[[], str] = "Dictator: keeping the agent reachable",
                 log: Callable[[str], None] = lambda m: None, interval: float = INTERVAL):
        self._reason = reason
        self.log = log
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._handle = None
        self._reason_buf = None
        self.active = False

    @property
    def reason(self) -> str:
        return self._reason() if callable(self._reason) else self._reason

    def start(self) -> None:
        if sys.platform != "win32" or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="keep-awake", daemon=True)
        self._thread.start()
        self.log("keep awake on")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self.log("keep awake off")

    def set(self, on: bool) -> None:
        self.start() if on else self.stop()

    # --- the thread ---
    def _kernel32(self):
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.PowerCreateRequest.restype = wintypes.HANDLE
        k.PowerCreateRequest.argtypes = (ctypes.POINTER(REASON_CONTEXT),)
        k.PowerSetRequest.argtypes = (wintypes.HANDLE, ctypes.c_int)
        k.PowerClearRequest.argtypes = (wintypes.HANDLE, ctypes.c_int)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.SetThreadExecutionState.restype = wintypes.DWORD
        k.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
        return k

    def _create(self, k) -> bool:
        self._reason_buf = ctypes.create_unicode_buffer(self.reason)
        ctx = REASON_CONTEXT(POWER_REQUEST_CONTEXT_VERSION, POWER_REQUEST_CONTEXT_SIMPLE_STRING)
        ctx.Reason.SimpleReasonString = ctypes.cast(self._reason_buf, wintypes.LPWSTR)
        handle = k.PowerCreateRequest(ctypes.byref(ctx))
        if not handle or handle == INVALID_HANDLE_VALUE:
            self.log(f"keep awake: PowerCreateRequest failed ({ctypes.get_last_error()})")
            return False
        self._handle = handle
        return True

    def _assert(self, k) -> bool:
        if self._handle is None and not self._create(k):
            return False
        k.PowerClearRequest(self._handle, POWER_REQUEST_SYSTEM_REQUIRED)   # keep the count at one
        if not k.PowerSetRequest(self._handle, POWER_REQUEST_SYSTEM_REQUIRED):
            self.log(f"keep awake: PowerSetRequest failed ({ctypes.get_last_error()}); recreating")
            k.CloseHandle(self._handle)
            self._handle = None
            return False
        return True

    def _run(self) -> None:
        k = self._kernel32()
        try:
            while not self._stop.is_set():
                ok = self._assert(k)
                if not ok:   # fallback that also keeps the system awake while this thread lives
                    k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
                self.active = True
                self._stop.wait(self.interval)
        finally:
            if self._handle is not None:
                k.PowerClearRequest(self._handle, POWER_REQUEST_SYSTEM_REQUIRED)
                k.CloseHandle(self._handle)
                self._handle = None
            k.SetThreadExecutionState(ES_CONTINUOUS)
            self.active = False
