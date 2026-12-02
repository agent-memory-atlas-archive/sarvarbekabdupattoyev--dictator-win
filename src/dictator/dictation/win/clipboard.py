"""Clipboard snapshot / write / restore (study 05 §5.7 step 4).

- OpenClipboard is retried (another process may hold it).
- Snapshot keeps every HGLOBAL format except the ones Windows synthesizes from an authoritative one and GDI
  handle formats; slow (delay-rendered) formats are timed and logged.
- A clipboard carrying `ExcludeClipboardContentFromMonitorProcessing` (password managers) is concealed and is
  never restored.
- Dictated text written for a paste that will be restored is marked `CanIncludeInClipboardHistory = 0`,
  `CanUploadToCloudClipboard = 0` and `ExcludeClipboardContentFromMonitorProcessing`, so it stays out of
  Win+V history, the cloud clipboard and clipboard managers.
"""
from __future__ import annotations

import ctypes
import time
from collections.abc import Callable

from ..paste_rules import (
    CF_UNICODETEXT,
    CONCEALED_FORMAT,
    SLOW_FORMAT,
    ClipboardFormat,
    ClipboardSnapshot,
    should_preserve,
)
from . import api

OPEN_RETRIES = 10
OPEN_RETRY_DELAY = 0.01
_CF_PRIVATEFIRST, _CF_GDIOBJFIRST, _CF_GDIOBJLAST = 0x200, 0x300, 0x3FF


class ClipboardBusy(OSError):
    pass


_registered: dict[str, int] = {}


def registered(name: str) -> int:
    if name not in _registered:
        _registered[name] = api.RegisterClipboardFormatW(name)
    return _registered[name]


def sequence_number() -> int:
    return int(api.GetClipboardSequenceNumber())


def format_name(fmt: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    n = api.GetClipboardFormatNameW(fmt, buf, 256)
    return buf.value if n else ""


class _Open:
    def __init__(self, hwnd: int | None = None):
        self.hwnd = hwnd

    def __enter__(self) -> _Open:  # noqa: PYI034
        for attempt in range(OPEN_RETRIES):
            if api.OpenClipboard(self.hwnd):
                return self
            time.sleep(OPEN_RETRY_DELAY * (attempt + 1))
        raise ClipboardBusy(f"the clipboard is held by another window ({api.GetOpenClipboardWindow() or 0:#x})")

    def __exit__(self, *_exc: object) -> None:
        api.CloseClipboard()


def _global_bytes(handle: int) -> bytes | None:
    size = api.GlobalSize(handle)
    if not size:
        return None
    pointer = api.GlobalLock(handle)
    if not pointer:
        return None
    try:
        return ctypes.string_at(pointer, size)
    finally:
        api.GlobalUnlock(handle)


def _global_from(data: bytes) -> int:
    handle = api.GlobalAlloc(api.GMEM_MOVEABLE, max(len(data), 1))
    if not handle:
        raise MemoryError("GlobalAlloc failed")
    pointer = api.GlobalLock(handle)
    try:
        ctypes.memmove(pointer, data, len(data))
    finally:
        api.GlobalUnlock(handle)
    return handle


def capture(slow: Callable[[str, float], None] | None = None) -> ClipboardSnapshot:
    with _Open():
        present: list[int] = []
        fmt = 0
        while True:
            fmt = api.EnumClipboardFormats(fmt)
            if not fmt:
                break
            present.append(fmt)
        present_set = set(present)
        formats: list[ClipboardFormat] = []
        for fmt in present:
            name = format_name(fmt) if fmt >= 0xC000 else ""
            if not should_preserve(fmt, present_set) or _CF_GDIOBJFIRST <= fmt <= _CF_GDIOBJLAST:
                continue
            started = time.monotonic()
            handle = api.GetClipboardData(fmt)
            took = time.monotonic() - started
            if slow is not None and took > SLOW_FORMAT:
                slow(name or str(fmt), took)
            if not handle:
                if name == CONCEALED_FORMAT:
                    formats.append(ClipboardFormat(fmt, name, b""))
                continue
            data = _global_bytes(handle)
            if data is None and name != CONCEALED_FORMAT:
                continue
            formats.append(ClipboardFormat(fmt, name, data or b""))
        return ClipboardSnapshot(tuple(formats))


def _put(fmt: int, data: bytes) -> None:
    handle = _global_from(data)
    if not api.SetClipboardData(fmt, handle):
        api.GlobalFree(handle)
        raise OSError(f"SetClipboardData({fmt}) failed: {ctypes.get_last_error()}")


def write_text(text: str, transient: bool) -> int:
    """Replace the clipboard with `text`; returns the sequence number after writing."""
    with _Open():
        api.EmptyClipboard()
        _put(CF_UNICODETEXT, (text + "\0").encode("utf-16-le"))
        if transient:
            zero = (0).to_bytes(4, "little")
            _put(registered("CanIncludeInClipboardHistory"), zero)
            _put(registered("CanUploadToCloudClipboard"), zero)
            _put(registered(CONCEALED_FORMAT), b"\0")
    return sequence_number()


def restore(snapshot: ClipboardSnapshot) -> None:
    with _Open():
        api.EmptyClipboard()
        for f in snapshot.formats:
            fmt = registered(f.name) if f.name else f.format
            try:
                _put(fmt, f.data)
            except OSError:
                continue


def read_text() -> str | None:
    with _Open():
        handle = api.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        data = _global_bytes(handle) or b""
    text = data.decode("utf-16-le", errors="replace")
    return text.split("\0", 1)[0]
