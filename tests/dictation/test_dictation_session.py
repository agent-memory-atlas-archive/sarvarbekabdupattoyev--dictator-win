"""Port of DictationSessionTests.swift (Apple engine → local "whisper", Whisper-in-VM → "external")."""
from dictator.dictation.audio_core import ClipStats
from dictator.dictation.clock import MS, SECOND
from dictator.dictation.engine_plan import NO_SPEECH, TIMED_OUT, EnginePlan, failed, failure, success
from dictator.dictation.gesture import CANCEL, CANCEL_SHORTCUT, FINISH, START, Gesture, Input, discard
from dictator.dictation.session import (
    CANCELLED,
    DISCARDED,
    EMPTY,
    MICROPHONE_STOPPED,
    PASTED,
    SILENT,
    InsertOutcome,
    SessionMachine,
    SessionOptions,
    SessionOutcome,
)
from dictator.dictation.shortcut import Flags

T0 = 10 * SECOND
LOUD = ClipStats(16_000, -20)
PLAN = EnginePlan("automatic", "whisper", "external")
WH = "whisper"
EX = "external"


def machine(warm=True, plan=None) -> SessionMachine:
    return SessionMachine(SessionOptions(warm=warm, sounds=True), plan or PLAN)


def recorded(session: SessionMachine) -> int:
    session.handle(("gesture", START, T0))
    id = session.capture.id
    session.handle(("timer", "reveal", id, T0 + 40 * MS))
    session.handle(("timer", "intentional", id, T0 + 300 * MS))
    return id


def test_a_cancel_during_the_release_tail_cancels_instead_of_pasting():
    s = machine()
    id = recorded(s)
    s.handle(("gesture", FINISH, T0 + 2 * SECOND))
    assert s.capture.phase == "finishing"
    assert s.handle(("menuCancel", T0 + 2 * SECOND + 20 * MS)) == [("tone", "cancel")]
    assert s.handle(("gesture", CANCEL_SHORTCUT, T0 + 2 * SECOND + 50 * MS)) == []
    assert s.handle(("captured", id, LOUD)) == [("cancelRecognizer", id), ("discardClip", id),
                                                ("indicator", ("cancelled",)), ("report", id, CANCELLED)]
    assert not s.jobs and s.capture is None


def test_a_press_arms_reveals_at_the_grace_and_records_at_the_hold_threshold():
    s = machine()
    assert s.handle(("gesture", START, T0)) == [("snapshotTarget", 1), ("beginClip", 1, T0 - 450 * MS),
                                                ("schedule", "reveal", 1, T0 + 40 * MS),
                                                ("schedule", "intentional", 1, T0 + 300 * MS)]
    assert s.capture.phase == "armed"
    assert s.handle(("timer", "reveal", 1, T0 + 40 * MS)) == [("indicator", ("started",)), ("tone", "start")]
    assert s.handle(("timer", "intentional", 1, T0 + 300 * MS)) == [("beginActivity", 1), ("beginRecognizer", 1, WH)]
    assert s.capture.phase == "recording"


def test_release_finishes_with_the_tail_then_transcribes_and_pastes():
    s = machine()
    id = recorded(s)
    release = T0 + 2 * SECOND
    assert s.handle(("gesture", FINISH, release)) == [("tone", "stop"),
                                                      ("captureTail", id, release + 200 * MS, release + 300 * MS),
                                                      ("endActivity", id)]
    assert s.capture.phase == "finishing"
    assert s.handle(("captured", id, LOUD)) == [("indicator", ("submitted", id)), ("finishRecognizer", id)]
    assert s.capture is None
    assert s.jobs[0].phase == "transcribing"
    assert s.handle(("recognized", id, WH, success("  Hello world.  "))) == [("releaseClip", id),
                                                                           ("insert", id, "Hello world.")]
    assert s.jobs[0].phase == "inserting"
    assert s.handle(("inserted", id, PASTED, release + 2500 * MS)) == [
        ("indicator", ("jobCompleted", id)), ("tone", "done"), ("report", id, SessionOutcome("inserted", PASTED))]
    assert s.is_idle


