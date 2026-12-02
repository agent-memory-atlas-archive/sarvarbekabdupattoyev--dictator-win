"""Paste routing, continuation, clipboard restore bookkeeping and keystroke chunking
(port of DictationPasteRules.swift, DictationClipboardRestore, DictationKeystrokes typing rules).
Pure: the Windows side (win/clipboard.py, win/inject.py, paste.py) feeds it facts.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import l10n
from .clock import MS
from .text import join

ACTIVATION_POLL = 10 * MS
ACTIVATION_LIMIT = 220 * MS
ACTIVATION_SETTLE = 25 * MS
MODIFIER_POLL = 10 * MS
MODIFIER_LIMIT = 350 * MS
SETTLE_DELAY = 100 * MS
RESTORE_DELAY = 500 * MS
SLOW_FORMAT = 0.1
MAX_UNICODE_UNITS = 20
PASTE_THRESHOLD = 240

# Remote/VM console windows: Ctrl+V goes to the remote clipboard, which is not ours.
REMOTE_CONSOLES = frozenset({"mstsc.exe", "vmconnect.exe", "virtualboxvm.exe", "vmware-vmx.exe", "vmware.exe",
                             "msrdc.exe", "vncviewer.exe", "tvnviewer.exe"})


def copied_message() -> str:
    return l10n.tr("paste.copied")


def secure_field_message() -> str:
    return l10n.tr("paste.secureField")


def keyboard_moved_message(app: str | None) -> str:
    return l10n.tr("paste.keyboardMovedTo", app=app) if app else l10n.tr("paste.keyboardMoved")


@dataclass(frozen=True)
class PasteApp:
    pid: int
    exe: str = ""                 # lower-case image name, e.g. "notepad.exe"
    hwnd: int = 0
    is_dictator: bool = False
    elevated: bool = False
    title: str = ""


@dataclass(frozen=True)
class KeyboardMove:
    pid: int
    app: str | None = None


@dataclass(frozen=True)
class Route:
    kind: str                     # paste | type | reactivate | copy | secureField
    message: str = ""
    app: PasteApp | None = None


PASTE = Route("paste")
SECURE_FIELD = Route("secureField")


@dataclass(frozen=True)
class PasteOutcome:
    kind: str                     # pasted | typed | copied | secureField | cancelled | failed
    message: str = ""

    @property
    def user_message(self) -> str | None:
        if self.kind in ("copied", "failed"):
            return self.message
        if self.kind == "secureField":
            return secure_field_message()
        return None


def route(mode: str, press: PasteApp | None, front: PasteApp | None, secure_at_press: bool, secure_now: bool,
          *, self_elevated: bool = False, keyboard_moved: KeyboardMove | None = None,
          app_rules: dict[str, str] | None = None) -> Route:
    """mode: "continue" | "standalone" | "copyOnly". Order follows DictationPasteRules.route plus the Windows
    guards from study 05 §5.7: elevated target (UIPI drops SendInput silently), remote consoles, per-app rules."""
    if secure_at_press or secure_now:
        return SECURE_FIELD
    if mode == "copyOnly":
        return Route("copy", copied_message())
    if front is not None and front.is_dictator and press is not None and not press.is_dictator:
        return Route("reactivate", app=press)
    if keyboard_moved is not None:
        return Route("copy", keyboard_moved_message(keyboard_moved.app))
    target = front or press
    if target is not None and target.elevated and not self_elevated:
        return Route("copy", l10n.tr("paste.elevated"))
    if target is not None and target.exe in REMOTE_CONSOLES:
        return Route("copy", l10n.tr("paste.remoteDesktop"))
    rule = (app_rules or {}).get(target.exe if target else "", "")
    if rule == "copy":
        return Route("copy", copied_message())
    if rule == "type":
        return Route("type")
    return PASTE


def keyboard_moved(at_press: int | None, press_app: int | None, now: int | None) -> bool:
    if at_press is None or now is None:
        return False
    return now != at_press and now != press_app


def resets_continuation(press: PasteApp | None, front: PasteApp | None) -> bool:
    if press is None or front is None:
        return True
    return press.pid != front.pid


def continued_text(text: str, previous: str | None) -> str:
    return text if previous is None else join(previous, text)


@dataclass(frozen=True)
class Continuation:
    revision: int
    inserted: str

    @staticmethod
    def previous(continuation: Continuation | None, mode: str, revision: int) -> str | None:
        if mode != "continue" or continuation is None or continuation.revision != revision:
            return None
        return continuation.inserted


# --- clipboard snapshot / restore ---

CONCEALED_FORMAT = "ExcludeClipboardContentFromMonitorProcessing"


@dataclass(frozen=True)
class ClipboardFormat:
    format: int
    name: str
    data: bytes


@dataclass(frozen=True)
class ClipboardSnapshot:
    formats: tuple[ClipboardFormat, ...] = ()

    @property
    def is_concealed(self) -> bool:
        return any(f.name == CONCEALED_FORMAT for f in self.formats)

    @property
    def restorable(self) -> ClipboardSnapshot | None:
        return None if self.is_concealed else self


# Formats Windows synthesizes from CF_UNICODETEXT (the macOS "system translated" flavours).
CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE = 1, 7, 13, 16
CF_BITMAP, CF_METAFILEPICT, CF_ENHMETAFILE, CF_PALETTE, CF_DIB, CF_DIBV5 = 2, 3, 14, 9, 8, 17
CF_OWNERDISPLAY, CF_DSPTEXT, CF_DSPBITMAP, CF_DSPMETAFILEPICT, CF_DSPENHMETAFILE = 0x80, 0x81, 0x82, 0x83, 0x8E
SYNTHESIZED_FROM = {CF_TEXT: CF_UNICODETEXT, CF_OEMTEXT: CF_UNICODETEXT, CF_LOCALE: CF_UNICODETEXT,
                    CF_BITMAP: CF_DIB, CF_DIBV5: CF_DIB, CF_METAFILEPICT: CF_ENHMETAFILE}
HANDLE_FORMATS = frozenset({CF_BITMAP, CF_ENHMETAFILE, CF_PALETTE, CF_METAFILEPICT, CF_OWNERDISPLAY,
                            CF_DSPBITMAP, CF_DSPMETAFILEPICT, CF_DSPENHMETAFILE})


def should_preserve(fmt: int, present: set[int] | frozenset[int]) -> bool:
    """Skip formats Windows regenerates from an authoritative one that is also present; skip GDI handles."""
    if fmt in HANDLE_FORMATS and SYNTHESIZED_FROM.get(fmt) not in present:
        return False
    authoritative = SYNTHESIZED_FROM.get(fmt)
    return authoritative is None or authoritative not in present


@dataclass
class ClipboardRestore:
    """DictationClipboardRestore: rapid pastes keep the original clipboard for the latest restore."""
    generation: int = 0
    original: ClipboardSnapshot | None = None
    last_change_count: int | None = None

    def register(self, previous: ClipboardSnapshot | None, previous_change_count: int, inserted_change_count: int) -> int:
        self.generation += 1
        if self.last_change_count != previous_change_count:
            self.original = previous
        self.last_change_count = inserted_change_count
        return self.generation

    def keep(self) -> None:
        self.generation += 1
        self.original = None
        self.last_change_count = None

    def take(self, generation: int, change_count: int) -> ClipboardSnapshot | None:
        if generation != self.generation:
            return None
        if self.last_change_count != change_count:
            self.original = None
            self.last_change_count = None
            return None
        snapshot, self.original, self.last_change_count = self.original, None, None
        return snapshot


@dataclass(frozen=True)
class PreparedClipboard:
    change_count: int
    snapshot: ClipboardSnapshot


class ClipboardChanged(Exception):
    pass


class PasteCancelled(Exception):
    pass


def snapshot_for_paste(prepared: PreparedClipboard | None, change_count, capture) -> tuple[ClipboardSnapshot, int]:
    before = change_count()
    snapshot = prepared.snapshot if prepared is not None and prepared.change_count == before else capture()
    if change_count() != before:
        raise ClipboardChanged()
    return snapshot, before


def commit_prepared(prepare, commit, paste):
    prepared = prepare()
    if not commit():
        raise PasteCancelled()
    return paste(prepared)


def complete(post, schedule_restore, wait) -> None:
    """Post the keystroke, schedule the restore even when posting failed, then settle."""
    error: BaseException | None = None
    try:
        post()
    except BaseException as e:  # noqa: BLE001 - re-raised after scheduling the restore
        error = e
    schedule_restore()
    if error is not None:
        raise error
    wait(SETTLE_DELAY)


# --- keystroke chunking (typing path) ---

@dataclass(frozen=True)
class TypingChunk:
    kind: str                     # text | newline
    units: tuple[int, ...] = field(default_factory=tuple)   # UTF-16 code units


def utf16_units(text: str) -> list[int]:
    data = text.encode("utf-16-le")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def typing_chunks(text: str, limit: int = MAX_UNICODE_UNITS) -> list[TypingChunk]:
    """≤ `limit` UTF-16 units per SendInput batch, never splitting a surrogate pair; each line break
    (\\n or \\r\\n) becomes one Shift+Enter."""
    chunks: list[TypingChunk] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for index, line in enumerate(lines):
        if index:
            chunks.append(TypingChunk("newline"))
        units = utf16_units(line)
        current: list[int] = []
        i = 0
        while i < len(units):
            unit = units[i]
            pair = 0xD800 <= unit <= 0xDBFF and i + 1 < len(units)
            size = 2 if pair else 1
            if len(current) + size > limit:
                chunks.append(TypingChunk("text", tuple(current)))
                current = []
            current += units[i:i + size]
            i += size
        if current:
            chunks.append(TypingChunk("text", tuple(current)))
    return chunks
