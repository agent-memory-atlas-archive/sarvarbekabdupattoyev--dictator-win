"""Port of DictationGestureTests.swift (⌥ → Alt, right ⌘ → right Win; fn bindings → right Ctrl)."""
from dictator.dictation.clock import MS
from dictator.dictation.gesture import (
    CANCEL,
    CANCEL_SHORTCUT,
    FINISH,
    MOUSE_DOWN,
    START,
    TAP_DISABLED,
    Configuration,
    Gesture,
    Input,
    discard,
)
from dictator.dictation.shortcut import CANCEL_DEFAULT, Flags, ShortcutBinding, ShortcutModifiers

BASE = 60_000_000_000
ALT = Flags.ALT
SHIFT = Flags.SHIFT
RIGHT_WIN = Flags.WIN | Flags.RIGHT_WIN
RIGHT_CTRL = Flags.CONTROL | Flags.RIGHT_CONTROL
ESC = 0x1B
SPACE = 0x20
TAB = 0x09

ALT_ONLY = ShortcutBinding(ShortcutModifiers(alt="either"))
SHIFT_SPACE = ShortcutBinding(ShortcutModifiers(shift="either"), SPACE, "Space")
RIGHT_WIN_ONLY = ShortcutBinding(ShortcutModifiers(win="right"))
RIGHT_WIN_SPACE = ShortcutBinding(ShortcutModifiers(win="right"), SPACE, "Space")
RIGHT_CTRL_ONLY = ShortcutBinding(ShortcutModifiers(control="right"))


def ms(v: int) -> int:
    return BASE + v * MS


def gesture(binding=ALT_ONLY, mode="holdOrDoubleTap", cancel=CANCEL_DEFAULT) -> Gesture:
    return Gesture(Configuration(binding=binding, mode=mode, cancel=cancel))


def flags(f: int) -> Input:
    return Input.flags_(f)


def shift_space(down: bool) -> Input:
    return Input.key(SPACE, down, SHIFT)


def escape(down: bool, f: int = 0) -> Input:
    return Input.key(ESC, down, f)


def edges(binding: ShortcutBinding, f: int):
    if binding.key_code is None:
        return flags(f), flags(0)
    return Input.key(binding.key_code, True, f), Input.key(binding.key_code, False, f)


def test_double_tap_locks_for_modifier_and_key_bindings():
    for binding, f in [(ALT_ONLY, ALT), (RIGHT_WIN_ONLY, RIGHT_WIN), (RIGHT_CTRL_ONLY, RIGHT_CTRL),
                       (RIGHT_WIN_SPACE, RIGHT_WIN)]:
        hotkey = gesture(binding)
        press, release = edges(binding, f)
        actions = [hotkey.process(press, ms(0)), hotkey.process(release, ms(80)), hotkey.process(press, ms(180)),
                   hotkey.process(release, ms(260)), hotkey.process(press, ms(1000)), hotkey.process(release, ms(1080))]
        assert actions == [START, FINISH, START, None, FINISH, None], binding.display
        assert not hotkey.is_recording
        assert not Gesture.keeps_clip(ms(0), ms(80))
        assert Gesture.keeps_clip(ms(180), ms(1000))


def test_hold_and_double_tap_boundaries_are_milliseconds():
    for duration in (299, 300, 301):
        assert Gesture.keeps_clip(ms(0), ms(duration)) == (duration >= 300)
        hotkey = gesture()
        hotkey.process(flags(ALT), ms(0))
        hotkey.process(flags(0), ms(80))
        hotkey.process(flags(ALT), ms(180))
        hotkey.process(flags(0), ms(80 + duration))
        assert hotkey.is_recording == (duration < 300), duration
    assert not Gesture.keeps_clip(ms(10), ms(0))


def test_toggle_mode_starts_on_a_press_and_finishes_on_the_next():
    for binding, f in [(ALT_ONLY, ALT), (RIGHT_CTRL_ONLY, RIGHT_CTRL), (RIGHT_WIN_SPACE, RIGHT_WIN)]:
        hotkey = gesture(binding, mode="tap")
        press, release = edges(binding, f)
        assert hotkey.process(press, ms(0)) == START
        assert hotkey.process(release, ms(80)) is None
        assert hotkey.is_recording
        assert hotkey.process(press, ms(3000)) == FINISH
        assert hotkey.process(release, ms(3080)) is None
        assert not hotkey.is_recording


