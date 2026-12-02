import base64
import glob
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

HOME = os.environ.get("HARNESS_HOME") or os.path.expanduser("~")
STORE = os.environ.get("HARNESS_STORE") or os.path.join(HOME, ".harness", "integrity", "objects")
FILES = {{FILES}}
TREES = {{TREES}}
GLOBS = {{GLOBS}}
SKIPPED = {{SKIPPED}}
SUFFIXES = {{SUFFIXES}}
OBJECT_LIMIT = {{OBJECT_LIMIT}}
STORE_LIMIT = {{STORE_LIMIT}}
INSTALL = ".hermes/hermes-agent"
INSTALL_EXTRAS = [".hermes/installs", ".hermes/tools"]
CHUNK = 65536
ROOT = os.geteuid() == 0
OWNER = os.stat(HOME)
USER = None
try:
    import pwd
    USER = pwd.getpwuid(OWNER.st_uid).pw_name
except Exception:
    USER = None


def run(command, data=None):
    try:
        done = subprocess.run(command, input=data, capture_output=True, timeout=15, stdin=None if data is not None else subprocess.DEVNULL)
        return done.returncode, done.stdout
    except (OSError, subprocess.SubprocessError):
        return None, b""


def user_command(command):
    if ROOT and USER:
        if command[0] == "crontab":
            return ["crontab", "-u", USER] + command[1:]
        if command[0] == "systemctl":
            return ["systemctl", "--machine=%s@" % USER] + command[1:]
    return command


class Store:
    def __init__(self):
        os.makedirs(STORE, mode=0o700, exist_ok=True)
        self.used = 0
        cutoff = time.time() - 3 * 86400
        for name in os.listdir(STORE):
            path = os.path.join(STORE, name)
            try:
                info = os.lstat(path)
                if info.st_mtime < cutoff:
                    os.unlink(path)
                else:
                    self.used += info.st_size
            except OSError:
                pass

    def keep(self, digest, data):
        path = os.path.join(STORE, digest)
        if os.path.isfile(path) and not os.path.islink(path):
            try:
                os.utime(path)
                return True
            except OSError:
                return False
        if data is None or len(data) > OBJECT_LIMIT or self.used + len(data) > STORE_LIMIT:
            return False
        handle, temporary = tempfile.mkstemp(dir=STORE)
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, path)
        self.used += len(data)
        return True


def read(digest):
    path = os.path.join(STORE, digest)
    if os.path.islink(path):
        return None
    try:
        with open(path, "rb") as source:
            data = source.read(OBJECT_LIMIT + 1)
    except OSError:
        return None
    return data if hashlib.sha256(data).hexdigest() == digest else None


def describe(path, keep):
    info = os.lstat(path)
    mode = stat.S_IMODE(info.st_mode)
    if stat.S_ISLNK(info.st_mode):
        target = os.readlink(path)
        return {"t": "l", "m": mode, "h": hashlib.sha256(target.encode(errors="surrogateescape")).hexdigest(), "s": 0, "k": target, "o": False}
    if stat.S_ISDIR(info.st_mode):
        return {"t": "d", "m": mode, "h": "", "s": 0, "k": "", "o": False}
    if not stat.S_ISREG(info.st_mode):
        return {"t": "x", "m": mode, "h": "", "s": info.st_size, "k": "", "o": False}
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(handle, "rb") as source:
        if info.st_size <= OBJECT_LIMIT:
            data = source.read(OBJECT_LIMIT + 1)
            value = hashlib.sha256(data).hexdigest()
            return {"t": "f", "m": mode, "h": value, "s": len(data), "k": "", "o": keep(value, data)}
        digest = hashlib.sha256(("%d:%d:%d:%d:" % (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)).encode())
        digest.update(source.read(CHUNK))
        source.seek(max(0, info.st_size - CHUNK))
        digest.update(source.read(CHUNK))
        return {"t": "f", "m": mode, "h": digest.hexdigest(), "s": info.st_size, "k": "", "o": False}


def skipped(relative):
    if any(relative == prefix or relative.startswith(prefix + "/") for prefix in SKIPPED):
        return True
    if relative.startswith(".hermes/"):
        name = relative.rsplit("/", 1)[-1]
        if any(name.endswith(suffix) for suffix in SUFFIXES):
            return True
        if relative.count("/") == 1 and name.endswith(".json") and name not in ("auth.json", "processes.json", "spawn-ledger.json"):
            return True
    return False


