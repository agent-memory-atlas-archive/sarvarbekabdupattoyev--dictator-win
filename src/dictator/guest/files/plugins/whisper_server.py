import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import av
import numpy
from faster_whisper import WhisperModel

MODEL = WhisperModel(os.environ.get("WHISPER_MODEL", "base"), device="cpu", compute_type="int8",
                     download_root="/opt/harness-whisper/models", local_files_only=True)
LOCK = threading.Lock()
LIMIT = 25 * 1024 * 1024
try:
    from faster_whisper.tokenizer import _LANGUAGE_CODES as CODES
except Exception:
    CODES = None


def candidates(query):
    raw = parse_qs(query).get("languages", [""])[0]
    result = []
    for code in raw.split(","):
        code = code.strip().lower()
        if code and code.isalpha() and (CODES is None or code in CODES) and code not in result:
            result.append(code)
    return result


def run(audio, languages):
    forced = languages[0] if len(languages) == 1 else None
    segments, info = MODEL.transcribe(audio, beam_size=1, vad_filter=True, language=forced)
    if len(languages) > 1 and info.language not in languages:
        probabilities = dict(info.all_language_probs or [])
        best = max(languages, key=lambda code: probabilities.get(code, 0.0))
        segments, info = MODEL.transcribe(audio, beam_size=1, vad_filter=True, language=best)
    return " ".join(segment.text.strip() for segment in segments).strip(), info.language


def decode(path):
    chunks = []
    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    with av.open(path) as container:
        for frame in container.decode(container.streams.audio[0]):
            for output in resampler.resample(frame):
                chunks.append(output.to_ndarray().reshape(-1))
    for output in resampler.resample(None):
        chunks.append(output.to_ndarray().reshape(-1))
    if not chunks:
        return numpy.zeros(0, dtype=numpy.float32)
    return numpy.concatenate(chunks).astype(numpy.float32) / 32768.0


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"ok": True})
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/transcribe":
            return self.reply(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > LIMIT:
            return self.reply(413, {"error": "audio must be between 1 byte and 25 MB"})
        data = self.rfile.read(length)
        with tempfile.NamedTemporaryFile(suffix=".audio") as handle:
            handle.write(data)
            handle.flush()
            try:
                audio = decode(handle.name)
                with LOCK:
                    text, language = run(audio, candidates(url.query))
            except Exception as error:
                return self.reply(422, {"error": "could not decode the audio: %s" % error})
        self.reply(200, {"text": text, "language": language})

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("127.0.0.1", 8643), Handler).serve_forever()
