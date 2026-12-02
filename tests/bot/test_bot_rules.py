"""Study 04 §23 cases 1-13: token, redaction, errors, pairing, classify, refusals, split, backoff, machine."""
import pytest

from dictator.telegram.bot import api, fmt, rules
from dictator.telegram.bot.api import APIError

from .conftest import TOKEN, private_message

T0 = 1_700_000_000.0


# 1 token plausibility
@pytest.mark.parametrize("raw", [TOKEN, f"  {TOKEN}\n"])
def test_plausible_tokens(raw):
    assert api.is_plausible(api.normalize_token(raw))


@pytest.mark.parametrize("raw", ["", "nocolon", "12ab5:" + "A" * 35, "123456:short", "123456: " + "A" * 35,
                                 "123456:/../" + "A" * 33])
def test_implausible_tokens(raw):
    assert not api.is_plausible(api.normalize_token(raw))


# 2 redaction
def test_redaction():
    assert api.redact(f"https://api.telegram.org/bot{TOKEN}/getUpdates") == \
        "https://api.telegram.org/bot[bot token]/getUpdates"
    err = APIError("network", 0, f"failed for {TOKEN}")
    assert TOKEN not in str(err) and "[bot token]" in str(err)


# 3 error table
def _err(status, body):
    import json

    with pytest.raises(APIError) as e:
        APIError.from_response(status, json.dumps(body).encode() if not isinstance(body, bytes) else body)
    return e.value


def test_error_table():
    assert APIError.from_response(200, b'{"ok":true,"result":{"a":1}}') == {"a": 1}
    assert _err(401, {"ok": False, "error_code": 401, "description": "Unauthorized"}).kind == "unauthorized"
    assert _err(404, {"ok": False, "error_code": 404, "description": "Not Found"}).kind == "unauthorized"
    e = _err(404, {"ok": False, "error_code": 404, "description": "Not Found: method not found"})
    assert e.kind == "refused" and e.code == 404
    e = _err(409, {"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates"})
    assert e.kind == "conflict" and "other getUpdates" in e.description and e.transient
    e = _err(429, {"ok": False, "error_code": 429, "description": "Too Many", "parameters": {"retry_after": 17}})
    assert e.kind == "rate_limited" and e.retry_after == 17 and e.transient
    assert _err(429, {"ok": False, "error_code": 429, "description": "x"}).retry_after == 5
    e = _err(502, b"<html>bad gateway</html>")
    assert e.kind == "server" and e.transient
    e = _err(400, {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})
    assert e.kind == "refused" and not e.transient
    assert _err(413, {"ok": False, "error_code": 413, "description": "Request Entity Too Large"}).kind == "too_big"
    assert _err(400, {"ok": False, "error_code": 400, "description": "Bad Request: file is too big"}).kind == "too_big"
    assert _err(200, b"not json").kind == "malformed"
    assert _err(200, {"ok": True}).kind == "malformed"
    assert _err(400, {"ok": False, "error_code": 400,
                      "description": "Bad Request: can't parse entities"}).is_rejected_formatting
    assert _err(400, {"ok": False, "error_code": 400, "description": "Bad Request: message is not modified: "
                      "specified new message content"}).is_not_modified
    assert not APIError("unauthorized").transient and not APIError("too_big").transient


# 4 pairing basics
def _pairing(value="ABCDEFGH"):
    p = rules.Pairing()
    seq = iter(rules.ALPHABET.index(c) for c in value)
    code = p.begin(T0, random=lambda n: next(seq))
    return p, code


def test_pairing_accepts_dash_and_lowercase_once():
    p, code = _pairing()
    assert code.display == "ABCD-EFGH"
    assert p.attempt("abcd-efgh", 1, T0 + 1) == "paired"
    assert p.attempt("ABCDEFGH", 1, T0 + 2) == "noCode"


def test_pairing_lifetime():
    p, _ = _pairing()
    assert p.active(T0 + 599) is not None
    assert p.active(T0 + 600) is None
    assert p.attempt("ABCDEFGH", 1, T0 + 600) == "expired"
    assert p.attempt("ABCDEFGH", 1, T0 + 601) == "noCode"


