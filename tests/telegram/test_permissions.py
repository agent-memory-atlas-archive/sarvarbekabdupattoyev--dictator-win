"""telegram-permissions.json, the decision (Allow/Ask/Never, Full Access, Lockdown, plan, eval chats), hard rules."""

from __future__ import annotations

import json

import pytest

from dictator.telegram.permissions import (
    CallInfo,
    PermissionStore,
    TelegramPermissions,
    check_target,
    decide,
    is_eval_chat,
)

EVAL = "-77777" + "0" * 17


def d(p, action, **kw):
    return decide(p, CallInfo(action=action, **kw)).verdict


def test_defaults_read_allowed_write_asks():
    p = TelegramPermissions()
    assert d(p, "read_messages") == "allow"
    assert d(p, "send_message") == "ask"
    assert d(p, "delete_messages") == "ask"
    assert d(p, "nonexistent") == "deny"


def test_file_roundtrip_and_full_access_needs_version_2():
    p = TelegramPermissions.from_json(
        {
            "version": 1,
            "fullAccess": True,
            "actions": {"send_message": "allow"},
            "blockedChats": ["@ex"],
            "maxMessages": 50,
        }
    )
    assert p.fullAccess is False
    assert p.actions["send_message"] == "allow" and p.blockedChats == ["@ex"] and p.maxMessages == 50
    assert TelegramPermissions.from_json({"version": 2, "fullAccess": True}).fullAccess is True
    data = TelegramPermissions(fullAccess=True).to_json()
    assert data["version"] == 2 and data["fullAccess"] is True
    assert TelegramPermissions.from_json({"maxMessages": 500}).maxMessages == 30
    assert TelegramPermissions.from_json({"actions": {"send_message": "yes"}}).actions["send_message"] == "confirm"


def test_full_access_runs_sends_but_still_asks_for_dangerous():
    p = TelegramPermissions(fullAccess=True)
    for action in ("send_message", "send_file", "forward_messages", "react", "pin_message", "send_poll"):
        assert d(p, action) == "allow", action
    for action in (
        "edit_message",
        "delete_messages",
        "block_user",
        "leave_chat",
        "set_privacy",
        "set_admin",
        "restrict_member",
        "share_live_location",
        "clear_history",
        "delete_chat",
        "remove_member",
    ):
        assert d(p, action) == "ask", action


@pytest.mark.parametrize("source", ["hook", "watch", "schedule", "task"])
def test_full_access_still_asks_for_automated_writes(source):
    p = TelegramPermissions(fullAccess=True)
    assert d(p, "send_message", source=source) == "ask"
    assert d(p, "read_messages", source=source) == "allow"


def test_explicit_allow_still_asks_for_automated_write():
    p = TelegramPermissions()
    p.actions["send_message"] = "allow"
    assert d(p, "send_message") == "allow"
    assert d(p, "send_message", source="hook") == "ask"


def test_never_and_disabled():
    p = TelegramPermissions()
    p.actions["read_messages"] = "deny"
    dec = decide(p, CallInfo(action="read_messages"))
    assert dec.verdict == "deny" and "Never" in dec.reason
    p = TelegramPermissions(enabled=False)
    assert d(p, "list_chats") == "deny"
    assert d(TelegramPermissions(fullAccess=True, actions={"send_message": "deny"}), "send_message") == "deny"


def test_lockdown_only_reads_with_allow_rule():
    p = TelegramPermissions(fullAccess=True)
    assert d(p, "read_messages", lockdown=True) == "allow"
    assert d(p, "send_message", lockdown=True) == "deny"
    assert d(p, "download_control", lockdown=True) == "deny"  # interactive
    assert d(p, "addon_new", lockdown=True) == "deny"  # building
    reason = decide(p, CallInfo(action="send_message", lockdown=True)).reason
    assert "Lockdown" in reason


def test_eval_chats_are_read_only():
    assert is_eval_chat(EVAL) and not is_eval_chat("-77777") and not is_eval_chat("42-7")
    p = TelegramPermissions(fullAccess=True)
    assert d(p, "list_chats", chat=EVAL) == "allow"
    assert d(p, "send_message", chat=EVAL) == "deny"
    assert d(p, "read_messages", chat=EVAL) == "deny"  # not in EvalChats.readActions


def test_plan_turn_refuses_writes():
    p = TelegramPermissions(fullAccess=True)
    assert d(p, "send_message", plan=True) == "deny"
    assert d(p, "read_messages", plan=True) == "allow"


