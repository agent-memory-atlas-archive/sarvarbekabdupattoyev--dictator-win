"""dictator.update: release check, verified download, Setup launch and the outcome after Setup ran."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from dictator.core.harness import Harness
from dictator.core.paths import Paths
from dictator.update import updater as upd
from dictator.update.updater import Release, UpdateError, Updater

REPO = "owner/dictator-win"
SETUP = b"MZ fake installer " * 4000


def keypair() -> tuple[object, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, base64.b64encode(public).decode()


class FakeGitHub:
    """api.github.com + release downloads in one test server."""

    def __init__(self) -> None:
        self.version = "9.1.0"
        self.setup = SETUP
        self.sums: bytes | None = None
        self.sig: bytes | None = None
        self.requests: list[tuple[str, dict]] = []
        self.status = 200
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.handle)
        self.server = TestServer(app)

    @property
    def url(self) -> str:
        return str(self.server.make_url("")).rstrip("/")

    @property
    def downloads(self) -> str:
        return f"{self.url}/{REPO}/releases/download/"

    def release(self) -> dict:
        tag = f"v{self.version}"
        base = f"{self.downloads}{tag}/"
        assets = [{"name": f"Dictator-Setup-{self.version}.exe", "size": len(self.setup), "state": "uploaded",
                   "browser_download_url": base + f"Dictator-Setup-{self.version}.exe"},
                  {"name": "SHA256SUMS.txt", "size": 100, "state": "uploaded",
                   "browser_download_url": base + "SHA256SUMS.txt"}]
        if self.sig is not None:
            assets.append({"name": "SHA256SUMS.txt.sig", "size": 90, "state": "uploaded",
                           "browser_download_url": base + "SHA256SUMS.txt.sig"})
        return {"tag_name": tag, "name": f"Dictator {tag}", "body": "## New\n- things", "draft": False,
                "prerelease": False, "html_url": f"https://github.com/{REPO}/releases/tag/{tag}",
                "published_at": "2026-12-03T12:00:00Z", "assets": assets}

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.requests.append((request.path, dict(request.headers)))
        if request.path == f"/repos/{REPO}/releases/latest":
            if self.status != 200:
                return web.json_response({"message": "x"}, status=self.status)
            body = self.release()
            etag = '"' + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16] + '"'
            if request.headers.get("If-None-Match") == etag:
                return web.Response(status=304)
            return web.json_response(body, headers={"ETag": etag})
        name = request.path.rsplit("/", 1)[-1]
        if name.endswith(".exe"):
            return web.Response(body=self.setup)
        if name == "SHA256SUMS.txt":
            sums = self.sums if self.sums is not None else (
                f"{hashlib.sha256(self.setup).hexdigest()}  Dictator-Setup-{self.version}.exe\n".encode())
            return web.Response(body=sums)
        if name == "SHA256SUMS.txt.sig" and self.sig is not None:
            return web.Response(body=self.sig)
        return web.Response(status=404)


@pytest.fixture
async def github():
    gh = FakeGitHub()
    await gh.server.start_server()
    yield gh
    await gh.server.close()


@pytest.fixture
def harness(tmp_path):
    return Harness(Paths(tmp_path / "home"))


def make(harness, github, keys=(), current="0.2.0") -> Updater:
    return Updater(harness, repo=REPO, current=current, public_keys=keys, api=github.url, downloads=github.downloads)


# --- pure helpers --------------------------------------------------------------------------------------------------

def test_versions():
    assert upd.parse_version("v0.3.0") == (0, 3, 0) and upd.parse_version("1.10.2") == (1, 10, 2)
    assert upd.parse_version("v0.3.0-beta1") is None and upd.parse_version("") is None
    assert upd.newer("0.10.0", "0.9.9") and not upd.newer("0.2.0", "0.2.0") and not upd.newer("0.1.9", "0.2.0")
    assert not upd.newer("v1.0.0-rc1", "0.2.0")


def test_release_parsing_refuses_incomplete_or_foreign_releases():
    gh = FakeGitHub.__new__(FakeGitHub)
    gh.version, gh.setup, gh.sig = "0.3.0", SETUP, None
    gh.server = None
    body = {"tag_name": "v0.3.0", "draft": False, "prerelease": False, "assets": [
        {"name": "Dictator-Setup-0.3.0.exe", "size": 4000,
         "browser_download_url": f"https://github.com/{REPO}/releases/download/v0.3.0/Dictator-Setup-0.3.0.exe"},
        {"name": "SHA256SUMS.txt", "size": 80,
         "browser_download_url": f"https://github.com/{REPO}/releases/download/v0.3.0/SHA256SUMS.txt"}]}
    release = upd.parse_release(body, REPO)
    assert release.version == "0.3.0" and release.setup_size == 4000 and not release.sig_url
    assert release.page == f"https://github.com/{REPO}/releases/tag/v0.3.0"
    for broken in ({**body, "draft": True}, {**body, "prerelease": True}, {**body, "tag_name": "nightly"},
                   {**body, "assets": body["assets"][:1]},
                   {**body, "assets": [dict(a, browser_download_url="https://evil.example/x") for a in body["assets"]]},
                   {**body, "assets": [dict(body["assets"][0], size=0), body["assets"][1]]}):
        with pytest.raises(UpdateError):
            upd.parse_release(broken, REPO)


def test_checksums_and_signatures():
    sums = "ab" * 32 + "  Dictator-Setup-0.3.0.exe\n" + "cd" * 32 + " *other.exe\n"
    assert upd.checksum_for(sums, "Dictator-Setup-0.3.0.exe") == "ab" * 32
    assert upd.checksum_for(sums, "other.exe") == "cd" * 32
    with pytest.raises(UpdateError):
        upd.checksum_for(sums, "missing.exe")
    key, public = keypair()
    _other, wrong = keypair()
    data = sums.encode()
    signature = base64.b64encode(key.sign(data))
    assert upd.verify_signature(data, signature, (wrong, public))
    assert not upd.verify_signature(data, signature, (wrong,))
    assert not upd.verify_signature(data + b"x", signature, (public,))
    assert not upd.verify_signature(data, b"not base64!", (public,))


def test_setup_arguments_are_the_update_mode():
    args = upd.setup_arguments("user", "ru", Path("C:/Users/A B/update.log"), 1234, "Sig-1")
    assert args[:6] == ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", "/UPDATE=1", "/WAITPID=1234"]
    assert "/SIGNAL=Sig-1" in args and "/CURRENTUSER" in args and "/LANG=ru" in args
    assert any(a.startswith("/LOG=") and "A B" in a for a in args)
    assert "/ALLUSERS" in upd.setup_arguments("machine", "xx", Path("l.log"), 1, "S")


def test_installer_and_updater_agree_on_the_contract():
    """The names the updater passes and the ones dictator.iss reads must not drift apart."""
    iss = (Path(__file__).resolve().parents[1] / "installer" / "dictator.iss").read_text("utf-8")
    assert "ParamOn('UPDATE'" in iss and "{param:WAITPID|" in iss and "{param:SIGNAL|" in iss
    from dictator.app import launch
    from dictator.app.main import SETUP_MUTEX

    assert f'#define AppMutexName "{SETUP_MUTEX}"' in iss
    assert f"SetupMutex={launch.SETUP_MUTEX},Global" + "\\" + launch.SETUP_MUTEX in iss
    assert f"ExecAsOriginalUser(Exe, '{launch.AFTER_UPDATE}'" in iss
    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8")
    assert 'dictator-app = "dictator.app.launch:main"' in pyproject
    assert re.search(r"AppId=\{\{\{#AppGuid\}\}", iss)
    guid = re.search(r'#define AppGuid "([0-9A-F-]+)"', iss)[1]
    assert guid in upd.UNINSTALL_KEY


@pytest.mark.skipif(sys.platform != "win32", reason="Windows mutexes")
def test_mutex_signal_is_seen():
    import ctypes

    name = "DictatorTestSignal-" + str(id(object()))
    assert not upd.mutex_exists(name)
    create = ctypes.windll.kernel32.CreateMutexW
    create.restype = ctypes.c_void_p
    handle = create(None, False, name)
    try:
        assert upd.mutex_exists(name)
    finally:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
    assert not upd.mutex_exists(name)


def test_version_matches_pyproject():
    import dictator

    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8")
    assert dictator.__version__ == re.search(r'^version = "([^"]+)"$', text, re.M)[1]


# --- the updater against a fake GitHub -----------------------------------------------------------------------------

async def test_check_finds_a_newer_release_and_uses_the_etag(harness, github):
    updater = make(harness, github)
    seen = []
    updater.on_change(seen.append)
    release = await updater.check(force=True)
    assert release is not None and release.version == "9.1.0" and release.notes.startswith("## New")
    path, headers = github.requests[-1]
    assert path == f"/repos/{REPO}/releases/latest" and headers["User-Agent"].startswith("Dictator-for-Windows/")
    status = updater.status()
    assert status["available"]["version"] == "9.1.0" and not status["skipped"] and status["error"] == ""
    assert seen and seen[-1]["available"]
    again = await updater.check(force=True)                       # 304: the cached release stays
    assert again is not None and github.requests[-1][1]["If-None-Match"] == updater.state.etag
    assert await updater.check() is not None and len(github.requests) == 2      # not due yet: no request
    updater.skip("9.1.0")
    assert updater.status()["skipped"]
    assert updater.mark_notified("9.1.0") and not updater.mark_notified("9.1.0")
    reloaded = make(harness, github)                              # state survives a restart
    assert reloaded.status()["available"]["version"] == "9.1.0" and reloaded.status()["skipped"]


async def test_check_when_up_to_date_or_failing(harness, github):
    assert await make(harness, github, current="9.1.0").check(force=True) is None
    github.status = 404                                            # no release published yet
    assert await make(harness, github).check(force=True) is None
    github.status = 503
    failing = make(harness, github)
    assert await failing.check(force=True) is None and "503" in failing.status()["error"]


async def test_download_verifies_size_checksum_and_signature(harness, github):
    key, public = keypair()
    updater = make(harness, github, keys=(public,))
    release = await updater.check(force=True)
    with pytest.raises(UpdateError, match="isn't signed"):
        await updater.download(release)
    github.sig = base64.b64encode(key.sign(b"something else"))
    release = await make(harness, github, keys=(public,)).check(force=True)
    updater = make(harness, github, keys=(public,))
    with pytest.raises(UpdateError, match="signature"):
        await updater.download(release)
    sums = f"{hashlib.sha256(SETUP).hexdigest()}  Dictator-Setup-9.1.0.exe\n".encode()
    github.sig = base64.b64encode(key.sign(sums))
    progress: list[float] = []
    path = await updater.download(release, progress.append)
    assert path.read_bytes() == SETUP and progress[-1] == 1.0 and updater.status()["ready"]
    assert not list(path.parent.glob("*.part"))


async def test_download_refuses_a_tampered_installer(harness, github):
    updater = make(harness, github)
    release = await updater.check(force=True)
    github.sums = (hashlib.sha256(SETUP).hexdigest() + "  Dictator-Setup-9.1.0.exe\n").encode()
    github.setup = SETUP[:-1] + b"X"                               # same size, different bytes
    with pytest.raises(UpdateError, match="SHA-256"):
        await updater.download(release)
    assert not list(updater.dir.glob("Dictator-Setup-*")) and not updater.status()["ready"]
    github.setup = SETUP + b"more"                                 # bigger than the release says
    with pytest.raises(UpdateError, match="larger"):
        await updater.download(release)


async def test_install_starts_setup_and_quits_only_once_it_runs(harness, github, monkeypatch, tmp_path):
    updater = make(harness, github)
    release = await updater.check(force=True)
    with pytest.raises(UpdateError, match="wasn't installed by Setup"):
        await updater.install(release)
    updater.app_dir = tmp_path / "app"
    with pytest.raises(UpdateError, match="download"):
        await updater.install(release)
    await updater.download(release)
    calls: list[str] = []
    updater.release_mutex = lambda: calls.append("release")
    updater.hold_mutex = lambda: calls.append("hold")
    updater.quit_app = lambda: calls.append("quit")

    class Proc:
        returncode = None

        def poll(self):
            return self.returncode

    launched: list[list[str]] = []
    proc = Proc()
    monkeypatch.setattr(upd, "launch", lambda path, args: launched.append(args) or proc)
    monkeypatch.setattr(upd, "install_scope", lambda *_a: "machine")
    updater.start_timeout = 2
    # Setup exits before signalling (the UAC prompt was declined): Dictator keeps running
    proc.returncode = 5
    monkeypatch.setattr(upd, "mutex_exists", lambda name: False)
    with pytest.raises(UpdateError, match="cancelled"):
        await updater.install(release)
    assert calls == ["release", "hold"] and updater.state.pending is None
    assert "/ALLUSERS" in launched[-1] and any(a.startswith("/WAITPID=") for a in launched[-1])
    log = next(a for a in launched[-1] if a.startswith("/LOG="))
    assert "setup-logs" in log                 # an elevated Setup never logs into a folder the user can write
    # Setup signals that it runs: Dictator records the pending update and quits
    calls.clear()
    proc.returncode = None
    monkeypatch.setattr(upd, "mutex_exists", lambda name: name.startswith("DictatorUpdateStarted-"))
    await updater.install(release)
    assert calls == ["release", "quit"] and updater.state.pending["version"] == "9.1.0"
    # the installer changed on disk after it was verified: refused
    Path(updater.state.downloaded["path"]).write_bytes(b"swapped")
    with pytest.raises(UpdateError, match="changed on disk"):
        await updater.install(release)


async def test_outcome_after_setup_ran(harness, github):
    updater = make(harness, github)
    updater.state.pending = {"version": "9.1.0", "from": "0.2.0", "log": "C:/x/update-9.1.0.log"}
    updater._save()
    assert make(harness, github, current="9.1.0").outcome == {"ok": True, "version": "9.1.0", "from": "0.2.0"}
    assert make(harness, github, current="9.1.0").outcome is None            # told once
    updater.state.pending = {"version": "9.1.0", "from": "0.2.0", "log": "C:/x/update-9.1.0.log"}
    updater._save()
    failed = make(harness, github, current="0.2.0").outcome
    assert failed == {"ok": False, "version": "9.1.0", "log": "C:/x/update-9.1.0.log"}


def test_release_signing_script_round_trip(tmp_path, monkeypatch, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "release_sign", Path(__file__).resolve().parents[1] / "scripts" / "release_sign.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    key_file = tmp_path / "keys" / "update-signing.key"
    assert module.main(["keygen", "--out", str(key_file)]) == 0
    public = re.search(r"public key for .*: (\S+)", capsys.readouterr().out)[1]
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_text("ab" * 32 + "  Dictator-Setup-9.1.0.exe\n")
    monkeypatch.delenv("UPDATE_SIGNING_KEY", raising=False)
    monkeypatch.setattr(module, "PUBLIC_KEYS", ())
    assert module.main(["sign", str(sums)]) == 0 and not sums.with_name("SHA256SUMS.txt.sig").exists()
    monkeypatch.setattr(module, "PUBLIC_KEYS", (public,))
    assert module.main(["sign", str(sums)]) == 1                   # keys shipped, no secret: the release must fail
    monkeypatch.setenv("UPDATE_SIGNING_KEY", key_file.read_text().strip())
    assert module.main(["sign", str(sums)]) == 0 and module.main(["verify", str(sums)]) == 0
    assert key_file.read_text().strip() not in capsys.readouterr().out      # the secret never reaches the log
    with pytest.raises(SystemExit):
        module.main(["keygen", "--out", str(key_file)])           # never overwrites a key


def test_release_model_round_trip():
    release = Release("1.0.0", "v1.0.0", "p", "Dictator-Setup-1.0.0.exe", "u", 1, "s")
    assert Release.from_json(release.to_json()) == release and Release.from_json({"x": 1}) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows share modes")
def test_held_installer_cannot_be_swapped_but_still_runs(tmp_path):
    import shutil
    import subprocess

    exe = tmp_path / "Dictator-Setup-9.1.0.exe"
    shutil.copy(Path(r"C:\Windows\System32\where.exe"), exe)
    held = upd.HeldFile(exe)
    try:
        assert held.sha256() == upd.sha256_file(exe)
        with pytest.raises(OSError):
            exe.write_bytes(b"swapped")
        with pytest.raises(OSError):
            exe.unlink()
        with pytest.raises(OSError):
            exe.rename(tmp_path / "moved.exe")
        run = subprocess.run([str(exe), "/?"], capture_output=True, timeout=30)   # Setup can still start it
        assert run.returncode == 0
    finally:
        held.close()
    exe.unlink()                                                    # free again once Setup runs


def test_launch_gate(monkeypatch):
    import dictator.app.main as app_main
    from dictator.app import launch

    told: list[str] = []
    monkeypatch.setattr(launch, "_tell", told.append)
    monkeypatch.setattr(app_main, "main", lambda: 7)
    monkeypatch.setattr(launch, "setup_running", lambda: False)
    monkeypatch.setattr(sys, "argv", ["dictator-app"])
    assert launch.main() == 7 and not told
    monkeypatch.setattr(launch, "setup_running", lambda: True)       # Setup runs: a hand-started copy steps aside
    assert launch.main() == 0 and told and "Dictator" in told[0]
    states = iter([True, True, False])                               # started by Setup: waits for it to finish
    monkeypatch.setattr(launch, "setup_running", lambda: next(states))
    monkeypatch.setattr(launch.time, "sleep", lambda _s: None)
    monkeypatch.setattr(sys, "argv", ["dictator-app", "--after-update"])
    assert launch.main() == 7 and sys.argv == ["dictator-app"] and len(told) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows mutexes")
def test_launch_sees_setups_mutex():
    import ctypes

    from dictator.app import launch

    if launch.setup_running():
        pytest.skip("a Dictator Setup is running on this PC")
    create = ctypes.windll.kernel32.CreateMutexW
    create.restype = ctypes.c_void_p
    handle = create(None, False, launch.SETUP_MUTEX)
    try:
        assert launch.setup_running()
    finally:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
