"""A stdio MCP client for servers launched on the host (port of MCPStdioClient, protocol 2024-11-05).

Line-delimited JSON-RPC over the child's stdin/stdout. Server-to-client requests get minimal answers (ping, an
empty roots/list); progress and log notifications go to `on_note`. The child runs without a console window, in
the user's profile folder, as the user.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
CLIENT_INFO = {"name": "agent-harness", "version": "1.0"}
START_TIMEOUT = 60.0
CALL_TIMEOUT = 300.0
LINE_LIMIT = 64 * 1024 * 1024
MAX_TOOLS = 500
MAX_PAGES = 50
_BATCH_UNSAFE = set('&|<>^%!"\r\n')


class MCPError(Exception):
    pass


def missing_program_hint(command: str) -> str:
    stem = os.path.splitext(os.path.basename(command))[0].lower()
    if stem in ("npx", "node", "npm", "corepack"):
        return (f"{command} isn't installed: this server needs Node.js. Install it (winget install OpenJS.NodeJS.LTS "
                "or nodejs.org), then turn the server off and on again.")
    if stem in ("uvx", "uv"):
        return (f"{command} isn't installed: this server needs uv. Install it (winget install astral-sh.uv), then "
                "turn the server off and on again.")
    if stem in ("python", "python3", "py"):
        return f"{command} isn't installed: install Python 3 (winget install Python.Python.3.12)."
    if stem == "docker":
        return "docker isn't installed or isn't on PATH: install Docker Desktop."
    return f"{command} wasn't found on this PC"


def resolve_program(command: str, env: dict[str, str]) -> list[str]:
    """The argv prefix to start `command` (PATHEXT-aware). Batch shims (npx.cmd) get their arguments checked."""
    if os.path.isabs(command):
        if not os.path.isfile(command):
            raise MCPError(f"no program at {command}")
        return [command]
    path = next((v for k, v in env.items() if k.upper() == "PATH"), None)
    found = shutil.which(command, path=path)
    if not found:
        raise MCPError(missing_program_hint(command))
    return [found]


def check_batch_args(program: str, args: list[str]) -> None:
    """cmd.exe re-parses a .cmd/.bat command line; refuse characters it would treat as code."""
    if program.lower().endswith((".cmd", ".bat")):
        for arg in args:
            bad = sorted(set(arg) & _BATCH_UNSAFE)
            if bad:
                raise MCPError(f"the argument {arg!r} has {''.join(bad)}, which a .cmd launcher would run as a "
                               "command; use the program's .exe or remove those characters")


class StdioMCPClient:
    def __init__(self, command: str, args: list[str], env: dict[str, str], *, cwd: str | None = None,
                 on_note: Callable[[str], None] | None = None):
        self.command = command
        self.args = list(args)
        self.env = env
        self.cwd = cwd or os.path.expanduser("~")
        self.on_note = on_note or (lambda text: None)
        self.proc: asyncio.subprocess.Process | None = None
        self.server_info: dict[str, Any] = {}
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self._err_reader: asyncio.Task | None = None
        self._stderr_tail = b""
        self._write_lock = asyncio.Lock()

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    @property
    def stderr_tail(self) -> str:
        return self._stderr_tail.decode("utf-8", errors="replace").strip()[-600:]

    async def start(self, timeout: float = START_TIMEOUT) -> None:
        argv = resolve_program(self.command, self.env)
        check_batch_args(argv[0], self.args)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *argv, *self.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env=self.env, cwd=self.cwd, limit=LINE_LIMIT, creationflags=flags)
        except FileNotFoundError:
            raise MCPError(missing_program_hint(self.command)) from None
        except OSError as e:
            raise MCPError(f"couldn't start {self.command}: {e}") from None
        self._reader = asyncio.ensure_future(self._read())
        self._err_reader = asyncio.ensure_future(self._read_stderr())
        try:
            result = await self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                                       "clientInfo": CLIENT_INFO}, timeout=timeout)
        except BaseException:
            await self.stop()
            raise
        self.server_info = result.get("serverInfo", {}) if isinstance(result, dict) else {}
        await self.notify("notifications/initialized", {})

    async def _send(self, message: dict[str, Any]) -> None:
        if not self.alive or self.proc is None or self.proc.stdin is None:
            raise MCPError(self._died())
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            try:
                self.proc.stdin.write(data)
                await self.proc.stdin.drain()
            except (ConnectionError, BrokenPipeError):
                raise MCPError(self._died()) from None

    def _died(self) -> str:
        tail = self.stderr_tail
        return f"the server stopped{': ' + tail if tail else ''}"

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def request(self, method: str, params: dict[str, Any], *, timeout: float = CALL_TIMEOUT) -> Any:
        rid = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            raise MCPError(f"{method} got no answer in {int(timeout)} s") from None
        finally:
            self._pending.pop(rid, None)

    async def _read(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        try:
            while True:
                try:
                    line = await self.proc.stdout.readline()
                except ValueError:   # a line over the limit: skip it
                    continue
                if not line:
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    continue   # servers sometimes print banners on stdout
                if isinstance(message, dict):
                    await self._dispatch(message)
        finally:
            error = MCPError(self._died())
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(error)

    async def _read_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        while True:
            chunk = await self.proc.stderr.read(4096)
            if not chunk:
                break
            self._stderr_tail = (self._stderr_tail + chunk)[-8192:]

    async def _dispatch(self, message: dict[str, Any]) -> None:
        if "id" in message and ("result" in message or "error" in message) and "method" not in message:
            fut = self._pending.get(message["id"]) if isinstance(message["id"], int) else None
            if fut and not fut.done():
                if "error" in message:
                    err = message["error"] if isinstance(message["error"], dict) else {}
                    fut.set_exception(MCPError(str(err.get("message") or "the server returned an error")))
                else:
                    fut.set_result(message.get("result"))
            return
        method = message.get("method")
        if "id" in message and isinstance(method, str):    # a request from the server
            if method == "ping":
                reply: dict[str, Any] = {"result": {}}
            elif method == "roots/list":
                reply = {"result": {"roots": []}}
            else:
                reply = {"error": {"code": -32601, "message": f"unsupported {method}"}}
            with contextlib.suppress(MCPError):
                await self._send({"jsonrpc": "2.0", "id": message["id"], **reply})
            return
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "notifications/progress":
            text = params.get("message") or (f"{params.get('progress')} of {params.get('total')}"
                                              if params.get("total") else str(params.get("progress", "")))
            self.on_note(str(text))
        elif method == "notifications/message" and params.get("level", "info") in ("info", "notice", "warning"):
            data = params.get("data")
            text = data if isinstance(data, str) else (data or {}).get("message", "") if isinstance(data, dict) else ""
            if text:
                self.on_note(str(text).strip())

    async def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            result = await self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout=START_TIMEOUT)
            page = result.get("tools", []) if isinstance(result, dict) else []
            tools.extend(t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str))
            cursor = result.get("nextCursor") if isinstance(result, dict) else None
            if not cursor or len(tools) >= MAX_TOOLS:
                break
        return tools[:MAX_TOOLS]

    async def call_tool(self, name: str, arguments: dict[str, Any], *, timeout: float = CALL_TIMEOUT) -> tuple[str, bool]:
        result = await self.request("tools/call", {"name": name, "arguments": arguments,
                                                   "_meta": {"progressToken": f"p{next(self._ids)}"}}, timeout=timeout)
        if not isinstance(result, dict):
            return json.dumps(result), False
        return content_text(result.get("content")), bool(result.get("isError"))

    async def stop(self) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.returncode is None:
            with contextlib.suppress(Exception):
                if proc.stdin:
                    proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                if sys.platform == "win32":
                    await asyncio.to_thread(subprocess.run, ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    proc.kill()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(proc.wait(), 5)
        for task in (self._reader, self._err_reader):
            if task and not task.done():
                task.cancel()


def content_text(content: Any) -> str:
    if not isinstance(content, list):
        return "" if content is None else json.dumps(content, ensure_ascii=False)
    parts = []
    for item in content:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            parts.append(str(item.get("text", "")))
        elif kind in ("image", "audio"):
            size = len(item.get("data", "")) * 3 // 4
            parts.append(f"[{kind}: {item.get('mimeType', '?')}, about {size} bytes]")
        elif kind == "resource" and isinstance(item.get("resource"), dict):
            res = item["resource"]
            parts.append(str(res.get("text") or f"[resource {res.get('uri', '')}]"))
        elif kind == "resource_link":
            parts.append(f"[resource {item.get('uri', '')}]")
    return "\n".join(parts)
