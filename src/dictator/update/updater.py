"""Updates from GitHub Releases: check, download, verify, install.

  check     GET https://api.github.com/repos/<repo>/releases/latest — the newest published, non-draft,
            non-prerelease release. ETag-cached; automatic checks run at most every CHECK_EVERY.
  download  SHA256SUMS.txt (+ SHA256SUMS.txt.sig) and Dictator-Setup-<version>.exe from that release, only from
            https://github.com/<repo>/releases/download/. The installer must have the size GitHub reports and the
            SHA-256 listed in SHA256SUMS.txt. When this build carries release-signing keys (keys.PUBLIC_KEYS),
            SHA256SUMS.txt must also carry a valid Ed25519 signature by one of them, so an installer swapped on the
            release page is refused even though its checksum file was swapped with it.
  install   (Windows) Setup runs in its upgrade mode: /SILENT /UPDATE=1 /WAITPID=<this process>. It asks nothing,
            keeps the data folder (settings, keys, chats, memory, models) and the choices of the first install,
            rebuilds only the program files once this process has exited, and starts Dictator again as the user.
            Setup is started unelevated and elevates itself; Dictator quits only after Setup signals that it runs
            (a named mutex, /SIGNAL=), so a declined UAC prompt leaves Dictator running.

Nothing here touches Qt: the UI subscribes with `on_change` and calls the coroutines through the Bridge.
"""
# ruff: noqa: BLE001 - a failed check or download is reported in the status, never raised into the app
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import aiohttp

from .. import __version__
from . import keys

REPO = "sarvarbekabdupattoyev/dictator-win"
API = "https://api.github.com"
CHECK_EVERY = 6 * 3600.0
FIRST_CHECK_DELAY = 90.0
MAX_SETUP_BYTES = 300 * 1024 * 1024
SETUP_START_TIMEOUT = 15 * 60.0      # time for the user to answer the UAC prompt
SUMS = "SHA256SUMS.txt"
SIGNATURE = SUMS + ".sig"
SETUP_NAME = re.compile(r"^Dictator-Setup-(\d+\.\d+\.\d+)\.exe$")
STABLE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{6B0E6F7C-3A0B-4F7E-9C1D-2E5A8D4B7F10}_is1"


class UpdateError(Exception):
    pass


def parse_version(text: str) -> tuple[int, int, int] | None:
    """"v0.3.0" / "0.3.0" → (0, 3, 0); anything else (pre-releases, dev builds) → None."""
    m = STABLE.match((text or "").strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def newer(candidate: str, current: str) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return new is not None and (old is None or new > old)


@dataclass
class Release:
    version: str
    tag: str
    page: str
    setup_name: str
    setup_url: str
    setup_size: int
    sums_url: str
    sig_url: str = ""
    name: str = ""
    notes: str = ""
    published: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Any) -> Release | None:
        if not isinstance(data, dict):
            return None
        try:
            return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})
        except TypeError:
            return None


def parse_release(body: Any, repo: str = REPO, prefix: str = "") -> Release:
    """A GitHub "release" object → Release, or UpdateError when it isn't a complete, stable Dictator release.
    Asset links must point into this repo's release downloads (`prefix`, by default on github.com)."""
    if not isinstance(body, dict):
        raise UpdateError("GitHub answered something that isn't a release")
    if body.get("draft") or body.get("prerelease"):
        raise UpdateError("the newest release is a draft or a pre-release")
    tag = str(body.get("tag_name") or "")
    if parse_version(tag) is None:
        raise UpdateError(f"the newest release's tag isn't a version: {tag!r}")
    version = tag.lstrip("v")
    prefix = prefix or f"https://github.com/{repo}/releases/download/"
    assets: dict[str, dict[str, Any]] = {}
    for asset in body.get("assets") or []:
        if not isinstance(asset, dict) or asset.get("state", "uploaded") != "uploaded":
            continue
        url = str(asset.get("browser_download_url") or "")
        if isinstance(asset.get("name"), str) and url.startswith(prefix):
            assets[asset["name"]] = asset
    setup_name = f"Dictator-Setup-{version}.exe"
    setup, sums = assets.get(setup_name), assets.get(SUMS)
    if setup is None or sums is None:
        raise UpdateError(f"release {tag} has no {setup_name} and {SUMS}")
    size = setup.get("size")
    if not isinstance(size, int) or not 0 < size <= MAX_SETUP_BYTES:
        raise UpdateError(f"release {tag}: the installer's size is wrong ({size!r})")
    sig = assets.get(SIGNATURE)
    page = str(body.get("html_url") or "")
    if not page.startswith(f"https://github.com/{repo}/"):
        page = f"https://github.com/{repo}/releases/tag/{tag}"
    return Release(version=version, tag=tag, page=page, setup_name=setup_name,
                   setup_url=setup["browser_download_url"], setup_size=size,
                   sums_url=sums["browser_download_url"], sig_url=sig["browser_download_url"] if sig else "",
                   name=str(body.get("name") or ""), notes=str(body.get("body") or "")[:20000],
                   published=str(body.get("published_at") or ""))