def test_random_codes_distinct_and_in_alphabet():
    codes = {rules.Pairing().begin(T0).value for _ in range(20)}
    assert len(codes) == 20
    assert all(len(c) == 8 and all(ch in rules.ALPHABET for ch in c) for c in codes)
    assert not rules.Pairing.well_formed("ABCDEFGI")


# 5 limits
def test_five_wrong_per_sender_limits_only_that_sender():
    p, _ = _pairing()
    for i in range(5):
        assert p.attempt("ZZZZZZZZ", 1, T0 + i) == "wrong"
    assert p.attempt("ABCDEFGH", 1, T0 + 10) == "limited"
    assert p.attempt("ABCDEFGH", 2, T0 + 10) == "paired"


def test_twenty_wrong_burn_the_code():
    p, _ = _pairing()
    for i in range(20):
        assert p.attempt("ZZZZZZZZ", 100 + i, T0 + i) == "wrong"
    assert p.burned
    assert p.attempt("ABCDEFGH", 999, T0 + 30) == "noCode"


def test_limit_window_expires():
    p, _ = _pairing()
    for i in range(5):
        p.attempt("ZZZZZZZZ", 1, T0 + i)
    assert p.attempt("ABCDEFGH", 1, T0 + 100) == "limited"
    p.begin(T0 + 605)
    assert p.attempt("YYYYYYYY", 1, T0 + 606) == "wrong"


def test_malformed_and_deep_links_never_count():
    p, _ = _pairing()
    for _ in range(30):
        assert p.attempt("promo", 1, T0) == "malformed"
    assert p.code is not None and p.code.failures == 0
    assert p.attempt("ABCDEFGH", 1, T0) == "paired"


# 6-9 classify
OWNER = rules.Owner(42, 42, "Ann")


def c(update, owner=OWNER, now=None):
    import time

    return rules.classify(update, owner, now or time.time())


def test_classify_owner_and_strangers():
    assert c(private_message("hello")).kind == "owner"
    assert c(private_message("hello", user=7)).kind == "stranger"
    other_chat = private_message("hello")
    other_chat["message"]["chat"]["id"] = 43
    assert c(other_chat).reason == "not a person's own private chat"
    for kind in ("group", "supergroup", "channel"):
        u = private_message("x")
        u["message"]["chat"] = {"id": -100, "type": kind}
        assert c(u).reason == f"{kind} chat"
    bot = private_message("x")
    bot["message"]["from"]["is_bot"] = True
    assert c(bot).kind == "ignore"
    sc = private_message("x", sender_chat={"id": -5})
    assert c(sc).kind == "ignore"
    assert c({"update_id": 1, "edited_message": {}}).reason == "edited_message"
    assert c({"update_id": 1, "channel_post": {}}).reason == "channel_post"
    assert c({"update_id": 1, "callback_query": {}}).reason == "callback_query"


def test_forwarded_and_via_bot():
    assert c(private_message("x", forward_origin={"type": "user"})).reason == "forwarded"
    assert c(private_message("x", forward_from={"id": 1})).reason == "forwarded"
    assert c(private_message("x", via_bot={"id": 5})).reason == "via_bot"
    assert c(private_message("x", user=7, forward_origin={})).reason == "forwarded message from a stranger"
    assert c(private_message("x", user=7, via_bot={})).reason == "via-bot message from a stranger"
    assert c(private_message("/pair ABCDEFGH", user=7, forward_origin={}), owner=None).kind == "ignore"
    assert c(private_message("/pair ABCDEFGH", sender_business_bot={"id": 3}), owner=None).kind == "ignore"
    assert c(private_message("x", is_from_offline=True)).reason == "a business bot's or away message"


def test_pair_commands_only_while_unpaired():
    assert c(private_message("/pair abcd-efgh", user=7), owner=None).kind == "pair"
    assert c(private_message("/start ABCDEFGH", user=7), owner=None).text == "ABCDEFGH"
    assert c(private_message("/pair@dict_bot ABCDEFGH", user=7), owner=None).kind == "pair"
    assert c(private_message("/start", user=7), owner=None).kind == "stranger"
    assert c(private_message("/pair X", user=7)).kind == "stranger"
    assert c(private_message("/pair")).reason == "already_paired"


