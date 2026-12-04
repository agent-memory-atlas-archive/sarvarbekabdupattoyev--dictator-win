"""Secrets (replaces the macOS Keychain; port of SecretStore.swift).

Each secret is a DPAPI-protected blob (CryptProtectData, current user, with a fixed entropy) in
%LOCALAPPDATA%\\Dictator\\secrets\\<file>. DPAPI ties the blob to the Windows user's logon
credentials, so copying the folder to another account or machine yields nothing readable.

File names are the lowercase base32 of the UTF-8 name without padding, plus ".secret" (`llm` ->
`nrwg2.secret`). Base32 has one letter case, so two names can never share a file on a case-insensitive
file system such as NTFS, and ':' never reaches a file name.

Older versions used `<url-safe base64 of the name>.bin`. Base64 mixes letter cases, so on NTFS two names
whose encodings differ only in case (`env:AE` and `env:A_`) opened the same file, and saving the second
replaced the first. Old files move to the new names when the store loads, and again on access if a move
failed (`_move_legacy`): write the new file, read it back, then delete the old one. Every step leaves a
state that reads correctly (the new file first, else the old one), so an interrupted move simply runs again.
An old file belongs to the name its exact on-disk spelling encodes: replacing a file on NTFS leaves the last
writer's spelling with the last writer's value. A name whose old path opens another name's file reads as not
set, and the store logs both names (never a value): if that name had a value, saving the other one replaced it.

Names used by the app (same accounts as upstream where they exist):
  llm                  model provider API key
  chatgpt-oauth        ChatGPT plan tokens (JSON)
  telegram-bot-token   remote control bot token
  telethon-session     Telethon StringSession for the user's Telegram account
  telegram-api         {"api_id":..,"api_hash":..} from my.telegram.org
  seal-key             HMAC key for core.seal
  env:<NAME>           secrets the agent asked for (Settings -> Secrets), sent to the VM as env vars

Non-Windows (CI, Linux dev boxes) falls back to an AES-GCM file key under the same folder; that is
only as strong as the folder's permissions and is refused unless DICTATOR_INSECURE_SECRETS=1.
"""
from __future__ import annotations

import base64
import os
import re
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from .jsonstore import atomic_write_bytes

_ENTROPY = b"dictator-win/secret-store/v1"
_NAME_RE = re.compile(r"^[A-Za-z0-9:_.-]{1,96}$")
_SUFFIX = ".secret"
_LEGACY_SUFFIX = ".bin"


class SecretStoreError(Exception):
    pass


def _dpapi_protect(data: bytes) -> bytes:
    import win32crypt  # type: ignore[import-not-found]

    return win32crypt.CryptProtectData(data, "dictator", _ENTROPY, None, None, 0)


def _dpapi_unprotect(blob: bytes) -> bytes:
    import win32crypt  # type: ignore[import-not-found]

    _desc, data = win32crypt.CryptUnprotectData(blob, _ENTROPY, None, None, 0)
    return data