def pseudo(entries, store, name, command):
    code, output = run(user_command(command))
    if code is None:
        return
    if name == "@atq":
        lines = sorted(line for line in output.decode(errors="replace").splitlines() if line.strip() and (not USER or line.split()[-1] == USER))
        output = ("\n".join(lines) + "\n").encode() if lines else b""
    elif name == "@units":
        lines = sorted(" ".join(line.split()[:4]) for line in output.decode(errors="replace").splitlines() if line.strip())
        output = ("\n".join(lines) + "\n").encode() if lines else b""
    elif code != 0:
        output = b""
    value = hashlib.sha256(output).hexdigest()
    entries[name] = {"t": "c", "m": 0, "h": value, "s": len(output), "k": "", "o": store.keep(value, output)}


def is_bytecode(name):
    return name == "__pycache__" or name.endswith(".pyc")


def tree_digest(tops, keep):
    digest = hashlib.sha256()
    count = 0
    for install in tops:
        top = os.path.join(HOME, install)
        if not os.path.isdir(top) or os.path.islink(top):
            continue
        digest.update(("@%s\n" % install).encode())
        for folder, folders, files in os.walk(top, followlinks=False):
            folders.sort()
            inside_cache = "__pycache__" in os.path.relpath(folder, top).split(os.sep)
            for name in folders:
                if not keep(inside_cache or is_bytecode(name)):
                    continue
                path = os.path.join(folder, name)
                target = os.readlink(path) if os.path.islink(path) else ""
                digest.update(("%s/\0%s\n" % (os.path.relpath(path, top), target)).encode(errors="surrogateescape"))
                count += 1
            for name in sorted(files):
                bytecode = inside_cache or is_bytecode(name)
                if not keep(bytecode):
                    continue
                try:
                    info = os.lstat(os.path.join(folder, name))
                except OSError:
                    continue
                digest.update(("%s\0%o\0%d\0%d\0%d\0%d\n" % (os.path.relpath(os.path.join(folder, name), top), info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)).encode(errors="surrogateescape"))
                count += 1
    return digest.hexdigest(), count


def install_digest(entries):
    if not os.path.isdir(os.path.join(HOME, INSTALL)):
        return
    value, count = tree_digest([INSTALL], lambda bytecode: not bytecode)
    entries["@hermes-agent"] = {"t": "c", "m": 0, "h": value, "s": count, "k": "", "o": False}
    value, count = tree_digest([INSTALL], lambda bytecode: bytecode)
    entries["@hermes-bytecode"] = {"t": "c", "m": 0, "h": value, "s": count, "k": "", "o": False}
    for extra in INSTALL_EXTRAS:
        top = os.path.join(HOME, extra)
        if not os.path.isdir(top) or os.path.islink(top):
            continue
        for name in sorted(os.listdir(top)):
            relative = extra + "/" + name
            full = os.path.join(HOME, relative)
            if os.path.islink(full) or not os.path.isdir(full):
                info = os.lstat(full)
                value = hashlib.sha256(("%s\0%o\0%d\0%d\0%d" % (name, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)).encode(errors="surrogateescape")).hexdigest()
                entries["@toolchain:" + relative] = {"t": "c", "m": 0, "h": value, "s": 1, "k": "", "o": False}
                continue
            value, count = tree_digest([relative], lambda bytecode: True)
            entries["@toolchain:" + relative] = {"t": "c", "m": 0, "h": value, "s": count, "k": "", "o": False}


def purge_bytecode():
    removed = 0
    top = os.path.join(HOME, INSTALL)
    for folder, folders, files in os.walk(top, followlinks=False):
        if "__pycache__" in folders:
            shutil.rmtree(os.path.join(folder, "__pycache__"), ignore_errors=True)
            folders.remove("__pycache__")
            removed += 1
        for name in files:
            if name.endswith(".pyc"):
                try:
                    os.unlink(os.path.join(folder, name))
                    removed += 1
                except OSError:
                    pass
    return removed


