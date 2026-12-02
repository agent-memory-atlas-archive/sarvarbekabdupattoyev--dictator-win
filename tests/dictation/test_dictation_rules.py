"""Port of DictationPasteTests (restore generations, routes, continuation, keystrokes), DictationTonesTests,
DictationSettingsTests basics."""
import json
import math

import numpy as np
import pytest

from dictator.dictation import l10n, tones
from dictator.dictation.paste_rules import (
    CF_BITMAP,
    CF_DIB,
    CF_LOCALE,
    CF_OEMTEXT,
    CF_TEXT,
    CF_UNICODETEXT,
    CONCEALED_FORMAT,
    PASTE,
    SECURE_FIELD,
    ClipboardChanged,
    ClipboardFormat,
    ClipboardRestore,
    ClipboardSnapshot,
    Continuation,
    KeyboardMove,
    PasteApp,
    PasteCancelled,
    PasteOutcome,
    PreparedClipboard,
    Route,
    commit_prepared,
    complete,
    continued_text,
    keyboard_moved,
    resets_continuation,
    route,
    should_preserve,
    snapshot_for_paste,
    typing_chunks,
    utf16_units,
)
from dictator.dictation.settings import DictationSettings, SettingsDelta, load, save
from dictator.dictation.shortcut import CTRL_WIN, ShortcutBinding, ShortcutModifiers


@pytest.fixture(autouse=True)
def english():
    l10n.set_language("en")
    yield
    l10n.set_language("uz")


def snap(fmt, data, name=""):
    return ClipboardSnapshot((ClipboardFormat(fmt, name, bytes(data)),))


def test_rapid_pastes_keep_the_original_clipboard_for_the_latest_restore():
    restore = ClipboardRestore()
    original = snap(CF_DIB, [1, 2, 3])
    first = restore.register(original, 10, 12)
    second = restore.register(snap(CF_UNICODETEXT, b"first"), 12, 14)
    assert first != second
    assert restore.original == original and restore.last_change_count == 14
    assert restore.take(first, 14) is None
    assert restore.original == original
    assert restore.take(second, 14) == original
    assert restore.original is None and restore.last_change_count is None


def test_a_kept_paste_leaves_nothing_to_restore():
    restore = ClipboardRestore()
    pending = restore.register(snap(CF_UNICODETEXT, b"before"), 10, 12)
    restore.keep()
    assert restore.generation != pending
    assert restore.original is None and restore.last_change_count is None
    now = snap(CF_UNICODETEXT, b"kept dictation")
    restore.register(now, 12, 14)
    assert restore.original == now


def test_a_clipboard_changed_after_the_paste_drops_the_original():
    restore = ClipboardRestore()
    generation = restore.register(snap(CF_DIB, [9]), 3, 4)
    assert restore.take(generation, 5) is None
    assert restore.original is None and restore.last_change_count is None
    nxt = restore.register(snap(CF_DIB, [7]), 5, 6)
    assert restore.take(nxt, 6) == snap(CF_DIB, [7])


def test_a_concealed_snapshot_is_never_kept():
    secret = ClipboardSnapshot((ClipboardFormat(CF_UNICODETEXT, "", "hunter2".encode("utf-16-le")),
                                ClipboardFormat(0xC0FF, CONCEALED_FORMAT, b"")))
    assert secret.is_concealed and secret.restorable is None
    restore = ClipboardRestore()
    generation = restore.register(secret.restorable, 1, 2)
    assert restore.take(generation, 2) is None
    assert not snap(CF_DIB, [1]).is_concealed


def test_synthesized_formats_are_skipped_when_the_authoritative_one_exists():
    present = {CF_UNICODETEXT, CF_TEXT, CF_OEMTEXT, CF_LOCALE}
    assert should_preserve(CF_UNICODETEXT, present)
    assert not should_preserve(CF_TEXT, present)
    assert not should_preserve(CF_OEMTEXT, present)
    assert should_preserve(CF_TEXT, {CF_TEXT})
    assert not should_preserve(CF_BITMAP, {CF_BITMAP, CF_DIB})
    assert should_preserve(CF_DIB, {CF_BITMAP, CF_DIB})


def test_rejected_commit_does_not_write_paste_or_restore():
    steps = []
    with pytest.raises(PasteCancelled):
        commit_prepared(lambda: steps.append("prepare") or "p", lambda: False, lambda p: steps.append("paste"))
    assert steps == ["prepare"]


