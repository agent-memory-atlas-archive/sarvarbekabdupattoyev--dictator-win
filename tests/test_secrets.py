"""core.secrets: file names that can't collide on NTFS, and the move away from the old base64 file names."""
import base64
import errno
import os
import string
import sys
import time
from pathlib import Path

import pytest

from dictator.core import secrets as secrets_mod
from dictator.core.jsonstore import atomic_write_bytes
from dictator.core.secrets import SecretStore, SecretStoreError


@pytest.fixture(autouse=True)
def insecure(monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")   # ignored on Windows, which uses DPAPI


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "secrets"


class Log(list):
    def __call__(self, message):
        self.append(message)


class Killed(BaseException):
    """The process dying mid-move: nothing in the store catches it."""


def die(*_args, **_kwargs):
    raise Killed


def refuse(*_args, **_kwargs):
    raise PermissionError(errno.EACCES, "locked by another program")


def case_insensitive(folder: Path) -> bool:
    probe = folder.parent / "Case-Probe"
    probe.write_bytes(b"")
    try:
        return (folder.parent / "case-probe").exists()
    finally:
        probe.unlink()


def old_stem(name: str) -> str:
    return base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")


def old_file(folder: Path, name: str) -> Path:
    return folder / f"{old_stem(name)}.bin"


def new_file(folder: Path, name: str) -> Path:
    return folder / f"{secrets_mod._stem(name)}.secret"


def put_old(folder: Path, name: str, value: str) -> None:
    """Save a secret the way versions before the fix did: an atomic replace onto `<base64 of the name>.bin`."""
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        blob = secrets_mod._dpapi_protect(value.encode())
    else:
        blob = secrets_mod._FileKeyCipher(folder).protect(value.encode())
    atomic_write_bytes(old_file(folder, name), blob)


def assert_no_values(log: Log, *values: str) -> None:
    text = "\n".join(log)
    for value in values:
        assert value not in text


def files(folder: Path, pattern: str) -> list[str]:
    return sorted(p.name for p in folder.glob(pattern))


# --- the collision ---
def test_names_differing_only_in_letter_case_keep_their_own_values(folder):
    assert old_stem("env:AE") != old_stem("env:A_")
    assert old_stem("env:AE").lower() == old_stem("env:A_").lower()   # one file on NTFS before the fix
    s = SecretStore(folder)
    s.set("env:AE", "value-ae")
    s.set("env:A_", "value-a_")
    assert s.get("env:AE") == "value-ae" and s.get("env:A_") == "value-a_"
    assert s.names() == ["env:AE", "env:A_"]
    names = files(folder, "*.secret")
    assert len(names) == 2 and all(n == n.lower() for n in names)
    assert s.delete("env:AE") and s.get("env:AE") is None and s.get("env:A_") == "value-a_"


def test_file_names_never_differ_only_in_letter_case():
    chars = string.ascii_uppercase + string.digits + "_"
    names = ["env:" + a + b + c for a in chars for b in chars for c in ["", *chars]]
    stems = {secrets_mod._stem(n) for n in names}
    assert len(stems) == len(names) and all(s == s.lower() for s in stems)
    assert len({old_stem(n).lower() for n in names}) < len(names)   # the old scheme collided here


# --- moving old files ---
def test_old_files_move_to_new_names_on_load(folder):
    put_old(folder, "llm", "sk-1")
    put_old(folder, "env:GITHUB_TOKEN", "ghp_x")
    (folder / "notes.txt").write_text("keep")
    (folder / "garbage!.bin").write_bytes(b"keep")   # not a name the old store wrote
    log = Log()
    s = SecretStore(folder, log=log)
    assert s.get("llm") == "sk-1" and s.env_values() == {"GITHUB_TOKEN": "ghp_x"}
    assert s.names() == ["env:GITHUB_TOKEN", "llm"]
    assert files(folder, "*.bin") == ["garbage!.bin"] and (folder / "notes.txt").exists()
    assert files(folder, "*.secret") == sorted([new_file(folder, "llm").name,
                                                new_file(folder, "env:GITHUB_TOKEN").name])
    assert any("env:GITHUB_TOKEN" in m and "llm" in m for m in log)
    assert_no_values(log, "sk-1", "ghp_x")
    assert SecretStore(folder).names() == ["env:GITHUB_TOKEN", "llm"]   # a second load has nothing to move


def test_collided_old_file_goes_to_the_name_whose_value_it_holds(folder):
    put_old(folder, "env:AE", "value-ae")
    put_old(folder, "env:A_", "value-a_")   # on NTFS this replaced env:AE's file, spelled now as env:A_'s
    log = Log()
    s = SecretStore(folder, log=log)
    assert s.get("env:A_") == "value-a_"
    if case_insensitive(folder):
        assert s.names() == ["env:A_"] and s.get("env:AE") is None
    else:
        assert s.names() == ["env:AE", "env:A_"] and s.get("env:AE") == "value-ae"
    assert files(folder, "*.bin") == []
    assert_no_values(log, "value-ae", "value-a_")


def test_a_name_never_reads_or_deletes_another_names_old_file(folder):
    log = Log()
    s = SecretStore(folder, log=log)   # loaded before the old files show up, as if their move had failed
    put_old(folder, "env:AE", "value-ae")
    put_old(folder, "env:A_", "value-a_")
    if not case_insensitive(folder):
        pytest.skip("the old file names only collide on a case-insensitive file system")
    assert s.get("env:AE") is None
    assert s.delete("env:AE") is False
    s.set("env:AE", "fresh")
    assert s.get("env:A_") == "value-a_" and s.get("env:AE") == "fresh"
    assert files(folder, "*.bin") == []
    reports = [m for m in log if "env:AE" in m and "env:A_" in m]
    assert len(reports) == 1   # once per name, names only
    assert_no_values(log, "value-ae", "value-a_", "fresh")


def test_old_file_is_still_read_while_its_move_fails(folder, monkeypatch):
    put_old(folder, "llm", "sk-1")
    log = Log()
    with monkeypatch.context() as m:
        m.setattr(secrets_mod, "_create_new", refuse)
        s = SecretStore(folder, log=log)
        assert s.get("llm") == "sk-1" and s.names() == ["llm"]
        assert old_file(folder, "llm").exists() and not new_file(folder, "llm").exists()
    assert any("llm" in m and "PermissionError" in m for m in log)
    assert s.get("llm") == "sk-1"   # this access moves it
    assert files(folder, "*.bin") == [] and new_file(folder, "llm").exists()
    assert_no_values(log, "sk-1")


def test_delete_and_set_also_remove_the_names_old_file(folder):
    s = SecretStore(folder)
    put_old(folder, "llm", "sk-old")
    put_old(folder, "telegram-bot-token", "bot-old")
    assert s.delete("llm") and s.get("llm") is None and s.names() == ["telegram-bot-token"]
    s.set("telegram-bot-token", "bot-new")
    assert files(folder, "*.bin") == []
    assert s.get("telegram-bot-token") == "bot-new" and SecretStore(folder).get("llm") is None


@pytest.mark.parametrize("crash", ["before-new-file", "before-old-delete"])
def test_interrupted_move_loses_nothing_and_finishes_next_time(folder, monkeypatch, crash):
    put_old(folder, "llm", "sk-1")
    put_old(folder, "env:GITHUB_TOKEN", "ghp_x")
    with monkeypatch.context() as m:
        if crash == "before-new-file":
            m.setattr(secrets_mod.os, "link", die)
        else:
            m.setattr(Path, "unlink", die)
        with pytest.raises(Killed):
            SecretStore(folder)
    # the first file (by name) was cut off; no old file is gone before its copy was verified
    assert len(files(folder, "*.bin")) == 2
    assert len(files(folder, "*.secret")) == (0 if crash == "before-new-file" else 1)

    with monkeypatch.context() as m:   # in between, with every move failing, each secret still reads
        m.setattr(secrets_mod, "_create_new", refuse)
        between = SecretStore(folder)
        assert between.names() == ["env:GITHUB_TOKEN", "llm"]
        assert between.get("llm") == "sk-1" and between.env_values() == {"GITHUB_TOKEN": "ghp_x"}

    log = Log()
    s = SecretStore(folder, log=log)
    assert s.get("llm") == "sk-1" and s.env_values() == {"GITHUB_TOKEN": "ghp_x"}
    assert files(folder, "*.bin") == [] and len(files(folder, "*.secret")) == 2
    assert files(folder, ".*.tmp") == []
    assert_no_values(log, "sk-1", "ghp_x")


@pytest.mark.parametrize("newer", ["new", "old"])
def test_when_old_and_new_files_differ_the_newer_wins(folder, newer):
    SecretStore(folder).set("llm", "sk-new")
    put_old(folder, "llm", "sk-old")   # e.g. an older Dictator ran again after the move
    now = time.time()
    winner, loser = new_file(folder, "llm"), old_file(folder, "llm")
    if newer == "old":
        winner, loser = loser, winner
    os.utime(winner, (now, now))
    os.utime(loser, (now - 3600, now - 3600))
    log = Log()
    s = SecretStore(folder, log=log)
    assert s.get("llm") == ("sk-new" if newer == "new" else "sk-old")
    assert files(folder, "*.bin") == []
    assert any("llm" in m for m in log)
    assert_no_values(log, "sk-new", "sk-old")


def test_an_unreadable_new_file_never_replaces_a_readable_old_one(folder):
    put_old(folder, "llm", "sk-old")
    new_file(folder, "llm").write_bytes(b"damaged")   # newer, but can't be decrypted
    s = SecretStore(folder)
    assert s.get("llm") == "sk-old" and files(folder, "*.bin") == []


def test_two_unreadable_files_are_both_kept(folder):
    folder.mkdir(parents=True)
    old_file(folder, "llm").write_bytes(b"damaged-old")
    new_file(folder, "llm").write_bytes(b"damaged-new")
    log = Log()
    s = SecretStore(folder, log=log)
    assert old_file(folder, "llm").read_bytes() == b"damaged-old"
    assert new_file(folder, "llm").read_bytes() == b"damaged-new"
    assert any("llm" in m and "neither" in m for m in log)
    with pytest.raises(SecretStoreError):
        s.get("llm")


def test_an_old_file_with_an_upper_case_suffix_is_still_its_own(folder):
    early = SecretStore(folder)   # loaded before the file shows up: reaches it through the access path
    for name, value in (("llm", "sk-1"), ("seal-key", "k-1")):
        put_old(folder, name, value)
        old_file(folder, name).rename(folder / f"{old_stem(name)}.BIN")
    assert early.get("llm") == "sk-1"
    assert SecretStore(folder).get("seal-key") == "k-1"   # and through the move on load
    assert not [p for p in folder.iterdir() if p.suffix.lower() == ".bin"]


def test_moves_work_without_hard_links(folder, monkeypatch):
    put_old(folder, "llm", "sk-1")

    def no_links(_src, _dst):
        raise OSError(errno.EPERM, "hard links are not supported here")

    monkeypatch.setattr(secrets_mod.os, "link", no_links)
    s = SecretStore(folder)
    assert s.get("llm") == "sk-1" and files(folder, "*.bin") == [] and new_file(folder, "llm").exists()
