"""Service `media` (Windows equivalents of MediaTools.swift where they are cheap; timeout 300, parallel).

- analyze_image: Windows.Media.Ocr (WinRT) text in reading order with line boxes, plus image size.
- transcribe_audio: the registered speech-to-text engines (`harness.transcribers`, e.g. faster-whisper).
- translate: the user's model provider (fast lane) — not offline like Apple Translation; the reply says so.
- analyze_text: script/language guess and simple stats.
- analyze_video, ask_on_device: not available on Windows yet; they say so clearly.
Uploads for audio/video arrive in 16 MB `video_chunk` parts from harness_mcp.py.
"""
from __future__ import annotations

import base64
import re
import time
import unicodedata
from typing import Any

from ..contracts import ToolContext
from .kit import Service, ToolFailure, int_arg, text_arg, tool

MAX_IMAGE = 20 * 1024 * 1024
MAX_UPLOAD = 200 * 1024 * 1024
UPLOAD_LIFETIME = 3600.0


async def winrt_ocr(data: bytes, language: str | None = None) -> dict[str, Any]:
    """OCR with Windows.Media.Ocr; raises ToolFailure when WinRT OCR isn't available."""
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except ImportError as e:
        raise ToolFailure("text recognition needs Windows OCR (the winrt packages), which isn't installed") from e
    engine = None
    if language:
        try:
            lang = Language(language)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
        except Exception:
            engine = None
    engine = engine or OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise ToolFailure("Windows has no OCR language installed (Settings → Time & language → Language)")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(data)
    await writer.store_async()
    stream.seek(0)
    try:
        decoder = await BitmapDecoder.create_async(stream)
    except Exception as e:
        raise ToolFailure("this image format can't be read (use PNG, JPEG, BMP, GIF or TIFF)") from e
    width, height = decoder.pixel_width, decoder.pixel_height
    bitmap = await decoder.get_software_bitmap_async()
    if max(width, height) > OcrEngine.max_image_dimension:
        raise ToolFailure(f"the image is larger than {OcrEngine.max_image_dimension} px on a side; crop or scale it")
    result = await engine.recognize_async(bitmap)
    lines = []
    for line in result.lines:
        boxes = [w.bounding_rect for w in line.words]
        if boxes:
            x0, y0 = min(b.x for b in boxes), min(b.y for b in boxes)
            x1, y1 = max(b.x + b.width for b in boxes), max(b.y + b.height for b in boxes)
            box = [round(x0 / width, 4), round(y0 / height, 4), round((x1 - x0) / width, 4),
                   round((y1 - y0) / height, 4)]
        else:
            box = None
        lines.append({"text": line.text, "box": box})
    return {"width": width, "height": height, "text": result.text, "lines": lines,
            "language": engine.recognizer_language.language_tag}


def script_of(text: str) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for ch in text:
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            script = name.split(" ")[0] if name else "OTHER"
            counts[script] = counts.get(script, 0) + 1
    total = sum(counts.values()) or 1
    main = max(counts, key=lambda k: counts[k]) if counts else ""
    guess = ""
    lowered = text.lower()
    if main == "CYRILLIC":
        guess = "uz" if re.search(r"[ўқғҳ]", lowered) else "uk" if re.search(r"[іїєґ]", lowered) else "ru"
    elif main == "LATIN":
        if re.search(r"\b(va|bilan|uchun|emas|qanday|men|sen|bu)\b|o'|g'|oʻ|gʻ", lowered):
            guess = "uz"
        elif re.search(r"\b(the|and|is|are|you|this|that)\b", lowered):
            guess = "en"
    return {"script": main.lower(), "share": round(counts.get(main, 0) / total, 2), "language_guess": guess or None}