def checksum_for(sums: str, file_name: str) -> str:
    """The SHA-256 of `file_name` in a `sha256sum`-style list ("<hex>  <name>" or "<hex> *<name>")."""
    for line in sums.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == file_name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    raise UpdateError(f"{SUMS} doesn't list {file_name}")


def verify_signature(data: bytes, signature: bytes, public_keys: tuple[str, ...]) -> bool:
    """Ed25519: `signature` is the base64 of a 64-byte signature over `data` by one of `public_keys`."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return False
    try:
        raw = base64.b64decode(signature.strip(), validate=True)
    except ValueError:
        return False
    for key in public_keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(raw, data)
            return True
        except (InvalidSignature, ValueError):
            continue
    return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- where and how this copy is installed (Windows) ----------------------------------------------------------------

def installed_app_dir(prefix: str | None = None) -> Path | None:
    """{app} of a Setup install ({app}\\runtime is this interpreter's prefix); None for a dev checkout."""
    app = Path(prefix or sys.prefix).resolve().parent
    return app if (app / "unins000.exe").is_file() and (app / "runtime").is_dir() else None


def install_scope() -> str:
    """"user" when Setup installed for this user only (/CURRENTUSER), else "machine" (needs elevation)."""
    if sys.platform != "win32":
        return "machine"
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY):
            return "user"
    except OSError:
        return "machine"


def setup_arguments(scope: str, language: str, log: Path, pid: int, signal: str) -> list[str]:
    """Setup's upgrade mode (installer/dictator.iss): no questions, keep the data and the first install's choices,
    wait for `pid` to exit before replacing files, create the mutex `signal` once it runs, start Dictator again."""
    args = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", "/UPDATE=1", f"/WAITPID={pid}",
            f"/SIGNAL={signal}", "/CURRENTUSER" if scope == "user" else "/ALLUSERS", f"/LOG={log}"]
    if language in ("uz", "en", "ru"):
        args.append(f"/LANG={language}")
    return args


def mutex_exists(name: str) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    kernel = ctypes.windll.kernel32
    kernel.OpenMutexW.restype = ctypes.c_void_p
    handle = kernel.OpenMutexW(0x00100000, False, name)          # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return True
    return False


def launch(setup: Path, arguments: list[str]) -> subprocess.Popen:
    """Start Setup as this user, not elevated: for an all-users install Setup asks for administrator rights itself
    (UAC), so it can still start Dictator again as this user when it's done. Raises UpdateError."""
    if sys.platform != "win32":
        raise UpdateError("updates install on Windows only")
    try:
        return subprocess.Popen([str(setup), *arguments], cwd=str(setup.parent), close_fds=True)
    except OSError as e:
        raise UpdateError(f"Setup couldn't be started: {e}") from e


# --- the updater ---------------------------------------------------------------------------------------------------

