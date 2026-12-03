"""Deep memory on this PC: Dictator installs, starts and watches a Hindsight server itself (no VM, no Docker).

Layout under `<DICTATOR_HOME>/hindsight/`: `venv/` (hindsight-api-slim with the embedded PostgreSQL "pg0" and local
ONNX models), `models/` (Hugging Face cache: multilingual-e5-small embeddings), `flashrank/` (reranker),
`launch.py`, `hindsight.log`, `install.log`, `installed.json`, `hindsight.pid`.

- PostgreSQL + pgvector come from pg0-embedded (instance "dictator-memory-<hash of the folder>" under ~/.pg0), so nothing else is
  installed system-wide. Checked on Windows 11: Postgres 18 + pgvector 0.8.
- The LLM goes through Dictator's proxy (`/llm/v1`, model `harness-fast`) with a long-lived token that the proxy
  accepts on `/llm/` only, so an agent restart (which rotates the relay token) doesn't break it.
- Python's own CA list is replaced by the Windows store (truststore) in the launcher, and output is UTF-8 (the
  server prints a banner a cp1252 console can't encode).
- The first start downloads the models (~220 MB) and can take a few minutes; later starts take ~20 s.
- `url()` is what DeepMemory uses (`harness.components["deep_memory_url"]`): the address while the server is
  healthy, else None (deep memory then simply stays inactive).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

VERSION = "1.1.0"
PACKAGES = (f"hindsight-api-slim[local-onnx,embedded-db]=={VERSION}", "flashrank", "openai<3", "truststore")
PREFERRED_PORT = 8888
READY_TIMEOUT = 20 * 60.0          # the first start downloads models
INSTALL_TIMEOUT = 30 * 60.0
MAX_RESTARTS = 5
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

LAUNCHER = '''"""Started by Dictator: Hindsight with the Windows certificate store."""
import sys

import truststore

truststore.inject_into_ssl()
sys.argv = ["hindsight-api"]
from hindsight_api.main import main  # noqa: E402

main()
'''

STATES = ("off", "installing", "starting", "running", "failed", "stopped")


def _image_path(pid: int) -> str:
    """The lower-cased exe path of a process ('' if gone or unreadable): a stale pid must really be our Python."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    handle = k.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return str(Path(buf.value).resolve()).lower()
    finally:
        k.CloseHandle(handle)


def _bundled_uv() -> str | None:
    """An installed Dictator ships uv in <app>\\uv (runtime\\Scripts\\python.exe -> <app>); it isn't on PATH."""
    parents = Path(sys.executable).resolve().parents
    if len(parents) < 3:
        return None
    candidate = parents[2] / "uv" / "uv.exe"
    return str(candidate) if candidate.is_file() else None


def _base_python() -> str:
    """The interpreter Dictator's own environment is built on (Python 3.12), so uv doesn't fetch another one."""
    base = Path(getattr(sys, "_base_executable", "") or sys.executable)
    console = base.with_name("python.exe")
    return str(console if base.name.lower() == "pythonw.exe" and console.exists() else base)


def free_port(preferred: int = PREFERRED_PORT) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free local port")


