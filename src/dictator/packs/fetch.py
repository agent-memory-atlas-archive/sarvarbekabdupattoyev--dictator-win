"""Download one pack (a GitHub repository at one commit) and unpack only its text files, safely.

The archive comes from codeload.github.com over TLS (Windows' trust store, so a corporate TLS-inspection CA works).
Unpacking keeps regular text files only: no links, devices, absolute or `..` paths, Windows device names, binaries,
images or oversized files, and nothing under docs/translations, assets, tests or dot-folders. A failed or partial
download never replaces a pack that is already there.
"""
from __future__ import annotations

import io
import ntpath
import re
import shutil
import ssl
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

MAX_ARCHIVE = 128 * 1024 * 1024
MAX_FILE = 1024 * 1024
MAX_TOTAL = 48 * 1024 * 1024
MAX_FILES = 6000
MAX_PATH = 240                     # Windows' classic MAX_PATH, with room for the atomic rename
TIMEOUT = 120.0

TEXT_SUFFIXES = frozenset("""
.md .markdown .txt .rst .py .sh .bash .ps1 .psm1 .js .mjs .cjs .ts .mts .cts .tsx .jsx .json .jsonc .jsonl .yaml .yml
.toml .ini .cfg .conf .sql .lua .rb .pl .pm .go .rs .java .kt .kts .swift .scala .cs .fs .php .c .h .cpp .hpp .html
.htm .css .scss .csv .tsv .xml .svg .env.example .gitignore .tmpl .template .j2 .r .dart .ex .exs .clj .hs .vue
.svelte .graphql .proto .dockerfile
""".split())
TEXT_NAMES = frozenset({"license", "licence", "license.md", "license.txt", "copying", "notice", "readme",
                        "makefile", "dockerfile", "justfile", "procfile"})
SKIP_DIRS = frozenset({"docs", "doc", "assets", "images", "img", "media", "tests", "test", "__tests__", "fixtures",
                       "node_modules", "vendor", "dist", "build", "site", "examples-media", "screenshots"})
WINDOWS_DEVICES = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                             *(f"lpt{i}" for i in range(1, 10))})
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


class FetchError(Exception):
    """A download or unpack failure the user can read."""


def keep(rel: str) -> bool:
    """Whether a path inside the repository (POSIX, no top folder) is worth keeping."""
    parts = PurePosixPath(rel).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        return False
    if any(p.startswith(".") for p in parts[:-1]):
        return False
    if any(p.lower() in SKIP_DIRS for p in parts[:-1]):
        return False
    name = parts[-1]
    lower = name.lower()
    if any(_BAD_CHARS.search(p) or p.rstrip(". ") != p or p.split(".")[0].lower() in WINDOWS_DEVICES
           for p in parts):
        return False
    if lower in TEXT_NAMES:
        return True
    if name.startswith(".") and lower not in (".gitignore", ".env.example"):
        return False
    suffix = PurePosixPath(lower).suffix
    return suffix in TEXT_SUFFIXES or lower.endswith(".env.example")