def test_double_tap_only_waits_for_two_complete_key_chord_taps():
    hotkey = gesture(SHIFT_SPACE, mode="doubleTap")
    assert hotkey.process(shift_space(True), ms(0)) is None
    assert not hotkey.is_recording
    assert hotkey.process(shift_space(False), ms(50)) is None
    assert hotkey.process(shift_space(True), ms(150)) is None
    assert hotkey.process(shift_space(False), ms(200)) == START
    assert hotkey.is_recording
    assert hotkey.process(shift_space(True), ms(1000)) == FINISH


def test_double_tap_only_needs_a_key_and_falls_back_to_hold_or_double_tap():
    hotkey = gesture(ALT_ONLY, mode="doubleTap")
    assert hotkey.process(flags(ALT), ms(0)) == START


def test_held_modifier_only_shortcut_plus_any_key_discards_after_the_hold_threshold():
    for chord in (300, 450, 2000):
        for key, hidden in [(0x31, True), (0x32, True), (0x33, True), (SPACE, True), (0x31, False)]:
            hotkey = gesture()
            hotkey.process(flags(ALT), ms(0))
            event = Input.physical(key) if hidden else Input.key(key, True, ALT)
            assert hotkey.process(event, ms(chord)) == discard("hid-key" if hidden else "key"), (key, hidden, chord)
            if not hidden:
                hotkey.process(Input.key(key, False, ALT), ms(chord))
            assert hotkey.process(flags(0), ms(chord + 50)) is None
            assert not hotkey.is_recording
    toggled = gesture(mode="tap")
    toggled.process(flags(ALT), ms(0))
    assert toggled.process(Input.physical(0x31), ms(500)) is None
    assert toggled.is_recording
    keyed = gesture(SHIFT_SPACE)
    keyed.process(shift_space(True), ms(0))
    assert keyed.process(Input.key(0x41, True, SHIFT), ms(500)) is None
    assert keyed.is_recording


def test_escape_never_ends_a_held_capture():
    hotkey = gesture()
    assert hotkey.process(flags(ALT), ms(0)) == START
    for at in (ms(0), ms(300_000)):
        for down in (True, False):
            assert hotkey.process(escape(down, ALT), at) is None
        assert hotkey.is_recording
    assert hotkey.process(flags(0), ms(301_000)) == FINISH


def test_the_cancel_shortcut_discards_only_a_toggled_recording():
    hotkey = gesture(SHIFT_SPACE, mode="tap")
    assert hotkey.process(escape(True), ms(0)) is None
    assert hotkey.process(escape(False), ms(20)) is None
    assert hotkey.process(shift_space(True), ms(100)) == START
    assert hotkey.process(shift_space(False), ms(160)) is None
    assert hotkey.is_locked
    assert hotkey.process(escape(True), ms(1000)) == CANCEL_SHORTCUT
    assert not hotkey.is_recording
    assert hotkey.process(escape(False), ms(1050)) is None
    assert hotkey.process(flags(0), ms(1060)) is None
    assert hotkey.process(shift_space(True), ms(2000)) == START

    held = gesture(SHIFT_SPACE, mode="tap")
    held.process(shift_space(True), ms(0))
    assert held.process(escape(True), ms(500)) == CANCEL_SHORTCUT

    hold = gesture(mode="holdOrDoubleTap", cancel=CANCEL_DEFAULT)
    hold.process(flags(ALT), ms(0))
    assert hold.process(escape(True, ALT), ms(500)) is None
    assert hold.is_recording


def test_key_chord_starts_on_key_down_and_finishes_on_key_up():
    hotkey = gesture(SHIFT_SPACE)
    assert hotkey.process(shift_space(True), ms(0)) == START
    assert hotkey.process(shift_space(False), ms(1000)) == FINISH


def test_key_chord_double_tap_locks_until_the_chord_is_pressed_again():
    hotkey = gesture(SHIFT_SPACE)
    assert hotkey.process(shift_space(True), ms(0)) == START
    assert hotkey.process(shift_space(False), ms(70)) == FINISH
    assert hotkey.process(shift_space(True), ms(150)) == START
    assert hotkey.process(shift_space(False), ms(230)) is None
    assert hotkey.is_recording
    assert hotkey.process(shift_space(True), ms(1000)) == FINISH


