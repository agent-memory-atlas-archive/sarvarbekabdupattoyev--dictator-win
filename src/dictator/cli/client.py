"""A small synchronous client for the local API, used by the CLIs."""
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from ..core.paths import Paths


class NotRunning(Exception):
    pass


class ApiClient:
    def __init__(self, paths: Paths | None = None, scope: str = "full"):
        from ..api.server import read_token

        self.paths = paths or Paths.default()
        try:
            self.port = json.loads(Path(self.paths.endpoint).read_text(encoding="utf-8"))["port"]
        except (FileNotFoundError, KeyError, ValueError):
            raise NotRunning("Dictator is not running") from None
        token_file = self.paths.client_token if scope == "full" else self.paths.setup_token
        token = read_token(token_file) or ""
        self.base = f"http://127.0.0.1:{self.port}"
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.http = httpx.Client(base_url=self.base, headers=self.headers, timeout=httpx.Timeout(30, read=None),
                                 trust_env=False)

    def get(self, path: str, **params: Any) -> dict:
        try:
            r = self.http.get(path, params=params)
        except httpx.ConnectError:
            raise NotRunning("Dictator is not running") from None
        return r.json()

    def post(self, path: str, body: dict | None = None) -> dict:
        try:
            r = self.http.post(path, json=body or {})
        except httpx.ConnectError:
            raise NotRunning("Dictator is not running") from None
        return r.json()

    def stream(self, path: str, body: dict) -> Iterator[dict]:
        try:
            with self.http.stream("POST", path, json=body) as r:
                for line in r.iter_lines():
                    if line.strip():
                        yield json.loads(line)
        except httpx.ConnectError:
            raise NotRunning("Dictator is not running") from None