class _FileKeyCipher:
    """Fallback for non-Windows development only."""

    def __init__(self, folder: Path):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key_path = folder / ".key"
        if not key_path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            key_path.write_bytes(AESGCM.generate_key(bit_length=256))
            os.chmod(key_path, 0o600)
        self._aes = AESGCM(key_path.read_bytes())

    def protect(self, data: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aes.encrypt(nonce, data, _ENTROPY)

    def unprotect(self, blob: bytes) -> bytes:
        return self._aes.decrypt(blob[:12], blob[12:], _ENTROPY)


# --- file names ---
def _stem(name: str) -> str:
    return base64.b32encode(name.encode()).decode().rstrip("=").lower()


def _legacy_stem(name: str) -> str:
    return base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")


def _name_of(file_name: str) -> str | None:
    """The secret name a `<base32>.secret` file holds, or None for any other file."""
    if not file_name.lower().endswith(_SUFFIX):
        return None
    stem = file_name[: -len(_SUFFIX)].lower()
    try:
        name = base64.b32decode(stem.upper() + "=" * (-len(stem) % 8)).decode()
    except (ValueError, UnicodeDecodeError):  # binascii.Error is a ValueError
        return None
    return name if _NAME_RE.match(name) and _stem(name) == stem else None


def _legacy_name_of(file_name: str) -> str | None:
    """The secret name an old `<base64>.bin` file holds, read from its exact spelling on disk, or None."""
    if not file_name.lower().endswith(_LEGACY_SUFFIX):
        return None
    stem = file_name[: -len(_LEGACY_SUFFIX)]
    try:
        name = base64.urlsafe_b64decode(stem + "=" * (-len(stem) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    # only what the old store wrote itself: the decoder skips stray characters and ignores trailing bits
    return name if _NAME_RE.match(name) and _legacy_stem(name) == stem else None


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _create_new(path: Path, data: bytes) -> bool:
    """Write `path` only if no file of that name exists; it appears complete or not at all. False if it existed."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)  # refuses an existing file, like O_EXCL, with the data already in place
        except FileExistsError:
            return False
        except OSError:  # a file system without hard links
            if path.exists():
                return False
            os.replace(tmp, path)
        return True
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


class SecretStore:
    def __init__(self, folder: Path, log: Callable[[str], None] | None = None):
        """`log` gets one line per migration event; lines name secrets, never values."""
        self.folder = folder
        self._lock = threading.Lock()
        self._log = log if log is not None else (lambda _message: None)
        self._reported: set[str] = set()
        if sys.platform == "win32":
            self._protect, self._unprotect = _dpapi_protect, _dpapi_unprotect
        elif os.environ.get("DICTATOR_INSECURE_SECRETS") == "1":
            cipher = _FileKeyCipher(folder)
            self._protect, self._unprotect = cipher.protect, cipher.unprotect
        else:
            raise SecretStoreError("secrets need Windows DPAPI (set DICTATOR_INSECURE_SECRETS=1 for dev only)")
        with self._lock:
            self._move_all_legacy()

    def _path(self, name: str) -> Path:
        if not _NAME_RE.match(name):
            raise SecretStoreError(f"bad secret name: {name!r}")
        return self.folder / (_stem(name) + _SUFFIX)

    def get(self, name: str) -> str | None:
        path = self._path(name)
        with self._lock:
            blob = _read(path)
            if blob is None:
                blob = self._read_legacy(name)
            if blob is None:
                return None
            try:
                return self._unprotect(blob).decode("utf-8")
            except Exception as e:  # wrong user, damaged blob
                raise SecretStoreError(f"secret {name} can't be read: {e}") from e

    def set(self, name: str, value: str) -> None:
        path = self._path(name)
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(path, self._protect(value.encode("utf-8")))
            old = self._own_legacy_file(name)
            if old is not None:  # else get() would find it again after a later delete()
                old.unlink(missing_ok=True)

    def delete(self, name: str) -> bool:
        path = self._path(name)
        with self._lock:
            removed = False
            for p in (path, self._own_legacy_file(name)):
                if p is None:
                    continue
                try:
                    p.unlink()
                    removed = True
                except FileNotFoundError:
                    pass
            return removed

    def names(self) -> list[str]:
        try:
            entries = os.listdir(self.folder)
        except OSError:
            return []
        return sorted({n for e in entries if (n := _name_of(e) or _legacy_name_of(e))})

    # --- agent environment secrets (Settings -> Secrets) ---
    def env_names(self) -> list[str]:
        return [n[4:] for n in self.names() if n.startswith("env:")]

    def env_values(self) -> dict[str, str]:
        return {n: v for n in self.env_names() if (v := self.get("env:" + n)) is not None}

    # --- old `<base64>.bin` files (callers hold self._lock) ---
    def _own_legacy_file(self, name: str) -> Path | None:
        """This name's old file, spelled exactly as on disk, or None.

        On a case-insensitive file system the old path may open another name's file; that file is never
        read, replaced or deleted on this name's behalf."""
        expected = _legacy_stem(name) + _LEGACY_SUFFIX
        if not (self.folder / expected).exists():
            return None
        try:
            entries = os.listdir(self.folder)
        except OSError:
            return None
        if expected in entries:
            return self.folder / expected
        owners = {e: _legacy_name_of(e) for e in entries if e.lower() == expected.lower()}
        for entry, owner in owners.items():
            if owner == name:  # only the suffix is spelled differently
                return self.folder / entry
        owner = next((o for o in owners.values() if o is not None), None)
        if owner is not None and name not in self._reported:
            self._reported.add(name)
            self._log(f"secret {name}: its old file name differed from {owner}'s only in letter case, so both used "
                      f"one file, which holds {owner}'s value; {name} never reads it (if {name} had a value there, "
                      f"saving {owner} replaced it)")
        return None

    def _read_legacy(self, name: str) -> bytes | None:
        """The blob of a name that is still in its old file (moved now when possible), else None."""
        old = self._own_legacy_file(name)
        blob = _read(old) if old is not None else None
        if old is not None and blob is not None:
            self._try_move(name, old)
        return blob

    def _move_all_legacy(self) -> None:
        try:
            entries = sorted(os.listdir(self.folder))
        except OSError:
            return
        moved = [n for e in entries if (n := _legacy_name_of(e)) and self._try_move(n, self.folder / e)]
        if moved:
            self._log(f"moved {len(moved)} secret(s) to file names that can't collide: {', '.join(moved)}")

    def _try_move(self, name: str, old: Path) -> bool:
        try:
            return self._move_legacy(name, old)
        except Exception as e:  # locked by another program, disk full: the old file stays and is still read
            self._log(f"secret {name} stays in its old file for now ({type(e).__name__}); moving it is retried")
            return False

    def _move_legacy(self, name: str, old: Path) -> bool:
        """Move one old file to its new name; True once the old file is gone. The blob is copied as is."""
        new = self._path(name)
        blob = old.read_bytes()
        if not _create_new(new, blob):  # an interrupted move, or a value saved by this version
            current = new.read_bytes()
            if current != blob:
                keep = self._pick(new, current, old, blob)
                if keep is None:
                    self._log(f"secret {name}: neither its old nor its new file can be read; both are left as they are")
                    return False
                if keep == "new":
                    old.unlink(missing_ok=True)
                    self._log(f"secret {name}: its old and new files differed; kept the new one (newer, or the "
                              "only readable one)")
                    return True
                atomic_write_bytes(new, blob)
                self._log(f"secret {name}: its old and new files differed; kept the old one (saved later by an "
                          "older Dictator, or the only readable one)")
        if new.read_bytes() != blob:
            raise SecretStoreError(f"the new file of secret {name} doesn't match its old file")
        old.unlink(missing_ok=True)
        return True

    def _pick(self, new: Path, new_blob: bytes, old: Path, old_blob: bytes) -> str | None:
        """Which of two different files of one name to keep: "new", "old", or None when neither can be read."""
        new_ok, old_ok = self._readable(new_blob), self._readable(old_blob)
        if new_ok and old_ok:
            return "old" if old.stat().st_mtime > new.stat().st_mtime else "new"
        return "new" if new_ok else "old" if old_ok else None

    def _readable(self, blob: bytes) -> bool:
        try:
            self._unprotect(blob).decode("utf-8")
            return True
        except Exception:  # wrong user, damaged blob
            return False
