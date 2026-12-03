"""Bake the latest GitHub release into the website before it is deployed (run by .github/workflows/pages.yml).

Writes site/release.json, which the page's script reads first, and puts the direct download link and the version
into index.html. So the Download button points at the newest Setup.exe even without JavaScript and without
api.github.com, which allows only 60 requests an hour per visitor IP. With no release, or no Setup.exe in it, the
site keeps its fallback link to the releases page and the build goes on.

    python scripts/site_release.py site [--repo owner/name]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_REPO = "sarvarbekabdupattoyev/dictator-win"
SETUP = re.compile(r"^Dictator-Setup-[\w.+-]+\.exe$", re.IGNORECASE)
SUMS = "SHA256SUMS.txt"
DOWNLOAD_LINK = re.compile(r'(<a class="[^"]*\bjs-download\b[^"]*" href=")[^"]*(")')
VERSION_LABEL = re.compile(r'(<span class="js-version">)[^<]*(</span>)')


def _get(url: str, token: str | None, accept: str = "application/vnd.github+json") -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "dictator-site-build"})
    if token and url.startswith("https://api.github.com/"):
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def latest_release(repo: str, token: str | None) -> dict[str, Any] | None:
    try:
        return json.loads(_get(f"https://api.github.com/repos/{repo}/releases/latest", token))
    except urllib.error.HTTPError as e:
        if e.code == 404:          # no published release yet
            return None
        raise


def sha256_for(name: str, sums_text: str) -> str | None:
    """The hash for `name` from a sha256sum-style file ("<hex>  <name>" or "<hex> *<name>")."""
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


def summary(release: dict[str, Any], sums_text: str | None = None) -> dict[str, Any] | None:
    """What the site needs from a release, or None when it has no Setup.exe."""
    assets = release.get("assets") or []
    setup = next((a for a in assets if SETUP.match(a.get("name", ""))), None)
    if not setup:
        return None
    tag = release.get("tag_name") or ""
    return {
        "tag": tag,
        "version": tag.lstrip("vV"),
        "published": release.get("published_at"),
        "page": release.get("html_url"),
        "name": setup["name"],
        "url": setup["browser_download_url"],
        "size": int(setup.get("size") or 0),
        "sha256": sha256_for(setup["name"], sums_text) if sums_text else None,
    }


def size_label(size: int) -> str:
    return f"{size / 1048576:.1f} MB"


def bake(html: str, info: dict[str, Any]) -> str:
    """Point every Download button at the Setup.exe and fill the version labels (the page's script relabels them
    per language)."""
    html, links = DOWNLOAD_LINK.subn(lambda m: m.group(1) + info["url"] + m.group(2), html)
    label = f"· {info['tag']} · {size_label(info['size'])}"
    html, labels = VERSION_LABEL.subn(lambda m: m.group(1) + label + m.group(2), html)
    if not links or not labels:
        raise ValueError(f"index.html lost its download markers (links={links}, labels={labels})")
    return html


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("site", type=Path, help="the site folder (with index.html)")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO)
    args = ap.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")

    release = latest_release(args.repo, token)
    if not release:
        print(f"{args.repo}: no published release; the site keeps its link to the releases page")
        return 0
    sums_asset = next((a for a in release.get("assets") or [] if a.get("name") == SUMS), None)
    sums_text = None
    if sums_asset:          # the hash is extra information: a failed download never stops the site build
        try:
            sums_text = _get(sums_asset["browser_download_url"], None, "application/octet-stream").decode("utf-8", "replace")
        except (OSError, urllib.error.URLError) as e:
            print(f"warning: could not read {SUMS}: {e}", file=sys.stderr)
    info = summary(release, sums_text)
    if not info:
        print(f"{release.get('tag_name')}: no Dictator-Setup-*.exe asset; the site keeps its link to the releases page")
        return 0

    index = args.site / "index.html"
    index.write_text(bake(index.read_text(encoding="utf-8"), info), encoding="utf-8", newline="\n")
    (args.site / "release.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"site -> {info['tag']} {info['name']} ({size_label(info['size'])}) sha256={info['sha256'] or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