def test_the_done_tone_needs_two_seconds_after_the_stop_tone():
    s = machine()
    id = recorded(s)
    release = T0 + SECOND
    s.handle(("gesture", FINISH, release))
    s.handle(("captured", id, LOUD))
    s.handle(("recognized", id, WH, success("Hi")))
    effects = s.handle(("inserted", id, PASTED, release + 1999 * MS))
    assert ("tone", "done") not in effects
    assert ("indicator", ("jobCompleted", id)) in effects


def test_a_release_before_the_hold_threshold_discards_quietly():
    s = machine()
    s.handle(("gesture", START, T0))
    assert s.handle(("gesture", FINISH, T0 + 299 * MS)) == [("discardClip", 1), ("indicator", ("discarded",)),
                                                            ("report", 1, DISCARDED)]
    assert s.capture is None
    assert s.handle(("timer", "reveal", 1, T0 + 40 * MS)) == []
    assert s.handle(("timer", "intentional", 1, T0 + 300 * MS)) == []


def test_a_release_after_the_tone_retracts_it():
    s = machine()
    s.handle(("gesture", START, T0))
    s.handle(("timer", "reveal", 1, T0 + 40 * MS))
    effects = s.handle(("gesture", FINISH, T0 + 120 * MS))
    assert effects[0] == ("retractStartTone",)
    assert ("indicator", ("discarded",)) in effects
    assert ("tone", "stop") not in effects


def test_a_release_at_the_threshold_keeps_the_clip_before_the_timer_fires():
    s = machine()
    s.handle(("gesture", START, T0))
    effects = s.handle(("gesture", FINISH, T0 + 300 * MS))
    assert ("beginRecognizer", 1, WH) in effects
    assert ("tone", "stop") in effects
    assert s.capture.phase == "finishing"


def test_a_chord_discards_without_a_stop_tone():
    s = machine()
    s.handle(("gesture", START, T0))
    assert s.handle(("gesture", discard("key"), T0 + 20 * MS)) == [("discardClip", 1), ("indicator", ("discarded",)),
                                                                   ("report", 1, DISCARDED)]
    held = machine()
    id = recorded(held)
    assert held.handle(("gesture", discard("key"), T0 + 900 * MS)) == [
        ("retractStartTone",), ("cancelRecognizer", id), ("discardClip", id), ("endActivity", id),
        ("indicator", ("discarded",)), ("report", id, DISCARDED)]


def test_cancel_paths_play_the_cancel_tone_only_for_the_shortcut_and_the_menu():
    for event, tone in [(("gesture", CANCEL, T0 + 800 * MS), False), (("gesture", CANCEL_SHORTCUT, T0 + 800 * MS), True),
                        (("menuCancel", T0 + 800 * MS), True)]:
        s = machine()
        id = recorded(s)
        effects = s.handle(event)
        assert (("tone", "cancel") in effects) == tone, event
        assert ("indicator", ("cancelled",)) in effects
        assert ("cancelRecognizer", id) in effects
        assert ("endActivity", id) in effects
        assert ("tone", "stop") not in effects
        assert s.capture is None


def test_a_locked_recording_finishes_on_the_next_press():
    s = machine()
    s.handle(("gesture", START, T0))
    s.handle(("timer", "reveal", 1, T0 + 40 * MS))
    s.handle(("timer", "intentional", 1, T0 + 300 * MS))
    assert s.capture.phase == "recording"
    press = T0 + 5 * SECOND
    assert ("captureTail", 1, press + 200 * MS, press + 300 * MS) in s.handle(("gesture", FINISH, press))


