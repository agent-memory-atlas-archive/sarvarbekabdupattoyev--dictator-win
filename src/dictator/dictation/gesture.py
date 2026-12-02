"""Pure gesture state machine (port of DictationGesture.swift).

Feeds on keyboard/mouse inputs stamped in nanoseconds and emits start / finish / discard / cancel /
cancelShortcut. No OS calls: the keyboard hook (win/hook.py) builds the inputs.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .clock import MS, SECOND, elapsed, saturating
from .shortcut import CANCEL_DEFAULT, CTRL_WIN, Flags, ShortcutBinding, ShortcutKeys

# --- modes (DictationShortcutMode) ---

MODES = ("holdOrDoubleTap", "hold", "tap", "doubleTap")


def mode_toggle(mode: str) -> bool:
    return mode == "tap"


def mode_double_tap_lock(mode: str) -> bool:
    return mode != "hold"


def mode_double_tap_only(mode: str) -> bool:
    return mode == "doubleTap"


def effective_mode(mode: str, binding: ShortcutBinding) -> str:
    return "holdOrDoubleTap" if mode == "doubleTap" and binding.key_code is None else mode


# --- inputs and actions ---

@dataclass(frozen=True)
class Input:
    kind: str                     # flags | key | physical | mouse | tapDisabled
    flags: int | None = None
    code: int | None = None
    down: bool = False

    @staticmethod
    def flags_(flags: int) -> Input:
        return Input("flags", flags=flags)

    @staticmethod
    def key(code: int, down: bool, flags: int) -> Input:
        return Input("key", flags=flags, code=code, down=down)

    @staticmethod
    def physical(code: int) -> Input:
        return Input("physical", code=code)

    @staticmethod
    def mouse() -> Input:
        return Input("mouse")

    @staticmethod
    def tap_disabled() -> Input:
        return Input("tapDisabled")

    @property
    def event_flags(self) -> int | None:
        return self.flags if self.kind in ("flags", "key") else None

    @property
    def key_code(self) -> int | None:
        return self.code if self.kind in ("key", "physical") else None


MOUSE_DOWN = Input.mouse()
TAP_DISABLED = Input.tap_disabled()


@dataclass(frozen=True)
class Action:
    kind: str                     # start | finish | discard | cancel | cancelShortcut
    cause: str = ""               # discard: key | hid-key | mouse | extra-modifier

    def __repr__(self) -> str:
        return f"Action({self.kind}{':' + self.cause if self.cause else ''})"


START = Action("start")
FINISH = Action("finish")
CANCEL = Action("cancel")
CANCEL_SHORTCUT = Action("cancelShortcut")


def discard(cause: str) -> Action:
    return Action("discard", cause)


@dataclass
class PhysicalKeyboard:
    flags: Callable[[], int] = lambda: 0
    key_down: Callable[[int], bool] = lambda _code: False


# --- states ---

@dataclass(frozen=True)
class State:
    kind: str                     # idle | firstTapPressed | awaitingSecondTap | secondTapPressed | recording | locked | dirty
    last_release: int | None = None       # idle
    released_at: int | None = None        # awaitingSecondTap / secondTapPressed(firstReleasedAt)
    started_at: int | None = None         # recording
    previous_release: int | None = None   # recording

    @property
    def is_idle(self) -> bool:
        return self.kind == "idle"

    @property
    def is_pending_gesture(self) -> bool:
        return self.kind in ("firstTapPressed", "awaitingSecondTap", "secondTapPressed")


def idle(last_release: int | None = None) -> State:
    return State("idle", last_release=last_release)


DIRTY = State("dirty")
LOCKED = State("locked")


@dataclass(frozen=True)
class Configuration:
    binding: ShortcutBinding = CTRL_WIN
    mode: str = "holdOrDoubleTap"
    tap_or_hold: bool = False
    cancel: ShortcutBinding | None = CANCEL_DEFAULT


@dataclass
class _ModifierHistory:
    flags_at: int
    flags: int = 0
    since_neutral: int = 0
    neutral_at: int | None = None


class Gesture:
    MINIMUM_HOLD = 300 * MS
    DOUBLE_TAP_WINDOW = MINIMUM_HOLD
    BOTH_SIDES_WINDOW = 80 * MS
    CHORD_GRACE = 40 * MS
    STALE_KEY_NEUTRAL = 100 * MS
    TRACKED_KEY_REPEAT_TIMEOUT = 5 * SECOND
    STALE_POLL_INTERVAL = 50 * MS
    PHYSICAL_HISTORY_LIMIT = 8

    @staticmethod
    def keeps_clip(pressed_at: int, released_at: int) -> bool:
        e = elapsed(released_at, pressed_at)
        return e is not None and e >= Gesture.MINIMUM_HOLD

    def __init__(self, configuration: Configuration | None = None, trigger_held: bool = False,
                 physical: PhysicalKeyboard | None = None):
        configuration = configuration or Configuration()
        self.configuration = configuration
        self._binding = configuration.binding
        self.physical = physical or PhysicalKeyboard()
        self.state: State = DIRTY if trigger_held else idle()
        self.chord_break_deadline: int | None = None
        self._pending: Configuration | None = None
        self._toggle = False
        self._double_tap_enabled = True
        self._double_tap_only = False
        self._tap_or_hold = False
        self._cancel: ShortcutBinding | None = None
        self._pressed: set[int] = set()
        self._key_down_at: dict[int, int] = {}
        self._side_down_at: dict[int, int] = {}
        self._physical_downs: list[tuple[int, int]] = []
        self._history = _ModifierHistory(flags_at=0)
        self._ignore_before: int | None = None
        self._stale_neutral_since: int | None = None
        self._recovery_ignore_through: int | None = None
        self._recovery_updated: set[int] = set()
        self._install(configuration)

    # --- properties ---
    @property
    def binding(self) -> ShortcutBinding:
        return self._binding

    @property
    def is_recording(self) -> bool:
        return self.state.kind in ("recording", "locked")

    @property
    def is_locked(self) -> bool:
        return self.state.kind == "locked"

    @property
    def has_pending_configuration(self) -> bool:
        return self._pending is not None

    @property
    def pressed_keys(self) -> frozenset[int]:
        return frozenset(self._pressed)

    @property
    def needs_stale_key_poll(self) -> bool:
        if self.state.kind == "dirty":
            return True
        if self.state.kind in ("idle", "locked"):
            return bool(self._pressed)
        return False

    # --- configuration ---
    def apply(self, configuration: Configuration) -> None:
        if self.state.is_idle or self.state.is_pending_gesture:
            self._pending = None
            self._install(configuration)
        else:
            self._pending = configuration

    def _install_pending_if_idle(self) -> None:
        if self._pending is not None and (self.state.is_idle or self.state.is_pending_gesture):
            pending, self._pending = self._pending, None
            self._install(pending)

    def _install(self, configuration: Configuration) -> None:
        self.configuration = configuration
        if configuration.binding != self._binding:
            self._binding = configuration.binding
            self.state = idle()
        self._toggle = mode_toggle(configuration.mode)
        self._tap_or_hold = configuration.tap_or_hold
        self._cancel = configuration.cancel
        self._double_tap_enabled = mode_double_tap_lock(configuration.mode)
        if not self._double_tap_enabled and self.state.is_idle:
            self.state = idle()
        self._double_tap_only = (mode_double_tap_only(configuration.mode) and self._binding.key_code is not None
                                 and self._double_tap_enabled)
        if not self._double_tap_only and self.state.is_pending_gesture:
            self.state = idle()

    # --- external controls ---
    def suspend(self, at: int) -> Action | None:
        was_recording = self.is_recording
        self._history = _ModifierHistory(flags_at=at)
        self.state = idle()
        self._pressed.clear()
        self._key_down_at.clear()
        self._side_down_at.clear()
        self._stale_neutral_since = None
        self.chord_break_deadline = None
        self._install_pending_if_idle()
        return CANCEL if was_recording else None

    def wait_for_release(self, at: int, flags: int, binding_key_down: bool) -> None:
        self.suspend(at)
        self._ignore_before = at
        if binding_key_down and self._binding.key_code is not None:
            self._pressed.add(self._binding.key_code)
        if flags & Flags.MODIFIERS or self._pressed:
            self.state = DIRTY

    def lock(self) -> bool:
        if not (self.state.is_idle or self.state.is_pending_gesture):
            return False
        self.state = LOCKED
        self._pressed.clear()
        self._key_down_at.clear()
        self._stale_neutral_since = None
        self.chord_break_deadline = None
        return True

    def stop_recording(self) -> bool:
        if self.state.kind == "locked":
            self.state = idle()
        elif self.state.kind == "recording":
            self.state = DIRTY
        else:
            return False
        self.chord_break_deadline = None
        self._install_pending_if_idle()
        return True

    def recover_stale_keys(self, now: Callable[[], int], flags: Callable[[], int], key_down: Callable[[int], bool]) -> None:
        if not self.needs_stale_key_poll:
            self._stale_neutral_since = None
            return
        mask = Flags.MODIFIERS
        if (flags() & mask or (self._pressed and all(key_down(c) for c in self._pressed))
                or any(key_down(c) for c in _PHYSICAL_SCAN)):
            self._stale_neutral_since = None
            return
        sampled = now()
        if self._stale_neutral_since is None:
            self._stale_neutral_since = sampled
            return
        if saturating(sampled, self._stale_neutral_since) < self.STALE_KEY_NEUTRAL:
            return
        locked = self.state.kind == "locked"
        self._pressed.clear()
        self._key_down_at.clear()
        if not locked:
            self.state = idle()
        self.chord_break_deadline = None
        self._stale_neutral_since = None
        self._recovery_ignore_through = sampled
        self._recovery_updated.clear()
        self._install_pending_if_idle()

    # --- key state tracking ---
    def track_key_state(self, inp: Input, at: int) -> bool | None:
        self._stale_neutral_since = None
        fenced = ((self._ignore_before is not None and at < self._ignore_before)
                  or (self._recovery_ignore_through is not None and at <= self._recovery_ignore_through))
        if inp.kind == "flags":
            f = inp.flags or 0
            for mask in Flags.SIDES:
                if not f & mask:
                    self._side_down_at.pop(mask, None)
                elif mask not in self._side_down_at:
                    self._side_down_at[mask] = at
        elif inp.kind == "tapDisabled":
            self._side_down_at.clear()
            self._history = _ModifierHistory(flags_at=at)
        if inp.kind == "flags" and not fenced and at >= self._history.flags_at:
            f = inp.flags or 0
            self._history.flags = f
            self._history.flags_at = at
            if not f & Flags.MODIFIERS:
                self._history.since_neutral = 0
                self._history.neutral_at = at
            else:
                self._history.since_neutral |= f & Flags.MODIFIERS
        if inp.kind == "key" and self._recovery_ignore_through is not None:
            fence = self._recovery_ignore_through
            if at <= fence and inp.code in self._recovery_updated:
                return None
            if at > fence:
                self._recovery_updated.add(inp.code)  # type: ignore[arg-type]
        if inp.kind != "key":
            return False
        code = inp.code
        assert code is not None
        if inp.down:
            self._key_down_at[code] = max(self._key_down_at.get(code, at), at)
            fresh = code not in self._pressed
            self._pressed.add(code)
            return fresh
        self._pressed.discard(code)
        self._key_down_at.pop(code, None)
        return False

    # --- processing ---
    def process(self, inp: Input, at: int) -> Action | None:
        self._install_pending_if_idle()
        was_locked = self.is_locked
        action = self._process_event(inp, at)
        self._track_chord_break(inp, at, action, was_locked)
        self._install_pending_if_idle()
        return action

    def take_chord_break(self, now: int) -> bool:
        due = self.chord_break_deadline
        if due is None or now < due:
            return False
        self.chord_break_deadline = None
        return True

    def chord_break_applies(self, physical_flags: int) -> bool:
        return self._binding.key_code is None and self._binding.exact_modifiers(physical_flags)

    def _track_chord_break(self, inp: Input, now: int, action: Action | None, was_locked: bool) -> None:
        if self._binding.key_code is not None:
            self.chord_break_deadline = None
            return
        if inp.kind in ("flags", "key"):
            released = not self._binding.required_modifiers_down(inp.flags or 0)
        elif inp.kind == "tapDisabled":
            released = True
        else:
            released = False
        if action is not None and action.kind == "start":
            if self.state.kind == "recording":
                self.chord_break_deadline = now + (self.CHORD_GRACE if self._toggle else self.MINIMUM_HOLD)
            else:
                self.chord_break_deadline = None
        elif action is not None and action.kind == "finish" and was_locked and not released:
            self.chord_break_deadline = now
        elif action is not None or released:
            self.chord_break_deadline = None

    def _process_event(self, inp: Input, now: int) -> Action | None:
        self._stale_neutral_since = None
        if inp.kind == "tapDisabled":
            was_recording = self.is_recording
            self._history = _ModifierHistory(flags_at=now)
            self.state = DIRTY
            return CANCEL if was_recording else None
        if self._ignore_before is not None and now < self._ignore_before:
            return None
        prior = self._history.flags
        fresh = self.track_key_state(inp, now)
        if fresh is None:
            return None
        binding = self._binding
        binding_press = self._is_binding_press(inp, fresh, prior)

        if self._recovery_ignore_through is not None and now <= self._recovery_ignore_through:
            ef = inp.event_flags
            neutral = ef is not None and not ef & Flags.MODIFIERS and not self._pressed
            if not neutral and (self.state.is_idle or self.state.kind == "dirty"):
                self.state = DIRTY
            return None

        if (fresh and self._toggle and self.is_recording and inp.kind == "key" and inp.down
                and self._cancel is not None and self._cancel.matches_key_press(inp.code, inp.flags or 0)):  # type: ignore[arg-type]
            self.state = DIRTY
            return CANCEL_SHORTCUT

        if binding_press:
            self._resync_stale_press(now)
        trigger_pressed = self._is_trigger_pressed(inp, fresh)
        if inp.kind == "physical" and binding.key_code != inp.code:
            if len(self._physical_downs) == self.PHYSICAL_HISTORY_LIMIT:
                self._physical_downs.pop(0)
            self._physical_downs.append((now, inp.code))  # type: ignore[arg-type]
        if trigger_pressed:
            overtakable = self.state.is_idle or self.state.kind == "awaitingSecondTap"
            overtaken = False
            for at_evidence, _code in self._physical_downs:
                after = elapsed(at_evidence, now)
                if after is not None and 0 < after < self.MINIMUM_HOLD:
                    overtaken = True
                    break
            if overtakable and overtaken:
                self.state = DIRTY
                return None
        flags = inp.event_flags
        trigger_down = False
        if flags is not None:
            trigger_down = binding.required_modifiers_down(flags) and (
                binding.key_code is None or binding.key_code in self._pressed)
        trigger_released = flags is not None and not trigger_down
        unrelated_key_down = (inp.kind == "key" and inp.down) or inp.kind == "physical"
        unrelated_key_down = unrelated_key_down and binding.key_code != inp.code
        extra_modifiers = flags is not None and binding.required_modifiers_down(flags) and not binding.exact_modifiers(flags)
        chord_key_down = unrelated_key_down and inp.key_code != ShortcutKeys.escape
        mouse_down = inp.kind == "mouse"
        is_physical = inp.kind == "physical"
        st = self.state
        k = st.kind
        double_tap_window = self.DOUBLE_TAP_WINDOW

        if k == "idle" and self._double_tap_only and not self._toggle and trigger_pressed:
            self.state = State("firstTapPressed")
            return None
        if k == "firstTapPressed" and trigger_released:
            self.state = State("awaitingSecondTap", released_at=now)
            return None
        if (k == "awaitingSecondTap" and trigger_pressed
                and saturating(now, st.released_at or 0) < double_tap_window):
            self.state = State("secondTapPressed", released_at=st.released_at)
            return None
        if (k == "secondTapPressed" and trigger_released
                and saturating(now, st.released_at or 0) < double_tap_window):
            self.state = LOCKED
            return START
        if k == "secondTapPressed" and trigger_released:
            self.state = idle()
            return None
        if st.is_pending_gesture and (unrelated_key_down or extra_modifiers or mouse_down):
            self.state = DIRTY
            return None
        if k == "awaitingSecondTap" and saturating(now, st.released_at or 0) >= double_tap_window:
            self.state = State("firstTapPressed") if trigger_pressed else idle()
            return None
        if k == "locked" and trigger_pressed:
            self.state = DIRTY
            return FINISH
        if k == "idle" and trigger_pressed:
            previous = None
            if (st.last_release is not None and self._double_tap_enabled
                    and saturating(now, st.last_release) < double_tap_window):
                previous = st.last_release
            self.state = State("recording", started_at=now, previous_release=previous)
            return START
        if k == "recording":
            started = st.started_at or 0
            held = saturating(now, started)
            if trigger_released and self._toggle and (held < self.MINIMUM_HOLD or not self._tap_or_hold):
                self.state = LOCKED
                return None
            if (trigger_released and st.previous_release is not None
                    and saturating(now, st.previous_release) < double_tap_window):
                self.state = LOCKED
                return None
            if trigger_released:
                self.state = idle(now if self._double_tap_enabled else None)
                return FINISH
            if not (is_physical and now < started) and (
                    (held < self.MINIMUM_HOLD and (chord_key_down or mouse_down or extra_modifiers))
                    or (chord_key_down and binding.key_code is None and not self._toggle)):
                self.state = DIRTY
                if is_physical:
                    return discard("hid-key")
                if chord_key_down:
                    return discard("key")
                return discard("mouse" if mouse_down else "extra-modifier")
            return None
        if k == "dirty" and flags is not None and not flags & Flags.MODIFIERS and not self._pressed:
            self.state = idle()
            return None
        return None

    def _is_binding_press(self, inp: Input, fresh: bool, prior_flags: int) -> bool:
        b = self._binding
        if b.key_code is not None:
            return self._is_trigger_pressed(inp, fresh)
        if inp.kind != "flags":
            return False
        f = inp.flags or 0
        return (b.exact_modifiers(f) and not b.modifiers.is_empty and not b.required_modifiers_down(prior_flags)
                and self._both_sides_went_down_together())

    def _is_trigger_pressed(self, inp: Input, fresh: bool) -> bool:
        b = self._binding
        if b.key_code is not None:
            if not (fresh and inp.kind == "key" and inp.down):
                return False
            return inp.code == b.key_code and b.exact_modifiers(inp.flags or 0)
        if inp.kind != "flags":
            return False
        f = inp.flags or 0
        return (b.exact_modifiers(f) and not b.modifiers.is_empty and not self._pressed
                and self._both_sides_went_down_together())

    def _both_sides_went_down_together(self) -> bool:
        for left, right in self._binding.both_sides_masks:
            lt, rt = self._side_down_at.get(left), self._side_down_at.get(right)
            if lt is None or rt is None:
                return False
            if abs(lt - rt) > self.BOTH_SIDES_WINDOW:
                return False
        return True

    def _resync_stale_press(self, now: int) -> str | None:
        binding_key = self._binding.key_code

        def stale(code: int) -> bool:
            return code != binding_key
        has_stale = any(stale(c) for c in self._pressed)
        k = self.state.kind
        if k == "dirty" and has_stale:
            pass
        elif k == "dirty":
            return "waiting for a neutral keyboard"
        elif k in ("idle", "locked") and has_stale and binding_key is None:
            pass
        else:
            return None
        history = self._history
        downs = dict(self._key_down_at)

        def neutral_since_down(code: int) -> bool:
            down = downs.get(code)
            return history.neutral_at is not None and down is not None and history.neutral_at > down
        stale_keys = [c for c in self._pressed if stale(c)]
        if not all(neutral_since_down(c) for c in stale_keys):
            return "no neutral keyboard since the tracked keys went down"
        binding_mask = self._binding.modifiers.mask
        if history.since_neutral & ~binding_mask:
            return "another modifier went down since the keyboard was neutral"

        def silent(code: int) -> bool:
            down = downs.get(code)
            age = None if down is None else elapsed(now, down)
            return age is not None and age >= self.TRACKED_KEY_REPEAT_TIMEOUT
        held = [c for c in stale_keys if self.physical.key_down(c)]
        if not all(silent(c) for c in held):
            return "a tracked key is physically down"
        others = Flags.MODIFIERS & ~binding_mask
        if self.physical.flags() & others:
            return "another modifier is physically down"
        self._pressed = {c for c in self._pressed if not stale(c)}
        self._key_down_at = {c: t for c, t in self._key_down_at.items() if c in self._pressed}
        if self.state.kind != "locked":
            self.state = idle()
        self._stale_neutral_since = None
        self._recovery_ignore_through = now - 1 if now > 0 else None
        self._recovery_updated = {binding_key} if binding_key is not None and binding_key in self._pressed else set()
        return None


# Non-modifier virtual keys sampled by the stale-key poll (the Mac scans keycodes 0..127).
_PHYSICAL_SCAN: tuple[int, ...] = tuple(c for c in range(0x08, 0xFF)
                                        if c not in (0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5,
                                                     0x5B, 0x5C, 0xE7, 0xE8, 0x14, 0x90, 0x91, 0x15, 0x19)
                                        and not 0x01 <= c <= 0x06)

__all__ = [
    "CANCEL",
    "CANCEL_SHORTCUT",
    "FINISH",
    "MODES",
    "MOUSE_DOWN",
    "START",
    "TAP_DISABLED",
    "Action",
    "Configuration",
    "Gesture",
    "Input",
    "PhysicalKeyboard",
    "State",
    "discard",
    "effective_mode",
    "field",
]
