"""Onboarding checks (study 05 §1.13, §5.9): microphone privacy consent and an all-zero capture test.

Windows has no Accessibility permission; the microphone privacy switch is the one that matters. When desktop
apps are denied, capture often succeeds but delivers zeros, so both the registry and a 1 s capture are checked.
"""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass

from . import l10n

PRIVACY_URI = "ms-settings:privacy-microphone"
_CONSENT = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


@dataclass(frozen=True)
class MicrophoneCheck:
    ok: bool
    state: str                     # ok | denied | silent | missing | failed
    message: str
    device: str = ""
    loudest_dbfs: float = -120.0
    settings_uri: str | None = None


def consent() -> dict[str, str | None]:
    """Microphone consent values: system (HKLM), user (HKCU), desktop apps (HKCU NonPackaged): Allow | Deny | None."""
    out: dict[str, str | None] = {"system": None, "user": None, "desktop": None}
    if sys.platform != "win32":
        return out
    import winreg
    keys = (("system", winreg.HKEY_LOCAL_MACHINE, _CONSENT), ("user", winreg.HKEY_CURRENT_USER, _CONSENT),
            ("desktop", winreg.HKEY_CURRENT_USER, _CONSENT + r"\NonPackaged"))
    for name, hive, key in keys:
        try:
            with winreg.OpenKey(hive, key) as k:
                out[name] = winreg.QueryValueEx(k, "Value")[0]
        except OSError:
            pass
    return out


def denied_by_privacy() -> bool:
    return "Deny" in consent().values()


def check_microphone(seconds: float = 1.0, preferred: str | None = None) -> MicrophoneCheck:
    if denied_by_privacy():
        return MicrophoneCheck(False, "denied", l10n.tr("onboarding.micDenied"), settings_uri=PRIVACY_URI)
    from .audio import input_devices, test_capture
    try:
        if not input_devices():
            return MicrophoneCheck(False, "missing", l10n.tr("onboarding.noMic"))
        zero, loudest, device = test_capture(seconds, preferred)
    except Exception as e:  # noqa: BLE001 - PortAudio / device errors become a readable check result
        return MicrophoneCheck(False, "failed", f"{l10n.tr('error.microphoneUnavailable')} ({e})")
    if zero:
        return MicrophoneCheck(False, "silent", l10n.tr("onboarding.micSilent"), device, loudest, PRIVACY_URI)
    return MicrophoneCheck(True, "ok", l10n.tr("onboarding.micOk"), device, loudest)


def open_privacy_settings() -> None:
    if sys.platform == "win32":
        subprocess.Popen(["explorer.exe", PRIVACY_URI])


def try_it_hint(outcome_kind: str) -> str:
    """Hints shown after a try-it dictation (DictationOnboarding try-it step)."""
    if outcome_kind == "discarded":
        return l10n.tr("tryit.discarded")
    if outcome_kind in ("silent", "empty"):
        return l10n.tr("tryit.silent")
    if outcome_kind == "failed":
        return l10n.tr("tryit.failed")
    return l10n.tr("tryit.success")