class MediaService(Service):
    name = "media"
    timeout = 300
    parallel = True
    instructions = ("On-PC media helpers: text in images (Windows OCR), speech to text, quick text analysis and "
                    "translation. Video analysis and on-device questions aren't available on Windows yet.")
    unavailable = "media tools are not available"
    TOOLS = [
        tool("analyze_image", "Read the text in images (Windows OCR) in reading order, with line boxes as top-left "
             "fractions (x, y, width, height), and the image size. Up to 4 images, 20 MB each.",
             {"images": {"type": "array", "items": {"type": "string"}, "description": "Paths of the images."},
              "language": {"type": "string", "description": "Optional BCP-47 tag of the text, e.g. ru, en-US."}},
             ["images"]),
        tool("transcribe_audio", "Speech to text for an audio or voice file, on the PC.",
             {"path": {"type": "string"}, "language": {"type": "string", "description": "Optional language code, "
                                                       "e.g. uz, ru, en."}}, ["path"]),
        tool("analyze_text", "Quick facts about a text: script, likely language, length.",
             {"text": {"type": "string"}}, ["text"]),
        tool("translate", "Translate text with the user's model provider (not offline).",
             {"text": {"type": "string"}, "to": {"type": "string", "description": "Target language, e.g. uz, en, "
                                                 "ru."}, "from": {"type": "string"}}, ["text", "to"]),
        tool("analyze_video", "Video analysis (not available on Windows yet).", {"path": {"type": "string"}},
             ["path"]),
        tool("ask_on_device", "A question to an on-device model (not available on Windows yet).",
             {"prompt": {"type": "string"}}, ["prompt"]),
        tool("video_chunk", "(internal) Part of a file upload from the bridge.",
             {"upload": {"type": "string"}, "offset": {"type": "integer"}, "data": {"type": "string"}},
             ["upload", "data"]),
    ]

    def __init__(self, harness: Any, ocr: Any = winrt_ocr):
        super().__init__(harness)
        self.ocr = ocr
        self._uploads: dict[str, tuple[bytearray, float]] = {}

    def tools(self) -> list[dict[str, Any]]:
        return [t for t in self.TOOLS if t["name"] != "video_chunk"]

    @property
    def names(self) -> list[str]:
        return [t["name"] for t in self.TOOLS]

    async def t_video_chunk(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        token = text_arg(args, "upload")
        if not re.fullmatch(r"[a-f0-9]{32}", token):
            raise ToolFailure("bad upload id")
        now = time.monotonic()
        for key in [k for k, (_b, at) in self._uploads.items() if now - at > UPLOAD_LIFETIME]:
            self._uploads.pop(key, None)
        buffer, _at = self._uploads.get(token, (bytearray(), now))
        offset = int_arg(args, "offset") or 0
        if offset != len(buffer):
            raise ToolFailure("upload parts arrived out of order; send the file again")
        buffer.extend(base64.b64decode(text_arg(args, "data") or ""))
        if len(buffer) > MAX_UPLOAD:
            self._uploads.pop(token, None)
            raise ToolFailure("files are at most 200 MB")
        self._uploads[token] = (buffer, now)
        return {"received": len(buffer)}

    def _take_upload(self, args: dict[str, Any]) -> bytes:
        token = text_arg(args, "upload")
        found = self._uploads.pop(token, None)
        if found is None:
            raise ToolFailure("the file didn't arrive; call the tool again with its path")
        return bytes(found[0])

    async def t_analyze_image(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        images = args.get("image_data")
        if not isinstance(images, list) or not images:
            raise ToolFailure("images is required: paths of up to 4 images")
        out = []
        for image in images[:4]:
            data = base64.b64decode(str(image.get("data") or ""))
            if len(data) > MAX_IMAGE:
                raise ToolFailure("images are at most 20 MB")
            try:
                found = await self.ocr(data, text_arg(args, "language") or None)
            except ToolFailure as e:
                found = {"error": str(e)}
            out.append({"name": image.get("name"), **found})
        return {"images": out, "note": "Windows OCR reads printed text; it doesn't detect barcodes, faces or objects. "
                                       "Use your own vision on the file for those."}

    async def t_transcribe_audio(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        if not self.h.transcribers:
            raise ToolFailure("no speech-to-text engine is set up in Dictator (Settings → Dictation)")
        audio = self._take_upload(args)
        languages = [text_arg(args, "language")] if text_arg(args, "language") else None
        errors = []
        for engine in self.h.transcribers:
            try:
                found = await engine.transcribe(audio, languages)
            except Exception as e:
                errors.append(f"{getattr(engine, 'name', 'engine')}: {e}")
                continue
            if found.text.strip():
                return {"text": found.text, "language": found.language, "engine": getattr(engine, "name", "")}
        raise ToolFailure("no speech was recognised" + (f" ({'; '.join(errors)})" if errors else ""))

    async def t_analyze_text(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        text = args.get("text") if isinstance(args.get("text"), str) else ""
        if not text.strip():
            raise ToolFailure("text is required")
        return {**script_of(text), "characters": len(text), "words": len(text.split()),
                "note": "Entities and sentiment aren't available on Windows; read the text yourself for those."}

    async def t_translate(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        text, target = text_arg(args, "text"), text_arg(args, "to")
        if not text or not target:
            raise ToolFailure("text and to are required")
        llm = self.h.components.get("llm")
        if llm is None:
            raise ToolFailure("translation needs the model provider, which isn't available now")
        source = text_arg(args, "from")
        system = (f"Translate the user's text{' from ' + source if source else ''} into {target}. Reply with the "
                  "translation only, keeping formatting, names, links and emoji.")
        translated = await llm.complete([{"role": "system", "content": system}, {"role": "user", "content": text}],
                                        lane="fast", max_tokens=min(4000, len(text) * 2 + 200))
        return {"text": translated.strip(), "to": target, "via": "model provider (not offline)"}

    async def t_analyze_video(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        self._uploads.pop(text_arg(args, "upload"), None)
        raise ToolFailure("video analysis isn't available on Windows yet; extract frames with ffmpeg and look at "
                          "them, and transcribe the audio track with transcribe_audio")

    async def t_ask_on_device(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        raise ToolFailure("there is no on-device model on this PC; answer yourself")
