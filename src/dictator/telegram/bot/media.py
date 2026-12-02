"""Media in (parse, albums, languages) and media out (plan) — port of TelegramBotMedia.swift (study 04 §12-§13)."""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from typing import Any

from .fmt import u16

DOWNLOAD_LIMIT = 20 * 1024 * 1024
MESSAGE_BYTES = 40 * 1024 * 1024
MESSAGE_FILES = 10
VCARD_LIMIT = 1500
CAPTION_LIMIT = 1024
PHOTO_LIMIT = 10 * 1024 * 1024


@dataclass
class Attachment:
    kind: str           # photo document video videoNote animation sticker audio voice
    file_id: str
    name: str
    mime_type: str
    size: int | None = None


@dataclass
class Incoming:
    caption: str = ""
    notes: list[str] = field(default_factory=list)
    files: list[Attachment] = field(default_factory=list)
    voice: Attachment | None = None
    languages: list[str] = field(default_factory=list)
    album: str | None = None

    @property
    def is_plain_text(self) -> bool:
        return not self.notes and not self.files and self.voice is None

    def merge(self, part: Incoming) -> None:
        self.caption = "\n\n".join(c for c in (self.caption, part.caption) if c)
        self.notes += part.notes
        self.files += part.files
        self.voice = self.voice or part.voice
        if not self.languages:
            self.languages = list(part.languages)


def file_name(raw: str) -> str:
    """UploadStore.fileName: last path component, no separators/newlines/NUL, <= 120 chars, no leading dot."""
    name = raw.replace("\\", "/").split("/")[-1]
    name = "".join("_" if c in "\r\n\x00" else c for c in name).strip()[:120]
    if not name or name.startswith("."):
        name = "file" + name
    return name[:120]


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _attachment(kind: str, obj: dict[str, Any], name: str, mime: str, fixed: bool = False) -> Attachment:
    given = None if fixed else (file_name(obj["file_name"]) if isinstance(obj.get("file_name"), str) else None)
    given_mime = obj.get("mime_type")
    mtype = mime if fixed else (given_mime if isinstance(given_mime, str) and given_mime else mime)
    size = obj.get("file_size")
    return Attachment(kind, obj.get("file_id") if isinstance(obj.get("file_id"), str) else "", given or name, mtype,
                      size if isinstance(size, int) else None)


def _area(size: dict[str, Any]) -> int:
    pixels = int(_num(size.get("width")) or 0) * int(_num(size.get("height")) or 0)
    return pixels if pixels else int(_num(size.get("file_size")) or 0)


def _coordinates(loc: Any) -> str | None:
    if not isinstance(loc, dict):
        return None
    lat, lon = _num(loc.get("latitude")), _num(loc.get("longitude"))
    if lat is None or lon is None:
        return None
    return f"{lat:.5f}, {lon:.5f} https://www.openstreetmap.org/?mlat={lat}&mlon={lon}"


