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
    sealed = ConfigGuards(lockdown=False, internet=False, autoApprove=True)
    edited = ConfigGuards(lockdown=False, internet=True, autoApprove=True)
    met = edited.meet(sealed)
    assert met.internet is False and met.autoApprove is True
    strict = edited.strictest()
    assert strict.lockdown and not strict.internet and not strict.autoApprove and not strict.bypassPermissions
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
    seals.save_config(internet=False)
    rejected = []
    seals.state.on_rejected = lambda f, a: rejected.append((f, a))
    # outside edit that loosens: internet on
    data = json.loads(harness.paths.config.read_text())
    data.update(internet=True, model="x/y")
    harness.paths.config.write_text(json.dumps(data))
    assert seals.check_config(force=True) is True
    cfg = store.load()
    assert cfg.internet is False and cfg.model == "x/y"
    assert rejected and rejected[0][0] == "config.json" and rejected[0][1]
    assert list(harness.paths.home.glob("config.rejected-*.json"))
    # outside edit that tightens: kept
    data = json.loads(harness.paths.config.read_text())
    data.update(autoApprove=False)
    harness.paths.config.write_text(json.dumps(data))
    seals.check_config(force=True)
    assert store.load().autoApprove is False
    # a fresh process (new seal object) keeps the sealed state
    again = Seals(harness)
    again.migrate()
    data = json.loads(harness.paths.config.read_text())
    data.update(autoApprove=True)
    harness.paths.config.write_text(json.dumps(data))
    again.check_config(force=True)
    assert store.load().autoApprove is False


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
    assert cfg.lockdown is True and cfg.internet is False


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


def test_strictest_settings_while_locked_are_never_written(harness):
    """Key unreadable: the strictest settings apply in memory; an unrelated save must not put them in config.json."""
    from dictator.core.harness import Harness

    harness.config_store.set(internet=True, autoApprove=True, lockdown=False)
    first = Seals(harness)
    first.migrate()                                    # sealed while the key was readable
    # next launch: the key can't be read (DPAPI not ready)
    again = Harness(harness.paths)
    again.secrets = harness.secrets
    harness.secrets.fail = True
    seals = Seals(again)
    seals.migrate()
    cfg = again.config
    assert (cfg.lockdown, cfg.internet, cfg.autoApprove) == (True, False, False)
    again.config_store.set(model="some/other-model")   # an unrelated app-side change
    seals.save_config(language="ru")                   # also through the seal
    disk = json.loads(harness.paths.config.read_text())
    assert disk["model"] == "some/other-model" and disk["language"] == "ru"
    assert (disk["lockdown"], disk["internet"], disk["autoApprove"]) == (False, True, True)
    cfg = again.config
    assert (cfg.lockdown, cfg.internet, cfg.autoApprove) == (True, False, False)
    # a later check of the file still applies the strictest values in memory only
    assert seals.check_config(force=True) is False
    assert again.config.lockdown is True and json.loads(harness.paths.config.read_text())["lockdown"] is False
    # the key is back: the file's own (sealed) values apply again, nothing was rejected or rewritten
    harness.secrets.fail = False
    rejected = []
    seals.state.on_rejected = lambda f, a: rejected.append(f)
    seals.save_config(autoApprove=False)
    disk = json.loads(harness.paths.config.read_text())
    assert (disk["lockdown"], disk["internet"], disk["autoApprove"]) == (False, True, False)
    assert (again.config.lockdown, again.config.internet) == (False, True) and not again.config_store.held
    assert rejected == [] and not list(harness.paths.home.glob("config.rejected-*.json"))


def test_held_config_values_end_with_an_explicit_change(harness):
    store = harness.config_store
    store.set(internet=True)
    store.hold(internet=False, lockdown=True)
    store.set(lockdown=False)                          # written as given; internet keeps its file value
    disk = json.loads(harness.paths.config.read_text())
    assert disk["lockdown"] is False and disk["internet"] is True
    assert store.config.internet is False and store.config.lockdown is False and store.held
    store.load()
    assert store.config.internet is True and not store.held


def test_seal_from_before_0_6_1_with_a_daily_limit_is_still_trusted(harness, seals):
    """0.6.0 sealed "dailyRequestLimit" too; that seal must keep verifying, and the old key leaves config.json."""
    obj = ConfigGuards.from_config(harness.config).seal_object()
    seals.state._write_snapshot({"config": {**obj, "dailyRequestLimit": 100}})
    harness.config_store.save()
    data = json.loads(harness.paths.config.read_text())
    data["dailyRequestLimit"] = 100
    harness.paths.config.write_text(json.dumps(data))
    rejected = []
    fresh = Seals(harness)
    fresh.state.on_rejected = lambda f, a: rejected.append(f)
    fresh.migrate()
    assert fresh.check_config(force=True) is True
    assert rejected == [] and harness.config.lockdown is False
    assert not hasattr(harness.config, "dailyRequestLimit")
    fresh.save_config(language="en")
    assert "dailyRequestLimit" not in json.loads(harness.paths.config.read_text())


def test_app_side_guarded_save_sticks(harness, seals):
    """Settings > Agent computer saves internet/auto-approve through the seal, so its next check keeps them."""
    harness.components["seal"] = seals
    seals.save_config(internet=False, autoApprove=False)
    harness.save_guarded(internet=True, autoApprove=True)
    assert seals.check_config(force=True) is True
    assert (harness.config.internet, harness.config.autoApprove) == (True, True)


def test_lockdown_switch_restores_and_lets_bypass_work(harness, seals):
    harness.components["seal"] = seals
    harness.save_guarded(internet=True, autoApprove=True, bypassPermissions=True)
    assert harness.bypass_permissions() is True
    harness.set_lockdown(True)
    cfg = harness.config
    assert (cfg.lockdown, cfg.internet, cfg.autoApprove) == (True, False, False)
    assert cfg.lockdownRestore == {"internet": True, "autoApprove": True}
    assert harness.bypass_permissions() is False and harness.bypass_permissions("some-chat") is False
    harness.set_lockdown(False)
    assert seals.check_config(force=True) is True          # sealed: the seal doesn't take it back
    cfg = harness.config
    assert (cfg.lockdown, cfg.lockdownRestore, cfg.internet, cfg.autoApprove) == (False, None, True, True)
    assert harness.bypass_permissions() is True


def test_lockdown_from_the_strictest_fallback_can_be_turned_off(harness, seals):
    """The 0.6.0 case: an untrusted seal put Lockdown on; switching it off in the app must stick."""
    harness.components["seal"] = seals
    harness.save_guarded(bypassPermissions=True)
    path = harness.paths.seals / "state-seal.json"
    snap = json.loads(path.read_text())
    snap["mac"] = "0" * 64
    path.write_text(json.dumps(snap))
    fresh = Seals(harness)
    harness.components["seal"] = fresh
    fresh.migrate()
    assert harness.config.lockdown is True and harness.bypass_permissions() is False
    harness.set_lockdown(False)
    harness.set_bypass_permissions(True)
    again = Seals(harness)                                  # next launch
    harness.components["seal"] = again
    again.migrate()
    assert again.check_config(force=True) is True
    assert harness.config.lockdown is False and harness.bypass_permissions() is True