@dataclass
class State:
    checked_at: float = 0.0
    etag: str = ""
    latest: dict[str, Any] | None = None
    skipped: str = ""
    downloaded: dict[str, Any] | None = None       # {"version", "path", "sha256"}
    pending: dict[str, Any] | None = None          # {"version", "from", "at", "log"}: Setup was started
    notified: str = ""                             # the version the user was last told about
    error: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class Updater:
    def __init__(self, harness: Any, repo: str = REPO, current: str = __version__,
                 session: Callable[[], aiohttp.ClientSession] | None = None,
                 public_keys: tuple[str, ...] = keys.PUBLIC_KEYS, api: str = API, downloads: str = "") -> None:
        self.h = harness
        self.repo = repo
        self.downloads = downloads          # tests only: where release assets may come from
        self.current = current
        self.public_keys = public_keys
        self.api = api.rstrip("/")
        self._session_factory = session
        self.dir = harness.paths.home / "updates"
        self.state_path = harness.paths.state_file("update.json")
        self.state = self._load()
        self.phase = "idle"                        # idle | checking | downloading | verifying | ready | installing
        self.progress: float | None = None
        self._lock = asyncio.Lock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self.app_dir = installed_app_dir()
        self.release_mutex: Callable[[], None] = lambda: None
        self.hold_mutex: Callable[[], None] = lambda: None
        self.quit_app: Callable[[], None] = lambda: None
        self.outcome = self._outcome()            # what happened to the last update, once, on this start

    # --- state ---
    def _load(self) -> State:
        try:
            data = json.loads(self.state_path.read_text("utf-8"))
        except (OSError, ValueError):
            return State()
        if not isinstance(data, dict):
            return State()
        known = {k: data[k] for k in State.__dataclass_fields__ if k in data}
        try:
            return State(**known)
        except TypeError:
            return State()

    def _save(self) -> None:
        from ..core.jsonstore import atomic_write_json

        try:
            atomic_write_json(self.state_path, asdict(self.state))
        except OSError as e:
            self.h.log("update", f"couldn't save the update state: {e}")

    def _outcome(self) -> dict[str, Any] | None:
        pending = self.state.pending
        if not pending:
            return None
        self.state.pending = None
        target = str(pending.get("version") or "")
        if target and not newer(target, self.current):
            outcome = {"ok": True, "version": self.current, "from": pending.get("from") or ""}
            self.state.downloaded = None
            self._clean_downloads()
        else:
            outcome = {"ok": False, "version": target, "log": pending.get("log") or ""}
        self._save()
        return outcome

    def on_change(self, fn: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(fn)

    def _changed(self) -> None:
        snapshot = self.status()
        for fn in list(self._listeners):
            try:
                fn(snapshot)
            except Exception as e:
                self.h.log("update", f"listener failed: {e!r}")

    def latest(self) -> Release | None:
        return Release.from_json(self.state.latest)

    def available(self) -> Release | None:
        release = self.latest()
        return release if release is not None and newer(release.version, self.current) else None

    def status(self) -> dict[str, Any]:
        release = self.available()
        downloaded = self.state.downloaded or {}
        return {"current": self.current, "available": release.to_json() if release else None,
                "skipped": bool(release and release.version == self.state.skipped),
                "checked_at": self.state.checked_at or None, "error": self.state.error, "phase": self.phase,
                "progress": self.progress, "installable": self.app_dir is not None,
                "ready": bool(release and downloaded.get("version") == release.version
                              and Path(str(downloaded.get("path") or "")).is_file()),
                "auto": bool(getattr(self.h.config, "autoUpdate", True)), "repo": self.repo,
                "releases": f"https://github.com/{self.repo}/releases"}

    def skip(self, version: str) -> None:
        self.state.skipped = version
        self._save()
        self._changed()

    def mark_notified(self, version: str) -> bool:
        """True the first time the user is told about `version` (the tray message shows once per version)."""
        if self.state.notified == version:
            return False
        self.state.notified = version
        self._save()
        return True

    def _session(self) -> aiohttp.ClientSession:
        if self._session_factory is not None:
            return self._session_factory()
        return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60))

    def _headers(self) -> dict[str, str]:
        # No account, machine or user details: the app's name and version only.
        return {"User-Agent": f"Dictator-for-Windows/{self.current}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}

    # --- check ---
    async def check(self, force: bool = False) -> Release | None:
        """The newer release, if any. Automatic checks (force=False) run at most every CHECK_EVERY."""
        if not force and time.time() - self.state.checked_at < CHECK_EVERY:
            return self.available()
        async with self._lock:
            self.phase, self.progress = "checking", None
            self._changed()
            headers = self._headers()
            if self.state.etag and self.state.latest:
                headers["If-None-Match"] = self.state.etag
            own = self._session_factory is None
            session = self._session()
            try:
                async with session.get(f"{self.api}/repos/{self.repo}/releases/latest", headers=headers,
                                       timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    if resp.status == 304:
                        pass
                    elif resp.status == 404:
                        self.state.latest = None          # no release published yet
                    elif resp.status != 200:
                        raise UpdateError(f"GitHub answered HTTP {resp.status}")
                    else:
                        release = parse_release(await resp.json(content_type=None), self.repo, self.downloads)
                        self.state.latest = release.to_json()
                        self.state.etag = resp.headers.get("ETag", "")
                self.state.error = ""
            except Exception as e:
                self.state.error = str(e) or e.__class__.__name__
                self.h.log("update", f"update check failed: {self.state.error}")
            finally:
                if own:
                    await session.close()
                self.state.checked_at = time.time()
                self.phase = "idle"
                self._save()
            found = self.available()
            if found is not None:
                self.h.log("update", f"Dictator {found.version} is available (this is {self.current})")
            self._changed()
            return found

    # --- download and verify ---
    async def _get(self, session: aiohttp.ClientSession, url: str, limit: int) -> bytes:
        async with session.get(url, headers={"User-Agent": self._headers()["User-Agent"]},
                               timeout=aiohttp.ClientTimeout(total=60)) as resp:
            if resp.status != 200:
                raise UpdateError(f"download failed: HTTP {resp.status}")
            data = await resp.content.read(limit + 1)
            if len(data) > limit:
                raise UpdateError("the release file is larger than expected")
            return data

    async def download(self, release: Release, progress: Callable[[float], None] | None = None) -> Path:
        """Download and verify the installer; returns its path in <home>/updates. Raises UpdateError."""
        async with self._lock:
            self.phase, self.progress = "downloading", 0.0
            self._changed()
            own = self._session_factory is None
            session = self._session()
            try:
                sums = await self._get(session, release.sums_url, 64 * 1024)
                if self.public_keys:
                    if not release.sig_url:
                        raise UpdateError("this release isn't signed; Dictator only installs signed updates")
                    signature = await self._get(session, release.sig_url, 4096)
                    if not verify_signature(sums, signature, self.public_keys):
                        raise UpdateError("the release's signature is wrong; the update was refused")
                expected = checksum_for(sums.decode("utf-8", "replace"), release.setup_name)
                path = await self._fetch_setup(session, release, expected, progress)
            except UpdateError as e:
                self.state.error = str(e)
                self.h.log("update", f"update {release.version} refused: {e}")
                raise
            except Exception as e:
                self.state.error = str(e) or e.__class__.__name__
                self.h.log("update", f"update {release.version} download failed: {self.state.error}")
                raise UpdateError(self.state.error) from e
            finally:
                if own:
                    await session.close()
                self.phase, self.progress = "idle", None
                self._save()
                self._changed()
            self.state.downloaded = {"version": release.version, "path": str(path), "sha256": expected}
            self.state.error = ""
            self.phase = "ready"
            self._save()
            self._changed()
            self.h.log("update", f"Dictator {release.version} downloaded and verified ({release.setup_size} bytes)")
            return path

    async def _fetch_setup(self, session: aiohttp.ClientSession, release: Release, expected: str,
                           progress: Callable[[float], None] | None) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        final = self.dir / release.setup_name
        if final.is_file() and final.stat().st_size == release.setup_size \
                and await asyncio.to_thread(sha256_file, final) == expected:
            return final                                  # already here from an earlier attempt
        part = final.with_name(final.name + ".part")
        digest = hashlib.sha256()
        size = 0
        try:
            async with session.get(release.setup_url, headers={"User-Agent": self._headers()["User-Agent"]},
                                   timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60)) as resp:
                if resp.status != 200:
                    raise UpdateError(f"download failed: HTTP {resp.status}")
                with part.open("wb") as fh:
                    async for chunk in resp.content.iter_chunked(256 * 1024):
                        size += len(chunk)
                        if size > release.setup_size:
                            raise UpdateError("the installer is larger than the release says")
                        digest.update(chunk)
                        fh.write(chunk)
                        self.progress = size / release.setup_size
                        if progress is not None:
                            progress(self.progress)
            if size != release.setup_size:
                raise UpdateError("the download was cut off")
            self.phase = "verifying"
            if digest.hexdigest() != expected:
                raise UpdateError("the installer's SHA-256 doesn't match the release's checksum")
            os.replace(part, final)
        finally:
            try:
                part.unlink()
            except OSError:
                pass
        return final

    def _clean_downloads(self, keep: Path | None = None) -> None:
        try:
            for item in self.dir.glob("Dictator-Setup-*"):
                if keep is None or item.resolve() != keep.resolve():
                    item.unlink()
        except OSError:
            pass

    # --- install ---
    async def install(self, release: Release, timeout: float = SETUP_START_TIMEOUT) -> None:
        """Start Setup on the verified download and quit Dictator once Setup really runs (past the UAC prompt),
        so a declined prompt leaves Dictator running. Raises UpdateError ("cancelled" when Setup never started)."""
        if self.app_dir is None:
            raise UpdateError("this copy wasn't installed by Setup; download the new version from the release page")
        info = self.state.downloaded or {}
        path = Path(str(info.get("path") or ""))
        if info.get("version") != release.version or not path.is_file():
            raise UpdateError("download the update first")
        if await asyncio.to_thread(sha256_file, path) != info.get("sha256"):   # changed since it was verified
            self.state.downloaded = None
            self._save()
            raise UpdateError("the downloaded installer changed on disk; download it again")
        logs = self.h.paths.home / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        log = logs / f"update-{release.version}.log"
        signal = f"DictatorUpdateStarted-{os.getpid()}-{int(time.time())}"
        arguments = setup_arguments(install_scope(), getattr(self.h.config, "language", "") or "uz", log,
                                    os.getpid(), signal)
        self.phase = "installing"
        self._changed()
        self.release_mutex()            # Setup refuses to start while Dictator holds its AppMutex
        try:
            proc = launch(path, arguments)
            started = await self._wait_started(proc, signal, timeout)
        except BaseException:
            self.hold_mutex()
            self.phase = "ready"
            self._changed()
            raise
        if not started:
            self.hold_mutex()
            self.phase = "ready"
            self._changed()
            self.h.log("update", f"Setup for Dictator {release.version} didn't start (exit code {proc.returncode})")
            raise UpdateError("cancelled")
        self.state.pending = {"version": release.version, "from": self.current, "at": time.time(), "log": str(log)}
        self._save()
        self.h.log("update", f"Setup for Dictator {release.version} is running; Dictator quits so it can update")
        self.quit_app()

    async def _wait_started(self, proc: subprocess.Popen, signal: str, timeout: float) -> bool:
        """True once Setup has created `signal` (it runs, elevated if needed); False if it exits first."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if mutex_exists(signal):
                return True
            if proc.poll() is not None:
                return mutex_exists(signal)
            await asyncio.sleep(0.4)
        return False

    # --- automatic checks ---
    async def run(self) -> None:
        await asyncio.sleep(FIRST_CHECK_DELAY)
        while True:
            if getattr(self.h.config, "autoUpdate", True):
                try:
                    await self.check()
                except Exception as e:
                    self.h.log("update", f"update check failed: {e!r}")
            await asyncio.sleep(max(60.0, min(CHECK_EVERY, CHECK_EVERY - (time.time() - self.state.checked_at))))
