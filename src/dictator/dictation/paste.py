"""The paster (port of DictationPaster's final-insert path): routes text by the paste rules, then pastes via the
clipboard + Ctrl+V with restore, types it, or copies it. The OS is behind `PastePlatform` so tests use fakes.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

from . import clock, l10n
from .paste_rules import (
    RESTORE_DELAY,
    ClipboardChanged,
    ClipboardRestore,
    ClipboardSnapshot,
    Continuation,
    KeyboardMove,
    PasteApp,
    PasteOutcome,
    PreparedClipboard,
    Route,
    complete,
    continued_text,
    keyboard_moved,
    resets_continuation,
    route,
    snapshot_for_paste,
)
from .session import InsertOutcome
from .text import joined_after_caret


@dataclass(frozen=True)
class Target:
    app: PasteApp | None
    focus_hwnd: int = 0
    keyboard_pid: int | None = None
    secure: bool = False
    element_id: tuple = ()
    unknown: bool = False          # the focused element couldn't be read (UI Automation timed out): maybe a password

    @property
    def place(self) -> tuple:
        """Where keystrokes would land: window, process, focused child window and element."""
        app = self.app
        return (app.pid if app else None, app.hwnd if app else None, self.focus_hwnd, self.keyboard_pid,
                tuple(self.element_id))


UNREADABLE = Target(None, unknown=True)


class PastePlatform(Protocol):
    def target(self) -> Target: ...
    def self_elevated(self) -> bool: ...
    def input_revision(self) -> int: ...
    def wait_for_modifier_release(self) -> bool: ...
    def risky_modifiers_held(self) -> bool: ...
    def clipboard_sequence(self) -> int: ...
    def capture_clipboard(self) -> ClipboardSnapshot: ...
    def write_clipboard(self, text: str, transient: bool) -> int: ...
    def restore_clipboard(self, snapshot: ClipboardSnapshot) -> None: ...
    def press_paste(self, app: PasteApp | None) -> None: ...
    def type_text(self, text: str) -> None: ...
    def preceding_text(self) -> str | None: ...
    def reactivate(self, app: PasteApp) -> bool: ...
    def sleep(self, ns: int) -> None: ...
    def schedule(self, delay_ns: int, fn: Callable[[], None]) -> None: ...


@dataclass
class PasteOptions:
    copy_only: bool = False
    restore_clipboard: bool = True
    app_rules: dict[str, str] | None = None


class Paster:
    def __init__(self, platform: PastePlatform, options: Callable[[], PasteOptions],
                 log: Callable[[str], None] | None = None, notice: Callable[[str], None] | None = None):
        self.platform = platform
        self.options = options
        self.log = log or (lambda _m: None)
        self.notice = notice or (lambda _m: None)
        self.press: Target | None = None
        self.prepared: PreparedClipboard | None = None
        self.restore = ClipboardRestore()
        self.continuation: Continuation | None = None
        self.last_text: str = ""
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dictation-paste")

    # --- press time ---
    def snapshot(self) -> None:
        """At press (only while no jobs are pending): who has the keyboard, and the clipboard pre-captured so the
        paste doesn't have to read slow delay-rendered formats later."""
        target = self._read_target("at press")
        with self._lock:
            self.press = target
        if target.secure or target.unknown:
            return
        try:
            count = self.platform.clipboard_sequence()
            snapshot = self.platform.capture_clipboard()
            if self.platform.clipboard_sequence() == count:
                self.prepared = PreparedClipboard(count, snapshot)
        except Exception as e:  # noqa: BLE001 - the paste captures it again
            self.log(f"dictation couldn't pre-capture the clipboard: {type(e).__name__}")
            self.prepared = None

    # --- insert ---
    def insert(self, text: str, done: Callable[[InsertOutcome, int], None], standalone: bool = False) -> None:
        def job() -> None:
            outcome = self._insert(text, standalone)
            message = outcome.user_message
            if message:
                self.notice(message)
            done(_insert_outcome(outcome), clock.now())
        self._executor.submit(job)

    def insert_now(self, text: str, standalone: bool = False) -> PasteOutcome:
        return self._insert(text, standalone)

    def _insert(self, text: str, standalone: bool) -> PasteOutcome:
        p = self.platform
        options = self.options()
        with self._lock:
            press = self.press
        now = self._read_target("at paste time")
        if press is None or standalone:
            press = now
        mode = "copyOnly" if options.copy_only else "standalone" if standalone else "continue"
        moved = None
        if (press.app is not None and now.app is not None
                and keyboard_moved(press.keyboard_pid, press.app.pid, now.keyboard_pid)):
            moved = KeyboardMove(now.keyboard_pid or 0, _app_name(now.app))
        decision = route(mode, press.app, now.app, press.secure, now.secure, self_elevated=p.self_elevated(),
                         keyboard_moved=moved, app_rules=options.app_rules)
        if decision.kind == "secureField":
            return PasteOutcome("secureField")
        if decision.kind != "copy" and (press.unknown or now.unknown):
            # UI Automation didn't answer: the field may be a password one, so the text goes to the clipboard only
            decision = Route("copy", l10n.tr("paste.focusUnknown"))
        revision = p.input_revision()
        previous = None
        if decision.kind in ("paste", "type", "reactivate") and not resets_continuation(press.app, now.app):
            previous = Continuation.previous(self.continuation, mode, revision)
        if previous is not None:
            final = continued_text(text, previous)
        elif decision.kind in ("paste", "type", "reactivate") and mode != "standalone":
            final = joined_after_caret(p.preceding_text(), text)
        else:
            final = text
        expected = now
        if decision.kind == "reactivate":
            if decision.app is not None and p.reactivate(decision.app):
                # the window brought back must be the one from the press, with no password field focused
                expected = self._read_target("after reactivating")
                if (expected.app is not None and expected.app.hwnd == decision.app.hwnd
                        and expected.app.pid == decision.app.pid and not expected.secure and not expected.unknown):
                    decision = Route("paste")
                else:
                    decision = Route("copy", l10n.tr("paste.focusChanged"))
            else:
                decision = Route("copy", l10n.tr("paste.copied"))
        outcome = self._execute(decision, final, text, options, expected)
        if outcome.kind in ("pasted", "typed"):
            self.continuation = Continuation(p.input_revision(), final if previous is None else previous + final)
            self.last_text = text
        elif outcome.kind == "copied":
            self.continuation = None
            self.last_text = text
        return outcome

    def _execute(self, decision: Route, final: str, plain: str, options: PasteOptions,
                 expected: Target) -> PasteOutcome:
        p = self.platform
        if decision.kind == "copy":
            return self._copy(plain, decision.message)
        if not p.wait_for_modifier_release() and p.risky_modifiers_held():
            # Alt held turns Ctrl+V into AltGr+V; Win held turns it into Win+V (clipboard history).
            return self._copy(plain, l10n.tr("paste.copied"))
        if decision.kind == "type":
            if not self._still_at(expected):
                return self._copy(plain, l10n.tr("paste.focusChanged"))
            try:
                p.type_text(final)
                return PasteOutcome("typed")
            except Exception as e:  # noqa: BLE001
                self.log(f"dictation typing failed: {e}")
                return self._copy(plain, l10n.tr("paste.copied"))
        return self._paste(final, plain, options, expected)

    def _read_target(self, when: str) -> Target:
        try:
            return self.platform.target()
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation couldn't read the focused app {when}: {type(e).__name__}")
            return UNREADABLE

    def _still_at(self, expected: Target) -> bool:
        """Right before the keystrokes: the same window, process and focused element as when the route was chosen,
        and readable and not a password field. Otherwise the text is only copied."""
        now = self._read_target("before pasting")
        if now.place != expected.place or now.secure or now.unknown:
            self.log("dictation focus moved before pasting; copied instead")
            return False
        return True

    def _copy(self, text: str, message: str) -> PasteOutcome:
        try:
            self.restore.keep()
            self.platform.write_clipboard(text, False)
            return PasteOutcome("copied", message)
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation copy failed: {e}")
            return PasteOutcome("failed", l10n.tr("paste.clipboardBusy"))

    def _paste(self, text: str, plain: str, options: PasteOptions, expected: Target) -> PasteOutcome:
        p = self.platform
        app = expected.app
        try:
            snapshot, before = snapshot_for_paste(self.prepared, p.clipboard_sequence, p.capture_clipboard)
        except ClipboardChanged:
            try:
                snapshot, before = snapshot_for_paste(None, p.clipboard_sequence, p.capture_clipboard)
            except Exception as e:  # noqa: BLE001
                self.log(f"dictation clipboard kept changing: {e}")
                return PasteOutcome("failed", l10n.tr("paste.clipboardBusy"))
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation couldn't save the clipboard: {type(e).__name__}: {e}")
            snapshot, before = ClipboardSnapshot(), p.clipboard_sequence()
        self.prepared = None
        restore = options.restore_clipboard
        try:
            inserted = p.write_clipboard(text, restore)
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation couldn't write the clipboard: {e}")
            return PasteOutcome("failed", l10n.tr("paste.clipboardBusy"))
        if restore:
            generation = self.restore.register(snapshot.restorable, before, inserted)
        else:
            self.restore.keep()
            generation = None

        def schedule_restore() -> None:
            if generation is not None:
                p.schedule(RESTORE_DELAY, lambda: self._restore(generation))
        if not self._still_at(expected):
            return self._copy(plain, l10n.tr("paste.focusChanged"))      # drops the pending restore, keeps the text
        try:
            complete(lambda: p.press_paste(app), schedule_restore, p.sleep)
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation couldn't press Ctrl+V: {e}")
            return PasteOutcome("copied", l10n.tr("paste.copied"))
        return PasteOutcome("pasted")

    def _restore(self, generation: int) -> None:
        try:
            snapshot = self.restore.take(generation, self.platform.clipboard_sequence())
            if snapshot is not None:
                self.platform.restore_clipboard(snapshot)
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation couldn't restore the clipboard: {type(e).__name__}: {e}")

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def _app_name(app: PasteApp) -> str | None:
    if app.exe:
        return app.exe.removesuffix(".exe").capitalize()
    return app.title or None