def test_menu_start_is_intentional_at_once_and_converges_with_the_gesture_start():
    menu_first = machine()
    assert menu_first.handle(("menuStart", T0)) == [("snapshotTarget", 1), ("beginClip", 1, T0 - 450 * MS),
                                                    ("beginActivity", 1), ("indicator", ("started",)),
                                                    ("tone", "start"), ("beginRecognizer", 1, WH)]
    assert menu_first.handle(("gesture", START, T0 + MS)) == []
    assert menu_first.capture.phase == "recording"
    gesture_first = machine()
    gesture_first.handle(("gesture", START, T0))
    assert ("beginRecognizer", 1, WH) in gesture_first.handle(("menuStart", T0 + MS))
    assert gesture_first.capture.phase == "recording"
    assert gesture_first.handle(("menuStop", T0 + 100 * MS))[0] == ("tone", "stop")


def test_a_cold_microphone_opens_only_once_the_shortcut_is_held_and_tones_when_audio_flows():
    s = machine(warm=False)
    start = s.handle(("gesture", START, T0))
    assert ("openMicrophone", 1) not in start
    assert start[:2] == [("snapshotTarget", 1), ("beginClip", 1, T0 - 450 * MS)]
    assert s.handle(("timer", "reveal", 1, T0 + 40 * MS)) == [("indicator", ("started",))]
    assert s.handle(("timer", "intentional", 1, T0 + 300 * MS)) == [("openMicrophone", 1), ("beginActivity", 1),
                                                                   ("beginRecognizer", 1, WH)]
    assert s.handle(("audioOpened", 1, T0 + 400 * MS)) == [("tone", "start")]
    assert s.handle(("timer", "intentional", 1, T0 + 600 * MS)) == []


def test_a_cold_microphone_stays_closed_for_a_short_tap_or_a_chord():
    tap = machine(warm=False)
    tap.handle(("gesture", START, T0))
    released = tap.handle(("gesture", FINISH, T0 + 120 * MS))
    assert ("openMicrophone", 1) not in released
    assert ("indicator", ("discarded",)) in released
    assert tap.capture is None
    held = machine(warm=False)
    held.handle(("gesture", START, T0))
    assert ("openMicrophone", 1) not in held.handle(("gesture", FINISH, T0 + 320 * MS))


def test_a_double_tap_or_menu_start_opens_a_cold_microphone_at_once():
    s = machine(warm=False)
    assert ("openMicrophone", 1) in s.handle(("menuStart", T0))
    assert s.capture.phase == "recording"


def test_a_cold_microphone_that_is_not_ready_at_release_discards():
    s = machine(warm=False)
    s.handle(("gesture", START, T0))
    s.handle(("timer", "intentional", 1, T0 + 300 * MS))
    effects = s.handle(("gesture", FINISH, T0 + 500 * MS))
    assert ("indicator", ("discarded",)) in effects
    assert ("closeMicrophone",) in effects
    assert ("tone", "stop") not in effects


def test_a_cold_microphone_that_fails_to_open_is_retried_once():
    s = machine(warm=False)
    s.handle(("gesture", START, T0))
    s.handle(("timer", "intentional", 1, T0 + 300 * MS))
    assert s.handle(("audioFailed", 1, "")) == [("openMicrophone", 1)]
    second = s.handle(("audioFailed", 1, ""))
    assert ("indicator", ("failed",)) in second
    assert ("tone", "error") in second
    assert ("report", 1, SessionOutcome("failed", message=MICROPHONE_STOPPED)) in second
    assert s.capture is None


def test_a_silent_clip_is_discarded_quietly_after_the_tail():
    s = machine()
    id = recorded(s)
    s.handle(("gesture", FINISH, T0 + SECOND))
    assert s.handle(("captured", id, ClipStats(16_000, -50.5))) == [
        ("cancelRecognizer", id), ("discardClip", id), ("indicator", ("discarded",)), ("report", id, SILENT)]
    assert s.is_idle
    edge = machine()
    eid = recorded(edge)
    edge.handle(("gesture", FINISH, T0 + SECOND))
    assert edge.handle(("captured", eid, ClipStats(16_000, -50)))[0] == ("indicator", ("submitted", eid))


def test_an_empty_transcript_completes_without_paste_or_tone():
    s = SessionMachine(plan=EnginePlan("whisper", "whisper"))
    id = recorded(s)
    s.handle(("gesture", FINISH, T0 + SECOND))
    s.handle(("captured", id, LOUD))
    assert s.handle(("recognized", id, WH, success("   "))) == [("releaseClip", id), ("indicator", ("jobCompleted", id)),
                                                               ("report", id, EMPTY)]
    assert s.is_idle


