"""Removing stored secrets from anything that leaves for a model (SecretVault.redact; study 02 §1.5, §5.5)."""
# ruff: noqa: BLE001 - a broken store, desk or hook must never take the proxy down
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

MINIMUM_LENGTH = 6
CACHE_SECONDS = 5.0


def escaped_forms(value: str) -> list[str]:
    """The value plus its JSON-escaped forms (with and without `/` escaping)."""
    forms = [value]
    plain = json.dumps(value, ensure_ascii=False)[1:-1]
    ascii_ = json.dumps(value, ensure_ascii=True)[1:-1]
    for form in (plain, plain.replace("/", "\\/"), ascii_, ascii_.replace("/", "\\/")):
        if form not in forms:
            forms.append(form)
    return forms


class Redactor:
    """Replaces every stored secret (6+ chars) and its JSON-escaped forms with `[secret NAME]`, longest first."""

    def __init__(self, values: Callable[[], dict[str, str]]):
        self._values = values
        self._patterns: list[tuple[str, list[bytes]]] = []
        self._loaded = -1e18

    def _load(self) -> list[tuple[str, list[bytes]]]:
        now = time.monotonic()
        if now - self._loaded < CACHE_SECONDS:
            return self._patterns
        try:
            values = self._values()
        except Exception:
            values = {}
        items = sorted(((n, v) for n, v in values.items() if isinstance(v, str) and len(v) >= MINIMUM_LENGTH),
                       key=lambda nv: len(nv[1]), reverse=True)
        self._patterns = [(name, [f.encode("utf-8") for f in escaped_forms(value)]) for name, value in items]
        self._loaded = now
        return self._patterns

    def invalidate(self) -> None:
        self._loaded = -1e18

    def redact_bytes(self, data: bytes) -> tuple[bytes, bool]:
        changed = False
        for name, needles in self._load():
            for needle in needles:
                if needle in data:
                    data = data.replace(needle, f"[secret {name}]".encode())
                    changed = True
        return data, changed

    def redact(self, text: str) -> str:
        return self.redact_bytes(text.encode("utf-8"))[0].decode("utf-8", "replace")

    def redact_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, list):
            return [self.redact_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.redact_value(v) for k, v in value.items()}
        return value