def test_failed_preparation_does_not_commit_or_write():
    steps = []

    def prepare():
        raise ClipboardChanged()
    with pytest.raises(ClipboardChanged):
        commit_prepared(prepare, lambda: steps.append("commit") or True, lambda p: steps.append("paste"))
    assert steps == []


def test_sequential_pastes_settle_before_the_next_write():
    steps = []
    for _ in range(2):
        complete(lambda: steps.append("post"), lambda: steps.append("restore"), lambda d: steps.append(f"settle {d}"))
    assert steps == ["post", "restore", "settle 100000000"] * 2


def test_a_failed_post_still_schedules_the_restore_without_settling():
    steps = []

    def post():
        raise OSError("SendInput")
    with pytest.raises(OSError):
        complete(post, lambda: steps.append("restore"), lambda _d: steps.append("settle"))
    assert steps == ["restore"]


def test_the_prepared_snapshot_is_used_only_while_the_change_count_matches():
    counts = iter([5, 5])
    prepared = PreparedClipboard(5, snap(CF_UNICODETEXT, b"pre"))
    captured = []
    snapshot, count = snapshot_for_paste(prepared, lambda: next(counts), lambda: captured.append(1) or snap(CF_DIB, [1]))
    assert snapshot == prepared.snapshot and count == 5 and not captured
    counts = iter([6, 6])
    snapshot, count = snapshot_for_paste(prepared, lambda: next(counts), lambda: snap(CF_DIB, [1]))
    assert snapshot == snap(CF_DIB, [1]) and count == 6
    counts = iter([6, 7])
    with pytest.raises(ClipboardChanged):
        snapshot_for_paste(None, lambda: next(counts), lambda: snap(CF_DIB, [1]))


def test_routes_follow_the_press_time_app_and_the_guards():
    notepad = PasteApp(10, "notepad.exe")
    chrome = PasteApp(11, "chrome.exe")
    me = PasteApp(12, "python.exe", is_dictator=True)
    admin = PasteApp(13, "regedit.exe", elevated=True)
    rdp = PasteApp(14, "mstsc.exe")

    def r(mode="continue", press=notepad, front=notepad, secure_at_press=False, secure_now=False, **kw):
        return route(mode, press, front, secure_at_press, secure_now, **kw)
    assert r() == PASTE
    assert r(front=chrome) == PASTE
    assert r(front=me) == Route("reactivate", app=notepad)
    assert r(press=me, front=me) == PASTE
    assert r("copyOnly") == Route("copy", "Copied — press Ctrl+V")
    assert r(secure_at_press=True) == SECURE_FIELD
    assert r(secure_now=True, mode="copyOnly") == SECURE_FIELD
    assert r(front=admin) == Route("copy", l10n.tr("paste.elevated"))
    assert r(front=admin, self_elevated=True) == PASTE
    assert r(front=rdp).kind == "copy"
    assert r(keyboard_moved=KeyboardMove(20, "Telegram")) == Route("copy", "Telegram took the keyboard — copied, press Ctrl+V")
    assert r(app_rules={"notepad.exe": "type"}) == Route("type")
    assert r(app_rules={"notepad.exe": "copy"}).kind == "copy"
    assert resets_continuation(notepad, chrome)
    assert not resets_continuation(notepad, notepad)
    assert PasteOutcome("secureField").user_message == "Password field — not pasted"
    assert keyboard_moved(10, 10, 20) and not keyboard_moved(10, 10, 10) and not keyboard_moved(None, 10, 20)


def test_continuation_joins_only_while_nothing_else_happened():
    c = Continuation(7, "Because if I don't do that,")
    assert Continuation.previous(c, "continue", 7) == "Because if I don't do that,"
    assert Continuation.previous(c, "continue", 8) is None
    assert Continuation.previous(c, "standalone", 7) is None
    assert Continuation.previous(None, "continue", 7) is None
    assert continued_text("And if you see it.", "Because if I don't do that,") == " and if you see it."
    assert continued_text("And if you see it.", None) == "And if you see it."


def test_typing_splits_text_into_twenty_unit_events_without_splitting_surrogate_pairs():
    text = "a" * 19 + "😀" + "b" * 3
    chunks = typing_chunks(text)
    assert [len(c.units) for c in chunks] == [19, 5]
    assert chunks[1].units[:2] == tuple(utf16_units("😀"))
    assert all(len(c.units) <= 20 for c in typing_chunks("x" * 45))


