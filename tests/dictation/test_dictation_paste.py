"""Paste rules end to end with a fake platform: password fields, clipboard restore after 500 ms only if
unchanged, waiting for modifiers, continuation joining, copy routes."""
import pytest

from dictator.dictation import l10n
from dictator.dictation.paste import PasteOptions, Paster, Target
from dictator.dictation.paste_rules import (
    CF_UNICODETEXT,
    CONCEALED_FORMAT,
    RESTORE_DELAY,
    ClipboardFormat,
    ClipboardSnapshot,
    PasteApp,
)

NOTEPAD = PasteApp(100, "notepad.exe", hwnd=1)
CHROME = PasteApp(200, "chrome.exe", hwnd=2)
ADMIN = PasteApp(300, "regedit.exe", hwnd=3, elevated=True)


def text_snapshot(text):
    return ClipboardSnapshot((ClipboardFormat(CF_UNICODETEXT, "", text.encode("utf-16-le")),))


class FakePlatform:
    def __init__(self, target=None):
        self.current = target or Target(NOTEPAD, 11, 100)
        self.revision = 1
        self.clipboard = text_snapshot("user data")
        self.seq = 10
        self.events = []
        self.timers = []
        self.modifiers_released = True
        self.risky = False
        self.before_caret = None

    # PastePlatform
    def target(self):
        return self.current

    def self_elevated(self):
        return False

    def input_revision(self):
        return self.revision

    def wait_for_modifier_release(self):
        self.events.append("wait-modifiers")
        return self.modifiers_released

    def risky_modifiers_held(self):
        return self.risky

    def clipboard_sequence(self):
        return self.seq

    def capture_clipboard(self):
        return self.clipboard

    def write_clipboard(self, text, transient):
        self.seq += 1
        self.clipboard = text_snapshot(text)
        self.events.append(("write", text, transient))
        return self.seq

    def restore_clipboard(self, snapshot):
        self.seq += 1
        self.clipboard = snapshot
        self.events.append("restore")

    def press_paste(self, app):
        self.events.append(("ctrl+v", app.exe if app else None))

    def type_text(self, text):
        self.events.append(("type", text))

    def preceding_text(self):
        return self.before_caret

    def reactivate(self, app):
        self.events.append(("activate", app.exe))
        self.current = Target(app, 11, app.pid)
        return True

    def sleep(self, ns):
        self.events.append(("sleep", ns))

    def schedule(self, delay, fn):
        self.timers.append((delay, fn))

    def user_copy(self, text):
        self.seq += 1
        self.clipboard = text_snapshot(text)


@pytest.fixture(autouse=True)
def english():
    l10n.set_language("en")
    yield
    l10n.set_language("uz")


def paster(platform, **options):
    return Paster(platform, lambda: PasteOptions(**options))


def test_paste_writes_presses_ctrl_v_and_restores_after_500_ms():
    fake = FakePlatform()
    p = paster(fake)
    p.snapshot()
    out = p.insert_now("Salom dunyo.")
    assert out.kind == "pasted"
    assert fake.events[:3] == ["wait-modifiers", ("write", "Salom dunyo.", True), ("ctrl+v", "notepad.exe")]
    assert fake.events[3] == ("sleep", 100_000_000)
    assert [d for d, _ in fake.timers] == [RESTORE_DELAY]
    fake.timers[0][1]()
    assert fake.events[-1] == "restore"
    assert fake.clipboard == text_snapshot("user data")


def test_restore_is_skipped_when_the_user_copied_something_meanwhile():
    fake = FakePlatform()
    p = paster(fake)
    p.snapshot()
    p.insert_now("one two")
    fake.user_copy("the user's newer copy")
    fake.timers[0][1]()
    assert "restore" not in fake.events
    assert fake.clipboard == text_snapshot("the user's newer copy")


def test_rapid_pastes_restore_the_original_clipboard_once():
    fake = FakePlatform()
    p = paster(fake)
    p.snapshot()
    p.insert_now("first.")
    p.insert_now("second.")
    first, second = fake.timers
    first[1]()
    assert "restore" not in fake.events
    second[1]()
    assert fake.events.count("restore") == 1
    assert fake.clipboard == text_snapshot("user data")


