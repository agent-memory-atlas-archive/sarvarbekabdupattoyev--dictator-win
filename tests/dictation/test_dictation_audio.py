"""Port of DictationAudioTests / DictationVoicedTests (levels, meter, ring, clip recorder, WAV, resampling)."""
import struct

import numpy as np
import pytest

from dictator.dictation.audio_core import (
    AudioRing,
    Clip,
    ClipRecorder,
    Levels,
    Meter,
    StreamResampler,
    read_wav,
    wav_bytes,
)
from dictator.dictation.clock import MS, SECOND, saturating
from dictator.dictation.engine_plan import NO_SPEECH, EnginePlan, Fallback, failed, failure, success
from dictator.dictation.session import SessionTiming


def tone(amplitude, count, frequency=220.0, rate=16_000.0):
    return (amplitude * np.sin(2 * np.pi * frequency * np.arange(count) / rate)).astype(np.float32)


def zeros(n):
    return np.zeros(n, dtype=np.float32)


def full(n, v):
    return np.full(n, v, dtype=np.float32)


def test_the_silence_gate_matches_the_vectors():
    gate = SessionTiming().silence_threshold
    assert Levels.loudest_window_dbfs(zeros(16_000)) < gate
    assert Levels.loudest_window_dbfs(zeros(0)) < gate
    assert Levels.loudest_window_dbfs(tone(0.0007, 16_000)) < gate
    assert Levels.loudest_window_dbfs(full(16_000, 0.2)) < gate
    quiet = np.concatenate([zeros(8000), tone(0.01, 1600), zeros(6400)])
    assert Levels.loudest_window_dbfs(quiet) >= gate
    assert Levels.loudest_window_dbfs(quiet) == pytest.approx(-43, abs=0.5)
    assert Levels.loudest_window_dbfs(tone(0.1, 16_000)) >= gate


def test_the_gate_ignores_the_tail():
    clip = Clip(1, 0, np.concatenate([zeros(8000), tone(0.5, 3200)]), 3200)
    assert clip.stats.loudest_dbfs < -50
    assert clip.stats.samples == 11_200


def test_the_meter_splits_ten_millisecond_blocks_and_goes_stale():
    blocks = Levels.blocks(np.concatenate([full(1600, 0.5), zeros(80)]))
    assert len(blocks) == 11
    assert blocks[0][0] == pytest.approx(0.5, abs=1e-6)
    assert blocks[10][1] == 0
    meter = Meter()
    meter.ingest(tone(0.5, 1600), 1000 * MS)
    assert meter.reading(1250 * MS) is not None
    assert meter.reading(1251 * MS) is None
    assert meter.reading(1100 * MS).peak_dbfs == pytest.approx(-6.02, abs=0.1)


def test_the_ring_keeps_ten_seconds_and_the_pre_roll_starts_at_most_450_ms_early():
    ring = AudioRing()
    base = 100 * SECOND
    for index in range(1200):
        ring.append(full(160, float(index)), base + index * 10 * MS)
    assert ring.count == AudioRing.DEFAULT_CAPACITY
    assert ring.start_time == base + 2 * SECOND
    press = base + 11 * SECOND
    start, samples = ring.samples(press - 450 * MS)
    assert start == press - 450 * MS
    assert samples.size == 16_000 + 450 * 16
    assert samples[0] == 1055
    young = AudioRing()
    young.append(tone(0.1, 1600), base)
    early_start, early = young.samples(base + 50 * MS - 450 * MS)
    assert early_start == base and early.size == 1600


def test_gaps_up_to_two_seconds_are_filled_with_silence_and_longer_ones_fail():
    recorder = ClipRecorder()
    base = SECOND
    recorder.ingest(full(1600, 0.5), base)
    assert recorder.begin(7, base).size == 1600
    filled = recorder.ingest(full(160, 0.5), base + 350 * MS)
    assert len(filled) == 1 and filled[0].kind == "samples"
    np.testing.assert_array_equal(filled[0].samples, np.concatenate([zeros(4000), full(160, 0.5)]))
    dropout = recorder.ingest(full(160, 0.5), base + 360 * MS + 1900 * MS)
    assert dropout[0].samples.size == 30_400 + 160
    assert recorder.active_ids == [7]
    failed_events = recorder.ingest(full(160, 0.5), base + 2270 * MS + 2001 * MS)
    assert [(e.kind, e.id) for e in failed_events] == [("failed", 7)]
    assert recorder.active_ids == []
    assert recorder.ring.count == 160


def test_repeated_dropouts_while_recording_keep_the_clip_and_its_length():
    recorder = ClipRecorder()
    base = 3 * SECOND
    recorder.ingest(full(1600, 0.2), base)
    recorder.begin(1, base)
    at = base + 100 * MS
    for _ in range(5):
        at += 600 * MS
        events = recorder.ingest(full(1600, 0.2), at)
        assert not any(e.kind == "failed" for e in events)
        at += 100 * MS
    assert recorder.samples(1).size == 1600 + 5 * (600 * 16 + 1600)
    release = at
    assert recorder.finish(1, release, release + 200 * MS, release + 300 * MS) is None
    last = recorder.ingest(full(3200, 0.2), release)[-1]
    assert last.kind == "finished"
    assert last.clip.samples.size == saturating(release + 200 * MS, base) // MS * 16
    assert last.clip.tail_samples == 200 * 16


