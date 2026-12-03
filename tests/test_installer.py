"""The per-user steps Dictator-Setup.exe runs (dictator.cli.installer) and the packaged Docker build context."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from dictator.agent import docker_runtime
from dictator.cli import installer


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    return tmp_path / "home"


def read_status(path: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        out.setdefault(key, []).append(value)
    return out


def test_configure_writes_the_setup_choices(home):
    assert installer.main(["configure", "--language", "ru", "--mode", "docker", "--provider", "chatgpt",
                           "--whisper", "medium", "--dictation", "on", "--keep-awake", "on"]) == 0
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["language"] == "ru" and cfg["runMode"] == "docker" and cfg["provider"] == "chatgpt"
    assert cfg["keepAwake"] is True
    assert cfg["providerConfigured"] is False            # the app's guide runs the ChatGPT sign-in
    dictation = json.loads((home / "state" / "dictation.json").read_text(encoding="utf-8"))
    assert dictation["whisperModel"] == "medium" and dictation["enabled"] is True


def test_configure_local_provider_is_ready_without_a_key(home):
    installer.main(["configure", "--provider", "ollama", "--model", "qwen3:8b"])
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["provider"] == "ollama" and cfg["model"] == "qwen3:8b" and cfg["providerConfigured"] is True


def test_home_flag_redirects_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("DICTATOR_HOME", raising=False)
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    target = tmp_path / "portable"
    installer.main(["--home", str(target), "configure", "--language", "en"])
    assert json.loads((target / "config.json").read_text(encoding="utf-8"))["language"] == "en"


@pytest.mark.parametrize(("choice", "cuda", "name"), [
    ("auto", True, "large-v3-turbo"), ("auto", False, "small"), ("tiny", True, "tiny"), ("none", False, ""),
    ("", False, ""),
])
def test_whisper_auto_matches_the_engine_rule(choice, cuda, name):
    assert installer._whisper_name(choice, cuda) == name


def test_fetch_runs_every_step_and_reports_failures(home, tmp_path, monkeypatch):
    calls = []

    def ok(st):
        calls.append("whisper")
        st.progress("halfway", 0.5)

    def broken(st):
        calls.append("agent")
        raise RuntimeError("network down\nsecond line")

    monkeypatch.setattr(installer, "fetch_whisper", lambda st, name: ok(st))
    monkeypatch.setattr(installer, "fetch_agent", broken)
    status = tmp_path / "status.txt"
    code = installer.main(["fetch", "--status", str(status), "--whisper", "small", "--agent"])
    assert code == 1 and calls == ["whisper", "agent"]
    s = read_status(status)
    assert s["done"] == ["1"] and s["ok"] == ["0"] and s["total"] == ["2"] and s["percent"] == ["100"]
    assert s["failed"] == ["Hermes agent: network down second line"]          # one line per failure


def test_status_percent_counts_finished_steps(tmp_path):
    st = installer.Status(tmp_path / "s.txt", ["a", "b", "c", "d"])
    st.begin(1, "b")
    st.progress("x", 0.5)
    assert st.percent == 37
    assert read_status(tmp_path / "s.txt")["step"] == ["2"]


def test_download_refuses_a_wrong_hash(tmp_path, monkeypatch):
    class FakeResponse:
        headers = {"content-length": "4"}

        def raise_for_status(self):
            return None

        def iter_bytes(self, _size):
            yield b"evil"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    import httpx

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeResponse())
    dest = tmp_path / "f.exe"
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        installer.download("https://example.invalid/f.exe", dest, "0" * 64, lambda f: None)
    assert not dest.exists()


def test_uninstall_keeps_data_unless_asked(home, monkeypatch):
    installer.main(["configure", "--language", "uz"])
    monkeypatch.setattr(installer.shutil, "which", lambda _name: None)          # no docker calls in tests
    if sys.platform == "win32":
        from dictator.winctl import login

        monkeypatch.setattr(login, "disable", lambda *a, **k: None)
    installer.main(["uninstall"])
    assert home.exists()
    installer.main(["uninstall", "--remove-data"])
    assert not home.exists()


def test_packaged_agent_context_gets_this_pcs_roots(tmp_path, monkeypatch):
    src = tmp_path / "pkg" / "agent"
    (src / "certs").mkdir(parents=True)
    (src / "Dockerfile").write_text("FROM debian\n", encoding="utf-8")
    (src / "certs" / "README").write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(docker_runtime, "docker_context_dir", lambda name: src)
    ctx = docker_runtime.build_context("agent", tmp_path / "cache")
    assert ctx != src and (ctx / "Dockerfile").exists()
    if sys.platform == "win32":
        crts = list((ctx / "certs").glob("win-*.crt"))
        assert crts and crts[0].read_text(encoding="ascii").startswith("-----BEGIN CERTIFICATE-----")
    assert not list((src / "certs").glob("*.crt"))                             # the package stays untouched
    assert docker_runtime.build_context("relay", tmp_path / "cache") == src  # only the agent image needs CAs