def test_owner_commands_and_notices():
    import time

    assert c(private_message("/stop")).kind == "ownerStop"
    assert c(private_message("/start")).kind == "ownerHello"
    assert c(private_message("/help")).kind == "ownerHello"
    r = c(private_message("/goal x"))
    assert r.kind == "owner" and r.text == "/goal x"
    assert c(private_message(None, photo=[])).reason == "unsupported"
    assert c(private_message("hi", date=time.time() - 605)).reason == "stale"
    assert c(private_message("   ")).reason == "unsupported"
    assert c(private_message(None, game={"title": "x"})).reason == "unsupported"


# 10 refusals throttle
def test_refusal_throttle():
    r = rules.Refusals()
    assert r.should_log(1, T0)
    assert not r.should_log(1, T0 + 599)
    assert r.should_log(1, T0 + 600)
    for i in range(rules.REFUSAL_CAPACITY):
        r.should_log(1000 + i, T0 + 700)
    assert not r.should_log(99999, T0 + 701)


# 11 split
def test_reply_split():
    assert fmt.reply_split("  short  ") == ["short"]
    assert fmt.reply_split(" \n ") == []
    words = " ".join(f"word{i}" for i in range(1500))
    parts = fmt.reply_split(words)
    assert " ".join(parts) == words and all(fmt.u16(p) <= 4000 for p in parts)
    assert [len(p) for p in fmt.reply_split("x" * 9000)] == [4000, 4000, 1000]
    thumbs = fmt.reply_split("👍" * 3000)
    assert "".join(thumbs) == "👍" * 3000 and all(fmt.u16(p) <= 4000 for p in thumbs)


# 12 backoff
def test_backoff():
    b = rules.Backoff()
    assert [b.delay(i) for i in range(1, 9)] == [1, 2, 4, 8, 16, 32, 60, 60]
    assert b.delay(1, 17) == 17
    assert b.delay(7, 3) == 60
    assert b.delay(1, 100000) == 3600


# 13 machine
def test_machine_transitions():
    m = rules.Machine()
    assert not m.handle("validated")
    assert m.handle("start") and m.state == "validating"
    assert m.handle("transient", 10, error=APIError("network", 0, "x"))
    assert m.state == "backoff" and m.until == 11 and m.attempt == 1
    assert m.handle("elapsed") and m.state == "validating"
    assert m.handle("validated") and m.state == "polling" and m.attempt == 0
    m.handle("transient", 20, error=APIError("server", 502))
    assert m.handle("elapsed") and m.state == "polling"  # a polling error doesn't re-run getMe
    assert m.handle("polled") and m.attempt == 0
    assert m.handle("rejected", reason="bad token") and m.state == "failed"
    assert not m.handle("elapsed") and not m.handle("polled")  # a failed bot doesn't retry on its own
    assert m.handle("start") and m.state == "validating"
    assert m.handle("stop") and m.state == "off" and not m.is_running


def test_agent_chat_ids():
    assert rules.agent_chat(-1001234567890) == (2 << 32) | 1234567890
    assert rules.agent_chat(-4567) == (1 << 32) | 4567
    assert rules.agent_chat(42) == 42


def test_group_classification():
    import time

    def g(text, **kw):
        u = private_message(text, **kw)
        u["message"]["chat"] = {"id": -1001, "type": "supergroup", "title": "Team", "is_forum": True}
        u["message"]["ephemeral_message_id"] = 9
        u["message"]["message_thread_id"] = 5
        return u

    r = c(g("/TLDR@dict_bot last hour"))
    assert r.kind == "ownerCommand" and r.command.kind == "tldr" and r.command.argument == "last hour"
    assert r.command.thread == 5 and r.command.title == "Team"
    assert c(g("what's up")).command.kind == "ask"
    assert c(g("/weird")).reason == "an unknown group command"
    assert c(g("x", user=7)).kind == "stranger"
    assert c(g("x"), owner=None).kind == "stranger"
    assert c(g("x", date=time.time() - 120)).kind == "ignore"
    plain = private_message("x")
    plain["message"]["chat"] = {"id": -1001, "type": "group"}
    assert c(plain).reason == "group chat"
