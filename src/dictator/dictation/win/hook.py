"""Low-level keyboard + mouse hook on its own thread (study 05 §5.1, port of DictationEventTap).

The callback does almost nothing: it stamps `perf_counter_ns()`, keeps the modifier bitset, decides
swallowing from a precomputed snapshot (mirrors DictationSwallowMemo) and queues the input. A consumer
thread (the controller) runs the gesture machine. Our own injected events carry the "VOICE" marker in
dwExtraInfo and are passed through untouched.

Health (`healthInterval = 5 s`): Windows silently removes an LL hook whose callback exceeded
LowLevelHooksTimeout too often. If the system saw input (GetLastInputInfo) that our hook never did, the
hook is re-installed and `tapDisabled` is queued (cancel + wait for a neutral keyboard). Session lock /
unlock / console switch are treated the same (key-ups are lost across the secure desktop).
"""
from __future__ import annotations

import ctypes
import queue
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

from ..shortcut import GENERIC_MODIFIERS, MODIFIER_KEYS, VK, ShortcutBinding, flags_for_keys
from . import api

HEALTH_INTERVAL_MS = 5000
_TIMER_HEALTH = 1
_WM_REINSTALL = api.WM_USER + 1


@dataclass(frozen=True)
class RawInput:
    kind: str           # flags | key | mouse | tapDisabled | foreground
    at: int
    flags: int = 0
    code: int = 0
    down: bool = False
    detail: str = ""


class SwallowPolicy:
    """What the hook may swallow, recomputed by the controller whenever the binding or state changes."""

    def __init__(self) -> None:
        self.binding: ShortcutBinding | None = None
        self.cancel: ShortcutBinding | None = None
        self.cancel_active = False      # a toggled recording is running: the cancel key is ours
        self.passthrough = False        # shortcut recorder UI is active: everything passes


