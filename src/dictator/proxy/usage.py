"""Plan and rate-limit usage for the Model page.

`Usage` is what the page draws: a list of `Window`s (a bar each: percent used, reset time) plus plan, credits and
notes. Sources:

  ChatGPT plan (Codex)   GET https://chatgpt.com/backend-api/wham/usage, the endpoint the Codex CLI's /status
                         reads (codex-rs backend-client `get_rate_limits`), and the x-codex-* headers every
                         /responses answer carries.
  Anthropic API key      anthropic-ratelimit-{requests,tokens,input-tokens,output-tokens}-{limit,remaining,reset}
                         headers of the last answer (platform.claude.com/docs/en/api/rate-limits).
  OpenAI-style keys      x-ratelimit-{limit,remaining,reset}-{requests,tokens} headers of the last answer.
  OpenRouter             GET /api/v1/key (credits used and the key's limit).
  Dictator itself        requests today against the daily limit (policy.UsageCounter).
"""
# ruff: noqa: BLE001 - malformed usage data must never break the page
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Window:
    key: str                              # "5h", "week", "day", "requests", "tokens", ... (the page translates it)
    label: str = ""                       # shown as is when the page has no translation for `key`
    used_percent: float | None = None
    resets_at: float | None = None        # epoch seconds
    window_minutes: int | None = None
    used: float | None = None             # counts, when the source gives them
    limit: float | None = None
    unit: str = ""                        # "requests", "tokens", "usd"


@dataclass
class Usage:
    provider: str
    source: str = ""                      # "live", "headers", "statusline", "local", "none"
    plan: str = ""
    account: str = ""
    windows: list[Window] = field(default_factory=list)
    credits: dict[str, Any] | None = None
    limit_reached: bool = False
    notes: list[str] = field(default_factory=list)
    error: str = ""
    fetched_at: float = field(default_factory=time.time)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def drop_expired(windows: list[Window], now: float | None = None) -> list[Window]:
    """Windows whose reset time hasn't passed: an old share of a window that has since reset no longer holds."""
    now = time.time() if now is None else now
    return [w for w in windows if w.resets_at is None or w.resets_at > now]


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None      # NaN


NAMED_WINDOWS = ((300, "5h"), (1440, "day"), (10080, "week"), (43200, "month"), (525600, "year"))


