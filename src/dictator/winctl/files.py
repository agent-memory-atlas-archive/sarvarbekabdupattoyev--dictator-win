"""File gate: which PC files the agent may take (port of MacFileGate, study 07 §3.4 and §5.8).

- The path must be absolute (`~\\`, `%USERPROFILE%`-style variables expanded); device/NT paths (`\\\\.\\`,
  `\\\\?\\`), UNC shares and alternate data streams are refused. Symlinks, junctions and 8.3 names are resolved
  (`os.path.realpath` uses GetFinalPathNameByHandleW) and compared case-insensitively.
- Allowed roots: the user profile, the temp folder, removable drives, and other fixed non-system drives only when
  the user turned on `dataDrives`.
- Blocked: Windows, Program Files*, ProgramData, $Recycle.Bin, System Volume Information; under the profile:
  AppData (credential stores and browser profiles live there; only the temp folder inside it is allowed), .ssh,
  .gnupg, .aws, .azure, .config, .kube, .docker, .netrc, .git-credentials, .password-store, NTUSER.DAT*/ntuser.*;
  and Dictator's own data folder wherever it is.
- A regular file; at most 40 MB to copy into the agent (`fetch`). `check_send` (contracts.PCFiles) has no
  size limit: a Telegram send_file given a PC path streams the file from the PC.
- Mention grants: paths seen in tool results are remembered for 6 h (a folder covers its subtree); too-broad ones
  (drive roots, C:\\Users, the profile, C:\\Users\\<x>, the temp root) are ignored. Anything else asks
  (`ConfirmRequest(kind="macfile", remote_ok=True)`).
"""
from __future__ import annotations

import base64
import mimetypes
import ntpath
import os
import re
import string
import sys
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..contracts import ConfirmRequest, ConfirmResult, PCFile
from . import l10n

SIZE_LIMIT = 40 * 1024 * 1024
TOO_BIG = ("files over 40 MB can't be copied to the agent; to send one on Telegram, give the telegram "
           "send_file tool its Windows path (path=C:\\...) and Dictator streams it from the PC")
MEMORY_SECONDS = 6 * 3600
BLOCKED_IN_PROFILE = ("AppData", ".ssh", ".gnupg", ".aws", ".azure", ".config", ".kube", ".docker", ".netrc",
                      ".git-credentials", ".password-store")
BLOCKED_PROFILE_FILE_PREFIXES = ("ntuser.",)
_TRIM = " \t\r\n\"'`()[]{}<>,;"

# Drive-letter paths, ~\ paths, and %VAR%\ paths; JSON-escaped backslashes are unescaped first.
_PATH_RE = re.compile(r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|~[\\/]|%[A-Za-z_]+%[\\/])[^\r\n\t\"'`<>|*?,;()\[\]{}]+")


class FileGateError(Exception):
    pass


Confirm = Callable[[ConfirmRequest], Awaitable[ConfirmResult]]


def path_key(path: str) -> str:
    return os.path.normcase(ntpath.normpath(path)).rstrip("\\") or path


def _under(path_key: str, root_key: str) -> bool:
    root_key = root_key.rstrip("\\")
    return path_key == root_key or path_key.startswith(root_key + "\\")


def _system_drive() -> str:
    return (os.environ.get("SystemDrive") or "C:").rstrip("\\") + "\\"


def _drive_type(root: str) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))


DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3