def test_typing_sends_each_line_break_as_one_shift_return():
    kinds = [c.kind for c in typing_chunks("one\r\ntwo\nthree")]
    assert kinds == ["text", "newline", "text", "newline", "text"]
    assert [c.kind for c in typing_chunks("\n")] == ["newline"]


# --- tones ---

DURATIONS = {"start": 116, "stop": 230, "done": 330, "cancel": 225, "error": 280}
PEAKS = {"start": -10.46, "stop": -14.53, "done": -13.34, "cancel": -11.88, "error": -9.46}


def test_tones_have_their_durations_loudness_and_ceiling():
    for name in tones.TONES:
        samples = tones.tones()[name]
        assert samples.size == DURATIONS[name] * 48
        assert tones.max_momentary_loudness(samples) == pytest.approx(tones.LOUDNESS[name], abs=0.1)
        assert tones.max_momentary_loudness(tones.pcm(name) / 32767) == pytest.approx(tones.LOUDNESS[name], abs=0.1)
        peak = 20 * math.log10(float(np.abs(samples).max()))
        assert peak <= -1.5
        assert peak == pytest.approx(PEAKS[name], abs=3)
        assert samples[0] == 0 and samples[-1] == 0


def test_the_meter_reads_a_997_hz_sine_like_bs1770():
    for amplitude in (1.0, 0.1, 0.01):
        sine = amplitude * np.sin(2 * np.pi * 997 * np.arange(48_000) / 48_000)
        assert tones.max_momentary_loudness(sine) == pytest.approx(20 * math.log10(amplitude) - 3.01, abs=0.05)


def test_wav_data_is_16_bit_mono_48khz_and_scales_with_volume():
    data = tones.wav("start")
    assert len(data) == 44 + tones.tones()["start"].size * 2 and data[:4] == b"RIFF"
    full_peak = int(np.abs(tones.pcm("stop").astype(int)).max())
    half_peak = int(np.abs(tones.pcm("stop", 0.5).astype(int)).max())
    assert half_peak == pytest.approx(full_peak / 2, abs=1)
    assert not tones.pcm("done", 0).any()


# --- settings ---

def test_settings_defaults_match_upstream_with_windows_shortcut():
    s = DictationSettings()
    assert (s.enabled, s.mode, s.tap_or_hold, s.engine, s.locale, s.sounds, s.sound_volume, s.hud_position,
            s.restore_clipboard, s.copy_only, s.clean_up, s.mute_other_audio, s.microphone_only_while_dictating,
            s.avoid_bluetooth_microphone) == (False, "holdOrDoubleTap", False, "automatic", None, True, 0.5, "top",
                                              True, False, False, False, True, True)
    assert s.shortcut == CTRL_WIN and s.cancel.key_code == 0x1B
    assert s.types_live and not s.updated(clean_up=True).types_live


def test_settings_decode_leniently_per_key(tmp_path):
    path = tmp_path / "dictation.json"
    path.write_text(json.dumps({"enabled": "yes", "soundVolume": 3, "mode": "tap", "hudPosition": "notch",
                                "shortcut": {"control": True, "option": "right", "keyCode": None},
                                "whisperLanguages": ["uz", 5, "ru"], "future": 1}))
    s = load(path)
    assert s.enabled is False and s.sound_volume == 1.0 and s.mode == "tap" and s.hud_position == "top"
    assert s.shortcut == ShortcutBinding(ShortcutModifiers(control="either", alt="right"))
    assert s.whisper_languages == ["uz", "ru"]
    save(path, s.updated(mute_other_audio=True))
    data = json.loads(path.read_text())
    assert data["muteOtherAudio"] is True and data["shortcut"]["keys"] == "win-vk"
    assert list(data) == sorted(data)
    assert load(path).mute_other_audio
    path.write_text("{broken")
    assert load(path) == DictationSettings()


def test_settings_delta_and_double_tap_needing_a_key():
    old = DictationSettings()
    assert SettingsDelta.between(old, old.updated(mode="tap")).gesture
    assert SettingsDelta.between(old, old.updated(whisper_model="small")).engine
    assert SettingsDelta.between(old, old.updated(hud_position="hidden")).hud_hidden
    assert old.updated(mode="doubleTap").effective_mode == "holdOrDoubleTap"
    keyed = old.updated(mode="doubleTap", shortcut=ShortcutBinding(ShortcutModifiers(control="either"), 0x20, "Space"))
    assert keyed.effective_mode == "doubleTap"
    with pytest.raises(KeyError):
        old.updated(nope=1)
