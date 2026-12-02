"""Secrets (replaces the macOS Keychain; port of SecretStore.swift).

Each secret is a DPAPI-protected blob (CryptProtectData, current user, with a fixed entropy) in
%LOCALAPPDATA%\\Dictator\\secrets\\<name>.bin. DPAPI ties the blob to the Windows user's logon
credentials, so copying the folder to another account or machine yields nothing readable.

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
import threading
from pathlib import Path

_ENTROPY = b"dictator-win/secret-store/v1"
_NAME_RE = re.compile(r"^[A-Za-z0-9:_.-]{1,96}$")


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


class SecretStore:
    def __init__(self, folder: Path):
        self.folder = folder
        self._lock = threading.Lock()
        if sys.platform == "win32":
            self._protect, self._unprotect = _dpapi_protect, _dpapi_unprotect
        elif os.environ.get("DICTATOR_INSECURE_SECRETS") == "1":
            cipher = _FileKeyCipher(folder)
            self._protect, self._unprotect = cipher.protect, cipher.unprotect
        else:
            raise SecretStoreError("secrets need Windows DPAPI (set DICTATOR_INSECURE_SECRETS=1 for dev only)")

    def _path(self, name: str) -> Path:
        if not _NAME_RE.match(name):
            raise SecretStoreError(f"bad secret name: {name!r}")
        # ':' is not allowed in Windows file names.
        safe = base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")
        return self.folder / f"{safe}.bin"

    def get(self, name: str) -> str | None:
        path = self._path(name)
        with self._lock:
            try:
                blob = path.read_bytes()
            except FileNotFoundError:
                return None
            try:
                return self._unprotect(blob).decode("utf-8")
            except Exception as e:  # wrong user, damaged blob
                raise SecretStoreError(f"secret {name} can't be read: {e}") from e

    def set(self, name: str, value: str) -> None:
        from .jsonstore import atomic_write_bytes

        path = self._path(name)
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(path, self._protect(value.encode("utf-8")))

    def delete(self, name: str) -> bool:
        with self._lock:
            try:
                self._path(name).unlink()
                return True
            except FileNotFoundError:
                return False

    def names(self) -> list[str]:
        out = []
        for p in self.folder.glob("*.bin"):
            try:
                stem = p.stem
                out.append(base64.urlsafe_b64decode(stem + "=" * (-len(stem) % 4)).decode())
            except Exception:
                continue
        return sorted(out)

    # --- agent environment secrets (Settings -> Secrets) ---
    def env_names(self) -> list[str]:
        return [n[4:] for n in self.names() if n.startswith("env:")]

    def env_values(self) -> dict[str, str]:
        return {n: v for n in self.env_names() if (v := self.get("env:" + n)) is not None}