def test_restore_clipboard_off_leaves_the_text():
    fake = FakePlatform()
    p = paster(fake, restore_clipboard=False)
    p.snapshot()
    p.insert_now("keep me")
    assert ("write", "keep me", False) in fake.events
    assert not fake.timers


def test_a_concealed_clipboard_is_never_restored():
    fake = FakePlatform()
    fake.clipboard = ClipboardSnapshot((ClipboardFormat(CF_UNICODETEXT, "", b"s\x00"),
                                        ClipboardFormat(0xC123, CONCEALED_FORMAT, b"")))
    p = paster(fake)
    p.snapshot()
    p.insert_now("text")
    fake.timers[0][1]()
    assert "restore" not in fake.events


def test_password_fields_are_never_pasted_or_copied():
    for press_secure, now_secure in [(True, False), (False, True)]:
        fake = FakePlatform(Target(NOTEPAD, 11, 100, secure=press_secure))
        p = paster(fake)
        p.snapshot()
        fake.current = Target(NOTEPAD, 11, 100, secure=now_secure)
        out = p.insert_now("hunter2")
        assert out.kind == "secureField"
        assert out.user_message == "Password field — not pasted"
        assert not any(isinstance(e, tuple) and e[0] in ("write", "ctrl+v", "type") for e in fake.events)


def test_copy_only_and_keyboard_moved_copy_with_a_message():
    fake = FakePlatform()
    out = paster(fake, copy_only=True).insert_now("x y")
    assert out.kind == "copied" and out.user_message == "Copied — press Ctrl+V"
    assert ("write", "x y", False) in fake.events and not fake.timers
    fake = FakePlatform()
    p = paster(fake)
    p.snapshot()
    fake.current = Target(CHROME, 22, 200)
    out = p.insert_now("hello")
    assert out.kind == "copied" and out.user_message == "Chrome took the keyboard — copied, press Ctrl+V"


def test_an_elevated_window_gets_a_copy_with_a_clear_message():
    fake = FakePlatform(Target(ADMIN, 33, 300))
    p = paster(fake)
    p.snapshot()
    out = p.insert_now("text")
    assert out.kind == "copied" and "administrator" in out.user_message


def test_modifiers_still_held_after_350_ms_copy_instead_of_ctrl_alt_v():
    fake = FakePlatform()
    fake.modifiers_released, fake.risky = False, True
    out = paster(fake).insert_now("text")
    assert out.kind == "copied"
    assert not any(e == ("ctrl+v", "notepad.exe") for e in fake.events)
    fake = FakePlatform()
    fake.modifiers_released, fake.risky = False, False          # only Shift/Ctrl: still paste
    assert paster(fake).insert_now("text").kind == "pasted"


def test_consecutive_dictations_join_while_nothing_else_happened():
    fake = FakePlatform()
    p = paster(fake)
    p.snapshot()
    p.insert_now("Because if I don't do that,")
    out = p.insert_now("And if you see it.")
    assert out.kind == "pasted"
    assert ("write", " and if you see it.", True) in fake.events
    fake.revision += 1                                   # the user typed or clicked
    fake.before_caret = "it."
    p.insert_now("next one")
    assert ("write", " Next one", True) in fake.events


def test_preceding_text_joins_the_first_dictation():
    fake = FakePlatform()
    fake.before_caret = "lo,"
    p = paster(fake)
    p.snapshot()
    p.insert_now("And then")
    assert ("write", " and then", True) in fake.events


def test_type_rule_types_instead_of_pasting():
    fake = FakePlatform()
    out = paster(fake, app_rules={"notepad.exe": "type"}).insert_now("typed text")
    assert out.kind == "typed" and ("type", "typed text") in fake.events


def test_insert_reports_through_the_callback_on_the_paste_thread():
    import threading
    fake = FakePlatform()
    notices, results = [], []
    finished = threading.Event()
    p = Paster(fake, lambda: PasteOptions(copy_only=True), notice=notices.append)
    p.insert("abc", lambda outcome, at: (results.append(outcome), finished.set()))
    assert finished.wait(5)
    assert results[0].kind == "copied" and notices == ["Copied — press Ctrl+V"]
    p.close()


