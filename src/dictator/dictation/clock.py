"""Monotonic nanosecond clock (port of DictationClock.swift).

Core logic works in integer nanoseconds, as upstream (`UInt64`, CLOCK_UPTIME_RAW). On Windows the
source is `time.perf_counter_ns()` (QueryPerformanceCounter), which the keyboard hook also stamps.
"""
from __future__ import annotations

import time

MS = 1_000_000
SECOND = 1_000_000_000


def now() -> int:
    return time.perf_counter_ns()


def ms(value: float) -> int:
    return int(value * MS)


def elapsed(time_ns: int, since: int) -> int | None:
    """`time - since`, or None when `time` is before `since` (upstream `elapsed`)."""
    return time_ns - since if time_ns >= since else None


def saturating(time_ns: int, since: int) -> int:
    """`time - since`, clamped at 0 (upstream `saturating`)."""
    return time_ns - since if time_ns >= since else 0
