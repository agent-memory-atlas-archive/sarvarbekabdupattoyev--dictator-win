"""ChatGPT plan through the Codex sign-in (OpenAI's public Codex CLI OAuth client).

Windows replacement for the upstream "agent plan sharing" sign-in (chatgpt.py), which relies on a client
registration OpenAI grants to Telegram's macOS app. Codex is the route OpenAI offers any ChatGPT Plus/Pro/
Business user for third-party agent harnesses; Hermes Agent ships the same flow (hermes_cli/auth_codex.py,
agent/codex_headers.py), which this module follows:

  sign-in   device code: POST /api/accounts/deviceauth/usercode → the user enters the code at
            https://auth.openai.com/codex/device → poll /api/accounts/deviceauth/token → exchange the
            authorization code at /oauth/token (redirect_uri /deviceauth/callback).
  refresh   POST /oauth/token grant_type=refresh_token with the Codex client id (single-use refresh tokens).
  requests  POST https://chatgpt.com/backend-api/codex/responses (Responses API, store=false, streamed) with
            ChatGPT-Account-ID (and the residency header) taken from the access token's claims.

Dictator gets its own session (it never reads or writes ~/.codex/auth.json), so signing in here doesn't sign
the Codex app or CLI out. Tokens live in the DPAPI secret `codex-oauth`; the agent never sees them: Hermes
talks chat/completions to the proxy, and the proxy speaks Responses to Codex (responses.py bridge).
"""
# ruff: noqa: BLE001 - a broken store or network must never take the proxy down
from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from .catalog import ModelInfo, parse_models
from .chatgpt import ChatGPTAccount, ChatGPTError, ChatGPTForwarder, Credentials
from .usage import Usage, drop_expired, parse_codex_usage