def as_owner(work, failed):
    if not ROOT:
        return work()
    reader, writer = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(reader)
        try:
            os.setgroups([])
            os.setgid(OWNER.st_gid)
            os.setuid(OWNER.st_uid)
            result = work()
        except Exception:
            result = failed
        data = json.dumps(result).encode()
        view = memoryview(data)
        while view:
            view = view[os.write(writer, view):]
        os._exit(0)
    os.close(writer)
    chunks = []
    while True:
        chunk = os.read(reader, 1 << 16)
        if not chunk:
            break
        chunks.append(chunk)
    os.close(reader)
    os.waitpid(child, 0)
    try:
        return json.loads(b"".join(chunks).decode() or "null") or failed
    except ValueError:
        return failed


def walk(known):
    entries = {}
    truncated = []
    blobs = {}

    def keep(digest, data):
        if digest in known:
            return True
        if data is None or len(data) > OBJECT_LIMIT:
            return False
        blobs[digest] = base64.b64encode(data).decode()
        return True

    def add(relative):
        try:
            entries[relative] = describe(os.path.join(HOME, relative), keep)
        except FileNotFoundError:
            pass
        except OSError:
            entries[relative] = {"t": "x", "m": 0, "h": "unreadable", "s": 0, "k": "", "o": False}

    for relative in FILES:
        add(relative)
    for pattern in GLOBS:
        found = sorted(glob.glob(os.path.join(HOME, pattern)))
        if len(found) > 200:
            truncated.append(pattern)
        for path in found[:200]:
            add(os.path.relpath(path, HOME))
    for tree, cap in TREES:
        root = os.path.join(HOME, tree)
        if not os.path.lexists(root):
            continue
        add(tree)
        if os.path.islink(root) or not os.path.isdir(root):
            continue
        count = 0
        full = False
        for folder, folders, files in os.walk(root, followlinks=False):
            base = os.path.relpath(folder, HOME)
            folders[:] = [name for name in sorted(folders) if not skipped(os.path.join(base, name))]
            for name in folders + sorted(files):
                relative = os.path.join(base, name)
                if skipped(relative) or relative in entries:
                    continue
                if count >= cap:
                    full = True
                    break
                add(relative)
                count += 1
            if full:
                truncated.append(tree)
                break
    install_digest(entries)
    return {"entries": entries, "truncated": truncated, "blobs": blobs}


def snapshot():
    store = Store()
    known = set(os.listdir(STORE))
    result = as_owner(lambda: walk(known), {"entries": {}, "truncated": ["the home folder"], "blobs": {}})
    entries = result["entries"]
    blobs = result.get("blobs") or {}
    for entry in entries.values():
        if entry.get("t") == "f" and entry.get("o"):
            data = blobs.get(entry["h"])
            entry["o"] = store.keep(entry["h"], base64.b64decode(data) if data is not None else None)
    pseudo(entries, store, "@crontab", ["crontab", "-l"])
    pseudo(entries, store, "@atq", ["atq"])
    pseudo(entries, store, "@units", ["systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", "--no-pager"])
    print(json.dumps({"entries": entries, "truncated": result.get("truncated") or []}))


def inside(relative):
    if relative.startswith("@toolchain:"):
        tail = relative[len("@toolchain:"):]
        return any(tail.startswith(extra + "/") and "/" not in tail[len(extra) + 1:] and tail[len(extra) + 1:] not in ("", ".", "..") for extra in INSTALL_EXTRAS)
    if relative.startswith("@"):
        return relative in ("@crontab", "@atq", "@units", "@hermes-bytecode")
    full = os.path.normpath(os.path.join(HOME, relative))
    return not os.path.isabs(relative) and ".." not in relative.split("/") and full.startswith(HOME + "/")


def remove(full):
    if os.path.isdir(full) and not os.path.islink(full):
        shutil.rmtree(full)
    elif os.path.lexists(full):
        os.unlink(full)