def _insert_outcome(outcome: PasteOutcome) -> InsertOutcome:
    if outcome.kind in ("pasted", "typed"):
        return InsertOutcome(outcome.kind)
    if outcome.kind == "copied":
        return InsertOutcome("copied", outcome.message)
    if outcome.kind in ("secureField", "cancelled"):
        return InsertOutcome("skipped", outcome.user_message or "")
    return InsertOutcome("failed", outcome.message)


class WindowsPastePlatform:
    """The real thing: UIA focus probe, clipboard, SendInput."""

    def __init__(self, focus, hook_revision: Callable[[], int], scheduler_schedule: Callable[[int, Callable[[], None]], None]):
        from .win import api, clipboard, inject
        self._api, self._clipboard, self._inject = api, clipboard, inject
        self.focus = focus
        self._revision = hook_revision
        self._schedule = scheduler_schedule
        self._self_elevated = api.self_elevated()

    def target(self) -> Target:
        t = self.focus.target()
        element = t.element
        return Target(t.app, t.focus_hwnd, t.keyboard_pid, bool(element and element.is_password),
                      element.runtime_id if element else (), unknown=t.unknown)

    def self_elevated(self) -> bool:
        return self._self_elevated

    def input_revision(self) -> int:
        return self._revision()

    def wait_for_modifier_release(self) -> bool:
        return self._inject.wait_for_modifier_release()

    def risky_modifiers_held(self) -> bool:
        api = self._api
        return any(api.key_down(vk) for vk in (0xA4, 0xA5, 0x5B, 0x5C))

    def clipboard_sequence(self) -> int:
        return self._clipboard.sequence_number()

    def capture_clipboard(self) -> ClipboardSnapshot:
        return self._clipboard.capture()

    def write_clipboard(self, text: str, transient: bool) -> int:
        return self._clipboard.write_text(text, transient)

    def restore_clipboard(self, snapshot: ClipboardSnapshot) -> None:
        self._clipboard.restore(snapshot)

    def press_paste(self, app: PasteApp | None) -> None:
        if app is not None and app.exe in ("mintty.exe", "putty.exe", "kitty.exe"):
            self._inject.press_shift_insert()
        else:
            self._inject.press_ctrl_v()

    def type_text(self, text: str) -> None:
        self._inject.type_text(text)

    def preceding_text(self) -> str | None:
        return self.focus.preceding_text()

    def reactivate(self, app: PasteApp) -> bool:
        api = self._api
        if not app.hwnd or not api.IsWindow(app.hwnd):
            return False
        api.SetForegroundWindow(app.hwnd)
        deadline = time.perf_counter_ns() + 220 * clock.MS
        while time.perf_counter_ns() < deadline:
            if api.GetForegroundWindow() == app.hwnd:
                time.sleep(0.025)
                return True
            time.sleep(0.01)
        return False

    def sleep(self, ns: int) -> None:
        time.sleep(ns / 1e9)

    def schedule(self, delay_ns: int, fn: Callable[[], None]) -> None:
        self._schedule(clock.now() + delay_ns, fn)
