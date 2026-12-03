"""Model lists for the Model page: id, display name, context window, reasoning levels and price per provider.

Each provider's own model listing is parsed into `ModelInfo`. When a listing can't be reached (no key yet, offline,
local server stopped) the provider's preferred models from `providers.PROVIDERS` are offered instead, so the page
always has something to pick from; a typed-in id is always allowed as well.

Listings understood:
  Codex (ChatGPT plan)   {"models": [{slug, display_name, description, context_window, priority, visibility,
                          default_reasoning_level, supported_reasoning_levels: [{effort, description}]}]}
  Anthropic              {"data": [{id, display_name, max_input_tokens, max_tokens, capabilities}]}
  OpenRouter             {"data": [{id, name, context_length, pricing: {prompt, completion} (USD per token),
                          top_provider: {max_completion_tokens}, supported_parameters}]}
  OpenAI-compatible      {"data": [{id, ...}]} (OpenAI, xAI, Ollama, LM Studio, custom, OmniRoute)
"""
# ruff: noqa: BLE001 - a broken listing must never break the page
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

import aiohttp

from .providers import ORDER, Provider, parse_efforts

LIST_TIMEOUT = 15.0
# OpenAI's /models lists every model of the account, most of which can't chat.
NOT_CHAT = re.compile(r"embed|tts|whisper|dall-e|davinci|babbage|moderation|image|audio|realtime|transcribe|"
                      r"search|sora|computer-use|codex-mini-latest", re.I)


@dataclass
class ModelInfo:
    id: str
    name: str = ""
    description: str = ""
    context: int | None = None          # input tokens
    output: int | None = None           # max output tokens
    efforts: list[str] = field(default_factory=list)
    default_effort: str = ""
    price_in: float | None = None       # USD per 1M input tokens
    price_out: float | None = None      # USD per 1M output tokens
    tag: str = ""                       # e.g. "alias" for Claude Code's opus/sonnet/haiku

    def to_json(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k == "id" or v not in (None, "", [])}


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _per_million(value: Any) -> float | None:
    """OpenRouter prices are USD per token as strings ("0.000003"); -1 means "varies"."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return round(price * 1_000_000, 4) if price >= 0 else None


def _codex(models: list[Any]) -> list[ModelInfo]:
    ranked: list[tuple[int, int, ModelInfo]] = []
    for n, m in enumerate(models):
        if not isinstance(m, dict):
            continue
        mid = m.get("slug") or m.get("id")
        if not isinstance(mid, str) or not mid:
            continue
        if (m.get("visibility") or "list") != "list":
            continue
        levels = [lv["effort"] for lv in m.get("supported_reasoning_levels") or []
                  if isinstance(lv, dict) and isinstance(lv.get("effort"), str) and lv["effort"]]
        info = ModelInfo(mid, str(m.get("display_name") or ""), str(m.get("description") or ""),
                         _int(m.get("context_window")), efforts=levels,
                         default_effort=str(m.get("default_reasoning_level") or ""))
        priority = m.get("priority")
        ranked.append((priority if isinstance(priority, int) else 1_000_000, n, info))
    return [info for _p, _n, info in sorted(ranked, key=lambda r: (r[0], r[1]))]


def parse_models(provider_id: str, body: Any) -> list[ModelInfo]:
    """Models from a provider's listing, in the provider's order (Codex: by its `priority`)."""
    obj = body if isinstance(body, dict) else {}
    if isinstance(obj.get("models"), list):
        return _codex(obj["models"])
    efforts = parse_efforts(provider_id, obj)
    out: list[ModelInfo] = []
    seen: set[str] = set()
    for m in obj.get("data") or []:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"] or m["id"] in seen:
            continue
        mid = m["id"]
        if provider_id == "openai" and NOT_CHAT.search(mid):
            continue
        if provider_id in ("ollama", "lmstudio") and "embed" in mid.lower():
            continue
        seen.add(mid)
        pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
        top = m.get("top_provider") if isinstance(m.get("top_provider"), dict) else {}
        level = efforts.get(mid)
        out.append(ModelInfo(
            mid, str(m.get("display_name") or m.get("name") or ""),
            str(m.get("description") or "")[:240],
            _int(m.get("max_input_tokens")) or _int(m.get("context_length")) or _int(m.get("context_window")),
            _int(m.get("max_tokens")) or _int(top.get("max_completion_tokens")),
            [e for e in (level.levels if level else ()) if e], level.default if level else "",
            _per_million(pricing.get("prompt")), _per_million(pricing.get("completion"))))
    return out


def fallback(p: Provider, current: str = "") -> list[ModelInfo]:
    """The provider's preferred models (and the configured one) when its listing can't be reached."""
    ids = [m for m in (current, p.default_model, *p.preferred) if m]
    return [ModelInfo(m) for m in dict.fromkeys(ids)]


def preferred_first(p: Provider, models: list[ModelInfo]) -> list[ModelInfo]:
    """The provider's recommended models lead, in the catalog's order; the rest keep the listing's order."""
    by_id = {m.id: m for m in models}
    head = [by_id[m] for m in dict.fromkeys((p.default_model, *p.preferred)) if m in by_id]
    lead = {m.id for m in head}
    return head + [m for m in models if m.id not in lead]


def sort_efforts(levels: list[str]) -> list[str]:
    return [o for o in ORDER if o in levels] + [lv for lv in levels if lv not in ORDER]


async def fetch(session: aiohttp.ClientSession, p: Provider, key: str | None) -> list[ModelInfo]:
    """GET <base>/models with the provider's auth headers. Raises on HTTP or network failure."""
    if not p.base_url:
        raise ValueError("no address set for this provider")
    url = p.base_url.rstrip("/") + "/models"
    params = {"limit": "1000"} if p.id == "anthropic" else None
    headers = p.headers(key) if key else {}
    async with session.get(url, params=params, headers=headers,
                           timeout=aiohttp.ClientTimeout(total=LIST_TIMEOUT)) as resp:
        body = await resp.json(content_type=None)
        if resp.status != 200:
            message = ""
            if isinstance(body, dict):
                err = body.get("error")
                message = (err.get("message") if isinstance(err, dict) else err) or body.get("detail") or ""
            raise RuntimeError(f"HTTP {resp.status}{': ' + str(message)[:160] if message else ''}")
    return parse_models(p.id, body)