def test_a_clip_runs_through_the_tail_and_knows_how_much_of_it_is_tail():
    recorder = ClipRecorder()
    base = SECOND
    recorder.ingest(full(16_000, 0.1), base)
    press = base + 900 * MS
    assert recorder.begin(1, press - 450 * MS).size == 550 * 16
    release = base + SECOND + 500 * MS
    recorder.ingest(full(8000, 0.1), base + SECOND)
    assert recorder.finish(1, release, release + 200 * MS, release + 300 * MS) is None
    events = recorder.ingest(full(4800, 0.2), release)
    clip = events[-1].clip
    assert clip.start == press - 450 * MS
    assert clip.samples.size == 1250 * 16
    assert clip.tail_samples == 200 * 16
    assert recorder.active_ids == []


def test_a_cold_clip_starts_at_the_first_buffer():
    recorder = ClipRecorder()
    first = 5 * SECOND
    assert recorder.begin(1, first - 450 * MS).size == 0
    recorder.ingest(full(160, 0.3), first)
    event = recorder.finish(1, first + 5 * MS, first + 10 * MS, first + 110 * MS)
    assert event.kind == "finished"
    assert event.clip.start == first
    assert event.clip.samples.size == 160
    assert event.clip.tail_samples == 80


def test_a_tail_that_never_arrives_expires_at_the_deadline():
    recorder = ClipRecorder()
    recorder.ingest(full(1600, 0.1), SECOND)
    recorder.begin(2, SECOND)
    release = SECOND + 100 * MS
    assert recorder.finish(2, release, release + 200 * MS, release + 300 * MS) is None
    assert recorder.expire(release + 299 * MS) == []
    clip = recorder.expire(release + 300 * MS)[0].clip
    assert clip.samples.size == 1600 and clip.tail_samples == 0


def test_a_wav_header_is_44_bytes_of_16_khz_mono_pcm16():
    data = wav_bytes([0, 1, -1, 0.5])
    assert len(data) == 44 + 8
    assert data[:4] == b"RIFF" and struct.unpack("<I", data[4:8])[0] == 44
    assert data[8:16] == b"WAVEfmt "
    assert struct.unpack("<IHHIIHH", data[16:36]) == (16, 1, 1, 16_000, 32_000, 2, 16)
    assert data[36:40] == b"data" and struct.unpack("<I", data[40:44])[0] == 8
    assert struct.unpack("<hh", data[46:50]) == (32767, -32767)
    samples, rate = read_wav(data)
    assert rate == 16_000 and samples.size == 4


def test_stereo_48_khz_becomes_16_khz_mono_streaming():
    resampler = StreamResampler(48_000)
    out = []
    for chunk in range(20):
        t = (chunk * 4800 + np.arange(4800)) / 48_000
        left, right = 0.8 * np.sin(2 * np.pi * 440 * t), 0.4 * np.sin(2 * np.pi * 440 * t)
        mono = ((left + right) / 2).astype(np.float32)
        out.append(resampler.process(mono))
    output = np.concatenate(out)
    assert 0 <= 32_000 - output.size <= 400
    steady = output[800:800 + 14_400]
    crossings = int(np.sum((steady[:-1] < 0) != (steady[1:] < 0)))
    assert crossings / 0.9 == pytest.approx(880, abs=12)
    assert float(np.abs(steady).max()) == pytest.approx(0.6, abs=0.03)


# --- DictationVoicedTests ---

def noise(seconds, level, seed):
    state = seed
    out = np.empty(int(seconds * 16_000), dtype=np.float32)
    mask = (1 << 64) - 1
    for i in range(out.size):
        state = (state * 6364136223846793005 + 1442695040888963407) & mask
        out[i] = ((state >> 40) / float(1 << 24) - 0.5) * 2 * level
    return out


AUTOMATIC = EnginePlan("automatic", "whisper", "external")


def test_silence_and_room_noise_have_no_voiced_time():
    assert Levels.voiced_seconds(noise(4, 0.001, 1)) == pytest.approx(0, abs=0.1)
    assert Levels.voiced_seconds(noise(4, 0.01, 2)) == pytest.approx(0, abs=0.1)


def test_speech_loud_enough_over_the_floor_counts():
    clip = np.concatenate([noise(1, 0.003, 3), tone(0.05, 24_000), noise(1, 0.003, 4)])
    assert Levels.voiced_seconds(clip) == pytest.approx(1.5, abs=0.1)


def test_a_click_is_not_speech():
    clip = np.concatenate([noise(1.5, 0.002, 5), tone(0.2, 1600), noise(1.5, 0.002, 6)])
    assert Levels.voiced_seconds(clip) < Fallback.RETRY_VOICED_SECONDS


def test_the_backup_runs_after_an_empty_result_only_when_there_was_voice():
    d = Fallback.decide
    assert d("whisper", success(""), -30, AUTOMATIC, False, 1.4).engine == "external"
    assert d("whisper", success(""), -30, AUTOMATIC, False, 0.1).kind == "discard"
    assert d("whisper", failure(NO_SPEECH), -30, AUTOMATIC, False, 0.2).kind == "discard"
    assert d("whisper", failure(failed("x")), -30, AUTOMATIC, False, 0.1).engine == "external"
    assert d("external", failure(failed("x")), -30, AUTOMATIC, False, 1).kind == "fail"
    assert d("whisper", failure(failed("x")), -30, AUTOMATIC, True, 1).kind == "fail"


def test_engine_plan_choice():
    assert EnginePlan.choose("automatic", whisper_ready=True, external=True) == EnginePlan("automatic", "whisper", "external")
    assert EnginePlan.choose("automatic", whisper_ready=False, external=True).primary == "external"
    p = EnginePlan.choose("automatic", whisper_ready=False, whisper_reason="no model", external=False)
    assert p.primary is None and p.unavailable_reason == "no model"
    assert EnginePlan.choose("whisper", whisper_ready=True, external=True).fallback is None
    assert EnginePlan.choose("external", whisper_ready=True, external=False).unavailable_reason == EnginePlan.EXTERNAL_UNAVAILABLE
