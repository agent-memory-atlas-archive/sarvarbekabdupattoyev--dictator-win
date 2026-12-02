import os

ROOT_CGROUP = os.environ.get("HARNESS_TAINT_CGROUP", "/sys/fs/cgroup/harness-taint")
AMBIGUOUS = "ambiguous"


def agent_uid():
    try:
        import pwd
        return pwd.getpwnam(os.environ.get("HARNESS_AGENT_USER", "hermes")).pw_uid
    except (ImportError, KeyError):
        return -1


HERMES = agent_uid()


def uids(pid):
    try:
        with open("/proc/%d/status" % pid) as handle:
            for line in handle:
                if line.startswith("Uid:"):
                    return set(int(value) for value in line.split()[1:5])
    except (OSError, ValueError):
        return None
    return None


def is_agent(pid):
    found = uids(pid)
    return found is not None and HERMES in found


def taint_window(pid):
    try:
        with open("/proc/%d/cgroup" % pid) as handle:
            for line in handle:
                path = line.strip().split(":", 2)[-1]
                if path.startswith("/harness-taint/"):
                    name = path.split("/")[2]
                    if name == AMBIGUOUS:
                        return AMBIGUOUS
                    return name.split("-")[0][1:] or None
    except OSError:
        return None
    return None


def comm(pid):
    try:
        with open("/proc/%d/comm" % pid) as handle:
            return handle.read().strip()
    except OSError:
        return ""


def argv_of(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            return [part.decode(errors="replace") for part in handle.read().split(b"\0") if part]
    except OSError:
        return []


def exe_of(pid):
    try:
        return os.readlink("/proc/%d/exe" % pid)
    except OSError:
        return ""


def parent_of(pid):
    try:
        with open("/proc/%d/stat" % pid) as handle:
            return int(handle.read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


GIT_READS = ("fetch", "clone", "pull", "ls-remote")
GIT_HELPERS = ("/usr/lib/git-core/git-remote-https", "/usr/lib/git-core/git-remote-http")
GIT_BINARIES = ("/usr/bin/git", "/usr/lib/git-core/git")


def git_subcommand(argv):
    index = 1
    while index < len(argv):
        part = argv[index]
        if part in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env") and index + 1 < len(argv):
            index += 2
            continue
        if part.startswith("-"):
            index += 1
            continue
        return part
    return ""


def git_fetch_only(pid):
    if exe_of(pid) not in GIT_HELPERS:
        return False
    parent = parent_of(pid)
    if not parent or exe_of(parent) not in GIT_BINARIES:
        return False
    return git_subcommand(argv_of(parent)) in GIT_READS


def label(pid):
    parts = argv_of(pid)
    name = comm(pid) or "?"
    if parts:
        name = os.path.basename(parts[0]) or name
        rest = [part for part in parts[1:] if not part.startswith("-")]
        if rest:
            name += " " + os.path.basename(rest[0].split()[0] if rest[0].split() else rest[0])
    return "".join(character if character.isprintable() else "?" for character in name)[:80]