def unpack(archive: Path | bytes, dest: Path) -> dict[str, int]:
    """Unpack a codeload tar.gz into dest (which must not exist yet). Returns counts {files, bytes, skipped}."""
    if dest.exists():
        raise FetchError(f"{dest} exists")
    tmp = dest.with_name(dest.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    files = total = skipped = 0
    seen: set[str] = set()          # Windows folders ignore letter case: a second spelling would overwrite
    try:
        source = tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") if isinstance(archive, bytes) \
            else tarfile.open(archive, mode="r:gz")
        with source as tar:
            for member in tar:
                parts = PurePosixPath(member.name).parts
                if len(parts) < 2 or not member.isreg():        # the top folder "<repo>-<sha>/" and non-files
                    continue
                rel = "/".join(parts[1:])
                if not keep(rel) or member.size > MAX_FILE or rel.lower() in seen:
                    skipped += 1
                    continue
                seen.add(rel.lower())
                target = tmp.joinpath(*parts[1:])
                if len(str(dest.joinpath(*parts[1:]))) > MAX_PATH:
                    skipped += 1
                    continue
                if files >= MAX_FILES or total + member.size > MAX_TOTAL:
                    raise FetchError("the repository is too big for a skill pack "
                                     f"(over {MAX_FILES} files or {MAX_TOTAL // 1024 // 1024} MB of text)")
                handle = tar.extractfile(member)
                if handle is None:
                    continue
                data = handle.read(MAX_FILE + 1)
                if b"\x00" in data[:8192]:                       # binary despite its name
                    skipped += 1
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                files += 1
                total += len(data)
    except (tarfile.TarError, EOFError, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise FetchError(f"the archive could not be unpacked: {e}") from None
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if files == 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise FetchError("the repository has no text files to use")
    tmp.replace(dest)
    return {"files": files, "bytes": total, "skipped": skipped}


def _client():
    import httpx

    try:
        import truststore

        ctx: ssl.SSLContext = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:  # noqa: BLE001 - truststore missing: Python's own context (Windows store on Windows)
        ctx = ssl.create_default_context()
    return httpx.AsyncClient(verify=ctx, timeout=TIMEOUT, follow_redirects=True,
                             headers={"User-Agent": "Dictator-skill-packs"})


_SHA = re.compile(r"^[0-9a-f]{40}$")


async def resolve_commit(owner: str, repo: str, ref: str = "") -> str:
    """The commit a branch, tag or the default branch ('') points at now."""
    if _SHA.match(ref or ""):
        return ref
    async with _client() as c:
        r = await c.get(f"https://api.github.com/repos/{owner}/{repo}/commits/{ref or 'HEAD'}",
                        headers={"Accept": "application/vnd.github.sha"})
    if r.status_code == 404:
        raise FetchError(f"github.com/{owner}/{repo}{'@' + ref if ref else ''} was not found (or is private)")
    if r.status_code in (403, 429):
        raise FetchError("GitHub's rate limit was hit; try again in a few minutes")
    if r.status_code != 200 or not _SHA.match(r.text.strip()):
        raise FetchError(f"GitHub answered {r.status_code} for {owner}/{repo}")
    return r.text.strip()


async def download(owner: str, repo: str, commit: str, dest: Path) -> dict[str, int]:
    """Download github.com/owner/repo at commit and unpack it into dest (atomically)."""
    if not _SHA.match(commit):
        raise FetchError("a pack is pinned to a full commit id")
    url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/{commit}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".download-", suffix=".tar.gz", delete=False) as f:
        part = Path(f.name)
    try:
        size = 0
        async with _client() as c, c.stream("GET", url) as r:
            if r.status_code == 404:
                raise FetchError(f"github.com/{owner}/{repo} at {commit[:12]} was not found")
            if r.status_code != 200:
                raise FetchError(f"GitHub answered {r.status_code} for the archive of {owner}/{repo}")
            with part.open("wb") as out:
                async for chunk in r.aiter_bytes(256 * 1024):
                    size += len(chunk)
                    if size > MAX_ARCHIVE:
                        raise FetchError(f"the archive is over {MAX_ARCHIVE // 1024 // 1024} MB")
                    out.write(chunk)
        import asyncio

        return await asyncio.to_thread(unpack, part, dest)
    except FetchError:
        raise
    except Exception as e:  # noqa: BLE001 - network errors in words
        raise FetchError(f"download failed: {e.__class__.__name__}: {e}") from None
    finally:
        part.unlink(missing_ok=True)


def windows_safe(name: str) -> bool:
    """A single file or folder name Windows can hold."""
    return bool(name) and not _BAD_CHARS.search(name) and name.rstrip(". ") == name and \
        ntpath.splitext(name)[0].lower() not in WINDOWS_DEVICES
