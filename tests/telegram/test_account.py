"""TelegramAccount login state machine with a fake Telethon client (no network)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from telethon import errors
from tg_fakes import ME, make_harness

from dictator.telegram.account import API_SECRET, SESSION_SECRET, TelegramAccount, mask_phone

API_HASH = "0123456789abcdef0123456789abcdef"
SESSION = "1BVtsOK8Bu0-fake-session-string"


class LoginClient:
    def __init__(self, session: str, *, authorized: bool = False, password: bool = False):
        self.session = SimpleNamespace(save=lambda: SESSION)
        self.started_with = session
        self.authorized = authorized
        self.needs_password = password
        self.connected = False
        self.codes: list[str] = []
        self.logged_out = False
        self.qr_ready = asyncio.Event()

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        return self.authorized

    async def send_code_request(self, phone):
        if phone.endswith("000"):
            raise errors.PhoneNumberInvalidError(request=None)
        self.codes.append(phone)
        return SimpleNamespace(phone_code_hash="hash1")

    async def sign_in(self, phone=None, code=None, phone_code_hash=None, password=None):
        if password is not None:
            if password != "secret":
                raise errors.PasswordHashInvalidError(request=None)
            self.authorized = True
            return ME
        assert phone_code_hash == "hash1"
        if code != "12345":
            raise errors.PhoneCodeInvalidError(request=None)
        if self.needs_password:
            raise errors.SessionPasswordNeededError(request=None)
        self.authorized = True
        return ME

    async def get_me(self):
        return ME

    async def log_out(self):
        self.logged_out = True
        return True

    async def qr_login(self):
        client = self

        class QR:
            url = "tg://login?token=abc"

            async def wait(self, timeout=None):
                await client.qr_ready.wait()
                if client.needs_password:
                    raise errors.SessionPasswordNeededError(request=None)
                client.authorized = True
                return ME

            async def recreate(self):
                QR.url = "tg://login?token=def"

        return QR()


@pytest.fixture
def env(tmp_path, monkeypatch):
    harness = make_harness(tmp_path, monkeypatch)
    made: list[LoginClient] = []
    options: dict = {}

    def factory(session, api_id, api_hash):
        assert api_id == 12345 and api_hash == API_HASH
        made.append(LoginClient(session, **options))
        return made[-1]

    ready: list = []
    account = TelegramAccount(harness, client_factory=factory, on_ready=ready.append)
    return harness, account, made, options, ready


def secrets_text(harness) -> str:
    return " ".join(harness.secrets.get(n) or "" for n in harness.secrets.names())


async def test_needs_api_first(env):
    harness, account, made, options, ready = env
    assert account.status()["state"] == "no_api"
    s = await account.begin_login("+998901234567")
    assert s["error"] == "login.no_api" and made == []
    assert account.set_api("abc", "short")["error"] == "login.bad_api"
    s = account.set_api("12345", API_HASH)
    assert s["state"] == "signed_out" and s["api_configured"] is True
    assert json.loads(harness.secrets.get(API_SECRET)) == {"api_id": 12345, "api_hash": API_HASH}


async def test_phone_code_flow_saves_session_only_in_secret(env):
    harness, account, made, options, ready = env
    account.set_api(12345, API_HASH)
    s = await account.begin_login("+998 90 000")
    assert s["error"] == "login.phone_invalid"
    s = await account.begin_login("+998 90 123-45-67")
    assert s["state"] == "code_sent" and s["phone"] == "+998•••••••67"
    assert "Kod" in s["message"]  # Uzbek by default
    s = await account.submit_code("11111")
    assert s["state"] == "code_sent" and s["error"] == "login.code_invalid"
    s = await account.submit_code("12-345")
    assert s["state"] == "ready" and s["user"]["id"] == str(ME.id) and ready == [account]
    assert harness.secrets.get(SESSION_SECRET) == SESSION
    assert SESSION not in json.dumps(account.status())
    # never on disk in plain text or in the journal
    for path in harness.paths.home.rglob("*"):
        if path.is_file():
            assert SESSION.encode() not in path.read_bytes(), path


async def test_two_step_password(env):
    harness, account, made, options, ready = env
    options["password"] = True
    account.set_api(12345, API_HASH)
    await account.begin_login("+998901234567")
    s = await account.submit_code("12345")
    assert s["state"] == "password_needed"
    s = await account.submit_password("wrong")
    assert s["state"] == "password_needed" and s["error"] == "login.password_invalid"
    s = await account.submit_password("secret")
    assert s["state"] == "ready"


async def test_wrong_step_is_refused(env):
    harness, account, made, options, ready = env
    account.set_api(12345, API_HASH)
    assert (await account.submit_code("12345"))["error"] == "login.wrong_state"
    assert (await account.submit_password("x"))["error"] == "login.wrong_state"


async def test_qr_login(env):
    harness, account, made, options, ready = env
    account.set_api(12345, API_HASH)
    s = await account.begin_qr_login()
    assert s["state"] == "qr_waiting" and s["qr_url"] == "tg://login?token=abc"
    await account.recreate_qr()
    assert account.status()["qr_url"] == "tg://login?token=def"
    made[0].qr_ready.set()
    s = await account.wait_qr()
    assert s["state"] == "ready"


async def test_qr_login_with_password(env):
    harness, account, made, options, ready = env
    options["password"] = True
    account.set_api(12345, API_HASH)
    await account.begin_qr_login()
    made[0].qr_ready.set()
    s = await account.wait_qr()
    assert s["state"] == "password_needed"
    assert (await account.submit_password("secret"))["state"] == "ready"


async def test_logout_forgets_session(env):
    harness, account, made, options, ready = env
    account.set_api(12345, API_HASH)
    await account.begin_login("+998901234567")
    await account.submit_code("12345")
    s = await account.logout()
    assert s["state"] == "signed_out" and made[0].logged_out
    assert harness.secrets.get(SESSION_SECRET) is None
    assert account.client is None


async def test_start_with_stored_session(env):
    harness, account, made, options, ready = env
    account.set_api(12345, API_HASH)
    assert (await account.start())["state"] == "signed_out" and made == []
    harness.secrets.set(SESSION_SECRET, SESSION)
    options["authorized"] = True
    s = await account.start()
    assert s["state"] == "ready" and made[0].started_with == SESSION and account.connected


async def test_start_with_revoked_session(env):
    harness, account, made, options, ready = env
    account.set_api(12345, API_HASH)
    harness.secrets.set(SESSION_SECRET, SESSION)
    s = await account.start()
    assert s["state"] == "signed_out" and harness.secrets.get(SESSION_SECRET) is None


def test_mask_phone():
    assert mask_phone("+998901234567") == "+998•••••••67"
    assert mask_phone("") == ""