def _duration(obj: dict[str, Any]) -> str | None:
    s = _num(obj.get("duration"))
    if not s or s <= 0:
        return None
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def parse(message: dict[str, Any], caption: str) -> Incoming | None:
    inc = Incoming(caption=caption)
    sender = message.get("from")
    if isinstance(sender, dict) and isinstance(sender.get("language_code"), str) and sender["language_code"]:
        inc.languages = [sender["language_code"]]
    album = message.get("media_group_id")
    inc.album = album if isinstance(album, str) else None
    photo = message.get("photo")
    if isinstance(photo, list):
        sizes = [p for p in photo if isinstance(p, dict) and isinstance(p.get("file_id"), str)]
        if sizes:
            best = max(sizes, key=_area)
            inc.files.append(_attachment("photo", best, "photo.jpg", "image/jpeg", fixed=True))
    if isinstance(message.get("animation"), dict):
        inc.files.append(_attachment("animation", message["animation"], "animation.mp4", "video/mp4"))
    elif isinstance(message.get("document"), dict):
        inc.files.append(_attachment("document", message["document"], "file", "application/octet-stream"))
    if isinstance(message.get("video"), dict):
        inc.files.append(_attachment("video", message["video"], "video.mp4", "video/mp4"))
    if isinstance(message.get("video_note"), dict):
        inc.files.append(_attachment("videoNote", message["video_note"], "video-note.mp4", "video/mp4", fixed=True))
    audio = message.get("audio")
    if isinstance(audio, dict):
        mime = audio.get("mime_type") if isinstance(audio.get("mime_type"), str) else "audio/mpeg"
        name = "audio.m4a" if mime in ("audio/mp4", "audio/x-m4a") else "audio.mp3"
        inc.files.append(_attachment("audio", audio, name, mime))
        title = " – ".join(v for v in (audio.get("performer"), audio.get("title")) if isinstance(v, str) and v)
        if title:
            d = _duration(audio)
            inc.notes.append(f"[Audio file: {title}{', ' + d if d else ''}]")
    voice = message.get("voice")
    if isinstance(voice, dict) and isinstance(voice.get("file_id"), str):
        inc.voice = _attachment("voice", voice, "voice.ogg", "audio/ogg", fixed=True)
    sticker = message.get("sticker")
    if isinstance(sticker, dict):
        animated = sticker.get("is_animated") is True
        video = sticker.get("is_video") is True
        inc.files.append(_attachment(
            "sticker", sticker, "sticker.tgs" if animated else "sticker.webm" if video else "sticker.webp",
            "application/x-tgsticker" if animated else "video/webm" if video else "image/webp", fixed=True))
        emoji = f" {sticker['emoji']}" if isinstance(sticker.get("emoji"), str) else ""
        set_name = f" from the set “{sticker['set_name']}”" if isinstance(sticker.get("set_name"), str) else ""
        inc.notes.append(f"[A sticker{emoji}{set_name}]")
    venue = message.get("venue")
    location = message.get("location")
    if isinstance(venue, dict):
        point = _coordinates(venue.get("location"))
        title = ", ".join(v for v in (venue.get("title"), venue.get("address")) if isinstance(v, str) and v)
        inc.notes.append(f"[A shared place: {title}{' — ' + point if point else ''}]")
    elif isinstance(location, dict) and (point := _coordinates(location)):
        live = "live " if _num(location.get("live_period")) is not None else ""
        acc = _num(location.get("horizontal_accuracy"))
        accuracy = f" (±{int(acc)} m)" if acc is not None else ""
        inc.notes.append(f"[A shared {live}location: {point}{accuracy}]")
    contact = message.get("contact")
    if isinstance(contact, dict):
        name = " ".join(v for v in (contact.get("first_name"), contact.get("last_name")) if isinstance(v, str) and v)
        phone = f", {contact['phone_number']}" if isinstance(contact.get("phone_number"), str) else ""
        line = f"[A shared contact: {name or 'no name'}{phone}"
        vcard = contact.get("vcard")
        if isinstance(vcard, str) and vcard:
            line += "\nvCard:\n" + vcard[:VCARD_LIMIT]
        inc.notes.append(line + "]")
    poll = message.get("poll")
    if isinstance(poll, dict):
        options = []
        for o in poll.get("options") or []:
            if isinstance(o, dict):
                count = _num(o.get("voter_count"))
                options.append(f"- {o.get('text') or ''}{f' ({int(count)})' if count is not None else ''}")
        traits = ["quiz" if poll.get("type") == "quiz" else "poll"]
        if poll.get("is_anonymous") is True:
            traits.append("anonymous")
        if poll.get("allows_multiple_answers") is True:
            traits.append("several answers allowed")
        if poll.get("is_closed") is True:
            traits.append("closed")
        inc.notes.append("\n".join([f"[A shared {', '.join(traits)}: {poll.get('question') or ''}"] + options) + "]")
    dice = message.get("dice")
    if isinstance(dice, dict) and _num(dice.get("value")) is not None:
        inc.notes.append(f"[Sent {dice.get('emoji') or '🎲'}, it landed on {int(dice['value'])}]")
    return None if inc.is_plain_text else inc


def megabytes(n: int) -> str:
    return f"{n / 1_048_576:.1f}"


# --- voice languages -------------------------------------------------------

_ALIASES = {"nb": "no", "iw": "he", "fil": "tl", "jv": "jw"}


