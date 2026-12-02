"""The user's Telegram account for the executor: login API for the UI (study 03 §5.3).

- `api_id`/`api_hash` (from my.telegram.org) are in the DPAPI secret `telegram-api` as JSON.
- The Telethon StringSession is a full account credential: only in the DPAPI secret `telethon-session`, never in a
  file, the config, the journal or the container. Nothing here logs it, the phone code or the password.
- The user types the phone, code and password in Dictator's own window; they never go through the agent.

States: no_api → signed_out → code_sent → (password_needed →) ready; qr_waiting is the QR alternative.
All methods return `status()` (a dict for the UI) and put a localized message in `status()["message"]`.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Callable

from .executor import ChatResolver, display_name
from .i18n import tr, ui_lang

API_SECRET = "telegram-api"
SESSION_SECRET = "telethon-session"

ClientFactory = Callable[[str, int, str], Any]


def default_client_factory(session: str, api_id: int, api_hash: str) -> Any:
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    try:
        from importlib.metadata import version

        app_version = version("dictator-win")
    except Exception:
        app_version = "0.1"
    return TelegramClient(
        StringSession(session or None),
        api_id,
        api_hash,
        device_model="Dictator for Windows",
        system_version="Windows",
        app_version=app_version,
        lang_code="uz",
        system_lang_code="uz",
        flood_sleep_threshold=5,
        request_retries=3,
        auto_reconnect=True,
    )


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 6:
        return "+" + "•" * len(digits) if digits else ""
    return "+" + digits[:3] + "•" * (len(digits) - 5) + digits[-2:]


class TelegramAccount:
    def __init__(
        self,
        harness: Any,
        *,
        client_factory: ClientFactory | None = None,
        permissions: Callable[[], Any] | None = None,
        on_ready: Callable[[TelegramAccount], None] | None = None,
        on_signed_out: Callable[[TelegramAccount], None] | None = None,
    ):
        self.harness = harness
        self.client_factory = client_factory or default_client_factory
        self.permissions = permissions
        self.on_ready = on_ready
        self.on_signed_out = on_signed_out
        self.client: Any = None
        self.resolver: ChatResolver | None = None
        self.state = "no_api"
        self.message = ""
        self.error = ""
        self.key = ""  # Telegram user id once signed in
        self.display = ""
        self.username = ""
        self._phone = ""
        self._phone_code_hash = ""
        self._qr: Any = None
        self._qr_task: asyncio.Task[Any] | None = None
        self._lock = asyncio.Lock()
        if self.api() is not None:
            self.state = "signed_out"

    # --- secrets ---
    @property
    def secrets(self) -> Any:
        return self.harness.secrets

    def api(self) -> tuple[int, str] | None:
        try:
            raw = self.secrets.get(API_SECRET)
        except Exception:
            return None
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return int(data["api_id"]), str(data["api_hash"])
        except (ValueError, KeyError, TypeError):
            return None

    def set_api(self, api_id: Any, api_hash: str) -> dict[str, Any]:
        try:
            number = int(str(api_id).strip())
        except ValueError:
            return self._fail("login.bad_api")
        api_hash = (api_hash or "").strip()
        if number <= 0 or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            return self._fail("login.bad_api")
        self.secrets.set(API_SECRET, json.dumps({"api_id": number, "api_hash": api_hash}))
        if self.state == "no_api":
            self.state = "signed_out"
        self.error = ""
        return self.status()

    def _session(self) -> str:
        try:
            return self.secrets.get(SESSION_SECRET) or ""
        except Exception:
            return ""

    def _save_session(self) -> None:
        try:
            value = self.client.session.save()
        except Exception:
            return
        if value:
            self.secrets.set(SESSION_SECRET, value)

    # --- status ---
    @property
    def connected(self) -> bool:
        return self.state == "ready" and self.client is not None and bool(self.client.is_connected())

    @property
    def lang(self) -> str:
        return ui_lang(self.harness)

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"state": self.state, "message": self.message, "api_configured": self.api() is not None}
        if self.error:
            out["error"] = self.error
        if self._phone:
            out["phone"] = mask_phone(self._phone)
        if self.state == "ready":
            out["user"] = {"id": self.key, "name": self.display, "username": self.username or None}
        if self.state == "qr_waiting" and self._qr is not None:
            out["qr_url"] = self._qr.url
        return out

    def _set(self, state: str, key: str = "", **args: Any) -> dict[str, Any]:
        self.state = state
        self.message = tr(key, self.lang, **args) if key else ""
        self.error = ""
        return self.status()

    def _fail(self, key: str, **args: Any) -> dict[str, Any]:
        self.message = tr(key, self.lang, **args)
        self.error = key
        return self.status()

    def _log(self, text: str) -> None:
        try:
            self.harness.log("telegram", text)
        except Exception:
            pass

    # --- connection ---
    async def _client(self) -> Any:
        if self.client is None:
            api = self.api()
            if api is None:
                return None
            self.client = self.client_factory(self._session(), api[0], api[1])
            self.resolver = ChatResolver(self.client, self.permissions or _default_permissions)
        if not self.client.is_connected():
            await self.client.connect()
        return self.client

    async def start(self) -> dict[str, Any]:
        """At app start: connect with the stored session, if any."""
        if self.api() is None:
            return self._set("no_api")
        if not self._session():
            return self._set("signed_out")
        try:
            client = await self._client()
            if await client.is_user_authorized():
                await self._became_ready()
            else:
                self.secrets.delete(SESSION_SECRET)
                self._set("signed_out", "login.session_ended")
        except Exception as e:
            self.error = type(e).__name__
            self.message = tr("login.failed", self.lang, error=type(e).__name__)
            self._log(f"connect failed: {type(e).__name__}")
        return self.status()

    async def ensure_connected(self) -> None:
        if self.state != "ready":
            from ..contracts import TelegramActionError

            raise TelegramActionError("No Telegram account is signed in. The user can sign in in Dictator › Telegram.")
        if self.client is not None and not self.client.is_connected():
            await self.client.connect()

    async def stop(self) -> None:
        if self._qr_task is not None:
            self._qr_task.cancel()
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass

    async def _became_ready(self) -> dict[str, Any]:
        me = await self.client.get_me()
        self.key = str(me.id)
        self.display = display_name(me)
        self.username = me.username or ""
        self._phone = ""
        self._phone_code_hash = ""
        self._save_session()
        self._set("ready", "login.ready", name=self.display)
        self._log(f"signed in as user {self.key}")
        if self.on_ready:
            self.on_ready(self)
        return self.status()

    # --- phone login ---
    async def begin_login(self, phone: str) -> dict[str, Any]:
        from telethon import errors

        async with self._lock:
            if self.api() is None:
                return self._fail("login.no_api")
            phone = re.sub(r"[\s()-]", "", phone or "")
            if not re.fullmatch(r"\+?\d{7,15}", phone):
                return self._fail("login.phone_invalid")
            try:
                client = await self._client()
                sent = await client.send_code_request(phone)
            except errors.FloodWaitError as e:
                return self._fail("login.flood", seconds=e.seconds)
            except (errors.PhoneNumberInvalidError, errors.PhoneNumberUnoccupiedError):
                return self._fail("login.phone_invalid")
            except errors.PhoneNumberBannedError:
                return self._fail("login.phone_banned")
            except errors.RPCError as e:
                return self._fail("login.failed", error=getattr(e, "message", type(e).__name__))
            self._phone = phone
            self._phone_code_hash = getattr(sent, "phone_code_hash", "")
            return self._set("code_sent", "login.code_sent")

    async def submit_code(self, code: str) -> dict[str, Any]:
        from telethon import errors

        async with self._lock:
            if self.state != "code_sent":
                return self._fail("login.wrong_state")
            code = re.sub(r"\D", "", code or "")
            try:
                await self.client.sign_in(phone=self._phone, code=code, phone_code_hash=self._phone_code_hash)
            except errors.SessionPasswordNeededError:
                return self._set("password_needed", "login.password_needed")
            except errors.PhoneCodeInvalidError:
                return self._fail("login.code_invalid")
            except errors.PhoneCodeExpiredError:
                self._set("signed_out")
                return self._fail("login.code_expired")
            except errors.FloodWaitError as e:
                return self._fail("login.flood", seconds=e.seconds)
            except errors.RPCError as e:
                return self._fail("login.failed", error=getattr(e, "message", type(e).__name__))
            return await self._became_ready()

    async def submit_password(self, password: str) -> dict[str, Any]:
        from telethon import errors

        async with self._lock:
            if self.state != "password_needed":
                return self._fail("login.wrong_state")
            try:
                await self.client.sign_in(password=password)
            except errors.PasswordHashInvalidError:
                return self._fail("login.password_invalid")
            except errors.FloodWaitError as e:
                return self._fail("login.flood", seconds=e.seconds)
            except errors.RPCError as e:
                return self._fail("login.failed", error=getattr(e, "message", type(e).__name__))
            finally:
                password = ""  # noqa: F841  (drop the reference early)
            return await self._became_ready()

    # --- QR login ---
    async def begin_qr_login(self) -> dict[str, Any]:
        """Show `status()["qr_url"]` as a QR code; the result arrives by itself (poll `status()`)."""
        from telethon import errors

        async with self._lock:
            if self.api() is None:
                return self._fail("login.no_api")
            try:
                client = await self._client()
                self._qr = await client.qr_login()
            except errors.FloodWaitError as e:
                return self._fail("login.flood", seconds=e.seconds)
            except errors.RPCError as e:
                return self._fail("login.failed", error=getattr(e, "message", type(e).__name__))
            if self._qr_task is not None:
                self._qr_task.cancel()
            self._qr_task = asyncio.ensure_future(self._wait_qr())
            return self._set("qr_waiting", "login.qr_scan")

    async def _wait_qr(self) -> None:
        from telethon import errors

        try:
            await self._qr.wait(timeout=120)
        except errors.SessionPasswordNeededError:
            self._set("password_needed", "login.password_needed")
            return
        except asyncio.TimeoutError:
            if self.state == "qr_waiting":
                self._set("signed_out")
                self._fail("login.qr_expired")
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._set("signed_out")
            self._fail("login.failed", error=type(e).__name__)
            return
        await self._became_ready()

    async def wait_qr(self) -> dict[str, Any]:
        if self._qr_task is not None:
            try:
                await self._qr_task
            except asyncio.CancelledError:
                pass
        return self.status()

    async def recreate_qr(self) -> dict[str, Any]:
        if self.state != "qr_waiting" or self._qr is None:
            return await self.begin_qr_login()
        await self._qr.recreate()
        return self.status()

    # --- logout ---
    async def cancel_login(self) -> dict[str, Any]:
        if self._qr_task is not None:
            self._qr_task.cancel()
            self._qr_task = None
        self._qr = None
        self._phone = ""
        self._phone_code_hash = ""
        return self._set("signed_out" if self.api() else "no_api")

    async def logout(self) -> dict[str, Any]:
        """End this session at Telegram and forget it here."""
        if self.client is not None:
            try:
                if await self.client.is_user_authorized():
                    await self.client.log_out()
            except Exception as e:
                self._log(f"log_out failed: {type(e).__name__}")
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.resolver = None
        self.secrets.delete(SESSION_SECRET)
        old = self.key
        self.key = self.display = self.username = ""
        self._set("signed_out", "login.signed_out")
        self._log(f"signed out (user {old})" if old else "signed out")
        if self.on_signed_out:
            self.on_signed_out(self)
        return self.status()

    def forget_api(self) -> dict[str, Any]:
        self.secrets.delete(API_SECRET)
        return self._set("no_api")


def _default_permissions() -> Any:
    from .permissions import TelegramPermissions

    return TelegramPermissions()
