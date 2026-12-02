"""Study 04 §23 cases 49-54, 56, 65, 66 and the HTTP client against the fake Bot API."""
import base64
import json

import httpx
import pytest

from dictator.telegram.bot import api, media, security_log
from dictator.telegram.bot.api import APIError, BotAPI
from dictator.telegram.bot.fmt import Entity, Formatted

from .conftest import TOKEN, private_message


# 49 every incoming kind
def test_incoming_kinds():
    photo = media.parse({"photo": [{"file_id": "s", "width": 90, "height": 90},
                                   {"file_id": "l", "width": 1280, "height": 720},
                                   {"file_id": "m", "width": 320, "height": 320}],
                         "from": {"id": 1, "language_code": "en"}, "media_group_id": "g1"}, "cap")
    assert [f.file_id for f in photo.files] == ["l"] and photo.files[0].name == "photo.jpg"
    assert photo.languages == ["en"] and photo.album == "g1" and photo.caption == "cap"
    doc = media.parse({"document": {"file_id": "d"}}, "")
    assert (doc.files[0].name, doc.files[0].mime_type) == ("file", "application/octet-stream")
    named = media.parse({"document": {"file_id": "d", "file_name": "../../.env", "mime_type": "text/plain"}}, "")
    assert named.files[0].name == "file.env" and named.files[0].mime_type == "text/plain"
    assert media.parse({"video": {"file_id": "v"}}, "").files[0].name == "video.mp4"
    assert media.parse({"video_note": {"file_id": "n", "file_name": "x"}}, "").files[0].name == "video-note.mp4"
    anim = media.parse({"animation": {"file_id": "a"}, "document": {"file_id": "a"}}, "")
    assert len(anim.files) == 1 and anim.files[0].kind == "animation"
    audio = media.parse({"audio": {"file_id": "au", "mime_type": "audio/mp4", "performer": "P", "title": "T",
                                   "duration": 125}}, "")
    assert audio.files[0].name == "audio.m4a" and audio.notes == ["[Audio file: P – T, 2:05]"]
    voice = media.parse({"voice": {"file_id": "vo", "mime_type": "audio/whatever"}}, "")
    assert voice.voice.name == "voice.ogg" and voice.voice.mime_type == "audio/ogg" and not voice.files
    for flags, name in (({"is_animated": True}, "sticker.tgs"), ({"is_video": True}, "sticker.webm"),
                        ({}, "sticker.webp")):
        s = media.parse({"sticker": {"file_id": "st", "emoji": "😂", "set_name": "X", **flags}}, "")
        assert s.files[0].name == name and s.notes == ["[A sticker 😂 from the set “X”]"]
    loc = media.parse({"location": {"latitude": 55.7558, "longitude": 37.6173, "horizontal_accuracy": 25}}, "")
    assert loc.notes[0].startswith("[A shared location: 55.75580, 37.61730 https://www.openstreetmap.org/")
    assert loc.notes[0].endswith("(±25 m)]")
    venue = media.parse({"venue": {"title": "Cafe", "address": "Main 1",
                                   "location": {"latitude": 1, "longitude": 2}},
                         "location": {"latitude": 1, "longitude": 2}}, "")
    assert len(venue.notes) == 1 and venue.notes[0].startswith("[A shared place: Cafe, Main 1 — 1.00000, 2.00000")
    contact = media.parse({"contact": {"first_name": "Bo", "last_name": "Li", "phone_number": "+1",
                                       "vcard": "V" * 2000}}, "")
    assert contact.notes[0].startswith("[A shared contact: Bo Li, +1\nvCard:\n") and len(contact.notes[0]) < 1600
    poll = media.parse({"poll": {"question": "Q?", "type": "quiz", "is_anonymous": True,
                                 "options": [{"text": "a", "voter_count": 2}]}}, "")
    assert poll.notes == ["[A shared quiz, anonymous: Q?\n- a (2)]"]
    assert media.parse({"dice": {"emoji": "🎲", "value": 4}}, "").notes == ["[Sent 🎲, it landed on 4]"]
    assert media.parse({"game": {}}, "") is None


