"""A small async wrapper around the `docker` CLI (Docker Desktop on Windows).

The CLI is used instead of the Docker SDK so the app follows whatever context/engine the user's Docker
Desktop is set to and needs no extra dependency. Every call has a timeout; output is decoded as UTF-8.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import AsyncIterator, Sequence


class DockerError(Exception):
    def __init__(self, message: str, code: int = 1, stderr: str = ""):
        super().__init__(message)
        self.code = code
        self.stderr = stderr


class DockerUnavailable(DockerError):
    """Docker Desktop is not installed or its engine is not running."""


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str


_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def docker_path() -> str:
    found = shutil.which("docker")
    if found:
        return found
    default = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
    if os.path.exists(default):
        return default
    raise DockerUnavailable("Docker Desktop is not installed (docker.exe not found)")


class Docker:
    def __init__(self, context: str = ""):
        self.context = context

    def _base(self) -> list[str]:
        base = [docker_path()]
        if self.context:
            base += ["--context", self.context]
        return base

    async def run(self, *args: str, timeout: float = 120, check: bool = True, input: bytes | None = None) -> Result:
        proc = await asyncio.create_subprocess_exec(
            *self._base(), *args,
            stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=_NO_WINDOW)
        try:
            out, err = await asyncio.wait_for(proc.communicate(input), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise DockerError(f"docker {args[0]} timed out after {timeout:.0f} s") from None
        res = Result(proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))
        if check and res.code != 0:
            msg = res.stderr.strip() or res.stdout.strip()
            if "cannot connect to the docker daemon" in msg.lower() or "docker_engine" in msg.lower() \
                    or "error during connect" in msg.lower():
                raise DockerUnavailable("Docker Desktop is not running", res.code, msg)
            raise DockerError(f"docker {' '.join(args[:2])}: {msg}", res.code, msg)
        return res

    async def stream(self, *args: str) -> AsyncIterator[str]:
        """Run a long command (build, logs -f) and yield its output lines (stdout+stderr)."""
        proc = await asyncio.create_subprocess_exec(
            *self._base(), *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, creationflags=_NO_WINDOW)
        assert proc.stdout is not None
        try:
            async for raw in proc.stdout:
                yield raw.decode("utf-8", "replace").rstrip("\r\n")
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            code = await proc.wait()
        if code != 0:
            raise DockerError(f"docker {args[0]} exited with {code}", code)

    # --- queries ---
    async def available(self) -> bool:
        try:
            await self.run("version", "--format", "{{.Server.Version}}", timeout=20)
            return True
        except DockerError:
            return False

    async def server_info(self) -> dict:
        res = await self.run("info", "--format", "{{json .}}", timeout=30)
        return json.loads(res.stdout or "{}")

    async def image_exists(self, ref: str) -> bool:
        return (await self.run("image", "inspect", ref, timeout=30, check=False)).code == 0

    async def image_labels(self, ref: str) -> dict[str, str]:
        res = await self.run("image", "inspect", "--format", "{{json .Config.Labels}}", ref, timeout=30, check=False)
        if res.code != 0:
            return {}
        return json.loads(res.stdout or "null") or {}

    async def inspect(self, name: str) -> dict | None:
        res = await self.run("container", "inspect", name, timeout=30, check=False)
        if res.code != 0:
            return None
        data = json.loads(res.stdout or "[]")
        return data[0] if data else None

    async def state(self, name: str) -> str | None:
        info = await self.inspect(name)
        return info["State"]["Status"] if info else None  # created|running|exited|paused|...

    # --- objects ---
    async def ensure_volume(self, name: str) -> None:
        if (await self.run("volume", "inspect", name, check=False, timeout=30)).code != 0:
            await self.run("volume", "create", "--label", "dictator=1", name, timeout=30)

    async def ensure_network(self, name: str, internal: bool) -> None:
        if (await self.run("network", "inspect", name, check=False, timeout=30)).code != 0:
            args = ["network", "create", "--label", "dictator=1"]
            if internal:
                args.append("--internal")
            await self.run(*args, name, timeout=30)

    async def rm(self, name: str, force: bool = True) -> None:
        await self.run("rm", *(["-f"] if force else []), name, check=False, timeout=60)

    async def stop(self, name: str, grace: int = 20) -> None:
        await self.run("stop", "-t", str(grace), name, check=False, timeout=grace + 30)

    async def start(self, name: str) -> None:
        await self.run("start", name, timeout=120)

    async def commit(self, name: str, ref: str, labels: dict[str, str] | None = None) -> None:
        args = ["commit"]
        for k, v in (labels or {}).items():
            args += ["--change", f"LABEL {k}={json.dumps(v)}"]
        await self.run(*args, name, ref, timeout=900)

    async def tag(self, src: str, dst: str) -> None:
        await self.run("tag", src, dst, timeout=60)

    async def rmi(self, ref: str) -> None:
        await self.run("rmi", ref, check=False, timeout=120)

    async def exec(self, name: str, cmd: Sequence[str], user: str = "root", timeout: float = 120) -> Result:
        return await self.run("exec", "-u", user, name, *cmd, timeout=timeout, check=False)

    async def update_limits(self, name: str, cpus: float, memory_mb: int) -> None:
        await self.run("update", "--cpus", str(cpus), "--memory", f"{memory_mb}m",
                       "--memory-swap", f"{int(memory_mb * 1.5)}m", name, timeout=60, check=False)