class FileGate:
    def __init__(self, *, home: str | None = None, temp: str | None = None, dictator_home: str | None = None,
                 data_drives: Callable[[], bool] = lambda: False, now: Callable[[], float] = time.time,
                 drive_type: Callable[[str], int] = _drive_type, resolve: Callable[[str], str] | None = None,
                 system_drive: str | None = None):
        self.home = ntpath.normpath(home or str(Path.home()))
        self.temp = ntpath.normpath(temp or tempfile.gettempdir())
        self.dictator_home = ntpath.normpath(dictator_home) if dictator_home else None
        self.data_drives = data_drives
        self.now = now
        self.drive_type = drive_type
        self.resolve = resolve or (lambda p: os.path.realpath(p))
        self.system_drive = system_drive or _system_drive()
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    # --- normalizing ---
    def normalize(self, raw: str) -> str:
        value = raw.strip().strip(_TRIM)
        if value.startswith(("~\\", "~/")) or value == "~":
            value = self.home + value[1:]
        if "%" in value:
            value = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%",
                           lambda m: self._env(m[1]) if self._env(m[1]) is not None else m[0], value)
        return ntpath.normpath(value.replace("/", "\\")) if value else value

    def _env(self, name: str) -> str | None:
        if name.upper() == "USERPROFILE":
            return self.home
        if name.upper() in ("TEMP", "TMP"):
            return self.temp
        return os.environ.get(name)

    @staticmethod
    def _shape_error(path: str) -> str | None:
        if path.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
            return "device and NT paths aren't allowed; give a normal path like C:\\Users\\you\\Desktop\\file.png"
        if path.startswith("\\\\"):
            return "network shares aren't available; copy the file to this PC first"
        if not re.match(r"^[A-Za-z]:\\", path):
            return "give the full Windows path, e.g. C:\\Users\\you\\Desktop\\file.png"
        if ":" in path[2:]:
            return "alternate data streams (file:stream) aren't allowed"
        base = ntpath.basename(path).split(".")[0].upper()
        if base in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
            return "device names aren't files"
        return None

    # --- mention memory ---
    def too_broad(self, path: str) -> bool:
        k = path_key(path)
        if re.fullmatch(r"[a-z]:\\?", k):
            return True
        users = path_key(self.system_drive + "Users")
        if k in (users, path_key(self.home), path_key(self.temp)):
            return True
        return bool(k.startswith(users + "\\") and "\\" not in k[len(users) + 1:])

    def paths_in(self, text: str) -> list[str]:
        unescaped = text.replace("\\\\", "\\").replace("\\/", "/")
        found = []
        for m in _PATH_RE.finditer(unescaped):
            candidate = self.normalize(m.group(0).rstrip(". :"))
            if candidate and self._shape_error(candidate) is None:
                found.append(candidate)
        return found

    def remember(self, text: str) -> None:
        if not text:
            return
        paths = [p for p in self.paths_in(text) if not self.too_broad(p)]
        if not paths:
            return
        now = self.now()
        with self._lock:
            for p in paths:
                self._seen[path_key(p)] = now
            self._seen = {k: t for k, t in self._seen.items() if now - t < MEMORY_SECONDS}

    def was_mentioned(self, path: str) -> bool:
        k = path_key(self.normalize(path))
        now = self.now()
        with self._lock:
            return any(now - t < MEMORY_SECONDS and _under(k, key) for key, t in self._seen.items())

    # --- the check ---
    def blocked_reason(self, resolved: str) -> str | None:
        k = path_key(resolved)
        sysroot = path_key(os.environ.get("SystemRoot") or self.system_drive + "Windows")
        always = [sysroot, path_key(self.system_drive + "Windows"), path_key(self.system_drive + "ProgramData")]
        for root in always:
            if _under(k, root):
                return "that is a Windows system folder; it can't be fetched"
        rest = k[3:]
        first = rest.split("\\", 1)[0]
        if first.startswith("program files") or first in ("$recycle.bin", "system volume information"):
            return f"{first} isn't available to the agent"
        if self.dictator_home and _under(k, path_key(self.dictator_home)):
            return "Dictator's own data folder holds its keys and settings; it can't be fetched"
        home = path_key(self.home)
        if _under(k, home) and not _under(k, path_key(self.temp)):
            relative = k[len(home) + 1:]
            top = relative.split("\\", 1)[0]
            for blocked in BLOCKED_IN_PROFILE:
                if top == blocked.lower():
                    return f"%USERPROFILE%\\{blocked} holds private settings, browser profiles or keys; it can't be fetched"
            if "\\" not in relative and top.startswith(BLOCKED_PROFILE_FILE_PREFIXES):
                return "the user's registry hive can't be fetched"
        return None

    def allowed_root(self, resolved: str) -> bool:
        k = path_key(resolved)
        if _under(k, path_key(self.home)) or _under(k, path_key(self.temp)):
            return True
        root = resolved[:3]
        kind = self.drive_type(root)
        if kind == DRIVE_REMOVABLE:
            return True
        return bool(kind == DRIVE_FIXED and path_key(root) != path_key(self.system_drive) and self.data_drives())

    def allowed_file(self, raw: str) -> Path:
        """The resolved file at `raw` if it is in a folder the agent may take files from (any size)."""
        if not isinstance(raw, str) or not raw.strip():
            raise FileGateError("path is required")
        path = self.normalize(raw)
        error = self._shape_error(path)
        if error:
            raise FileGateError(error)
        resolved = self.resolve(path)
        if resolved.upper().startswith("\\\\?\\UNC\\"):
            resolved = "\\\\" + resolved[8:]
        elif resolved.startswith("\\\\?\\"):
            resolved = resolved[4:]
        error = self._shape_error(resolved)
        if error:   # a link that leads to a share or a device
            raise FileGateError(error)
        reason = self.blocked_reason(resolved)
        if reason:
            raise FileGateError(reason)
        if not self.allowed_root(resolved):
            extra = "" if self.data_drives() else " (other drives only when the user allows them in Dictator)"
            raise FileGateError("only files in the user's folder, the temp folder or removable drives can be fetched"
                                + extra)
        p = Path(resolved)
        if not p.is_file():
            raise FileGateError(f"no file at {path} on this PC")
        return p

    def check(self, raw: str) -> Path:
        """A file the agent may copy (get_mac_file): allowed, and at most 40 MB."""
        p = self.allowed_file(raw)
        if p.stat().st_size > SIZE_LIMIT:
            raise FileGateError(TOO_BIG)
        return p

    def check_send(self, raw: str) -> PCFile:
        """contracts.PCFiles: a file a tool may read on the PC and send on (no size limit)."""
        try:
            p = self.allowed_file(raw)
            size = p.stat().st_size
        except FileGateError as e:
            raise ValueError(str(e)) from None
        except OSError as e:
            raise ValueError(f"can't read {raw}: {e.strerror or e}") from None
        return PCFile(path=p, size=size, mentioned=self.was_mentioned(str(p)) or self.was_mentioned(raw))

    async def fetch(self, raw: str, confirm: Confirm, *, chat: str | None = None,
                    log: Callable[[str], None] = lambda m: None) -> dict[str, Any]:
        """The get_mac_file payload: {name, mac_path, windows_path, mime_type, bytes, data(base64)}."""
        p = self.check(raw)
        if not self.was_mentioned(str(p)) and not self.was_mentioned(raw):
            result = await confirm(ConfirmRequest(kind="macfile", title=l10n.tr("file.give"), text=str(p),
                                                  key=f"macfile\x1f{path_key(str(p))}", remote_ok=True, chat=chat))
            if result.answer != "approved":
                log(f"fetching {p.name} from the PC declined")
                raise FileGateError(f"the user declined sharing {p}")
        data = p.read_bytes()
        if len(data) > SIZE_LIMIT:
            raise FileGateError(TOO_BIG)
        log(f"copied {p.name} ({len(data)} bytes) from the PC to the agent")
        return {"name": p.name, "mac_path": str(p), "windows_path": str(p), "mime_type": mime_type(p),
                "bytes": len(data), "data": base64.b64encode(data).decode("ascii")}


def mime_type(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def removable_drives() -> list[str]:
    return [f"{d}:\\" for d in string.ascii_uppercase if _drive_type(f"{d}:\\") == DRIVE_REMOVABLE]


@dataclass
class TextPreview:
    """`get_windows_file` in the mac service: text files come back inline (≤200 KB), others point to get_mac_file."""
    limit: int = 200 * 1024

    def read(self, p: Path) -> dict[str, Any]:
        size = p.stat().st_size
        mime = mime_type(p)
        info: dict[str, Any] = {"path": str(p), "name": p.name, "bytes": size, "mime_type": mime}
        if size <= self.limit:
            raw = p.read_bytes()
            encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else (
                "utf-8-sig" if b"\x00" not in raw[:8192] else None)
            if encoding:
                try:
                    info["text"] = raw.decode(encoding)
                    return info
                except UnicodeDecodeError:
                    pass
        info["note"] = "Not plain text or larger than 200 KB: copy it with mcp__macmcp__get_mac_file."
        return info