def test_album_merge():
    a = media.Incoming(caption="one", files=[media.Attachment("photo", "1", "photo.jpg", "image/jpeg")],
                       album="g")
    b = media.Incoming(caption="two", files=[media.Attachment("photo", "2", "photo.jpg", "image/jpeg")],
                       languages=["ru"], album="g")
    a.merge(b)
    assert a.caption == "one\n\ntwo" and len(a.files) == 2 and a.languages == ["ru"]


# 52-53 outgoing
def _file(mime, size=10, **extra):
    return {"name": "x", "mime": mime, "data": base64.b64encode(b"x" * size).decode(), **extra}


def test_outgoing_method_per_mime():
    m = lambda f, text="": media.plan({"text": text, "file": f}, 42)[0]
    assert m(_file("image/png")).method == "sendPhoto"
    assert m(_file("image/jpeg", 10 * 1024 * 1024 + 1)).method == "sendDocument"
    assert m(_file("image/gif")).method == "sendAnimation"
    assert m(_file("audio/mpeg")).method == "sendAudio"
    v = m(_file("video/mp4"))
    assert v.method == "sendVideo" and v.fields["supports_streaming"] == "true"
    voice = m(_file("audio/ogg", voice={"duration": 7}))
    assert voice.method == "sendVoice" and voice.fields["duration"] == "7" and voice.file_field == "voice"
    assert m(_file("audio/wav")).method == "sendDocument"


def test_long_caption_widget_and_bad_base64():
    steps = media.plan({"text": "c" * 1100, "file": _file("image/png")}, 42)
    assert steps[0].method == "sendPhoto" and "caption" not in steps[0].fields and steps[1] == "c" * 1100
    short = media.plan({"text": "hi", "file": _file("image/png")}, 42)
    assert short[0].fields["caption"] == "hi" and len(short) == 1
    assert media.plan({"widget": {"name": "Clock"}}, 42, widget_text=lambda t: f"W:{t}") == ["W:“Clock”"]
    assert media.plan({"file": {"name": "x", "mime": "image/png", "data": "!!!"}}, 42) == []
    assert media.plan({"text": "only text"}, 42) == ["only text"]


# 54 multipart bytes
def test_multipart_exact_bytes_and_injection():
    body, ctype = api.multipart({"chat_id": "42", "caption": "Привет"}, "photo", 'a"b\\c\n.png', "image/png",
                                b"\x89PNG", boundary="XyZ")
    expected = (b'--XyZ\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n42\r\n'
                + '--XyZ\r\nContent-Disposition: form-data; name="caption"\r\n\r\nПривет\r\n'.encode()
                + b'--XyZ\r\nContent-Disposition: form-data; name="photo"; filename="a_b_c_.png"\r\n'
                  b'Content-Type: image/png\r\n\r\n\x89PNG\r\n--XyZ--\r\n')
    assert body == expected and ctype == "multipart/form-data; boundary=XyZ"
    odd, _ = api.multipart({}, "document", "f", "text/plain\r\nX-Evil: 1", b"", boundary="B")
    assert b"Content-Type: application/octet-stream\r\n" in odd and b"X-Evil" not in odd


# 56 languages
def test_voice_language_candidates():
    assert media.candidates(["en"], ["ru-RU", "en-US", "ru"]) == ["ru", "en"]
    assert media.candidates(["en"], []) == []
    assert media.candidates(["nb"], ["iw-IL", "fil", "jv"]) == ["he", "tl", "jw", "no"]


# 65 webhook summaries
def test_webhook_summaries():
    polling = api.WebhookInfo.parse({"url": "", "pending_update_count": 2,
                                     "allowed_updates": ["message", "callback_query"]})
    assert polling.host is None
    assert polling.summary(["message", "guest_message"]) == \
        "no webhook, updates come by polling; 2 waiting; Telegram doesn't send guest_message yet"
    hooked = api.WebhookInfo.parse({"url": "https://example.com/secret/path", "pending_update_count": 0,
                                    "last_error_message": "Connection refused"})
    assert hooked.summary(["message"]) == \
        "a webhook is set to example.com, so polling gets no updates; 0 waiting; last delivery error: Connection refused"
    complete = api.WebhookInfo.parse({"url": "", "pending_update_count": 0, "allowed_updates": api.ALLOWED_UPDATES})
    assert complete.summary(api.ALLOWED_UPDATES).endswith("Telegram sends every update type Dictator asks for")
    assert api.WebhookInfo.parse({"pending_update_count": 0}) is None
    assert api.WebhookInfo.parse({"url": "https://app5.tgcloud.ai/x"}).is_serverless