SECRET = "codex-oauth"
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
ISSUER = "https://auth.openai.com"
USERCODE_URL = f"{ISSUER}/api/accounts/deviceauth/usercode"
DEVICE_TOKEN_URL = f"{ISSUER}/api/accounts/deviceauth/token"
DEVICE_PAGE = f"{ISSUER}/codex/device"
DEVICE_REDIRECT = f"{ISSUER}/deviceauth/callback"
TOKEN_URL = f"{ISSUER}/oauth/token"
BASE_URL = "https://chatgpt.com/backend-api/codex"
SIGN_IN_TIMEOUT = 15 * 60.0
AUTH_CLAIMS = "https://api.openai.com/auth"
# The models endpoint hides models newer than `client_version`; "99.0.0" lists everything the plan has,
# "0.0.0" is the fallback Hermes keeps for the day the backend rejects out-of-sequence versions.
CLIENT_VERSIONS = ("99.0.0", "0.0.0")
# Offline fallback (Hermes' DEFAULT_CODEX_MODELS); the live list replaces it once signed in.
DEFAULT_MODELS = ("gpt-6-sol", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna")
# Requests are built by Hermes Agent and relayed by Dictator; OpenAI asks third-party harnesses to say so.
ORIGINATOR = "hermes-agent"
USER_AGENT = "HermesAgent/0.23.6 (Dictator for Windows)"
DEFAULT_INSTRUCTIONS = "You are a helpful assistant."
USAGE_FRESH = 30.0


def jwt_claims(token: str | None) -> dict[str, Any]:
    """Claims of a token received straight from OpenAI's token endpoint (read only, not a trust decision)."""
    if not isinstance(token, str) or token.count(".") != 2:
        return {}
    part = token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:
        return {}
    return claims if isinstance(claims, dict) else {}


def account_headers(access_token: str) -> dict[str, str]:
    """ChatGPT-Account-ID and the residency header the Codex backend derives from the token."""
    auth = jwt_claims(access_token).get(AUTH_CLAIMS)
    auth = auth if isinstance(auth, dict) else {}
    out: dict[str, str] = {}
    account = auth.get("chatgpt_account_id")
    if isinstance(account, str) and account:
        out["ChatGPT-Account-ID"] = account
    residency = auth.get("chatgpt_data_residency") or auth.get("chatgpt_compute_residency")
    if isinstance(residency, str) and residency.strip():
        out["x-openai-internal-codex-residency"] = residency.strip()
    return out


def plan_type(token: str | None) -> str:
    auth = jwt_claims(token).get(AUTH_CLAIMS)
    value = auth.get("chatgpt_plan_type") if isinstance(auth, dict) else None
    return value if isinstance(value, str) else ""


def expiry(tokens: dict[str, Any]) -> float:
    exp = jwt_claims(tokens.get("access_token")).get("exp")
    if isinstance(exp, (int, float)) and exp > 0:
        return float(exp)
    return time.time() + float(tokens.get("expires_in") or 3600)


@dataclass
class DeviceCode:
    user_code: str
    device_auth_id: str
    interval: float
    url: str = DEVICE_PAGE


class CodexAccount(ChatGPTAccount):
    """Codex OAuth session. Reuses ChatGPTAccount's storage, locking and refresh-failure handling."""

    secret_name = SECRET
    kind = "codex"

    def _token_url(self) -> str:
        return TOKEN_URL

    async def _post_json(self, url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        own = self._session_factory is None
        session = self._session()
        try:
            async with session.post(url, json=payload, headers={"Accept": "application/json"}) as resp:
                status, text = resp.status, await resp.text()
        finally:
            if own:
                await session.close()
        try:
            body = json.loads(text)
        except ValueError:
            body = {}
        return status, body if isinstance(body, dict) else {}

    # --- sign-in (device code) ---
    async def start_sign_in(self) -> DeviceCode:
        for attempt in range(4):
            status, body = await self._post_json(USERCODE_URL, {"client_id": CLIENT_ID})
            if status != 429:
                break
            await asyncio.sleep(min(2 ** (attempt + 1), 30))
        if status == 429:
            raise ChatGPTError("OpenAI is limiting sign-in attempts right now. Try again in a minute.", 429, True)
        code = body.get("user_code") or body.get("usercode")
        device = body.get("device_auth_id")
        if status != 200 or not code or not device:
            raise ChatGPTError(f"OpenAI didn't start the Codex sign-in (HTTP {status}).", 502, True)
        try:
            interval = max(3.0, float(body.get("interval") or 5))
        except (TypeError, ValueError):
            interval = 5.0
        return DeviceCode(str(code), str(device), interval)

    async def finish_sign_in(self, code: DeviceCode, timeout: float = SIGN_IN_TIMEOUT) -> Credentials:
        deadline = time.monotonic() + timeout
        blips = 0
        grant: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            await asyncio.sleep(code.interval)
            try:
                status, body = await self._post_json(DEVICE_TOKEN_URL, {"device_auth_id": code.device_auth_id,
                                                                        "user_code": code.user_code})
            except (aiohttp.ClientError, TimeoutError) as e:
                blips += 1
                if blips >= 6:
                    raise ChatGPTError(f"The Codex sign-in lost its connection: {e}", 502, True) from e
                continue
            blips = 0
            if status == 200:
                grant = body
                break
            if status not in (403, 404):     # 403/404: the user hasn't finished in the browser yet
                raise ChatGPTError(f"The Codex sign-in failed (HTTP {status}).", 401)
        if grant is None:
            raise ChatGPTError("The Codex sign-in timed out. Start it again.", 408)
        if not grant.get("authorization_code") or not grant.get("code_verifier"):
            raise ChatGPTError("OpenAI's sign-in answer was incomplete. Start it again.", 502)
        tokens = await self._token({"grant_type": "authorization_code", "code": grant["authorization_code"],
                                    "redirect_uri": DEVICE_REDIRECT, "client_id": CLIENT_ID,
                                    "code_verifier": grant["code_verifier"]})
        return self._store(tokens)

    async def sign_in(self, open_url: Callable[[str], None],
                      on_code: Callable[[str, str], None] | None = None,
                      timeout: float = SIGN_IN_TIMEOUT) -> Credentials:
        """Show the code (on_code), open the device page, wait for the user to approve in the browser."""
        code = await self.start_sign_in()
        if on_code is not None:
            on_code(code.user_code, code.url)
        try:
            open_url(code.url)
        except Exception:
            pass
        return await self.finish_sign_in(code, timeout)

    def _store(self, tokens: dict[str, Any]) -> Credentials:
        if not tokens.get("access_token") or not tokens.get("refresh_token"):
            raise ChatGPTError("OpenAI didn't return a usable Codex sign-in.", 502)
        id_claims = jwt_claims(tokens.get("id_token"))
        creds = Credentials(clientId=CLIENT_ID, accessToken=tokens["access_token"],
                            refreshToken=tokens["refresh_token"], idToken=tokens.get("id_token"),
                            expiresAt=expiry(tokens), email=id_claims.get("email") or None,
                            subject=id_claims.get("sub") or None,
                            scopes=str(tokens.get("scope") or "").split())
        self.save(creds)
        plan = plan_type(tokens.get("id_token")) or plan_type(tokens["access_token"])
        self.log(f"signed in to ChatGPT (Codex){' as ' + creds.email if creds.email else ''}"
                 f"{', plan ' + plan if plan else ''}")
        return creds

    # --- tokens ---
    async def _refresh(self, creds: Credentials) -> str:
        tokens = await self._token({"grant_type": "refresh_token", "refresh_token": creds.refreshToken or "",
                                    "client_id": CLIENT_ID})
        if not tokens.get("access_token"):
            raise ChatGPTError("OpenAI's refresh answer had no access token.", 503, True)
        creds.accessToken = tokens["access_token"]
        if tokens.get("refresh_token"):
            creds.refreshToken = tokens["refresh_token"]
        if tokens.get("id_token"):
            creds.idToken = tokens["id_token"]
        creds.expiresAt = expiry(tokens)
        self.save(creds)
        self._failed_at = 0.0
        return creds.accessToken or ""

    def describe(self) -> dict[str, Any]:
        creds = self.load()
        return {"signedIn": creds.signed_in, "email": creds.email,
                "plan": plan_type(creds.idToken) or plan_type(creds.accessToken)}


def codex_request(request: dict[str, Any]) -> dict[str, Any]:
    """Adapt the bridge's Responses request to what the Codex backend accepts."""
    out = dict(request)
    tools: list[dict[str, Any]] = []
    for tool in out.get("tools") or []:
        if isinstance(tool, dict) and tool.get("type") == "namespace":
            tools.extend(t for t in tool.get("tools") or [] if isinstance(t, dict))
        elif isinstance(tool, dict):
            tools.append(tool)
    if tools:
        out["tools"] = tools
        out.setdefault("tool_choice", "auto")
    else:
        out.pop("tools", None)
        out.pop("tool_choice", None)
        out.pop("parallel_tool_calls", None)
    items = []
    for item in out.get("input") or []:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        if item.get("type") == "function_call":
            item.pop("namespace", None)
        elif item.get("type") == "message" and item.get("role") == "system":
            item["role"] = "developer"
        items.append(item)
    out["input"] = items
    if not (isinstance(out.get("instructions"), str) and out["instructions"].strip()):
        out["instructions"] = DEFAULT_INSTRUCTIONS
    out["store"] = False
    out["stream"] = True
    for key in ("max_output_tokens", "temperature", "top_p"):
        out.pop(key, None)
    return out


class CodexForwarder(ChatGPTForwarder):
    def __init__(self, account: CodexAccount, session: Callable[[], aiohttp.ClientSession],
                 log: Callable[[str], None], base: str = BASE_URL):
        super().__init__(account, session, log, base)
        self._usage: Usage | None = None

    def build_request(self, chat: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
        return codex_request(super().build_request(chat, options))

    def request_headers(self, token: str, conversation: str) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                   "Accept": "text/event-stream", "originator": ORIGINATOR, "User-Agent": USER_AGENT}
        if conversation:
            headers["session_id"] = conversation
            headers["x-client-request-id"] = conversation
        headers.update(account_headers(token))
        return headers

    async def models(self, force: bool = False) -> tuple[int, dict[str, Any]]:
        from . import responses

        now = time.time()
        if self._models and now - self._models[0] < 600 and not force:
            return 200, self._models[1]
        try:
            token = await self.account.access_token()
        except ChatGPTError as e:
            return e.status, {"error": {"message": str(e), "type": "chatgpt"}}
        headers = {"Authorization": f"Bearer {token}", "originator": ORIGINATOR, "User-Agent": USER_AGENT,
                   **account_headers(token)}
        for version in CLIENT_VERSIONS:
            try:
                async with self._session().get(f"{self.base}/models", params={"client_version": version},
                                               headers=headers, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                    body = await resp.json(content_type=None)
                    if resp.status == 200 and responses.model_ids(body):
                        listed = responses.models_list(body)
                        self._models = (now, listed)
                        self._catalog = parse_models("chatgpt", body)
                        return 200, listed
            except Exception:
                continue
        if self._models:
            return 200, self._models[1]
        return 200, responses.models_list({"data": [{"id": m} for m in DEFAULT_MODELS]})

    async def catalog(self, refresh: bool = False) -> tuple[list[ModelInfo], bool]:
        """(models with names, reasoning levels and context, live?) — the plan's listing, else the defaults."""
        status, listed = await self.models(force=refresh)      # a failed refetch keeps the last good list
        if status != 200:
            raise ChatGPTError(str((listed.get("error") or {}).get("message") or "ChatGPT's model list failed"),
                               status)
        ids = [m["id"] for m in listed.get("data") or [] if isinstance(m, dict) and m.get("id")]
        by_id = {m.id: m for m in self._catalog}
        live = bool(by_id) and all(i in by_id for i in ids)
        return [by_id.get(i) or ModelInfo(i) for i in ids], live

    def usage_url(self) -> str:
        """https://chatgpt.com/backend-api/wham/usage (Codex backend-client: "/backend-api" bases use /wham)."""
        base = self.base.rstrip("/").removesuffix("/codex")
        return f"{base}/wham/usage" if "/backend-api" in base else f"{base}/api/codex/usage"

    async def usage(self, refresh: bool = False) -> Usage:
        """The plan's limits as the Codex CLI's /status shows them; falls back to the last answer's headers."""
        now = time.time()
        if not refresh and self._usage is not None and now - self._usage.fetched_at < USAGE_FRESH:
            return self._usage
        try:
            token = await self.account.access_token()
        except ChatGPTError as e:
            return Usage("chatgpt", "none", error=str(e))
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "originator": ORIGINATOR,
                   "User-Agent": USER_AGENT, **account_headers(token)}
        error = ""
        try:
            async with self._session().get(self.usage_url(), headers=headers,
                                           timeout=aiohttp.ClientTimeout(total=20)) as resp:
                body = await resp.json(content_type=None)
                if resp.status == 200 and isinstance(body, dict):
                    self._usage = parse_codex_usage(body, now)
                    return self._usage
                error = f"HTTP {resp.status}"
        except Exception as e:
            error = str(e) or e.__class__.__name__
        fallback = self.last_usage or self._usage
        if fallback is not None:
            return dataclasses.replace(fallback, windows=drop_expired(fallback.windows, now), error=error,
                                       fetched_at=fallback.fetched_at)
        return Usage("chatgpt", "none", error=error or "no usage data")