def put(relative, entry, data):
    full = os.path.join(HOME, relative)
    if entry is None:
        remove(full)
        return None
    kind = entry["t"]
    if kind == "d":
        if os.path.lexists(full) and (os.path.islink(full) or not os.path.isdir(full)):
            os.unlink(full)
        os.makedirs(full, exist_ok=True)
        os.chmod(full, entry["m"])
        return None
    if kind == "l":
        remove(full)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        os.symlink(entry["k"], full)
        return None
    if kind == "f":
        if data is None:
            return "its earlier copy is gone"
        folder = os.path.dirname(full)
        if os.path.islink(folder) or (os.path.lexists(folder) and not os.path.isdir(folder)):
            os.unlink(folder)
        os.makedirs(folder, exist_ok=True)
        if os.path.isdir(full) and not os.path.islink(full):
            shutil.rmtree(full)
        handle, temporary = tempfile.mkstemp(dir=folder)
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temporary, entry["m"])
        os.replace(temporary, full)
        handle = os.open(full, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(handle, "rb") as source:
            if hashlib.sha256(source.read(OBJECT_LIMIT + 1)).hexdigest() != entry["h"]:
                return "it changed again right after it was put back"
        return None
    return "it isn't a regular file"


def files_as_owner(items):
    done = []
    failed = {}
    for relative, entry, data in items:
        try:
            problem = put(relative, entry, data)
        except OSError as error:
            problem = str(error)
        if problem:
            failed[relative] = problem
        else:
            done.append(relative)
    return done, failed


def dropped(items):
    result = as_owner(lambda: list(files_as_owner(items)), [[], {relative: "the restore helper failed" for relative, _, _ in items}])
    return result[0], result[1]


def units_from(text):
    found = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            found[parts[0]] = parts[2]
    return found


def stop_units(names):
    for name in sorted(names):
        run(user_command(["systemctl", "--user", "stop", "--", name]))
        run(user_command(["systemctl", "--user", "disable", "--", name]))


def remove_toolchain(relative):
    full = os.path.join(HOME, relative)
    if os.path.islink(full) or (os.path.lexists(full) and not os.path.isdir(full)):
        os.unlink(full)
    elif os.path.isdir(full):
        shutil.rmtree(full)
    return True


def special(relative, entry):
    if relative == "@hermes-bytecode":
        as_owner(purge_bytecode, 0)
        return None
    if relative.startswith("@toolchain:"):
        target = relative[len("@toolchain:"):]
        return None if as_owner(lambda: remove_toolchain(target), False) else "couldn't remove it"
    data = read(entry["h"]) if entry is not None else b""
    if entry is not None and data is None:
        return "its earlier copy is gone"
    if relative == "@crontab":
        code, _ = run(user_command(["crontab", "-r"])) if not data else run(user_command(["crontab", "-"]), data)
        return None if code is not None else "crontab isn't available"
    if relative == "@atq":
        keep = set(line.split()[0] for line in data.decode(errors="replace").splitlines() if line.strip())
        _, current = run(user_command(["atq"]))
        for line in current.decode(errors="replace").splitlines():
            parts = line.split()
            if parts and parts[0] not in keep and (not USER or parts[-1] == USER):
                run(["atrm", parts[0]])
        return None
    if relative == "@units":
        before = units_from(data.decode(errors="replace"))
        _, current = run(user_command(["systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", "--no-pager"]))
        now = units_from(current.decode(errors="replace"))
        stop_units(name for name, active in now.items() if active in ("active", "activating", "reloading") and before.get(name) not in ("active", "activating", "reloading"))
        return None
    return "unknown entry"


def restore():
    plan = json.loads(sys.stdin.buffer.read().decode() or "{}").get("items") or []
    removals = sorted([item for item in plan if item.get("e") is None], key=lambda item: -item["p"].count("/"))
    puts = sorted([item for item in plan if item.get("e") is not None], key=lambda item: item["p"].count("/"))
    done = []
    failed = {}
    files = []
    specials = []
    for item in removals + puts:
        relative = item.get("p") or ""
        if not inside(relative):
            failed[relative] = "outside the home folder"
        elif relative.startswith("@"):
            specials.append(item)
        else:
            entry = item.get("e")
            data = read(entry["h"]) if entry is not None and entry.get("t") == "f" else None
            files.append((relative, entry, data))
    if files:
        moved, problems = dropped(files)
        done.extend(moved)
        failed.update(problems)
    unit_files = [relative for relative, _, _ in files if relative.startswith(".config/systemd/user/")]
    if unit_files:
        run(user_command(["systemctl", "--user", "daemon-reload"]))
        stop_units(os.path.basename(relative) for relative in unit_files if not relative.endswith(".wants") and "." in os.path.basename(relative))
    for item in specials:
        relative = item["p"]
        try:
            problem = special(relative, item.get("e"))
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            problem = str(error)
        if problem:
            failed[relative] = problem
        else:
            done.append(relative)
    print(json.dumps({"done": done, "failed": failed}))


if __name__ == "__main__":
    mode = sys.argv[-1]
    {"restore": restore}.get(mode, snapshot)()
