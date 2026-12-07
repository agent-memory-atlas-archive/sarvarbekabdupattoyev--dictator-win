"""Host-side model calls (`contracts.LLMClient`, harness.components["llm"]).

Like upstream's `quickCompletion`, every call goes through the proxy's own `/llm/v1/*` route (with the relay
token), so the same policy, secret stripping, request count and journal apply to host jobs too.
"""
from __future__ import annotations

import json
from typing import Any, Literal

import aiohttp

from ..contracts import LLMUnavailable
from .policy import lane_routes

DEFAULT_EMBEDDING_MODELS = {"openrouter": "openai/text-embedding-3-small", "openai": "text-embedding-3-small",
                            "ollama": "nomic-embed-text", "lmstudio": "text-embedding-nomic-embed-text-v1.5"}


class HostLLMClient:
    def __init__(self, proxy: Any, timeout: float = 120.0):
        self.proxy = proxy
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.proxy.relay_token}", "Content-Type": "application/json",
                "X-Harness-Client": "host"}

    async def _post(self, path: str, payload: dict[str, Any]) -> tuple[int, Any]:
        if not self.proxy.port:
            raise LLMUnavailable("the model proxy isn't running")
        url = f"{self.proxy.base_url}/llm/v1/{path}"
        try:
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            data = json.dumps(payload).encode()
            async with aiohttp.ClientSession(timeout=timeout) as session, \
                    session.post(url, data=data, headers=self._headers()) as resp:
                text = await resp.text()
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as e:
            raise LLMUnavailable(f"model request failed: {e}") from e
        try:
            return status, json.loads(text)
        except ValueError:
            return status, {"error": {"message": text[:300]}}

    async def complete(self, messages: list[dict[str, Any]], *, lane: Literal["fast", "deep", "default"] = "fast",
                       max_tokens: int = 1024, temperature: float | None = None,
                       response_format: dict[str, Any] | None = None) -> str:
        config = self.proxy.harness.config
        payload: dict[str, Any] = {"messages": messages, "max_tokens": max_tokens, "stream": False}
        if lane == "default":
            payload["model"] = config.model
        else:
            route = lane_routes(config)[lane]
            payload["model"] = route.model
            payload["reasoning_effort"] = route.effort
        if temperature is not None:
            payload["temperature"] = temperature
        if response_format is not None:
            payload["response_format"] = response_format
        status, body = await self._post("chat/completions", payload)
        if status != 200:
            message = (body.get("error") or {}).get("message") if isinstance(body, dict) and isinstance(
                body.get("error"), dict) else str(body)[:300]
            raise LLMUnavailable(f"model answered {status}: {message}")
        try:
            content = body["choices"][0]["message"].get("content")
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMUnavailable("the model's answer had no text") from e
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return content or ""

    async def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        config = self.proxy.harness.config
        provider = self.proxy.provider().id
        model = model or config.embeddingModel or DEFAULT_EMBEDDING_MODELS.get(provider)
        if provider == "chatgpt" or not model:
            raise LLMUnavailable(f"{provider} has no embeddings endpoint in Dictator")
        status, body = await self._post("embeddings", {"model": model, "input": texts})
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise LLMUnavailable(f"embeddings answered {status}")
        rows = sorted(body["data"], key=lambda r: r.get("index", 0) if isinstance(r, dict) else 0)
        try:
            return [list(map(float, r["embedding"])) for r in rows]
        except (KeyError, TypeError, ValueError) as e:
            raise LLMUnavailable("embeddings answer was malformed") from e
