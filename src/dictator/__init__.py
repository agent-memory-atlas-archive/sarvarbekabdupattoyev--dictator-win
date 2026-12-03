"""Dictator for Windows."""
from __future__ import annotations

WEBSITE = "https://diktator.uz"


def _version() -> str:
    """pyproject.toml's version, so About, the updater and Telegram's "app info" never drift from the release:
    read from pyproject.toml in a source checkout (an editable install's metadata goes stale), else from the
    installed distribution's metadata (the wheel Setup installed)."""
    import re
    from pathlib import Path

    project = Path(__file__).resolve().parents[2] / "pyproject.toml"      # <repo>/src/dictator/__init__.py
    try:
        text = project.read_text("utf-8")
    except OSError:
        text = ""
    if re.search(r'^name = "dictator-win"$', text, re.M):
        found = re.search(r'^version = "([^"]+)"$', text, re.M)
        if found:
            return found[1]
    try:
        from importlib.metadata import PackageNotFoundError, version

        return version("dictator-win")
    except (ImportError, PackageNotFoundError):
        return "0.0.0"


__version__ = _version()
