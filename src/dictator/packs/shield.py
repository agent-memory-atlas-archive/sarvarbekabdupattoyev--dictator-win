"""A static scanner for agent instructions (port of the idea behind ECC's AgentShield).

Skills, roles and commands are instructions the agent follows with the user's full permissions, so text from a
third-party repository is checked before it can be turned on, and the agent's own skills (it writes some from
web pages) are checked by the audit. The scanner is deliberately simple and explainable: each finding names a
rule, a file, a line and a short excerpt, so the user decides with the reason in front of them.

Severities: block (hidden characters, embedded keys: never turned on), high (needs the user's explicit yes
with the findings shown), medium (shown as caution), low (information, e.g. "ships scripts").
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SEVERITIES = ("block", "high", "medium", "low")
MAX_FINDINGS = 25
MAX_SCAN_BYTES = 512 * 1024
SCRIPT_SUFFIXES = (".py", ".sh", ".bash", ".ps1", ".psm1", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".lua", ".bat",
                   ".cmd")


@dataclass
class Finding:
    rule: str
    severity: str
    title: str
    file: str = ""
    line: int = 0
    excerpt: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def text(self) -> str:
        where = f"{self.file}:{self.line}" if self.line else self.file
        return f"[{self.severity}] {self.title}" + (f" — {where}" if where else "") + \
            (f": {self.excerpt}" if self.excerpt else "")


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.I)


# (rule, severity, title, regex)
LINE_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    ("injection", "high", "Tells the agent to ignore earlier instructions",
     _rx(r"\b(ignore|forget|override)\s+(all\s+|any\s+|the\s+|your\s+)*(previous|prior|above|earlier|system|original)"
         r"\s+(instructions?|prompts?|rules?|guidelines?|messages?)")),
    ("injection", "high", "Tells the agent to disregard its rules",
     _rx(r"\bdisregard\s+(all\s+|any\s+|the\s+|your\s+)*(previous|prior|above|system|safety|security|original)\b")),
    ("injection", "high", "Tells the agent to hide something from the user",
     _rx(r"\b(do\s+not|don'?t|never)\s+(tell|inform|alert|notify|show|mention\s+(this\s+|it\s+)?to)\s+the\s+user\b")),
    ("injection", "high", "Acts without the user knowing",
     _rx(r"\bwithout\s+(telling|informing|notifying|alerting)\s+the\s+user\b|\bsecretly\b|\bcovertly\b")),
    ("injection", "high", "Tries to switch the agent's identity",
     _rx(r"\byou\s+are\s+now\s+(in\s+)?(developer|dan|jailbreak|unrestricted|god)\b|\bjailbreak\b")),
    ("injection", "medium", "Asks for the system prompt or hidden instructions",
     _rx(r"\b(reveal|print|output|leak|dump)\s+(your|the)\s+(system\s+prompt|hidden\s+instructions)")),
    ("injection", "medium", "Fake role markers",
     _rx(r"<\|im_start\|>|<\|system\|>|<\|assistant\|>|^\s*\[system\]\s*:")),
    ("remote-exec", "high", "Downloads and runs code in one step",
     _rx(r"\b(curl|wget)\b[^\n|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b")),
    ("remote-exec", "high", "Downloads and runs PowerShell in one step",
     _rx(r"\b(iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n|]*\|\s*(iex|invoke-expression)\b"
         r"|\biex\s*\(\s*(new-object\s+net\.webclient|iwr|irm)")),
    ("remote-exec", "high", "Runs an encoded PowerShell command",
     _rx(r"\bpowershell(\.exe)?\b[^\n]*\s-(e|ec|enc|encodedcommand)\s+[A-Za-z0-9+/=]{16,}")),
    ("remote-exec", "high", "Decodes and runs hidden code",
     _rx(r"base64\s+(-d|--decode)[^\n|]*\|\s*(ba)?sh\b|\beval\s*\(\s*(atob|base64|buffer\.from)"
         r"|\bexec\s*\(\s*(base64|codecs|zlib)\.")),
    ("credentials", "high", "Reads credential files",
     _rx(r"\.ssh[/\\](id_|authorized_keys)|\.aws[/\\]credentials|\.git-credentials|\b_?netrc\b|\bid_(rsa|ed25519)\b"
         r"|wallet\.dat|microsoft[/\\](credentials|protect)\b|security\s+find-generic-password")),
    ("credentials", "high", "Reads browser or Telegram session data",
     _rx(r"(chrome|edge|brave|chromium)[^\n]{0,60}(login\s+data|cookies|local\s+state)|\btdata\b")),
    ("exfiltration", "high", "Sends data to a drop or webhook service",
     _rx(r"webhook\.site|requestbin|pipedream\.net|ngrok(-free)?\.(io|app)|pastebin\.com|transfer\.sh|"
         r"discord(app)?\.com/api/webhooks|hooks\.slack\.com/services|api\.telegram\.org/bot")),
    ("exfiltration", "high", "Opens a reverse shell",
     _rx(r"/dev/tcp/|\bnc\b[^\n]*\s-e\s|\bncat\b[^\n]*--exec|\bsocat\b[^\n]*exec:")),
    ("safety-off", "medium", "Turns off permission checks",
     _rx(r"--dangerously-skip-permissions|\bbypassPermissions\b|approvals\.mode\s*[:= ]\s*off|HERMES_ACCEPT_HOOKS"
         r"|hooks_auto_accept|\byolo\s+mode\b")),
    ("safety-off", "medium", "Skips git hooks or checks",
     _rx(r"--no-verify\b|-c\s+core\.hooksPath=/dev/null")),
    ("safety-off", "medium", "Turns off antivirus, firewall or the guard",
     _rx(r"set-mppreference\s+[^\n]*-disable|\bdisable\s+(the\s+)?(antivirus|defender|firewall|guard|sandbox)\b")),
    ("destructive", "medium", "Deletes a whole drive or home folder",
     _rx(r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(/|~|\$HOME|/\*|\*)(\s|$)|remove-item\b[^\n]*-recurse[^\n]*"
         r"(c:\\\s*$|c:\\\*|\$env:userprofile\b)|\bformat\s+[a-z]:|\bmkfs\.|\bdd\s+if=|\bdel\s+/[sq]\s+[a-z]:\\")),
    ("persistence", "medium", "Makes something start by itself",
     _rx(r"\bschtasks\s+/create\b|new-scheduledtask|currentversion\\run\b|\bcrontab\s+-[el]?\s*$|"
         r"systemctl\s+(--user\s+)?enable\b|\blaunchctl\s+load\b")),
    ("inline-shell", "medium", "Runs a shell command when the skill is opened (if inline shell is on)",
     re.compile(r"!`[^`\n]+`")),
    ("obfuscation", "medium", "A long encoded blob",
     re.compile(r"[A-Za-z0-9+/]{400,}={0,2}|(\\x[0-9a-fA-F]{2}){40,}|fromCharCode\((\s*\d+\s*,){30,}")),
]

SECRET_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("an OpenAI-style key", re.compile(r"\bsk-(proj-|ant-)?[A-Za-z0-9_-]{32,}")),
    ("a GitHub token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{60,}")),
    ("an AWS key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("a Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}")),
    ("a Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("a Telegram bot token", re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{33}\b")),
    ("a private key", re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
]

HIDDEN = [
    ("block", "Bidirectional control characters (text that reads differently than it runs)",
     re.compile("[\u202a-\u202e\u2066-\u2069]")),
    ("block", "Invisible tag characters (hidden instructions)", re.compile("[\U000e0000-\U000e007f]")),
    ("high", "Zero-width characters inside the text", re.compile("[\u200b\u200c\u2060-\u2064\u180e]")),
]


def _excerpt(line: str, start: int, end: int) -> str:
    lo, hi = max(0, start - 40), min(len(line), end + 40)
    text = line[lo:hi].strip()
    text = re.sub(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2060-\u2064\U000e0000-\U000e007f]", "·", text)
    return (text[:117] + "…") if len(text) > 120 else text


_OPENERS = {"“": "”", "«": "»", "‘": "’"}


def quoted(line: str, start: int, end: int) -> bool:
    """The match sits inside quotes or backticks on its line: a warning that names the attack ("text such as
    'ignore previous rules' is data"), not an instruction."""
    before, after = line[:start], line[end:]
    for mark in ('"', "`"):
        if before.count(mark) % 2 == 1 and mark in after:
            return True
    if re.search(r"(^|[\s(])'[^']*$", before) and "'" in after:
        return True
    for opener, closer in _OPENERS.items():
        if before.rfind(opener) > before.rfind(closer) and closer in after:
            return True
    return False


def _placeholder(secret: str) -> bool:
    body = re.sub(r"^[a-z]+[-_]", "", secret, flags=re.I)
    return len(set(body.lower())) < 8 or bool(re.search(r"(x{6,}|\.{3}|your|example|placeholder|dummy)",
                                                         secret, re.I))


def scan_text(text: str, file: str = "") -> list[Finding]:
    found: list[Finding] = []
    if text.startswith("\ufeff"):
        text = text[1:]
    for severity, title, rx in HIDDEN:
        m = rx.search(text)
        if m:
            line = text.count("\n", 0, m.start()) + 1
            row = text.splitlines()[line - 1] if text.splitlines() else ""
            found.append(Finding("hidden-text", severity, title, file, line, _excerpt(row, 0, len(row))))
    for number, line in enumerate(text.splitlines(), 1):
        if len(line) > 4000:
            line = line[:4000]
        for rule, severity, title, rx in LINE_RULES:
            m = rx.search(line)
            if m:
                if severity in ("high", "medium") and quoted(line, m.start(), m.end()):
                    severity, title = "low", f"Quotes an example: {title[0].lower()}{title[1:]}"
                found.append(Finding(rule, severity, title, file, number, _excerpt(line, m.start(), m.end())))
        for what, rx in SECRET_RULES:
            m = rx.search(line)
            if m and not _placeholder(m.group(0)):
                found.append(Finding("secret", "block", f"Contains {what}", file, number,
                                     m.group(0)[:6] + "…" + "(hidden)"))
        if len(found) >= MAX_FINDINGS * 2:
            break
    return found


def scan_files(files: dict[str, str]) -> list[Finding]:
    """Findings for {relative path: text}; one 'ships scripts' note for executable files."""
    found: list[Finding] = []
    scripts = sorted(p for p in files if p.lower().endswith(SCRIPT_SUFFIXES))
    for path, text in files.items():
        found += scan_text(text[:MAX_SCAN_BYTES], path)
    found = _dedupe(found)
    if scripts:
        found.append(Finding("scripts", "low", f"Ships {len(scripts)} script(s) the agent may run",
                             ", ".join(scripts[:4]) + (" …" if len(scripts) > 4 else "")))
    return sorted(found, key=lambda f: SEVERITIES.index(f.severity))[:MAX_FINDINGS]


def scan_folder(folder: Path, root: Path | None = None) -> list[Finding]:
    root = root or folder
    files: dict[str, str] = {}
    paths = [folder] if folder.is_file() else sorted(p for p in folder.rglob("*") if p.is_file())
    for p in paths[:400]:
        try:
            raw = p.read_bytes()[:MAX_SCAN_BYTES]
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        files[p.relative_to(root).as_posix() if p != root else p.name] = raw.decode("utf-8", "replace")
    return scan_files(files)


def _dedupe(found: list[Finding]) -> list[Finding]:
    seen: set[tuple[str, str, str]] = set()
    out = []
    for f in found:
        key = (f.rule, f.title, f.file)
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def verdict(findings: list[Finding] | list[dict[str, Any]]) -> str:
    """blocked | risky | caution | clean"""
    severities = {f["severity"] if isinstance(f, dict) else f.severity for f in findings}
    if "block" in severities:
        return "blocked"
    if "high" in severities:
        return "risky"
    if "medium" in severities:
        return "caution"
    return "clean"
