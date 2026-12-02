"""Single instance (study 07 §0, §5.1): named mutex `Local\\Dictator.<user SID>` (8 s wait) + a pid file.

The loser reads the pid file to say "Another copy of Dictator is already running (pid N). Quit it first." and
forwards its argv to the winner (the app area owns that channel).
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Self

WAIT_SECONDS = 8.0
ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0, WAIT_ABANDONED = 0x0, 0x80


def mutex_name(prefix: str = "Dictator") -> str:
    from .winutil import user_sid
    return f"Local\\{prefix}.{user_sid()}"


class SingleInstance:
    def __init__(self, name: str | None = None, pid_file: Path | None = None):
        self.name = name or mutex_name()
        self.pid_file = pid_file
        self._handle = None

    def acquire(self, wait: float = WAIT_SECONDS) -> bool:
        if sys.platform != "win32":
            return True
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        handle = k.CreateMutexW(None, True, self.name)
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateMutexW failed")
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            state = k.WaitForSingleObject(handle, int(wait * 1000))
            if state not in (WAIT_OBJECT_0, WAIT_ABANDONED):
                k.CloseHandle(handle)
                return False
        self._handle = handle
        if self.pid_file is not None:
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.write_text(str(os.getpid()), encoding="ascii")
        return True

    def release(self) -> None:
        if self._handle is None:
            return
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.ReleaseMutex(wintypes.HANDLE(self._handle))
        k.CloseHandle(wintypes.HANDLE(self._handle))
        self._handle = None
        if self.pid_file is not None:
            try:
                if self.pid_file.read_text(encoding="ascii").strip() == str(os.getpid()):
                    self.pid_file.unlink()
            except OSError:
                pass

    def other_pid(self) -> int | None:
        if self.pid_file is None:
            return None
        try:
            return int(self.pid_file.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return None

    def __enter__(self) -> Self:
        if not self.acquire():
            raise RuntimeError(f"Another copy of Dictator is already running (pid {self.other_pid() or '?'}). "
                               "Quit it first.")
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