# 66 security log
def test_security_log_throttle_and_previews(tmp_path):
    t = security_log.Throttle()
    assert [t.verdict(1, 0) for _ in range(6)] == ["record"] * 4 + ["recordLast", "skip"]
    assert t.verdict(1, 601) == "record"
    msg = private_message("x" * 400, user=7)["message"]
    assert security_log.Suspicious.preview_of(msg) == "x" * 300 + "…"
    assert security_log.Suspicious.preview_of({"photo": [{}], "caption": ""}) == "a photo"
    assert security_log.Suspicious.preview_of({"voice": {}}) == "a voice message"
    log = security_log.SecurityLog(tmp_path / "telegram-bot-security.log")
    for _ in range(6):
        log.record(private_message("hello\nthere", user=7)["message"], 7, "Message from someone else", 1000.0)
    entries = log.tail()
    assert len(entries) == 5
    assert entries[0] == {"action": "bot_ignored", "chat": "Ann @ann · id 7", "date": "1970-01-01T00:16:40Z",
                          "detail": "Message from someone else: hello there", "outcome": "blocked", "source": "bot"}
    assert entries[-1]["detail"].endswith("(more from them in the next 10 minutes isn't logged)")
    raw = (tmp_path / "telegram-bot-security.log").read_text("utf-8").splitlines()[0]
    assert list(json.loads(raw)) == sorted(json.loads(raw))


def test_security_log_is_bounded(tmp_path):
    path = tmp_path / "s.log"
    big = security_log.Suspicious("id 1", "Message from someone else", "y" * 300)
    for i in range(2000):
        security_log.append(path, big, float(i))
    assert path.stat().st_size <= security_log.MAX_BYTES
    for line in path.read_text("utf-8").splitlines():
        json.loads(line)


# HTTP client against the fake server
async def test_client_fallback_not_modified_and_errors(fake_api):
    async with httpx.AsyncClient() as client:
        bot = BotAPI(TOKEN, base=fake_api.base, client=client)
        f = Formatted("hi", [Entity("bold", 0, 2)])
        fake_api.script("sendMessage", (400, {"ok": False, "error_code": 400,
                                              "description": "Bad Request: can't parse entities"}))
        assert await bot.send_message(42, f) == 101
        first, second = fake_api.sent()
        assert "entities" in first and "entities" not in second and second["text"] == "hi"
        assert all("parse_mode" not in p for p in fake_api.sent())
        assert first["link_preview_options"] == {"is_disabled": True}
        fake_api.script("editMessageText", (400, {"ok": False, "error_code": 400,
                                                  "description": "Bad Request: message is not modified"}))
        await bot.edit_message_text(42, 101, f)  # success
        fake_api.script("editMessageText", (400, {"ok": False, "error_code": 400,
                                                  "description": "Bad Request: entities are wrong"}))
        await bot.edit_message_text(42, 101, f)
        assert "entities" not in fake_api.sent("editMessageText")[-1]
        bad = BotAPI("nope", base=fake_api.base, client=client)
        calls = len(fake_api.calls)
        with pytest.raises(APIError) as e:
            await bad.get_me()
        assert e.value.kind == "unauthorized" and len(fake_api.calls) == calls  # no network for implausible
        fake_api.files["f1"] = ("photos/a.jpg", b"abc")
        path, size = await bot.get_file("f1")
        assert (path, size) == ("photos/a.jpg", 3)
        assert await bot.download(path, 10) == b"abc"
        with pytest.raises(APIError) as e:
            await bot.download(path, 2)
        assert e.value.kind == "too_big"
        for unsafe in ("/etc/passwd", "a/../b", "a?b", "a\\b", ""):
            with pytest.raises(APIError):
                await bot.download(unsafe, 10)
        dead = BotAPI(TOKEN, base="http://127.0.0.1:9", client=client)
        with pytest.raises(APIError) as e:
            await dead.get_me()
        assert e.value.kind == "network" and TOKEN not in str(e.value)
