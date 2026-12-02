"""Model key presence, without importing Qt (used by the UI, the setup doctor and the headless runner)."""
from __future__ import annotations

from ..core.harness import Harness


def has_model_key(h: Harness) -> bool:
    """True when the proxy can authenticate to the configured provider (key, ChatGPT sign-in or a local server)."""
    proxy = h.components.get("proxy")
    try:
        if proxy is not None and hasattr(proxy, "llm_key"):
            return proxy.llm_key() is not None
        return h.secrets.get("llm") is not None
    except Exception:  # noqa: BLE001
        return False