def test_mass_writes_always_ask():
    p = TelegramPermissions()
    p.actions["forward_messages"] = "allow"
    assert d(p, "forward_messages", bulk=3) == "allow"
    assert d(p, "forward_messages", bulk=30) == "ask"
    assert d(TelegramPermissions(fullAccess=True), "add_members", bulk=20) == "ask"


def test_read_with_write_args_is_a_write():
    p = TelegramPermissions()
    assert d(p, "default_auto_delete") == "allow"
    assert d(p, "default_auto_delete", params={"period": 86400}) == "ask"
    assert d(p, "archive_settings", params={"archive_new": True}, lockdown=True) == "deny"
    assert d(p, "default_auto_delete", params={"period": 86400}, plan=True) == "deny"


def test_hard_rules():
    p = TelegramPermissions(fullAccess=True, blockedChats=["@boss", "-1003001"])
    assert "Secret chats" in check_target(p, peer_id=5, names=[], secret=True)
    assert "777000" in check_target(p, peer_id=777000, names=["Telegram"])
    assert "blocked" in check_target(p, peer_id=9, names=["Boss", "boss"])
    assert "blocked" in check_target(p, peer_id=-1003001, names=["Family"])
    assert check_target(p, peer_id=42, names=["Ali", "ali"]) is None


def test_cli_verbs_and_loosening():
    p = TelegramPermissions()
    q = p.applied(["set", "send_message", "allow"])
    assert q.actions["send_message"] == "allow" and p.actions["send_message"] == "confirm"
    assert p.loosens(q) and not q.loosens(p)
    blocked = p.applied(["block", "@Boss"])
    assert blocked.blockedChats == ["@boss"] and not p.loosens(blocked) and blocked.loosens(p)
    assert p.loosens(p.applied(["full-access", "on"]))
    assert not p.loosens(p.applied(["max-messages", "10"])) and p.loosens(p.applied(["max-messages", "60"]))
    assert p.applied(["disable"]).enabled is False
    with pytest.raises(ValueError):
        p.applied(["set", "nope", "allow"])
    with pytest.raises(ValueError):
        p.applied(["max-messages", "500"])


def test_store_roundtrip_and_cache(tmp_path):
    store = PermissionStore(tmp_path / "telegram-permissions.json")
    assert store.load().fullAccess is False
    store.change(lambda p: p.applied(["full-access", "on"]))
    raw = json.loads((tmp_path / "telegram-permissions.json").read_text(encoding="utf-8"))
    assert raw["version"] == 2 and raw["fullAccess"] is True
    assert store.load().fullAccess is True


class FakeSealState:
    """Stands in for core.seal.StateSeal: a loosening edit made outside the app is cut back to the sealed state."""

    def __init__(self):
        self.registered = None
        self.trusted = None
        self.writes = 0

    def register(self, cls, path, reader):
        self.registered = (cls.seal_name, path)

    def resolve(self, edited, path, rewrite=None):
        if self.trusted is None:
            return edited, True
        base = type(edited).from_seal_object(self.trusted)
        resolved = edited.meet(base)
        if rewrite and resolved.seal_object() != edited.seal_object():
            rewrite(resolved)
        return resolved, True

    def refuse_while_locked(self, path):
        return None

    def did_write(self, state, path=None):
        self.trusted = state.seal_object()
        self.writes += 1


def test_seal_ignores_outside_loosening(tmp_path):
    seal = FakeSealState()
    path = tmp_path / "telegram-permissions.json"
    store = PermissionStore(path, seal=type("Seals", (), {"state": seal})())
    assert seal.registered == ("telegram-permissions", path)
    store.save(TelegramPermissions())
    assert seal.writes == 1
    data = json.loads(path.read_text(encoding="utf-8"))
    data["fullAccess"] = True
    data["actions"]["delete_messages"] = "allow"
    path.write_text(json.dumps(data), encoding="utf-8")
    store._cache = None
    p = store.load()
    assert p.fullAccess is False and p.actions["delete_messages"] == "confirm"


def test_store_works_without_seal_component(tmp_path):
    store = PermissionStore(tmp_path / "p.json", seal=None)
    store.save(TelegramPermissions(maxMessages=40))
    assert store.load().maxMessages == 40


def test_meet_and_strictest_match_seal_semantics():
    a = TelegramPermissions(fullAccess=True, blockedChats=["@a"], maxMessages=50)
    b = TelegramPermissions(fullAccess=False, blockedChats=["@b"], maxMessages=20)
    m = a.meet(b)
    assert m.fullAccess is False and set(m.blockedChats) == {"@a", "@b"} and m.maxMessages == 20
    s = TelegramPermissions(actions={"read_messages": "allow"}).strictest()
    assert s.actions["read_messages"] == "confirm" and s.fullAccess is False