def window_key(minutes: int | None, fallback: str = "limit") -> str:
    """Named by length like the Codex TUI does (within 5%): 300 min is the 5-hour limit, 10080 the weekly one.
    The position (primary / secondary) says nothing: a weekly-only plan puts its weekly window first."""
    if not minutes or minutes <= 0:
        return fallback
    for length, name in NAMED_WINDOWS:
        if abs(minutes - length) <= length * 0.05:
            return name
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def _codex_window(raw: Any, now: float, fallback: str) -> Window | None:
    """RateLimitWindowSnapshot: used_percent (may exceed 100), limit_window_seconds, reset_at (epoch seconds)."""
    if not isinstance(raw, dict):
        return None
    used = _num(raw.get("used_percent"))
    seconds = _num(raw.get("limit_window_seconds"))
    minutes = int((seconds + 59) // 60) if seconds and seconds > 0 else None
    if minutes is None:
        given = _num(raw.get("window_minutes"))
        minutes = int(given) if given and given > 0 else None
    reset = _num(raw.get("reset_at"))
    if reset is None:
        after = _num(raw.get("reset_after_seconds"))
        reset = now + after if after is not None else None
    if used is None:
        return None
    return Window(window_key(minutes, fallback), used_percent=used, resets_at=reset, window_minutes=minutes)


def _codex_credits(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key in ("has_credits", "unlimited"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    balance = raw.get("balance")
    if isinstance(balance, (str, int, float)) and not isinstance(balance, bool):
        out["balance"] = str(balance)
    return out or None


def _codex_limits(usage: Usage, details: Any, now: float, title: str = "") -> None:
    if not isinstance(details, dict):
        return
    for name, fallback in (("primary_window", "usage"), ("secondary_window", "usage2")):
        win = _codex_window(details.get(name), now, fallback)
        if win is None:
            continue
        if title:
            win.label = title
            win.key = f"extra:{win.key}"
        usage.windows.append(win)


def parse_codex_usage(body: Any, now: float | None = None) -> Usage:
    """The Codex /wham/usage answer (RateLimitStatusPayload; codex-backend-openapi-models)."""
    now = time.time() if now is None else now
    obj = body if isinstance(body, dict) else {}
    usage = Usage("chatgpt", "live", plan=str(obj.get("plan_type") or ""))
    limits = obj.get("rate_limit") if isinstance(obj.get("rate_limit"), dict) else {}
    usage.limit_reached = limits.get("limit_reached") is True or limits.get("allowed") is False
    _codex_limits(usage, limits, now)
    for extra in obj.get("additional_rate_limits") or []:
        if isinstance(extra, dict):
            title = str(extra.get("limit_name") or extra.get("metered_feature") or "")
            _codex_limits(usage, extra.get("rate_limit"), now, title or "extra")
    usage.credits = _codex_credits(obj.get("credits"))
    spend = obj.get("spend_control") if isinstance(obj.get("spend_control"), dict) else {}
    individual = spend.get("individual_limit") if isinstance(spend.get("individual_limit"), dict) else None
    if individual is not None:
        used = _num(individual.get("used_percent"))
        if used is not None:
            usage.windows.append(Window("spend", used_percent=used, resets_at=_num(individual.get("reset_at")),
                                        used=_num(individual.get("used")), limit=_num(individual.get("limit")),
                                        unit="usd" if individual.get("unit") == "usd" else "credits"))
    if spend.get("reached") is True:
        usage.limit_reached = True
    reached = obj.get("rate_limit_reached_type")
    if isinstance(reached, dict) and isinstance(reached.get("type"), str):
        usage.extra["reached_type"] = reached["type"]
    return usage


def _bool_header(value: Any) -> bool | None:
    if isinstance(value, str) and value.strip().lower() in ("true", "1", "false", "0"):
        return value.strip().lower() in ("true", "1")
    return None


def parse_codex_headers(headers: Any) -> Usage | None:
    """Rate limits on every Codex /responses answer (codex-api rate_limits.rs): the default family
    x-codex-{primary,secondary}-{used-percent,window-minutes,reset-at}, per-limit families
    x-<limit id>-primary-used-percent (+ x-<limit id>-limit-name), and x-codex-credits-*."""
    get = (lambda k: headers.get(k)) if hasattr(headers, "get") else (lambda _k: None)
    keys = [str(k).lower() for k in headers.keys()] if hasattr(headers, "keys") else []
    usage = Usage("chatgpt", "headers")
    families = ["x-codex"] + sorted({k.removesuffix("-primary-used-percent") for k in keys
                                     if k.endswith("-primary-used-percent")} - {"x-codex"})
    for prefix in families:
        title = "" if prefix == "x-codex" else str(get(f"{prefix}-limit-name") or prefix[2:])
        for name, fallback in (("primary", "usage"), ("secondary", "usage2")):
            used = _num(get(f"{prefix}-{name}-used-percent"))
            if used is None:
                continue
            minutes = _num(get(f"{prefix}-{name}-window-minutes"))
            reset = _num(get(f"{prefix}-{name}-reset-at"))
            if not used and not minutes and reset is None:
                continue
            win = Window(window_key(int(minutes) if minutes else None, fallback), used_percent=used,
                         resets_at=reset, window_minutes=int(minutes) if minutes else None)
            if title:
                win.label, win.key = title, f"extra:{win.key}"
            usage.windows.append(win)
    credits: dict[str, Any] = {}
    for header, key in (("x-codex-credits-has-credits", "has_credits"), ("x-codex-credits-unlimited", "unlimited")):
        value = _bool_header(get(header))
        if value is not None:
            credits[key] = value
    balance = get("x-codex-credits-balance")
    if isinstance(balance, str) and balance:
        credits["balance"] = balance
    usage.credits = credits or None
    return usage if usage.windows or usage.credits else None


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")


def _reset_time(value: Any, now: float) -> float | None:
    """RFC 3339 (Anthropic) or a Go-style duration such as "6m0s" / "20ms" (OpenAI)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    parts = _DURATION.findall(value)
    if not parts:
        return None
    scale = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
    return now + sum(float(n) * scale[u] for n, u in parts)


RATE_KINDS = ("requests", "tokens", "input-tokens", "output-tokens")


def parse_rate_headers(provider_id: str, headers: Any, now: float | None = None) -> Usage | None:
    """anthropic-ratelimit-<kind>-{limit,remaining,reset} or x-ratelimit-{limit,remaining,reset}-<kind>."""
    now = time.time() if now is None else now
    get = (lambda k: headers.get(k)) if hasattr(headers, "get") else (lambda _k: None)
    usage = Usage(provider_id, "headers")
    for kind in RATE_KINDS:
        names = (f"anthropic-ratelimit-{kind}-limit", f"anthropic-ratelimit-{kind}-remaining",
                 f"anthropic-ratelimit-{kind}-reset")
        if get(names[0]) is None:
            names = (f"x-ratelimit-limit-{kind}", f"x-ratelimit-remaining-{kind}", f"x-ratelimit-reset-{kind}")
        limit, remaining = _num(get(names[0])), _num(get(names[1]))
        if limit is None or remaining is None or limit <= 0:
            continue
        used = max(0.0, limit - remaining)
        usage.windows.append(Window(f"rl:{kind}", used_percent=round(100 * used / limit, 1),
                                    resets_at=_reset_time(get(names[2]), now), used=used, limit=limit,
                                    unit="requests" if kind == "requests" else "tokens"))
    return usage if usage.windows else None


def parse_openrouter_key(body: Any) -> Usage | None:
    """GET /api/v1/key → {"data": {label, usage, limit, limit_remaining, is_free_tier, usage_daily, ...}}."""
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return None
    usage = Usage("openrouter", "live", plan="free" if data.get("is_free_tier") is True else "")
    limit, remaining = _num(data.get("limit")), _num(data.get("limit_remaining"))
    if limit:
        # limit_remaining is for the current period of a key that resets daily/weekly/monthly; "usage" is all-time
        spent = max(0.0, limit - remaining) if remaining is not None else (_num(data.get("usage")) or 0.0)
        usage.windows.append(Window("credit", used_percent=round(100 * spent / limit, 1), used=spent,
                                    limit=limit, unit="usd"))
    extra = {k: _num(data.get(k)) for k in ("usage", "usage_daily", "usage_weekly", "usage_monthly")}
    usage.extra["spent_usd"] = {k: v for k, v in extra.items() if v is not None}
    if isinstance(data.get("label"), str):
        usage.account = data["label"]
    return usage
