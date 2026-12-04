import asyncio
import json

import pytest

from dictator.contracts import ConfirmRequest, ConfirmResult
from dictator.core.approvals import ApprovalCenter, RememberedAnswers
from dictator.core.config import ConfigStore, HarnessConfig
from dictator.core.journal import Journal
from dictator.core.jsonstore import JsonStore, load_json
from dictator.core.paths import Paths
from dictator.core.secrets import SecretStore


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path).ensure()


def test_config_defaults_and_unknown_keys_survive(paths):
    paths.config.write_text(json.dumps({"model": "x/y", "futureKey": 7, "cpus": "four"}))
    store = ConfigStore(paths)
    cfg = store.load()
    assert cfg.model == "x/y"
    assert cfg.cpus == 2  # wrong type -> default
    assert cfg.provider == "openrouter"
    store.set(cpus=4)
    data = json.loads(paths.config.read_text())
    assert data["futureKey"] == 7 and data["cpus"] == 4


def test_config_provider_inferred_from_base_url():
    assert HarnessConfig.from_json({"llmBaseURL": "https://api.anthropic.com/v1"}).provider == "anthropic"


def test_corrupt_json_is_set_aside(paths):
    p = paths.state_file("x.json")
    p.write_text("{nope")
    assert load_json(p, dict) == {}
    assert not p.exists()
    assert list(paths.state.glob("x.unreadable-*.json"))


def test_jsonstore_update(paths):
    s = JsonStore(paths.state_file("s.json"), dict)
    s.update(lambda d: d.__setitem__("a", 1))
    assert JsonStore(paths.state_file("s.json"), dict).reload() == {"a": 1}


def test_journal_redacts_and_rotates(paths):
    j = Journal(paths.journal)
    j.set_secrets(["sk-verysecret"])
    line = j.write("proxy", "key sk-verysecret\nnext")
    assert "sk-verysecret" not in line and "[secret]" in line and "\n" not in line
    assert j.tail(1)[0] == line


def test_secret_store_roundtrip(paths, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    s = SecretStore(paths.secrets)
    s.set("env:GITHUB_TOKEN", "ghp_x")
    s.set("llm", "sk-1")
    assert s.get("llm") == "sk-1"
    assert s.env_values() == {"GITHUB_TOKEN": "ghp_x"}
    assert sorted(s.names()) == ["env:GITHUB_TOKEN", "llm"]
    assert s.delete("llm") and s.get("llm") is None
    raw = b"".join(p.read_bytes() for p in paths.secrets.iterdir() if p.is_file())
    assert b"ghp_x" not in raw


class Desk:
    def __init__(self, name, answer, delay=0.0):
        self.name, self.answer, self.delay, self.resolved_with = name, answer, delay, None

    async def ask(self, request):
        await asyncio.sleep(self.delay)
        return self.answer

    async def resolved(self, request, result):
        self.resolved_with = result


async def test_first_desk_wins_and_always_is_remembered(paths):
    center = ApprovalCenter(RememberedAnswers(paths.state_file("ra.json")))
    slow, fast = Desk("ui", ConfirmResult("declined"), 0.5), Desk("bot", ConfirmResult("approved", always=True), 0.01)
    center.add_desk(slow)
    center.add_desk(fast)
    r = await center.confirm(ConfirmRequest(kind="send_message", title="Send to Bob", remote_ok=True))
    assert r.answer == "approved" and slow.resolved_with is r
    again = await center.confirm(ConfirmRequest(kind="send_message", title="Send to Bob", remote_ok=True))
    assert again.answered_by == "remembered"


async def test_bot_desk_skipped_for_local_only_kinds_and_timeout(paths):
    center = ApprovalCenter(RememberedAnswers(paths.state_file("ra.json")))
    bot = Desk("bot", ConfirmResult("approved"))
    center.add_desk(bot)
    r = await center.confirm(ConfirmRequest(kind="loosen", title="Full access", lifetime=0.1))
    assert r.answer == "declined" and r.answered_by == "no-desk"
    center.add_desk(Desk("ui", None))
    r = await center.confirm(ConfirmRequest(kind="loosen", title="Full access", lifetime=0.1))
    assert r.answer == "expired"


async def test_lockdown_ignores_remembered_allow(paths):
    lock = {"on": False}
    center = ApprovalCenter(RememberedAnswers(paths.state_file("ra.json")), lockdown=lambda: lock["on"])
    center.remembered.remember("script|Open link", "approved")
    lock["on"] = True
    center.add_desk(Desk("ui", ConfirmResult("declined")))
    r = await center.confirm(ConfirmRequest(kind="script", title="Open link"))
    assert r.answer == "declined"
