"""Extract the guest-side files that upstream Dictator embeds as Swift raw strings.

Usage: uv run python scripts/extract_guest_files.py <path-to-upstream-dictator>

Writes src/dictator/guest/files/<name> (LF line endings) and prints every `\\#(...)` interpolation it
found, which must be resolved by hand (they are Swift expressions, mostly constants).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# (swift file, static name) -> output file name
TARGETS = {
    ("GuestFiles.swift", "harnessMCP"): "harness_mcp.py",
    ("GuestFiles.swift", "repairDatabases"): "repair_db.py",
    ("GuestHealth.swift", "repairSkills"): "repair_skills.py",
    ("GuestHealth.swift", "bootScript"): "upstream/guest_health_boot.sh",
    ("GuestWidgets.swift", "server"): "harness_widgets.py",
    ("GuestWebPlugin.swift", "template"): "harness-guard/__init__.template.py",
    ("GuestWebPlugin.swift", "initModule"): "harness-web/__init__.py",
    ("EgressGuest.swift", "relaySource"): "egress/egress.py",
    ("GuestGuardian.swift", "transport"): "upstream/guardian_transport.py",
    ("GuestGuardian.swift", "taint"): "upstream/guardian_taint.py",
    ("GuestGuardian.swift", "service"): "upstream/guardian_service.py",
    ("IntegrityWatch.swift", "template"): "upstream/integrity.py",
    ("Plugins.swift", "whisperServer"): "plugins/whisper_server.py",
    ("PluginAddons.swift", "speakScript"): "plugins/speak.py",
    ("PluginAddons.swift", "webpageScript"): "plugins/webpage.py",
    ("PluginAddons.swift", "docsearchScript"): "plugins/docsearch.py",
    ("TinyAsrPlugin.swift", "tinyasrManifest"): "plugins/tinyasr-manifest.txt",
    ("TinyAsrPlugin.swift", "tinyasrInstall"): "plugins/tinyasr-install.sh",
    ("TinyAsrPlugin.swift", "tinyasrService"): "plugins/tinyasr.service",
}


# Swift constants used inside the raw strings. LoomWidgetProfile lives in Telegram's Loom package (not
# public); widgets are not rendered on Windows, 256 KiB is a safe cap for the guest-side size check.
CONSTANTS = {
    "WidgetLibrary.maxBundleBytes": str(4 * 1024 * 1024),
    "LoomWidget.maxSourceBytes": str(256 * 1024),
}


def extract(source: str, name: str) -> str | None:
    m = re.search(rf"static (?:let|var) {name}\s*=\s*#\"\"\"\n(.*?)\n(\s*)\"\"\"#", source, re.S)
    if not m:
        return None
    body, indent = m.group(1), m.group(2)
    # Swift strips the closing delimiter's indentation from every line.
    lines = [ln[len(indent):] if ln.startswith(indent) else ln.lstrip() if not ln.strip() else ln
             for ln in body.split("\n")]
    text = "\n".join(lines)
    # Raw strings: \#( is interpolation, \#n etc. are escapes; plain backslashes are literal.
    text = text.replace("\\#n", "\n").replace("\\#t", "\t").replace('\\#"', '"').replace("\\#\\", "\\")
    for expr, value in CONSTANTS.items():
        text = text.replace(f"\\#({expr})", value)
    return text + "\n"


SKILLS = {"proactive-jobs": "proactiveJobs", "follow-ups": "followUps", "daily-brief": "dailyBrief",
          "inbox-audit": "inboxAudit", "sender-triage": "senderTriage", "missions": "missions",
          "telegram-screen": "telegramScreen", "telegram-themes": "telegramThemes"}


def extract_plain(source: str, name: str) -> str | None:
    """A non-raw Swift multi-line string: handles \\" \\\\ \\n \\t escapes; reports interpolations."""
    m = re.search(rf"static (?:let|var) {name}\s*=\s*\"\"\"\n(.*?)\n(\s*)\"\"\"", source, re.S)
    if not m:
        return None
    body, indent = m.group(1), m.group(2)
    lines = [ln[len(indent):] if ln.startswith(indent) else ln for ln in body.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\\(.)", lambda e: {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "(": "\\("}.get(e.group(1), e.group(0)),
                  text)
    return text + "\n"


def main() -> int:
    upstream = Path(sys.argv[1]) / "Sources" / "HarnessCore"
    out_dir = Path(__file__).resolve().parents[1] / "src" / "dictator" / "guest" / "files"
    failures = 0
    for (swift, name), out_name in TARGETS.items():
        src = (upstream / swift).read_text(encoding="utf-8")
        text = extract(src, name)
        if text is None:
            print(f"MISSING {swift}:{name}")
            failures += 1
            continue
        out = out_dir / out_name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(text.encode("utf-8"))
        interps = sorted(set(re.findall(r"\\#\(([^)]*)\)", text)))
        print(f"{out_name:40} {len(text.splitlines()):5} lines" + (f"  INTERPOLATIONS: {interps}" if interps else ""))
    skills_src = (upstream / "GuestSkills.swift").read_text(encoding="utf-8")
    for skill, var in SKILLS.items():
        text = extract_plain(skills_src, var)
        if text is None:
            print(f"MISSING skill {skill}")
            failures += 1
            continue
        out = out_dir / "skills" / f"{skill}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(text.encode("utf-8"))
        interps = re.findall(r"\\\(([^)]*)\)", text)
        print(f"skills/{skill}.md".ljust(40) + f" {len(text.splitlines()):5} lines" +
              (f"  INTERPOLATIONS: {interps}" if interps else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