def test_function_keys_and_auto_repeat():
    """Windows has no implied fn flag; F-keys bind bare or with modifiers, and repeats are ignored."""
    f14 = 0x7D
    bare = ShortcutBinding(key_code=f14, key_label="F14")
    win = ShortcutBinding(ShortcutModifiers(win="either"), f14, "F14")
    for binding, held in [(bare, 0), (win, Flags.WIN)]:
        assert binding.matches_key_press(f14, held)
        assert not binding.matches_key_press(f14, held | SHIFT)
        hotkey = gesture(binding, mode="hold")
        if held:
            assert hotkey.process(flags(held), ms(0)) is None
        assert hotkey.process(Input.key(f14, True, held), ms(10)) == START
        assert hotkey.process(Input.key(f14, True, held), ms(100)) is None
        assert hotkey.process(Input.key(f14, False, held), ms(1000)) == FINISH


def test_a_held_modifier_only_shortcut_breaks_the_chord_once_after_the_hold_threshold():
    hotkey = gesture()
    for press in (0, 5000):
        assert hotkey.process(flags(ALT), ms(press)) == START
        assert hotkey.chord_break_deadline == ms(press + 300)
        assert not hotkey.take_chord_break(ms(press + 299))
        assert hotkey.take_chord_break(ms(press + 300))
        assert not hotkey.take_chord_break(ms(press + 2000))
        assert hotkey.process(flags(0), ms(press + 3000)) == FINISH
        assert not hotkey.take_chord_break(ms(press + 4000))


def test_short_taps_chords_and_other_bindings_never_break_the_chord():
    later = ms(1000)
    tap = gesture()
    tap.process(flags(ALT), ms(0))
    tap.process(flags(0), ms(200))
    assert not tap.take_chord_break(later)
    for chord, cause in [(Input.key(0x41, True, ALT), "key"), (Input.physical(0x31), "hid-key"),
                         (MOUSE_DOWN, "mouse"), (flags(ALT | SHIFT), "extra-modifier")]:
        hotkey = gesture()
        hotkey.process(flags(ALT), ms(0))
        assert hotkey.process(chord, ms(100)) == discard(cause)
        assert not hotkey.take_chord_break(later), cause
    held_key = gesture()
    held_key.process(flags(ALT), ms(0))
    held_key.process(Input.key(0x41, True, ALT), ms(400))
    assert not held_key.take_chord_break(later)
    keyed = gesture(SHIFT_SPACE)
    assert keyed.process(shift_space(True), ms(0)) == START
    assert not keyed.take_chord_break(later)
    suspended = gesture()
    suspended.process(flags(ALT), ms(0))
    assert suspended.suspend(ms(10)) == CANCEL
    assert not suspended.take_chord_break(later)


def test_locked_and_toggle_captures_break_the_chord_only_for_presses_they_own():
    locked = gesture()
    locked.process(flags(ALT), ms(0))
    locked.process(flags(0), ms(100))
    locked.process(flags(ALT), ms(200))
    locked.process(flags(0), ms(300))
    assert locked.is_locked
    assert not locked.take_chord_break(ms(2000))
    assert locked.process(flags(ALT), ms(3000)) == FINISH
    assert locked.take_chord_break(ms(3000))
    assert not locked.take_chord_break(ms(3050))

    programmatic = gesture()
    assert programmatic.lock()
    programmatic.process(flags(ALT), ms(1000))
    programmatic.process(flags(0), ms(1060))
    assert not programmatic.take_chord_break(ms(1060))

    toggle = gesture(mode="tap")
    toggle.process(flags(ALT), ms(0))
    assert not toggle.take_chord_break(ms(0))
    assert not toggle.take_chord_break(ms(39))
    assert toggle.take_chord_break(ms(40))
    toggle.process(flags(0), ms(80))
    assert toggle.is_locked
    assert not toggle.take_chord_break(ms(1000))
    toggle.process(flags(ALT), ms(2000))
    assert toggle.take_chord_break(ms(2000))

    chord = gesture(mode="tap")
    chord.process(flags(ALT), ms(0))
    assert chord.process(flags(ALT | SHIFT), ms(20)) == discard("extra-modifier")
    assert not chord.take_chord_break(ms(1000))
    assert chord.chord_break_applies(ALT) and not chord.chord_break_applies(ALT | SHIFT)


