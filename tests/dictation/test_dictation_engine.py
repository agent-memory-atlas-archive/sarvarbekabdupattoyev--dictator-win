"""faster-whisper engine with a generated WAV (Windows SAPI text-to-speech). Skipped when there is no TTS voice,
no faster-whisper, or the model can't be downloaded. Set DICTATION_TEST_MODEL to pick another model (default tiny).
"""
import asyncio
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

from dictator.dictation.audio_core import read_wav, resample, wav_bytes

pytest.importorskip("faster_whisper")
MODEL = os.environ.get("DICTATION_TEST_MODEL", "tiny")


def _say(text: str, path, voice_culture: str = "en-US") -> bool:
    if sys.platform != "win32" or not shutil.which("powershell"):
        return False
    script = (
        "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -eq '{voice_culture}' }} | "
        "Select-Object -First 1; if ($v) { $s.SelectVoice($v.VoiceInfo.Name) } else { exit 3 }; "
        f"$s.SetOutputToWaveFile('{path}'); $s.Speak('{text}'); $s.Dispose()"
    )
    result = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=60, check=False)
    return result.returncode == 0 and os.path.getsize(path) > 1000


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    from dictator.dictation.whisper_engine import WhisperConfig, WhisperWorker
    root = os.environ.get("DICTATION_TEST_MODELS") or str(tmp_path_factory.mktemp("whisper-models"))
    w = WhisperWorker(WhisperConfig(model=MODEL, device="cpu", download_root=root))
    w.start()
    if not w.wait_ready(600):
        w.stop()
        pytest.skip(f"Whisper model {MODEL} unavailable: {w.status.error}")
    yield w
    w.stop()


@pytest.fixture(scope="module")
def english_wav(tmp_path_factory):
    path = tmp_path_factory.mktemp("tts") / "hello.wav"
    if not _say("Hello world. This is a dictation test.", path):
        pytest.skip("no Windows TTS voice to generate speech")
    return path.read_bytes()


def test_the_engine_transcribes_generated_english_speech(worker, english_wav):
    audio, rate = read_wav(english_wav)
    audio = resample(audio, rate)
    transcript = worker.transcribe(audio, ["en", "ru", "uz"], timeout=120)
    words = transcript.text.lower()
    assert "hello" in words and "test" in words, transcript
    assert transcript.language == "en"


def test_one_candidate_language_is_forced(worker, english_wav):
    audio, rate = read_wav(english_wav)
    transcript = worker.transcribe(resample(audio, rate), ["ru"], timeout=120)
    assert transcript.language == "ru"


def test_silence_gives_no_text(worker):
    transcript = worker.transcribe(np.zeros(16_000, np.float32), ["en"], timeout=120)
    assert transcript.text.strip() == ""


def test_the_transcriber_contract_takes_wav_bytes_at_any_rate(worker, english_wav):
    from dictator.dictation.whisper_engine import WhisperTranscriber
    t = WhisperTranscriber(worker)
    assert t.name == "whisper-local"
    out = asyncio.run(t.transcribe(english_wav, ["en"]))
    assert "hello" in out.text.lower()
    audio, rate = read_wav(english_wav)
    out16 = asyncio.run(t.transcribe(wav_bytes(resample(audio, rate)), None))
    assert "hello" in out16.text.lower()


def _ogg_opus(samples: np.ndarray) -> bytes:
    """Encode 16 kHz mono float32 as OGG/Opus (what Telegram voice notes are) with PyAV."""
    import io

    import av
    buffer = io.BytesIO()
    with av.open(buffer, "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=48000)
        stream.layout = "mono"
        resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
        frame = av.AudioFrame.from_ndarray((samples * 32767).astype(np.int16).reshape(1, -1), format="s16",
                                           layout="mono")
        frame.sample_rate = 16000
        for f in resampler.resample(frame) + resampler.resample(None):
            for packet in stream.encode(f):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return buffer.getvalue()


def test_voice_notes_in_ogg_opus_decode_and_transcribe(worker, english_wav):
    from dictator.dictation.whisper_engine import WhisperTranscriber, decode
    audio, rate = read_wav(english_wav)
    try:
        ogg = _ogg_opus(resample(audio, rate))
    except Exception as e:  # noqa: BLE001 - PyAV build without libopus
        pytest.skip(f"no Opus encoder: {e}")
    decoded = decode(ogg)
    assert abs(decoded.size / 16000 - audio.size / rate) < 0.2
    out = asyncio.run(WhisperTranscriber(worker).transcribe(ogg, ["en", "ru", "uz"]))
    assert "hello" in out.text.lower()
