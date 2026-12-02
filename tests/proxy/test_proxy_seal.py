from __future__ import annotations

import json

import pytest

from dictator.core.seal import (
    ConfigGuards,
    SealLocked,
    Seals,
    StateSeal,
    TelegramPermissionsState,
    pairing_seal,
    pairing_verify,
)


def test_config_guards_meet_and_strictest():
    sealed = ConfigGuards(lockdown=False, internet=False, autoApprove=True, dailyRequestLimit=50)
    edited = ConfigGuards(lockdown=False, internet=True, autoApprove=True, dailyRequestLimit=0)
    met = edited.meet(sealed)
    assert met.internet is False and met.dailyRequestLimit == 50
    strict = edited.strictest()
    assert strict.lockdown and not strict.internet and strict.dailyRequestLimit == 100
    locked = ConfigGuards(lockdown=True, lockdownRestore={"internet": True, "autoApprove": True}, internet=False,
                          autoApprove=False)
    assert locked.meet(edited).lockdownRestore == {"internet": True, "autoApprove": True}
    assert ConfigGuards.from_seal_object(edited.seal_object()) == edited


def test_telegram_permissions_meet():
    a = TelegramPermissionsState(actions={"send": "allow", "read": "allow"}, maxMessages=50, fullAccess=True)
    b = TelegramPermissionsState(actions={"send": "confirm"}, blockedChats=["X"], maxMessages=30)
    m = a.meet(b)
    assert m.actions == {"send": "confirm", "read": "deny"} and m.maxMessages == 30 and not m.fullAccess
    assert m.blockedChats == ["X"]


@pytest.fixture
def seals(harness):
    s = Seals(harness)
    s.migrate()
    return s


def test_first_seal_then_loosening_rejected_and_tightening_kept(harness, seals):
    store = harness.config_store
    assert (harness.paths.seals / "sealed").exists()
    seals.save_config(internet=False, dailyRequestLimit=200)
    rejected = []
    seals.state.on_rejected = lambda f, a: rejected.append((f, a))
    # outside edit that loosens: internet on, limit unlimited
    data = json.loads(harness.paths.config.read_text())
    data.update(internet=True, dailyRequestLimit=0, model="x/y")
    harness.paths.config.write_text(json.dumps(data))
    assert seals.check_config(force=True) is True
    cfg = store.load()
    assert cfg.internet is False and cfg.dailyRequestLimit == 200 and cfg.model == "x/y"
    assert rejected and rejected[0][0] == "config.json" and rejected[0][1]
    assert list(harness.paths.home.glob("config.rejected-*.json"))
    # outside edit that tightens: kept
    data = json.loads(harness.paths.config.read_text())
    data.update(dailyRequestLimit=20)
    harness.paths.config.write_text(json.dumps(data))
    seals.check_config(force=True)
    assert store.load().dailyRequestLimit == 20
    # a fresh process (new seal object) keeps the sealed state
    again = Seals(harness)
    again.migrate()
    data = json.loads(harness.paths.config.read_text())
    data.update(dailyRequestLimit=1000)
    harness.paths.config.write_text(json.dumps(data))
    again.check_config(force=True)
    assert store.load().dailyRequestLimit == 20


def test_tampered_snapshot_means_strictest(harness, seals):
    path = harness.paths.seals / "state-seal.json"
    snap = json.loads(path.read_text())
    snap["files"]["config"]["lockdown"] = False
    snap["files"]["config"]["internet"] = True
    snap["mac"] = "0" * 64
    path.write_text(json.dumps(snap))
    fresh = Seals(harness)
    fresh.migrate()
    cfg = harness.config_store.load()
    assert cfg.lockdown is True and cfg.internet is False and cfg.dailyRequestLimit == 100


def test_unreadable_key_refuses_guarded_writes(harness, seals):
    fresh = Seals(harness)
    harness.secrets.fail = True
    with pytest.raises(SealLocked):
        fresh.save_config(lockdown=False)
    assert fresh.state.can_verify is False
    edited = ConfigGuards(internet=True)
    state, verified = fresh.state.resolve(edited, harness.paths.config)
    assert verified is False and state.lockdown is True and state.internet is False


def test_generic_state_registration(harness, tmp_path):
    seal = StateSeal(tmp_path / "seals", harness.secrets)
    path = tmp_path / "telegram-permissions.json"
    current = {"v": TelegramPermissionsState(actions={"send": "confirm"})}
    seal.register(TelegramPermissionsState, path, lambda: current["v"])
    path.write_text("{}")
    seal.migrate()
    loosened = TelegramPermissionsState(actions={"send": "allow"}, fullAccess=True)
    written = []
    state, ok = seal.resolve(loosened, path, rewrite=written.append)
    assert ok and state.actions["send"] == "confirm" and not state.fullAccess and written
    seal.did_write(loosened, path)  # the app itself loosened it: trusted
    assert seal.resolve(loosened, path)[0] == loosened


def test_pairing(harness, seals):
    key = b"k" * 32
    assert pairing_verify(pairing_seal(key), key) and not pairing_verify(pairing_seal(key), b"x" * 32)
    assert seals.pairing_state() == "unpaired"
    assert seals.mark_paired() is True
    assert seals.pairing_state() == "paired"
    harness.config_store.set(pairingSeal="AAAA")
    assert seals.pairing_state() == "unpaired"
    seals.mark_paired()
    seals.unpair()
    assert seals.pairing_state() == "unpaired"
    harness.config_store.set(paired=True, pairingSeal=pairing_seal(key))
    assert seals.pairing_state() == "unpaired"  # key rotated on unpair
    seals.pairing_keys._cached = None
    harness.secrets.fail = True
    assert seals.pairing_state() == "unverified"
