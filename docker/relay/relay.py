#!/usr/bin/env python3
"""dictator-relay: the only bridge between the agent container and Windows (replaces vsock).

  /run/harness/proxy.sock       (mode 0666)            -> http://$PROXY_HOST:$PROXY_PORT, header X-Harness-Relay: $RELAY_TOKEN
  /run/harness/root/proxy.sock  (dir 0700, root only)  -> same, header X-Harness-Relay: $ROOT_TOKEN  (privileged callers)
  0.0.0.0:<port> (published on Windows 127.0.0.1 only) -> /run/harness/<name>.sock   (FORWARDS="8642=agent.sock,...")

The tokens live only in this container's environment: the agent container never sees them, so an agent
process can reach the host proxy only through these sockets, and only root in the agent container can
use the privileged one. Every forwarded request is forced to `Connection: close` so each one is
stamped with exactly one token header (client keep-alive just reconnects).
"""
import asyncio
import os
import signal
import sys

RUN = "/run/harness"
PROXY_HOST = os.environ.get("PROXY_HOST", "host.docker.internal")
PROXY_PORT = int(os.environ["PROXY_PORT"])
RELAY_TOKEN = os.environ["RELAY_TOKEN"]
ROOT_TOKEN = os.environ["ROOT_TOKEN"]
FORWARDS = os.environ.get("FORWARDS", "8642=agent.sock")
MAX_HEAD = 64 * 1024
DROP = {b"x-harness-relay", b"connection", b"proxy-connection", b"keep-alive", b"x-harness-root"}


def log(*parts):
    print("relay:", *parts, file=sys.stderr, flush=True)


async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except (OSError, RuntimeError):
            pass


async def splice(r1, w1, r2, w2):
    await asyncio.gather(pipe(r1, w2), pipe(r2, w1), return_exceptions=True)
    for w in (w1, w2):
        try:
            w.close()
        except Exception:
            pass


def stamp(head: bytes, token: str) -> bytes:
    lines = head.split(b"\r\n")
    out = [lines[0]]
    for line in lines[1:]:
        if not line:
            continue
        name = line.split(b":", 1)[0].strip().lower()
        if name in DROP:
            continue
        out.append(line)
    out.append(b"X-Harness-Relay: " + token.encode())
    out.append(b"Connection: close")
    return b"\r\n".join(out) + b"\r\n\r\n"


def http_handler(token: str):
    async def handle(reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=30)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
            writer.close()
            return
        if len(head) > MAX_HEAD:
            writer.close()
            return
        try:
            ur, uw = await asyncio.wait_for(asyncio.open_connection(PROXY_HOST, PROXY_PORT), timeout=10)
        except (OSError, asyncio.TimeoutError) as e:
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n"
                         b"dictator host proxy unreachable\n")
            await writer.drain()
            writer.close()
            log("host proxy unreachable:", e)
            return
        uw.write(stamp(head[:-4], token))
        await uw.drain()
        await splice(reader, writer, ur, uw)
    return handle


def tcp_to_unix(sock_path: str):
    async def handle(reader, writer):
        try:
            ur, uw = await asyncio.wait_for(asyncio.open_unix_connection(sock_path), timeout=10)
        except (OSError, asyncio.TimeoutError):
            writer.close()
            return
        await splice(reader, writer, ur, uw)
    return handle


async def main():
    os.makedirs(RUN, exist_ok=True)
    os.makedirs(f"{RUN}/root", exist_ok=True)
    os.chown(f"{RUN}/root", 0, 0)
    os.chmod(f"{RUN}/root", 0o700)
    servers = []
    for path, token, mode in ((f"{RUN}/proxy.sock", RELAY_TOKEN, 0o666), (f"{RUN}/root/proxy.sock", ROOT_TOKEN, 0o600)):
        if os.path.exists(path):
            os.unlink(path)
        srv = await asyncio.start_unix_server(http_handler(token), path=path, limit=MAX_HEAD)
        os.chmod(path, mode)
        servers.append(srv)
    for spec in filter(None, (s.strip() for s in FORWARDS.split(","))):
        port, name = spec.split("=", 1)
        servers.append(await asyncio.start_server(tcp_to_unix(f"{RUN}/{name}"), "0.0.0.0", int(port)))
    log(f"ready: proxy -> {PROXY_HOST}:{PROXY_PORT}; forwards {FORWARDS}")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    for srv in servers:
        srv.close()


if __name__ == "__main__":
    asyncio.run(main())