class KeyboardHook:
    def __init__(self, on_input: Callable[[RawInput], None] | None = None, log: Callable[[str], None] | None = None):
        self.events: queue.SimpleQueue[RawInput] = queue.SimpleQueue()
        self._on_input = on_input
        self.log = log or (lambda _m: None)
        self.policy = SwallowPolicy()
        self.recorder: Callable[[RawInput], None] | None = None
        self._down_modifiers: set[int] = set()
        self._swallowed: set[int] = set()            # vks whose down was swallowed (repeats + up follow)
        self._down_at: dict[int, int] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._kb_hook = None
        self._mouse_hook = None
        self._win_event = None
        self._hwnd = None
        self._ready = threading.Event()
        self._error: str | None = None
        self.last_event_tick = 0
        self.input_revision = 0
        self.reinstalls = 0
        # keep the ctypes callbacks alive
        self._kb_proc = api.HOOKPROC(self._keyboard_proc)
        self._mouse_proc = api.HOOKPROC(self._mouse_proc_fn)
        self._wnd_proc = api.WNDPROC(self._window_proc)
        self._event_proc = api.WINEVENTPROC(self._foreground_proc)

    # --- lifecycle ---
    def start(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="dictation-hook", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("the keyboard hook thread didn't start")
        if self._error:
            self._thread = None
            raise RuntimeError(self._error)

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        api.PostThreadMessageW(self._thread_id, api.WM_QUIT, 0, 0)
        thread.join(3)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def reinstall(self) -> None:
        if self._thread_id:
            api.PostThreadMessageW(self._thread_id, _WM_REINSTALL, 0, 0)

    def modifier_flags(self) -> int:
        with self._lock:
            return flags_for_keys(self._down_modifiers)

    def drop_stale_modifiers(self, physically_down: Callable[[int], bool], settle_ns: int = 250_000_000) -> int | None:
        """Forget tracked modifiers that are physically up (key-ups lost across the secure desktop, elevated
        windows); returns the new flags if changed. The async key state is updated only after the hook chain ran,
        so a modifier must have been tracked for `settle_ns` before it can be called stale."""
        now = time.perf_counter_ns()
        with self._lock:
            stale = {vk for vk in self._down_modifiers
                     if now - self._down_at.get(vk, now) >= settle_ns and not physically_down(vk)}
            if not stale:
                return None
            self._down_modifiers -= stale
            self._swallowed -= stale
            return flags_for_keys(self._down_modifiers)

    # --- thread ---
    def _run(self) -> None:
        self._thread_id = api.GetCurrentThreadId()
        try:
            self._install()
            self._create_window()
        except OSError as e:
            self._error = str(e)
            self._ready.set()
            return
        api.SetTimer(None, _TIMER_HEALTH, HEALTH_INTERVAL_MS, None)
        self.last_event_tick = api.GetTickCount()
        self._ready.set()
        msg = wintypes.MSG()
        while True:
            result = api.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result in (0, -1):
                break
            try:
                if not msg.hWnd and msg.message == api.WM_TIMER and msg.wParam == _TIMER_HEALTH:
                    self._health()
                    continue
                if not msg.hWnd and msg.message == _WM_REINSTALL:
                    self._uninstall_hooks()
                    self._install()
                    continue
                api.TranslateMessage(ctypes.byref(msg))
                api.DispatchMessageW(ctypes.byref(msg))
            except Exception as e:  # noqa: BLE001 - the hook thread must survive anything
                self.log(f"dictation hook loop error: {type(e).__name__}: {e}")
        self._uninstall_hooks()
        if self._win_event:
            api.UnhookWinEvent(self._win_event)
            self._win_event = None
        if self._hwnd:
            api.WTSUnRegisterSessionNotification(self._hwnd)
            api.DestroyWindow(self._hwnd)
            self._hwnd = None

    def _install(self) -> None:
        module = api.GetModuleHandleW(None)
        self._kb_hook = api.SetWindowsHookExW(api.WH_KEYBOARD_LL, self._kb_proc, module, 0)
        if not self._kb_hook:
            raise OSError(f"SetWindowsHookExW(WH_KEYBOARD_LL) failed: {ctypes.get_last_error()}")
        self._mouse_hook = api.SetWindowsHookExW(api.WH_MOUSE_LL, self._mouse_proc, module, 0)
        if not self._mouse_hook:
            self.log(f"dictation mouse hook failed ({ctypes.get_last_error()}); mouse chords won't discard")

    def _uninstall_hooks(self) -> None:
        for name in ("_kb_hook", "_mouse_hook"):
            handle = getattr(self, name)
            if handle:
                api.UnhookWindowsHookEx(handle)
                setattr(self, name, None)

    def _create_window(self) -> None:
        cls = api.WNDCLASSW()
        cls.lpfnWndProc = self._wnd_proc
        cls.hInstance = api.GetModuleHandleW(None)
        cls.lpszClassName = "DictatorDictationHook"
        api.RegisterClassW(ctypes.byref(cls))       # fails harmlessly when already registered
        self._hwnd = api.CreateWindowExW(0, "DictatorDictationHook", "Dictator dictation", 0, 0, 0, 0, 0,
                                         None, None, cls.hInstance, None)
        if self._hwnd:
            api.WTSRegisterSessionNotification(self._hwnd, api.NOTIFY_FOR_THIS_SESSION)
        self._win_event = api.SetWinEventHook(api.EVENT_SYSTEM_FOREGROUND, api.EVENT_SYSTEM_FOREGROUND, None,
                                              self._event_proc, 0, 0, api.WINEVENT_OUTOFCONTEXT)

    def _health(self) -> None:
        last_input = api.last_input_tick()
        # The system saw input more than a second after our last callback: the hook was dropped.
        behind = (last_input - self.last_event_tick) & 0xFFFFFFFF     # tick counts wrap after 49.7 days
        if 1000 < behind < 0x80000000:
            self.reinstalls += 1
            self.log("dictation keyboard hook stopped receiving input; re-installed it")
            self._uninstall_hooks()
            try:
                self._install()
            except OSError as e:
                self.log(f"dictation keyboard hook re-install failed: {e}")
            self.last_event_tick = api.GetTickCount()
            self._reset_tracking()
            self._emit(RawInput("tapDisabled", time.perf_counter_ns(), detail="hook re-installed"))

    def _reset_tracking(self) -> None:
        with self._lock:
            self._down_modifiers.clear()
            self._swallowed.clear()

    def _emit(self, raw: RawInput) -> None:
        if self.recorder is not None and raw.kind in ("flags", "key"):
            self.recorder(raw)
            return
        if self._on_input is not None:
            self._on_input(raw)
        else:
            self.events.put(raw)

    # --- callbacks (keep them short: Windows drops slow LL hooks) ---
    def _keyboard_proc(self, code: int, wparam: int, lparam: int) -> int:
        if code != api.HC_ACTION:
            return api.CallNextHookEx(None, code, wparam, lparam)
        info = ctypes.cast(lparam, ctypes.POINTER(api.KBDLLHOOKSTRUCT)).contents
        self.last_event_tick = info.time
        if info.dwExtraInfo == api.MARKER:          # ours: pass, never feed back
            return api.CallNextHookEx(None, code, wparam, lparam)
        if info.dwExtraInfo == api.AGENT_MARKER:    # the desktop-control tools typing: not the user's shortcut,
            if wparam in (api.WM_KEYDOWN, api.WM_SYSKEYDOWN):     # but the text changed (no dictation joining)
                self.input_revision += 1
            return api.CallNextHookEx(None, code, wparam, lparam)
        now = time.perf_counter_ns()
        vk = info.vkCode
        down = wparam in (api.WM_KEYDOWN, api.WM_SYSKEYDOWN)
        if vk == VK.LCONTROL and info.scanCode & 0x200:     # AltGr's fake LCtrl
            return api.CallNextHookEx(None, code, wparam, lparam)
        vk = GENERIC_MODIFIERS.get(vk, vk)
        swallow = False
        if vk in MODIFIER_KEYS:
            with self._lock:
                before = flags_for_keys(self._down_modifiers)
                if down:
                    if vk not in self._down_modifiers:
                        self._down_at[vk] = now
                    self._down_modifiers.add(vk)
                else:
                    self._down_modifiers.discard(vk)
                flags = flags_for_keys(self._down_modifiers)
            if flags != before:                     # ignore modifier auto-repeat
                self._emit(RawInput("flags", now, flags=flags))
        else:
            with self._lock:
                flags = flags_for_keys(self._down_modifiers)
            swallow = self._decide_swallow(vk, down, flags)
            if not swallow and down:
                self.input_revision += 1
            self._emit(RawInput("key", now, flags=flags, code=vk, down=down))
        if swallow:
            return 1
        return api.CallNextHookEx(None, code, wparam, lparam)

    def _decide_swallow(self, vk: int, down: bool, flags: int) -> bool:
        policy = self.policy
        if policy.passthrough:
            return False
        if not down:
            if vk in self._swallowed:
                self._swallowed.discard(vk)
                return True
            return False
        if vk in self._swallowed:                   # auto-repeat of a swallowed press
            return True
        binding = policy.binding
        take = binding is not None and binding.key_code == vk and binding.exact_modifiers(flags)
        if not take and policy.cancel_active and policy.cancel is not None:
            take = policy.cancel.matches_key_press(vk, flags)
        if take:
            self._swallowed.add(vk)
        return take

    def _mouse_proc_fn(self, code: int, wparam: int, lparam: int) -> int:
        if code == api.HC_ACTION and wparam in (api.WM_LBUTTONDOWN, api.WM_RBUTTONDOWN, api.WM_MBUTTONDOWN,
                                                api.WM_XBUTTONDOWN):
            info = ctypes.cast(lparam, ctypes.POINTER(api.MSLLHOOKSTRUCT)).contents
            self.last_event_tick = info.time
            if info.dwExtraInfo == api.AGENT_MARKER:
                self.input_revision += 1                     # the desktop-control tools clicking: no gesture input
            elif info.dwExtraInfo != api.MARKER:
                self.input_revision += 1
                self._emit(RawInput("mouse", time.perf_counter_ns()))
        elif code == api.HC_ACTION:
            self.last_event_tick = ctypes.cast(lparam, ctypes.POINTER(api.MSLLHOOKSTRUCT)).contents.time
        return api.CallNextHookEx(None, code, wparam, lparam)

    def _window_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == api.WM_WTSSESSION_CHANGE and wparam in (api.WTS_SESSION_LOCK, api.WTS_SESSION_UNLOCK,
                                                          api.WTS_CONSOLE_CONNECT, api.WTS_CONSOLE_DISCONNECT,
                                                          api.WTS_REMOTE_CONNECT, api.WTS_REMOTE_DISCONNECT):
            self._reset_tracking()
            self._emit(RawInput("tapDisabled", time.perf_counter_ns(), detail=f"session change {wparam}"))
            return 0
        return api.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _foreground_proc(self, _hook, _event, hwnd, _obj, _child, _thread, _time) -> None:
        self.input_revision += 1
        self._emit(RawInput("foreground", time.perf_counter_ns(), code=int(hwnd or 0)))


def single_instance(name: str = "Local\\DictatorDictationHook") -> int | None:
    """Named mutex so two hooks never swallow the same key (double starts). Returns the handle or None."""
    handle = api.CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == api.ERROR_ALREADY_EXISTS:
        api.CloseHandle(handle)
        return None
    return handle
