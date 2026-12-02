#!/opt/harness-voice/bin/python
import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

VOICES = {__VOICES__}
SYSTEM_DIR = "/opt/harness-voice/voices"
USER_DIR = os.path.expanduser("~/.local/share/harness-voices")
BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def guess_language(text):
    if all(ord(char) < 128 for char in text):
        return "en"
    raise SystemExit("speak: pass -l with the language code of the text, one of: " + ", ".join(sorted(VOICES)))


def find(name):
    for folder in (SYSTEM_DIR, USER_DIR):
        path = os.path.join(folder, name + ".onnx")
        if os.path.isfile(path) and os.path.isfile(path + ".json"):
            return path
    return None


def download(name):
    parts = name.split("-")
    if len(parts) != 3 or "_" not in parts[0]:
        raise SystemExit("speak: %s is not a Piper voice name like en_US-lessac-medium" % name)
    code, speaker, quality = parts
    url = "%s%s/%s/%s/%s/%s" % (BASE, code.split("_")[0], code, speaker, quality, name)
    folder = SYSTEM_DIR if os.access(SYSTEM_DIR, os.W_OK) else USER_DIR
    os.makedirs(folder, exist_ok=True)
    for suffix in (".onnx.json", ".onnx"):
        target = os.path.join(folder, name + suffix)
        try:
            urllib.request.urlretrieve(url + suffix, target + ".part")
        except Exception as error:
            raise SystemExit("speak: couldn't download the voice %s (%s)" % (name, error))
        os.replace(target + ".part", target)
    return os.path.join(folder, name + ".onnx")


def model(voice, language):
    name = voice or VOICES.get(language)
    if not name:
        raise SystemExit("speak: no default voice for %s; pass --voice with a Piper voice name (see https://rhasspy.github.io/piper-samples/)" % language)
    return find(name) or download(name)


def synthesize(path, text, speed, wav_path):
    from piper import PiperVoice
    voice = PiperVoice.load(path)
    with wave.open(wav_path, "wb") as wav:
        if hasattr(voice, "synthesize_wav"):
            config = None
            if speed != 1.0:
                try:
                    from piper import SynthesisConfig
                    config = SynthesisConfig(length_scale=1.0 / speed)
                except Exception:
                    config = None
            voice.synthesize_wav(text, wav, syn_config=config)
        else:
            voice.synthesize(text, wav, length_scale=1.0 / speed)


def main():
    parser = argparse.ArgumentParser(prog="speak", description="Turn text into a Telegram voice message (.ogg Opus) with Piper, offline.")
    parser.add_argument("text", nargs="*", help="text to say; read from stdin when left out")
    parser.add_argument("-l", "--language", help="language code: " + ", ".join(sorted(VOICES)) + " (English when left out)")
    parser.add_argument("-v", "--voice", help="a Piper voice name, e.g. en_GB-alan-medium; downloaded on first use")
    parser.add_argument("-o", "--output", help="output .ogg path (default ~/work/voice/voice-<time>.ogg)")
    parser.add_argument("-s", "--speed", type=float, default=1.0, help="0.5 to 2.0")
    parser.add_argument("--prepare", nargs="*", metavar="LANGUAGE", help="download the default voices for these languages and exit")
    arguments = parser.parse_args()
    if arguments.prepare is not None:
        for language in arguments.prepare:
            print(model(None, language))
        return
    text = " ".join(arguments.text).strip() or sys.stdin.read().strip()
    if not text:
        raise SystemExit("speak: no text")
    language = (arguments.language or guess_language(text)).lower().split("_")[0].split("-")[0]
    path = model(arguments.voice, language)
    output = os.path.expanduser(arguments.output or "~/work/voice/voice-%d.ogg" % int(time.time()))
    if not output.endswith((".ogg", ".oga", ".opus")):
        output += ".ogg"
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    speed = min(max(arguments.speed, 0.5), 2.0)
    with tempfile.TemporaryDirectory() as folder:
        wav_path = os.path.join(folder, "speech.wav")
        synthesize(path, text, speed, wav_path)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav_path, "-c:a", "libopus", "-b:a", "32k", "-ar", "48000", "-ac", "1", "-application", "voip", output], check=True)
    print(output)


if __name__ == "__main__":
    main()