def test_an_empty_transcript_of_a_loud_clip_retries_on_the_backup_once_in_automatic():
    s = machine()
    id = recorded(s)
    s.handle(("gesture", FINISH, T0 + SECOND))
    s.handle(("captured", id, ClipStats(16_000, -40)))
    assert s.handle(("recognized", id, WH, success(""))) == [("rerun", id, EX)]
    assert s.handle(("recognized", id, WH, success("late"))) == []
    assert s.handle(("recognized", id, EX, success(""))) == [("releaseClip", id), ("indicator", ("jobCompleted", id)),
                                                            ("report", id, EMPTY)]
    quiet = machine()
    qid = recorded(quiet)
    quiet.handle(("gesture", FINISH, T0 + SECOND))
    quiet.handle(("captured", qid, ClipStats(16_000, -40.5)))
    assert quiet.handle(("recognized", qid, WH, failure(NO_SPEECH)))[-1] == ("report", qid, EMPTY)


def test_an_engine_failure_falls_back_then_fails_with_the_failure_hud():
    s = machine()
    id = recorded(s)
    s.handle(("gesture", FINISH, T0 + SECOND))
    s.handle(("captured", id, LOUD))
    assert s.handle(("recognized", id, WH, failure(failed("model")))) == [("rerun", id, EX)]
    assert s.handle(("recognized", id, EX, failure(failed("The agent isn't running.")))) == [
        ("releaseClip", id), ("tone", "error"), ("indicator", ("jobFailed", id)),
        ("report", id, SessionOutcome("failed", message="The agent isn't running."))]
    only = SessionMachine(plan=EnginePlan("whisper", "whisper"))
    oid = recorded(only)
    only.handle(("gesture", FINISH, T0 + SECOND))
    only.handle(("captured", oid, LOUD))
    assert ("indicator", ("jobFailed", oid)) in only.handle(("recognized", oid, WH, failure(TIMED_OUT)))


def test_no_usable_engine_fails_at_the_intentional_point():
    s = SessionMachine(plan=EnginePlan("whisper", unavailable_reason=EnginePlan.WHISPER_UNAVAILABLE))
    fail = [("indicator", ("failed",)), ("tone", "error"), ("unavailable", EnginePlan.WHISPER_UNAVAILABLE),
            ("releaseGesture",)]
    assert s.handle(("gesture", START, T0)) == [("schedule", "intentional", 1, T0 + 300 * MS)]
    assert s.handle(("timer", "intentional", 1, T0 + 300 * MS)) == fail
    assert s.capture is None
    assert s.handle(("gesture", FINISH, T0 + SECOND)) == []
    assert s.handle(("gesture", START, T0 + 2 * SECOND)) == [("schedule", "intentional", 2, T0 + 2300 * MS)]
    assert s.handle(("gesture", FINISH, T0 + 2400 * MS)) == fail
    assert s.handle(("timer", "intentional", 2, T0 + 2300 * MS)) == []
    assert s.handle(("menuStart", T0 + 3 * SECOND)) == fail


def test_a_press_during_the_tail_starts_after_that_clip_finishes():
    s = machine()
    first = recorded(s)
    release = T0 + SECOND
    s.handle(("gesture", FINISH, release))
    assert s.handle(("gesture", START, release + 100 * MS)) == []
    assert s.handle(("gesture", FINISH, release + 150 * MS)) == []
    assert len(s.deferred) == 2
    effects = s.handle(("captured", first, LOUD))
    assert effects[:2] == [("indicator", ("submitted", first)), ("finishRecognizer", first)]
    assert ("snapshotTarget", 2) not in effects
    assert ("beginClip", 2, release + 100 * MS - 450 * MS) in effects
    assert ("indicator", ("discarded",)) in effects
    assert s.capture is None and not s.deferred