def language_code(identifier: str) -> str | None:
    base = identifier.replace("_", "-").split("-")[0].lower()
    if not 2 <= len(base) <= 3 or not all(c.isascii() and c.isalpha() for c in base):
        return None
    return _ALIASES.get(base, base)


def candidates(owner: list[str], host: list[str]) -> list[str]:
    result: list[str] = []
    for ident in host:
        code = language_code(ident)
        if code and code not in result:
            result.append(code)
    if not result:
        return []
    for ident in owner:
        code = language_code(ident)
        if code and code not in result:
            result.append(code)
    return result


def host_languages() -> list[str]:
    """Windows preferred UI languages + installed keyboard layouts (best effort)."""
    out: list[str] = []
    try:
        import ctypes
        import locale

        windll = getattr(ctypes, "windll", None)
        if windll is not None:
            num = ctypes.c_ulong()
            size = ctypes.c_ulong()
            if windll.kernel32.GetUserPreferredUILanguages(8, ctypes.byref(num), None, ctypes.byref(size)):
                buf = ctypes.create_unicode_buffer(size.value)
                if windll.kernel32.GetUserPreferredUILanguages(8, ctypes.byref(num), buf, ctypes.byref(size)):
                    out += [s for s in buf[:size.value].split("\x00") if s]
            count = windll.user32.GetKeyboardLayoutList(0, None)
            if count > 0:
                arr = (ctypes.c_void_p * count)()
                windll.user32.GetKeyboardLayoutList(count, arr)
                for hkl in arr:
                    lang_id = (hkl or 0) & 0xFFFF
                    name = locale.windows_locale.get(lang_id)
                    if name:
                        out.append(name)
    except Exception:  # noqa: BLE001, S110
        pass
    return out


# --- media out (§13) -------------------------------------------------------

@dataclass
class Upload:
    method: str
    fields: dict[str, Any]
    file_field: str
    name: str
    mime: str
    data: bytes


def _kind(mime: str, size: int, voice: bool) -> tuple[str, str]:
    if voice:
        return "sendVoice", "voice"
    if mime in ("image/jpeg", "image/jpg", "image/png"):
        return ("sendPhoto", "photo") if size <= PHOTO_LIMIT else ("sendDocument", "document")
    if mime == "image/gif":
        return "sendAnimation", "animation"
    if mime in ("audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a"):
        return "sendAudio", "audio"
    if mime == "video/mp4":
        return "sendVideo", "video"
    return "sendDocument", "document"


def plan(params: dict[str, Any], chat: int, widget_text: Any = None) -> list[Upload | str]:
    """Steps to deliver `{"text", "file"?, "widget"?}`: Upload objects and text strings, in order.

    `widget_text(title)` builds the localized widget note.
    """
    caption = str(params.get("text") or "").strip()
    widget = params.get("widget")
    if isinstance(widget, dict):
        name = widget.get("name")
        title = caption or (f"“{name}”" if isinstance(name, str) and name else None)
        return [widget_text(title) if widget_text else f"🧩 {title or 'A widget'}"]
    file = params.get("file")
    if not isinstance(file, dict):
        return [caption] if caption else []
    encoded = file.get("data")
    if not isinstance(encoded, str):
        return []
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return []
    name = file_name(str(file.get("name") or "file"))
    mime = str(file.get("mime") or "").lower()
    voice = file.get("voice") if isinstance(file.get("voice"), dict) else None
    method, file_field = _kind(mime, len(data), voice is not None)
    fields: dict[str, Any] = {"chat_id": str(chat)}
    if voice is not None and _num(voice.get("duration")) is not None:
        fields["duration"] = str(int(voice["duration"]))
    if method == "sendVideo":
        fields["supports_streaming"] = "true"
    fits = bool(caption) and u16(caption) <= CAPTION_LIMIT
    if fits:
        fields["caption"] = caption
    steps: list[Upload | str] = [Upload(method, fields, file_field, name, mime or "application/octet-stream", data)]
    if caption and not fits:
        steps.append(caption)
    return steps


def as_document(u: Upload) -> Upload:
    return Upload("sendDocument", {k: v for k, v in u.fields.items() if k in ("chat_id", "caption")}, "document",
                  u.name, u.mime, u.data)