def test_a_binding_held_at_startup_waits_in_dirty_for_a_release():
    hotkey = Gesture(Configuration(binding=ALT_ONLY), trigger_held=True)
    assert hotkey.state.kind == "dirty"
    assert hotkey.process(flags(ALT), ms(0)) is None
    assert not hotkey.is_recording
    assert hotkey.process(flags(0), ms(500)) is None
    assert hotkey.process(flags(ALT), ms(1000)) == START


def test_a_disabled_tap_cancels_a_recording_and_waits_for_neutral():
    hotkey = gesture()
    hotkey.process(flags(ALT), ms(0))
    assert hotkey.process(TAP_DISABLED, ms(500)) == CANCEL
    assert hotkey.state.kind == "dirty"
    assert hotkey.process(TAP_DISABLED, ms(600)) is None
    assert hotkey.process(flags(0), ms(700)) is None
    assert hotkey.process(flags(ALT), ms(2000)) == START


def test_binding_and_mode_changes_wait_until_the_machine_is_idle():
    hotkey = gesture()
    assert hotkey.process(flags(ALT), ms(0)) == START
    hotkey.apply(Configuration(binding=SHIFT_SPACE, mode="tap"))
    assert hotkey.has_pending_configuration
    assert hotkey.configuration.binding == ALT_ONLY
    assert hotkey.process(flags(0), ms(1000)) == FINISH
    assert not hotkey.has_pending_configuration
    assert hotkey.configuration.binding == SHIFT_SPACE
    assert hotkey.process(flags(ALT), ms(2000)) is None
    assert hotkey.process(flags(0), ms(2100)) is None
    assert hotkey.process(shift_space(True), ms(3000)) == START
    assert hotkey.process(shift_space(False), ms(3100)) is None
    assert hotkey.is_locked


def test_both_sides_must_go_down_within_eighty_milliseconds():
    both = ShortcutBinding(ShortcutModifiers(alt="both"))
    left = ALT | Flags.LEFT_ALT
    both_down = left | Flags.RIGHT_ALT
    together = gesture(both)
    assert together.process(flags(left), ms(0)) is None
    assert together.process(flags(both_down), ms(80)) == START
    apart = gesture(both)
    assert apart.process(flags(left), ms(0)) is None
    assert apart.process(flags(both_down), ms(81)) is None
    assert not apart.is_recording


def test_the_menu_stop_ends_a_lock_without_a_second_finish():
    hotkey = gesture()
    assert hotkey.lock()
    assert hotkey.stop_recording()
    assert not hotkey.is_recording
    assert hotkey.process(flags(ALT), ms(1000)) == START
    assert hotkey.stop_recording()
    assert hotkey.state.kind == "dirty"
    assert hotkey.process(flags(0), ms(1500)) is None
    assert not hotkey.stop_recording()
    assert hotkey.process(flags(ALT), ms(3000)) == START


def test_stale_keys_recover_after_a_neutral_window_and_a_lock_stays_locked():
    hotkey = gesture()
    hotkey.process(flags(ALT), ms(0))
    hotkey.process(flags(0), ms(100))
    hotkey.process(flags(ALT), ms(200))
    hotkey.process(flags(0), ms(260))
    assert hotkey.is_locked
    hotkey.process(flags(Flags.WIN), ms(1000))
    hotkey.process(Input.key(TAB, True, Flags.WIN), ms(1050))
    hotkey.process(flags(0), ms(1100))
    assert hotkey.needs_stale_key_poll
    hotkey.recover_stale_keys(lambda: ms(1200), lambda: 0, lambda _c: False)
    assert hotkey.needs_stale_key_poll
    hotkey.recover_stale_keys(lambda: ms(1300), lambda: 0, lambda _c: False)
    assert not hotkey.needs_stale_key_poll
    assert hotkey.is_locked
    assert hotkey.process(flags(ALT), ms(2000)) == FINISH


def test_default_binding_is_ctrl_win_and_breaks_start():
    hotkey = Gesture()
    ctrl_win = Flags.CONTROL | Flags.LEFT_CONTROL | Flags.WIN | Flags.LEFT_WIN
    assert hotkey.process(flags(Flags.CONTROL | Flags.LEFT_CONTROL), ms(0)) is None
    assert hotkey.process(flags(ctrl_win), ms(30)) == START
    assert hotkey.binding.masks_start_or_menu
    assert hotkey.process(Input.key(0x25, True, ctrl_win), ms(400)) == discard("key")   # Ctrl+Win+Left: desktops