def test_a_press_while_transcribing_starts_a_new_session_and_pastes_keep_submission_order():
    s = machine()
    first = recorded(s)
    s.handle(("gesture", FINISH, T0 + SECOND))
    s.handle(("captured", first, LOUD))
    second = T0 + 3 * SECOND
    start = s.handle(("gesture", START, second))
    assert ("snapshotTarget", 2) not in start
    assert ("beginClip", 2, second - 450 * MS) in start
    s.handle(("timer", "intentional", 2, second + 300 * MS))
    s.handle(("gesture", FINISH, second + SECOND))
    s.handle(("captured", 2, LOUD))
    assert s.handle(("recognized", 2, WH, success("second"))) == []
    assert s.handle(("recognized", first, WH, success("first"))) == [
        ("releaseClip", first), ("insert", first, "first"), ("releaseClip", 2), ("insert", 2, "second")]
    assert [j.phase for j in s.jobs] == ["inserting", "inserting"]


def test_a_failed_paste_shows_the_failure_hud():
    s = machine()
    id = recorded(s)
    s.handle(("gesture", FINISH, T0 + SECOND))
    s.handle(("captured", id, LOUD))
    s.handle(("recognized", id, WH, success("text")))
    bad = InsertOutcome("failed", "clipboard")
    assert s.handle(("inserted", id, bad, T0 + 4 * SECOND)) == [
        ("tone", "error"), ("indicator", ("jobFailed", id)), ("report", id, SessionOutcome("inserted", bad))]
    copied = machine()
    cid = recorded(copied)
    copied.handle(("gesture", FINISH, T0 + SECOND))
    copied.handle(("captured", cid, LOUD))
    copied.handle(("recognized", cid, WH, success("text")))
    assert copied.handle(("inserted", cid, InsertOutcome("copied"), T0 + 1500 * MS))[0] == ("indicator", ("jobCompleted", cid))


def test_sounds_off_plays_no_tones():
    s = SessionMachine(SessionOptions(warm=True, sounds=False), PLAN)
    effects = s.handle(("gesture", START, T0))
    effects += s.handle(("timer", "reveal", 1, T0 + 40 * MS))
    effects += s.handle(("timer", "intentional", 1, T0 + 300 * MS))
    effects += s.handle(("gesture", FINISH, T0 + SECOND))
    effects += s.handle(("captured", 1, LOUD))
    effects += s.handle(("recognized", 1, WH, success("x")))
    effects += s.handle(("inserted", 1, PASTED, T0 + 9 * SECOND))
    assert not any(e[0] in ("tone", "retractStartTone") for e in effects)


def test_the_gesture_machine_drives_the_session_through_a_hold_and_a_double_tap_lock():
    from dictator.dictation.gesture import Configuration
    from dictator.dictation.shortcut import ShortcutBinding, ShortcutModifiers
    gesture = Gesture(Configuration(binding=ShortcutBinding(ShortcutModifiers(alt="either"))))
    s = machine()
    alt = Flags.ALT | Flags.LEFT_ALT

    def feed(inp, at):
        action = gesture.process(inp, at)
        if action:
            s.handle(("gesture", action, at))
    feed(Input.flags_(alt), T0)
    s.handle(("timer", "intentional", 1, T0 + 300 * MS))
    feed(Input.flags_(0), T0 + SECOND)
    assert s.capture.phase == "finishing"
    s.handle(("captured", 1, LOUD))
    tap = T0 + 3 * SECOND
    feed(Input.flags_(alt), tap)
    feed(Input.flags_(0), tap + 80 * MS)
    assert s.capture is None
    feed(Input.flags_(alt), tap + 200 * MS)
    feed(Input.flags_(0), tap + 260 * MS)
    assert gesture.is_locked
    assert s.capture.phase == "armed"
    s.handle(("timer", "intentional", 3, tap + 500 * MS))
    assert s.capture.phase == "recording"
    feed(Input.flags_(alt), tap + 4 * SECOND)
    assert s.capture.phase == "finishing"
    assert s.capture.finished_at == tap + 4 * SECOND
