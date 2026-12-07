"""scripts/site_release.py: picks the Setup.exe of the latest release and bakes it into the website (no network)."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("site_release", ROOT / "scripts" / "site_release.py")
site_release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site_release)

HASH = "ab" * 32
RELEASE = {
    "tag_name": "v0.3.0",
    "published_at": "2026-12-04T10:00:00Z",
    "html_url": "https://github.com/o/r/releases/tag/v0.3.0",
    "assets": [
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.test/SHA256SUMS.txt", "size": 92},
        {"name": "SHA256SUMS.txt.sig", "browser_download_url": "https://example.test/sig", "size": 64},
        {"name": "Dictator-Setup-0.3.0.exe", "browser_download_url": "https://example.test/Dictator-Setup-0.3.0.exe",
         "size": 4_200_000},
    ],
}
SUMS = f"{'cd' * 32}  other.zip\n{HASH} *Dictator-Setup-0.3.0.exe\n"


def test_summary_picks_the_setup_and_its_hash():
    info = site_release.summary(RELEASE, SUMS)
    assert info["tag"] == "v0.3.0" and info["version"] == "0.3.0"
    assert info["url"].endswith("/Dictator-Setup-0.3.0.exe") and info["size"] == 4_200_000
    assert info["sha256"] == HASH
    assert site_release.summary(RELEASE)["sha256"] is None


def test_summary_without_a_setup_is_none():
    assert site_release.summary({"tag_name": "v1", "assets": [{"name": "notes.txt"}]}) is None
    assert site_release.summary({"tag_name": "v1"}) is None


def test_sha256_for_ignores_other_files_and_bad_lines():
    assert site_release.sha256_for("a.exe", "zz  a.exe\n") is None
    assert site_release.sha256_for("a.exe", f"{HASH}  b.exe\n") is None
    assert site_release.sha256_for("a.exe", f"{HASH.upper()}  a.exe\n") == HASH


def test_bake_rewrites_every_download_button_and_version_label():
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    info = site_release.summary(RELEASE, SUMS)
    out = site_release.bake(html, info)
    assert out.count('href="https://example.test/Dictator-Setup-0.3.0.exe"') == html.count("js-download") >= 2
    assert out.count('<span class="js-version">· v0.3.0 · 4.0 MB</span>') == html.count('class="js-version"') >= 2
    assert "releases/latest" not in out.split("js-download")[1][:200]
    with pytest.raises(ValueError):
        site_release.bake("<p>no markers</p>", info)


@pytest.fixture
def site(tmp_path):
    shutil.copytree(ROOT / "site", tmp_path / "site", ignore=shutil.ignore_patterns("release.json"))
    return tmp_path / "site"


def test_main_writes_release_json_and_the_baked_page(site, monkeypatch):
    monkeypatch.setattr(site_release, "latest_release", lambda repo, token: RELEASE)
    monkeypatch.setattr(site_release, "_get", lambda url, token, accept="": SUMS.encode())
    assert site_release.main([str(site), "--repo", "o/r"]) == 0
    data = json.loads((site / "release.json").read_text(encoding="utf-8"))
    assert data["tag"] == "v0.3.0" and data["sha256"] == HASH
    assert "Dictator-Setup-0.3.0.exe" in (site / "index.html").read_text(encoding="utf-8")


def test_main_bakes_the_link_even_when_the_hash_file_cannot_be_read(site, monkeypatch):
    def no_sums(url, token, accept=""):
        raise site_release.urllib.error.URLError("blocked")

    monkeypatch.setattr(site_release, "latest_release", lambda repo, token: RELEASE)
    monkeypatch.setattr(site_release, "_get", no_sums)
    assert site_release.main([str(site)]) == 0
    data = json.loads((site / "release.json").read_text(encoding="utf-8"))
    assert data["sha256"] is None and data["url"].endswith("Dictator-Setup-0.3.0.exe")


def test_main_keeps_the_fallback_when_there_is_no_release(site, monkeypatch):
    before = (site / "index.html").read_text(encoding="utf-8")
    monkeypatch.setattr(site_release, "latest_release", lambda repo, token: None)
    assert site_release.main([str(site)]) == 0
    assert (site / "index.html").read_text(encoding="utf-8") == before
    assert not (site / "release.json").exists()


def test_localized_pages_have_static_content_and_the_same_download(site, monkeypatch):
    monkeypatch.setattr(site_release, "latest_release", lambda repo, token: RELEASE)
    monkeypatch.setattr(site_release, "_get", lambda url, token, accept="": SUMS.encode())
    assert site_release.main([str(site)]) == 0
    command = [sys.executable, str(ROOT / "scripts" / "site_localize.py"), str(site)]
    subprocess.run(command, check=True)
    subprocess.run(command, check=True)

    origin = "https://diktator.uz"
    for lang, path, heading in [
        ("en", "/", "An AI agent that works on your PC"),
        ("uz", "/uz/", "Kompyuteringizda ishlaydigan AI agent"),
        ("ru", "/ru/", "ИИ-агент, который работает на вашем ПК"),
    ]:
        content = (site / path.strip("/") / "index.html").read_text(encoding="utf-8")
        assert f'<html lang="{lang}">' in content
        assert content.count("<h1 ") == 1 and f">{heading}</h1>" in content
        assert f'rel="canonical" href="{origin}{path}"' in content
        for alternate_lang, alternate_path in [("en", "/"), ("uz", "/uz/"), ("ru", "/ru/"), ("x-default", "/")]:
            assert f'hreflang="{alternate_lang}" href="{origin}{alternate_path}"' in content
        assert content.count('href="https://example.test/Dictator-Setup-0.3.0.exe"') == content.count("js-download")
        match = re.search(r'<script type="application/ld\+json" id="software-schema">(.+?)</script>',
                          content, flags=re.DOTALL)
        assert match is not None
        structured = json.loads(match[1])
        assert structured["inLanguage"] == lang and structured["url"] == origin + path
        assert structured["screenshot"] == f"{origin}/assets/memory-graph.webp"