class LocalHindsight:
    def __init__(self, harness: Any):
        self.h = harness
        self.home: Path = harness.paths.home / "hindsight"
        self.venv = self.home / "venv"
        # one embedded Postgres per Dictator data folder (~/.pg0/instances/<name>)
        self.pg_name = "dictator-memory-" + hashlib.sha1(str(self.home.resolve()).lower().encode()).hexdigest()[:8]
        self.state = "off"
        self.detail = ""
        self.port: int | None = None
        self.proc: subprocess.Popen | None = None
        self.token = ""
        self._task: asyncio.Task | None = None
        self._stopping = False
        self.restarts = 0

    # --- paths / facts ---
    @property
    def python(self) -> Path:
        return self.venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    def enabled(self) -> bool:
        return bool(getattr(self.h.config, "deepMemoryLocal", True))

    def installed(self) -> bool:
        try:
            marker = json.loads((self.home / "installed.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return marker.get("version") == VERSION and self.python.exists()

    def url(self) -> str | None:
        return f"http://127.0.0.1:{self.port}" if self.state == "running" and self.port else None

    def info(self) -> dict[str, Any]:
        return {"state": self.state, "detail": self.detail, "port": self.port, "installed": self.installed(),
                "enabled": self.enabled(), "restarts": self.restarts}

    def _set(self, state: str, detail: str = "") -> None:
        if (state, detail) != (self.state, self.detail):
            self.state, self.detail = state, detail
            self.h.log("deep-memory", f"local Hindsight: {state}{(' — ' + detail) if detail else ''}")

    # --- lifecycle ---
    def start_background(self) -> None:
        """Called on harness start: never blocks it."""
        if self._task is None or self._task.done():
            self._stopping = False
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def startup(self) -> None:
        if self.enabled() and not self.h.components.get("headless"):
            self.start_background()

    async def restart(self) -> None:
        await self.stop()
        self.restarts = 0
        self.start_background()

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await asyncio.to_thread(self._kill)
        self._set("stopped" if self.enabled() else "off")

    async def _run(self) -> None:
        try:
            if not self.installed():
                await self._install()
            while not self._stopping:
                await self._spawn_and_wait()
                code = await asyncio.to_thread(self._wait_exit)
                if self._stopping:
                    return
                self.restarts += 1
                tail = self._log_tail()
                if self.restarts > MAX_RESTARTS:
                    self._set("failed", f"stopped after {MAX_RESTARTS} restarts (exit {code}): {tail}")
                    return
                self._set("failed", f"exited with {code}; restarting: {tail}")
                await asyncio.sleep(min(300, 15 * 2 ** (self.restarts - 1)))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self._set("failed", str(e)[:400] or e.__class__.__name__)
            await asyncio.to_thread(self._kill)

    # --- install ---
    async def install(self) -> None:
        """Install now (Dictator Setup's download step) instead of on the first start."""
        if not self.installed():
            await self._install()

    async def _install(self) -> None:
        self._set("installing", "downloading Hindsight and its embedded PostgreSQL (first time, a few minutes)")
        self.home.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "UV_SYSTEM_CERTS": "1", "UV_LINK_MODE": "copy", "PYTHONUTF8": "1",
               "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
        uv = shutil.which("uv") or _bundled_uv()
        log = self.home / "install.log"
        if uv:
            steps = [[uv, "venv", str(self.venv), "--python", _base_python(), "--allow-existing"],
                     [uv, "pip", "install", "--python", str(self.python), *PACKAGES]]
        else:
            steps = [[sys.executable, "-m", "venv", str(self.venv)],
                     [str(self.python), "-m", "pip", "install", "--upgrade", "pip"],
                     [str(self.python), "-m", "pip", "install", *PACKAGES]]

        def run_steps() -> None:
            with log.open("w", encoding="utf-8") as out:
                for cmd in steps:
                    out.write("$ " + " ".join(cmd) + "\n")
                    out.flush()
                    done = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, env=env, timeout=INSTALL_TIMEOUT,
                                          creationflags=NO_WINDOW, check=False)
                    if done.returncode != 0:
                        raise RuntimeError(f"install step failed ({done.returncode}); see {log}")

        await asyncio.to_thread(run_steps)
        (self.home / "installed.json").write_text(json.dumps({"version": VERSION, "at": time.time()}),
                                                  encoding="utf-8")
        self.h.log("deep-memory", f"local Hindsight {VERSION} installed in {self.venv}")

    # --- process ---
    def _env(self) -> dict[str, str]:
        proxy = self.h.components.get("proxy")
        if proxy is None or not getattr(proxy, "port", None):
            raise RuntimeError("Dictator's model proxy isn't running")
        if not self.token:
            self.token = secrets.token_hex(24)
        proxy.llm_tokens.add(self.token)
        return {
            **os.environ,
            "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
            "HINDSIGHT_API_HOST": "127.0.0.1", "HINDSIGHT_API_PORT": str(self.port),
            "HINDSIGHT_API_WORKERS": "1", "HINDSIGHT_API_LOG_LEVEL": "info",
            "HINDSIGHT_API_DATABASE_URL": f"pg0://{self.pg_name}",
            "HINDSIGHT_API_LLM_PROVIDER": "openai",
            "HINDSIGHT_API_LLM_BASE_URL": f"http://127.0.0.1:{proxy.port}/llm/v1",
            "HINDSIGHT_API_LLM_API_KEY": self.token, "HINDSIGHT_API_LLM_MODEL": "harness-fast",
            "HINDSIGHT_API_LLM_MAX_CONCURRENT": "2", "HINDSIGHT_API_SKIP_LLM_VERIFICATION": "true",
            "HINDSIGHT_API_MCP_ENABLED": "false",
            "HINDSIGHT_API_EMBEDDINGS_PROVIDER": "onnx",
            "HINDSIGHT_API_RERANKER_PROVIDER": "flashrank",
            "HINDSIGHT_API_RERANKER_FLASHRANK_MODEL": "ms-marco-MultiBERT-L-12",
            "HINDSIGHT_API_RERANKER_FLASHRANK_CACHE_DIR": str(self.home / "flashrank"),
            "HF_HOME": str(self.home / "models"), "HF_HUB_DISABLE_TELEMETRY": "1",
            "OMP_NUM_THREADS": "2",
            # Idle cost of a one-user desktop server (Hindsight's defaults are sized for a shared cluster):
            # the worker looks for queued jobs every 2 s instead of 500 ms (2 SQL round trips a second while idle;
            # retains are async and the poller still wakes at once when a job finishes), the pool opens extra
            # Postgres connections on demand instead of holding 5 (each one is a postgres.exe), and the
            # stall-logging watchdog thread that pings the event loop 4x a second is off (diagnostics only).
            "HINDSIGHT_API_WORKER_POLL_INTERVAL_MS": "2000",
            "HINDSIGHT_API_DB_POOL_MIN_SIZE": "1",
            "HINDSIGHT_API_LOOP_WATCHDOG_ENABLED": "false",
        }

    async def _spawn_and_wait(self) -> None:
        await asyncio.to_thread(self._kill_stale)
        self.port = free_port()
        self._set("starting", "loading models" if self.restarts == 0 else f"restart {self.restarts}")
        launcher = self.home / "launch.py"
        launcher.write_text(LAUNCHER, encoding="utf-8")
        env = self._env()
        log = (self.home / "hindsight.log").open("w", encoding="utf-8")
        self.proc = subprocess.Popen([str(self.python), str(launcher)], stdout=log, stderr=subprocess.STDOUT,
                                     env=env, cwd=str(self.home), creationflags=NO_WINDOW)
        log.close()
        (self.home / "hindsight.pid").write_text(str(self.proc.pid), encoding="utf-8")
        deadline = time.monotonic() + READY_TIMEOUT
        async with httpx.AsyncClient(timeout=3) as client:
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"Hindsight exited while starting ({self.proc.returncode}): {self._log_tail()}")
                try:
                    if (await client.get(f"http://127.0.0.1:{self.port}/health/ready")).status_code == 200:
                        self._set("running", f"127.0.0.1:{self.port}")
                        self._kick_sync()
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(2)
        raise RuntimeError(f"Hindsight didn't get ready in {int(READY_TIMEOUT / 60)} min: {self._log_tail()}")

    def _kick_sync(self) -> None:
        memory = self.h.components.get("memory")
        try:
            memory.deep.schedule_sync(memory.store, force=True)
        except Exception:  # noqa: BLE001 - the 5-minute sync picks it up anyway
            pass

    def _wait_exit(self) -> int | None:
        proc = self.proc
        if proc is None:
            return None
        while not self._stopping:
            try:
                return proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                continue
        return None

    def _kill(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._stop_postgres()
        proxy = self.h.components.get("proxy")
        if proxy is not None and self.token:
            proxy.llm_tokens.discard(self.token)
        self.token = ""

    def _kill_stale(self) -> None:
        """A Hindsight left over from a Dictator that crashed (same launcher, old pid)."""
        pid_file = self.home / "hindsight.pid"
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        if sys.platform == "win32" and _image_path(pid) == str(self.python.resolve()).lower():
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW,
                           check=False)
        self._stop_postgres()

    def _stop_postgres(self) -> None:
        if not self.python.exists():
            return
        subprocess.run([str(self.python), "-c", f"from pg0 import Pg0; Pg0(name={self.pg_name!r}).stop()"],
                       capture_output=True, timeout=60, creationflags=NO_WINDOW, check=False,
                       env={**os.environ, "PYTHONUTF8": "1"})

    def _log_tail(self, lines: int = 3) -> str:
        try:
            text = (self.home / "hindsight.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        useful = [ln.strip() for ln in text.splitlines() if ln.strip() and any(c.isalpha() for c in ln)]
        return " | ".join(useful[-lines:])[:300]