# --- review fixes: the focus is checked again right before the keystrokes; an unanswered probe means copy ---------

class MovingPlatform(FakePlatform):
    """The focus changes after the route was chosen: `moves` is what target() answers from the given call on."""

    def __init__(self, target=None, *, after=2, moved=None):
        super().__init__(target)
        self.calls, self.after, self.moved = 0, after, moved

    def target(self):
        self.calls += 1
        return self.moved if self.calls > self.after else self.current


def keystrokes(fake):
    return [e for e in fake.events if isinstance(e, tuple) and e[0] in ("ctrl+v", "type")]


@pytest.mark.parametrize("moved", [
    Target(CHROME, 22, 200),                                   # another window came to the front
    Target(NOTEPAD, 12, 100),                                  # same app, another child window has the focus
    Target(NOTEPAD, 11, 100, element_id=(42, 7)),              # same window, another element (a search box)
    Target(NOTEPAD, 11, 100, secure=True),                     # the focus moved into a password field
    Target(NOTEPAD, 11, 100, unknown=True),                    # UI Automation stopped answering
])
def test_a_focus_change_right_before_the_paste_copies_instead(moved):
    fake = MovingPlatform(after=2, moved=moved)                 # 1: press, 2: route; 3: just before Ctrl+V
    p = paster(fake)
    p.snapshot()
    out = p.insert_now("meet at noon")
    assert out.kind == "copied" and out.user_message == "The focus moved — copied, press Ctrl+V"
    assert keystrokes(fake) == [] and fake.events[-1] == ("write", "meet at noon", False)
    assert not fake.timers                                     # the clipboard isn't put back over the text


def test_a_focus_change_right_before_typing_copies_instead():
    fake = MovingPlatform(after=2, moved=Target(CHROME, 22, 200))
    p = paster(fake, app_rules={"notepad.exe": "type"})
    p.snapshot()
    assert p.insert_now("typed text").kind == "copied" and keystrokes(fake) == []


def test_an_unchanged_focus_still_pastes():
    fake = MovingPlatform(after=99)
    p = paster(fake)
    p.snapshot()
    assert p.insert_now("hello").kind == "pasted" and fake.calls == 3


@pytest.mark.parametrize("when", ["press", "paste"])
def test_an_unanswered_focus_probe_copies_and_never_presses(when):
    unknown = Target(NOTEPAD, 11, 100, unknown=True)
    fake = FakePlatform(unknown if when == "press" else None)
    p = paster(fake)
    p.snapshot()
    fake.current = Target(NOTEPAD, 11, 100) if when == "press" else unknown
    out = p.insert_now("maybe a password")
    assert out.kind == "copied" and out.user_message == "The focused app didn't answer — copied, press Ctrl+V"
    assert keystrokes(fake) == []


def test_a_failing_focus_read_counts_as_unknown():
    class Broken(FakePlatform):
        def target(self):
            raise OSError("access denied")
    fake = Broken()
    out = paster(fake).insert_now("text")
    assert out.kind == "copied" and keystrokes(fake) == []


def test_reactivating_the_press_window_pastes_only_if_it_really_came_back():
    dictator = PasteApp(999, "dictator.exe", hwnd=9, is_dictator=True)
    fake = FakePlatform()
    p = paster(fake)
    p.snapshot()                                               # pressed in Notepad
    fake.current = Target(dictator, 99, 999)                   # Dictator's window is in front at paste time
    assert p.insert_now("back to notepad").kind == "pasted"
    assert ("activate", "notepad.exe") in fake.events and ("ctrl+v", "notepad.exe") in fake.events

    class WrongWindow(FakePlatform):
        def reactivate(self, app):
            self.events.append(("activate", app.exe))
            self.current = Target(CHROME, 22, 200)             # something else took the front instead
            return True
    fake = WrongWindow()
    p = paster(fake)
    p.snapshot()
    fake.current = Target(dictator, 99, 999)
    out = p.insert_now("back to notepad")
    assert out.kind == "copied" and keystrokes(fake) == []


def test_focus_messages_have_three_languages():
    for key in ("paste.focusChanged", "paste.focusUnknown"):
        assert set(l10n.STRINGS[key]) >= {"uz", "en", "ru"}
