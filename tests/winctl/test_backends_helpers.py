import datetime as dt
import struct
import zlib

import pytest

from dictator.winctl.backends import format_events, sanitize_filename, unique_path, write_note
from dictator.winctl.capture import png_bytes
from dictator.winctl.keepawake import KeepAwake
from dictator.winctl.login import LoginState, approved_from_bytes, launched_at_login
from dictator.winctl.toast import toast_xml


@pytest.mark.parametrize("title,stem", [
    ("Shopping list", "Shopping list"),
    ('a<b>c:d"e/f\\g|h?i*j', "a b c d e f g h i j"),
    ("CON", "_CON"),
    ("nul.txt", "_nul.txt"),
    ("  dots...  ", "dots"),
    ("", "Note"),
    ("\x00\x1f", "Note"),
    ("x" * 300, "x" * 120),
])
def test_sanitize_filename(title, stem):
    assert sanitize_filename(title) == stem


def test_notes_never_leave_their_folder(tmp_path):
    folder = tmp_path / "Dictator Notes"
    first = write_note(folder, "..\\..\\escape", "body")
    assert first.parent == folder.resolve() and first.read_text(encoding="utf-8") == "# ..\\..\\escape\n\nbody\n"
    second = write_note(folder, "..\\..\\escape", "again")
    assert second.name == "escape (2).md" and first.name == "escape.md"
    assert unique_path(folder, "new").name == "new.md"


def test_format_events():
    assert format_events([]) == "no events today"
    events = [(dt.datetime(2026, 12, 2, 14, 0), "Demo"), (dt.datetime(2026, 12, 2, 9, 30), "Standup")]
    assert format_events(events) == "09:30  Standup\n14:00  Demo"


def test_toast_xml_escapes_values():
    xml = toast_xml('<script>&"', "a < b")
    assert "<text>&lt;script&gt;&amp;\"</text>" in xml and "<text>a &lt; b</text>" in xml
    assert xml.startswith('<toast><visual><binding template="ToastGeneric">')


def test_png_encoder():
    bgra = bytes([255, 0, 0, 255, 0, 255, 0, 255])   # blue, green
    png = png_bytes(2, 1, bgra)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr = png[16:29]
    assert struct.unpack(">II", ihdr[:8]) == (2, 1)
    idat_len = struct.unpack(">I", png[33:37])[0]
    raw = zlib.decompress(png[41:41 + idat_len])
    assert raw == b"\x00" + bytes([0, 0, 255, 0, 255, 0])    # RGB
    with pytest.raises(ValueError):
        png_bytes(2, 2, bgra)


def test_login_state_rules():
    assert approved_from_bytes(bytes([2, 0, 0])) is True
    assert approved_from_bytes(bytes([6, 0])) is True
    assert approved_from_bytes(bytes([3, 0])) is False
    assert approved_from_bytes(b"") is None
    assert LoginState(True, None).effective and LoginState(True, True).effective
    assert not LoginState(True, False).effective and LoginState(True, False).needs_approval
    assert not LoginState(False, None).effective
    assert launched_at_login(["app", "--login"]) and not launched_at_login(["app"])


def test_keep_awake_reason_is_lazy():
    ka = KeepAwake(reason=lambda: "Dictator: test")
    assert ka.reason == "Dictator: test" and not ka.active
