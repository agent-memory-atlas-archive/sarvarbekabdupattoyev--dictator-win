"""Readiness for working while the PC is locked: sleep timers, keep-awake, autostart, the lock state now.

A locked session keeps running: processes, network, Chrome (driven over CDP), PowerShell, files, UI Automation
pattern actions and PrintWindow screenshots all work (checked on a real lock). What stops it is the PC going to
sleep or hibernating, keyboard input (refused while locked), and Microsoft Store apps, which Windows suspends.
"""
from __future__ import annotations

import re
import subprocess
import sys
from typing import Any

from .winutil import session_locked

_AC = re.compile(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)")


def _ac_seconds(subgroup: str, setting: str) -> int | None:
    """powercfg's AC value for one setting of the active scheme (seconds; 0 = never), or None."""
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(["powercfg", "/q", "SCHEME_CURRENT", subgroup, setting], capture_output=True,
                             text=True, timeout=15, creationflags=0x08000000).stdout   # CREATE_NO_WINDOW
    except (OSError, subprocess.SubprocessError):
        return None
    m = _AC.search(out or "")
    return int(m.group(1), 16) if m else None


def _on_battery_capable() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
        st = _Status()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return False
        return (st.BatteryFlag & 0x80) == 0 and (st.BatteryFlag & 0xFF) != 0xFF   # 128 = no system battery
    except (OSError, AttributeError):
        return False


def readiness(keep_awake: bool, launch_at_login: bool) -> dict[str, Any]:
    return {
        "locked_now": session_locked(),
        "sleep_after_s": _ac_seconds("SUB_SLEEP", "STANDBYIDLE"),
        "hibernate_after_s": _ac_seconds("SUB_SLEEP", "HIBERNATEIDLE"),
        "laptop": _on_battery_capable(),
        "keep_awake": keep_awake,
        "launch_at_login": launch_at_login,
    }
