#!/usr/bin/env python3
import base64
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request

BASE = os.environ.get("HARNESS_URL", "http://127.0.0.1:8080/harness/widgets/")
ROOT = os.path.expanduser("~/widgets")
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_ANSWER = 1024
TIMEOUT = 30


def answer(name, data):
    if not NAME.match(name or ""):
        return {"ok": False, "error": "bad widget name"}
    handler = os.path.join(ROOT, name, "handler")
    if not (os.path.isfile(handler) and os.access(handler, os.X_OK)):
        return {"ok": False, "error": "%s has no executable handler" % name}
    try:
        done = subprocess.run([handler, data], cwd=os.path.dirname(handler), capture_output=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "the handler took longer than %ds" % TIMEOUT}
    except OSError as error:
        return {"ok": False, "error": str(error)}
    if done.returncode != 0:
        return {"ok": False, "error": done.stderr.decode(errors="replace")[-300:] or "the handler failed"}
    result = done.stdout.decode(errors="replace").strip()
    if len(result.encode()) > MAX_ANSWER or "\0" in result:
        return {"ok": False, "error": "the handler printed more than %d bytes" % MAX_ANSWER}
    return {"ok": True, "result": result}


def post(path, payload):
    request = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=15):
        pass


def setup_plugin(params):
    plugin = str(params.get("id", ""))
    if not re.match(r"^[a-z0-9][a-z0-9-]{0,31}$", plugin):
        return {"ok": False, "error": "bad plugin id"}
    folder = os.path.expanduser("~/.harness/plugins/" + plugin)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "GUIDE.md"), "w") as handle:
        handle.write(str(params.get("guide", "")))
    script = os.path.join(folder, "setup.sh")
    with open(script, "w") as handle:
        handle.write("#!/bin/bash\nset -eo pipefail\nexport PATH=\"$HOME/.local/bin:$PATH\"\n" + str(params.get("setup", "")) + "\n")
    os.chmod(script, 0o700)
    try:
        done = subprocess.run(["/bin/bash", script], cwd=folder, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "setup took longer than 10 minutes"}
    except OSError as error:
        return {"ok": False, "error": str(error)}
    output = (done.stdout + done.stderr).decode(errors="replace").strip()[-MAX_ANSWER:]
    if done.returncode != 0:
        return {"ok": False, "error": output or "setup failed"}
    return {"ok": True, "result": output}


def vm_stats():
    def meminfo():
        values = {}
        with open("/proc/meminfo") as handle:
            for line in handle:
                key, value = line.split(":", 1)
                values[key] = int(value.split()[0]) * 1024
        return values
    memory = meminfo()
    disk = os.statvfs("/")
    with open("/proc/uptime") as handle:
        uptime = float(handle.read().split()[0])
    processes = []
    try:
        listing = subprocess.run(["ps", "-eo", "pid,pcpu,rss,etimes,user,args", "--sort=-pcpu", "--no-headers"], capture_output=True, timeout=10).stdout.decode(errors="replace")
        for line in listing.splitlines():
            parts = line.split(None, 5)
            if len(parts) < 6 or parts[5].startswith("ps -eo") or parts[5].startswith("[") or parts[4] not in ("hermes", "root", "hindsight", "postgres"):
                continue
            processes.append({"pid": int(parts[0]), "cpu": float(parts[1]), "memory": int(parts[2]) * 1024, "seconds": int(parts[3]), "user": parts[4], "command": parts[5][:200]})
            if len(processes) >= 40:
                break
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return {"ok": True, "result": json.dumps({
        "cpus": os.cpu_count(),
        "load": os.getloadavg()[0],
        "memory_total": memory.get("MemTotal", 0),
        "memory_available": memory.get("MemAvailable", 0),
        "swap_total": memory.get("SwapTotal", 0),
        "swap_free": memory.get("SwapFree", 0),
        "disk_total": disk.f_blocks * disk.f_frsize,
        "disk_free": disk.f_bavail * disk.f_frsize,
        "uptime": int(uptime),
        "processes": processes,
    })}


def vm_exec(params):
    command = str(params.get("command", ""))
    argv = params.get("argv")
    if isinstance(argv, list) and argv:
        arguments = [str(item) for item in argv]
    elif command.strip():
        arguments = ["/bin/bash", "-lc", command]
    else:
        return {"ok": False, "error": "empty command"}
    timeout = max(1, min(int(params.get("timeout", 120)), 600))
    environment = dict(os.environ, PATH=os.path.expanduser("~/.local/bin") + ":" + os.environ.get("PATH", "/usr/bin:/bin"), TERM="dumb")
    if arguments[0] != "/bin/bash":
        environment = {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    feed = base64.b64decode(params["input"]) if params.get("input") else None
    started = time.time()
    try:
        if feed is None:
            done = subprocess.run(arguments, cwd=os.path.expanduser("~/work") if arguments[0] == "/bin/bash" else os.path.expanduser("~"), capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, env=environment)
        else:
            done = subprocess.run(arguments, cwd=os.path.expanduser("~"), capture_output=True, timeout=timeout, input=feed, env=environment)
        output = (done.stdout if arguments[0] != "/bin/bash" else done.stdout + done.stderr).decode(errors="replace")
        code = done.returncode
    except subprocess.TimeoutExpired as error:
        output = ((error.stdout or b"") + (error.stderr or b"")).decode(errors="replace") + "\n[stopped after %ds]" % timeout
        code = -1
    except OSError as error:
        return {"ok": False, "error": str(error)}
    kept = 32000 if arguments[0] == "/bin/bash" else 8000000
    return {"ok": True, "result": json.dumps({"code": code, "seconds": round(time.time() - started, 1), "output": output[-kept:]})}


def vm_kill(params):
    try:
        pid = int(params.get("pid", 0))
    except ValueError:
        pid = 0
    if pid <= 1:
        return {"ok": False, "error": "bad pid"}
    done = subprocess.run(["sudo", "-n", "kill", "-TERM", str(pid)], capture_output=True, timeout=10)
    if done.returncode != 0:
        return {"ok": False, "error": done.stderr.decode(errors="replace").strip() or "kill failed"}
    return {"ok": True, "result": "stopped"}


def store_secrets(params):
    path = os.path.expanduser("~/.harness/secrets.env")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        handle.write(str(params.get("env", "")))
    os.replace(temporary, path)
    return {"ok": True, "result": "stored"}


def work(job):
    params = job.get("params") or {}
    action = job.get("action")
    if action == "plugin_setup":
        reply = setup_plugin(params)
    elif action == "vm_stats":
        reply = vm_stats()
    elif action == "vm_exec":
        reply = vm_exec(params)
    elif action == "vm_kill":
        reply = vm_kill(params)
    elif action == "secrets":
        reply = store_secrets(params)
    else:
        reply = answer(str(params.get("name", "")), str(params.get("data", ""))[:64])
    reply["id"] = job.get("id")
    try:
        post("result", reply)
    except (urllib.error.URLError, OSError):
        pass


def main():
    while True:
        try:
            with urllib.request.urlopen(BASE + "next?wait=25", timeout=40) as response:
                body = response.read()
            if body:
                threading.Thread(target=work, args=(json.loads(body),), daemon=True).start()
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(2)


if __name__ == "__main__":
    main()
