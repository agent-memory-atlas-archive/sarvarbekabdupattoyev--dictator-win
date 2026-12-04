"""The SignPath Foundation preparation that lives in this repository (docs/signing.md): the code signing policy (marked
"not in effect yet" until the project is accepted), the privacy policy and the installer's privacy page, and the
release workflow's signing steps. Until the project is accepted no page may claim that releases are signed."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ATTRIBUTION = ("Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by "
               "[SignPath Foundation](https://signpath.org)")


def text(path: str) -> str:
    return (ROOT / path).read_text("utf-8-sig")


def test_policy_page_has_the_required_parts():
    policy = text("CODE_SIGNING_POLICY.md")
    assert policy.startswith("# Code signing policy")
    assert "Not in effect yet" in policy                       # docs/signing.md: drop this note once signed
    assert ATTRIBUTION.lower() in " ".join(policy.split()).lower()
    for part in ("Committers and reviewers", "Approvers", "multi-factor authentication", "PRIVACY.md"):
        assert part in policy, part


def test_nothing_claims_signing_before_approval():
    """Before applying, docs/signing.md puts the attribution lines back and turns this check around."""
    for page in ("README.md", "README.uz.md", "README.ru.md", "site/index.html", "installer/RELEASE_NOTES.md"):
        content = text(page)
        assert "Free code signing provided by" not in content, page
        assert "PRIVACY.md" in content, page
    for page in ("site/index.html", "installer/RELEASE_NOTES.md"):
        assert "Code signing policy" not in text(page), page


def test_privacy_policy_and_installer_page():
    privacy = text("PRIVACY.md")
    for part in ("no telemetry", "api.github.com", "Settings → About → Updates", "DPAPI"):
        assert part in privacy, part
    iss = text("installer/dictator.iss")
    for lang in ("uz", "en", "ru"):
        assert f'InfoBeforeFile: "privacy-{lang}.txt"' in iss
        raw = (ROOT / "installer" / f"privacy-{lang}.txt").read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf") and b"PRIVACY.md" in raw     # UTF-8 BOM: Inno reads it as Unicode
    for directive in ("VersionInfoProductName={#AppName}", "VersionInfoProductVersion={#AppVersion}"):
        assert directive in iss


def test_release_workflow_signs_before_hashing():
    steps = yaml.safe_load(text(".github/workflows/release.yml"))["jobs"]["windows-installer"]["steps"]
    names = [s.get("name", "") for s in steps]
    order = [names.index(n) for n in ("Build the installer", "Upload the unsigned installer for SignPath",
                                      "Sign the installer (SignPath Foundation)", "Use the signed installer",
                                      "Sign the checksums for the in-app updater",
                                      "Install, update in place, run and uninstall on this clean runner",
                                      "Publish the release")]
    assert order == sorted(order)
    sign = steps[names.index("Sign the installer (SignPath Foundation)")]
    assert sign["uses"].startswith("signpath/github-action-submit-signing-request@")
    assert len(sign["uses"].split("@")[1].split()[0]) == 40                 # pinned to a commit
    assert sign["with"]["github-artifact-id"] == "${{ steps.unsigned.outputs.artifact-id }}"
    upload = steps[names.index("Upload the unsigned installer for SignPath")]
    assert "vars.SIGNPATH_ORGANIZATION_ID" in upload["if"] and "refs/tags/" in upload["if"]
    assert (ROOT / ".signpath" / "artifact-configuration.xml").is_file()


def test_update_signature_is_made_for_release_tags_only():
    """workflow_dispatch runs on any branch: only a v* tag may get the Ed25519 signature installed copies trust."""
    workflow = yaml.safe_load(text(".github/workflows/release.yml"))
    triggers = workflow.get("on", workflow.get(True))            # YAML 1.1 reads the bare key `on` as True
    assert triggers["push"]["tags"] == ["v*"] and "workflow_dispatch" in triggers
    steps = workflow["jobs"]["windows-installer"]["steps"]
    sign = next(s for s in steps if s.get("name") == "Sign the checksums for the in-app updater")
    assert sign["if"] == "startsWith(github.ref, 'refs/tags/v')"
    assert sign["env"]["UPDATE_SIGNING_KEY"] == "${{ secrets.UPDATE_SIGNING_KEY }}"
    assert sign["run"] == "uv run --frozen python scripts/release_sign.py sign dist/SHA256SUMS.txt"
    # the only steps that touch the signing key or ship the .sig are tag-only
    for step in steps:
        if "UPDATE_SIGNING_KEY" in yaml.safe_dump(step) or "release_sign.py sign" in str(step.get("run", "")):
            assert step is sign
    publish = next(s for s in steps if s.get("name") == "Publish the release")
    assert "SHA256SUMS.txt.sig" in publish["with"]["files"] and publish["if"].startswith("startsWith(github.ref, 'refs/tags/")
