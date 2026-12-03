"""Small Win32 helpers (ctypes only, so they import on any platform and fail soft elsewhere)."""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20

# Windows that belong to the secure/credential surfaces or to Dictator itself: never automated.
REFUSED_PROCESSES = frozenset({
    "consent.exe",            # UAC prompt
    "logonui.exe",            # sign-in / lock screen
    "credentialuibroker.exe", # Windows Security credential prompts
    "lockapp.exe",            # lock screen
    "securityhealthsystray.exe",
})


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD))
    return k


def _advapi32():
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    a.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD))
    return a


def _token_elevated(process_handle) -> bool | None:
    advapi = _advapi32()
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(process_handle, TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        value = wintypes.DWORD()
        size = wintypes.DWORD()
        if not advapi.GetTokenInformation(token, TOKEN_ELEVATION, ctypes.byref(value), ctypes.sizeof(value),
                                          ctypes.byref(size)):
            return None
        return bool(value.value)
    finally:
        _kernel32().CloseHandle(token)


def is_elevated() -> bool:
    """True when this process runs with an administrator token."""
    if sys.platform != "win32":
        return False
    try:
        return bool(_token_elevated(ctypes.windll.kernel32.GetCurrentProcess()))
    except Exception:  # noqa: BLE001
        return False


def process_elevated(pid: int) -> bool | None:
    """True/False for the target's token; None when Windows won't even tell us (protected or other user's)."""
    if sys.platform != "win32":
        return None
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        return _token_elevated(handle)
    finally:
        k.CloseHandle(handle)


def process_path(pid: int) -> str:
    if sys.platform != "win32":
        return ""
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        k.CloseHandle(handle)


def process_name(pid: int) -> str:
    return os.path.basename(process_path(pid)).lower()


def session_locked() -> bool | None:
    """True while this Windows session is locked (Win+L, screen-saver lock), False when unlocked, None if unknown.

    The input-desktop check below doesn't see the Windows 10/11 lock screen (it stays on the "Default" desktop), so
    this asks Terminal Services: WTSQuerySessionInformation(WTSSessionInfoEx) -> WTSINFOEX_LEVEL1.SessionFlags,
    WTS_SESSIONSTATE_LOCK = 0, WTS_SESSIONSTATE_UNLOCK = 1 (swapped on Windows 7 / Server 2008 R2). The level-1
    record starts at offset 8 (the union holds LARGE_INTEGERs, so it is 8-byte aligned): SessionId @8,
    SessionState @12, SessionFlags @16.
    """
    if sys.platform != "win32":
        return False
    try:
        wts = ctypes.WinDLL("wtsapi32")
        wts.WTSQuerySessionInformationW.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD))
        wts.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
        session = wintypes.DWORD()
        if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
            return None
        buf, size = ctypes.c_void_p(), wintypes.DWORD()
        if not wts.WTSQuerySessionInformationW(None, session.value, 25, ctypes.byref(buf), ctypes.byref(size)):
            return None
        try:
            raw = ctypes.string_at(buf, size.value)
        finally:
            wts.WTSFreeMemory(buf)
        if len(raw) < 20 or int.from_bytes(raw[0:4], "little") != 1:
            return None
        flags = int.from_bytes(raw[16:20], "little", signed=True)
        if flags not in (0, 1):
            return None
        locked = flags == 0
        if sys.getwindowsversion()[:2] == (6, 1):       # Windows 7 / 2008 R2 report the two values swapped
            locked = not locked
        return locked
    except (OSError, AttributeError, ValueError):
        return None


def secure_desktop_active() -> bool:
    """True when the input desktop isn't the normal one (UAC prompt, Ctrl+Alt+Del, lock screen)."""
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    desk = user32.OpenInputDesktop(0, False, 0x0001)   # DESKTOP_READOBJECTS
    if not desk:
        return True   # the secure desktop can't be opened by a normal process
    try:
        name = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        user32.GetUserObjectInformationW.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        if user32.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):  # UOI_NAME
            return name.value.lower() != "default"
        return False
    finally:
        user32.CloseDesktop(desk)


def user_sid() -> str:
    """The current user's SID string (for per-user named objects)."""
    if sys.platform != "win32":
        return str(os.getuid()) if hasattr(os, "getuid") else "user"
    import win32api  # type: ignore[import-not-found]
    import win32security  # type: ignore[import-not-found]
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    return win32security.ConvertSidToStringSid(sid)
