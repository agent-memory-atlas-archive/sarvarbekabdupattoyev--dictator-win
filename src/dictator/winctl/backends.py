"""Windows implementations of the fixed scripts (study 07 §5.6). In-process COM/WinRT/Win32, no PowerShell.

Choices:
- add_reminder: classic Outlook present -> an Outlook task (closest to Reminders: a list item that syncs to the
  user's mailbox and phone, with an optional reminder time). Otherwise a toast scheduled with WinRT
  `ScheduledToastNotification`: Windows itself holds and shows it, even when Dictator is closed, with no helper
  process and no Task Scheduler entry to clean up. Without Outlook a reminder needs `remind_at`; we never invent a
  silent local list.
- create_note: Markdown file in Documents\\Dictator Notes (OneNote has no API without a Microsoft sign-in).
- today_events: classic Outlook calendar, otherwise a clear message.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import gc
import os
import re
import sys
import traceback
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..contracts import ConfirmRequest, ConfirmResult
from . import l10n, toast
from .scripts import ScriptError

Confirm = Callable[[ConfirmRequest], Awaitable[ConfirmResult]]

NOTES_FOLDER = "Dictator Notes"
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


# ---------------------------------------------------------------------------
# helpers (pure; tested on every platform)
# ---------------------------------------------------------------------------

def sanitize_filename(title: str, limit: int = 120) -> str:
    """A safe file stem from a note title: no <>:"/\\|?* or control chars, no reserved names, no trailing dot/space."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = re.sub(r"\s+", " ", name).strip(". ")
    name = name[:limit].rstrip(". ")
    if not name:
        name = "Note"
    if name.split(".")[0].upper() in _RESERVED:
        name = f"_{name}"
    return name


def unique_path(folder: Path, stem: str, suffix: str = ".md") -> Path:
    candidate = folder / f"{stem}{suffix}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def documents_folder() -> Path:
    if sys.platform == "win32":
        try:
            from win32com.shell import shell, shellcon  # type: ignore[import-not-found]
            return Path(shell.SHGetKnownFolderPath(shellcon.FOLDERID_Documents, 0, None))
        except Exception:  # noqa: BLE001, S110
            pass
    return Path.home() / "Documents"


def write_note(folder: Path, title: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, sanitize_filename(title))
    resolved = path.resolve()
    if resolved.parent != folder.resolve():   # never outside the notes folder
        raise ScriptError("the note name isn't usable")
    with open(resolved, "x", encoding="utf-8", newline="\n") as f:
        f.write(f"# {title}\n\n{text}\n")
    return resolved


def outlook_installed() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Outlook.Application\CLSID"):
            return True
    except OSError:
        return False


def format_events(events: list[tuple[dt.datetime, str]]) -> str:
    if not events:
        return "no events today"
    return "\n".join(f"{start.strftime('%H:%M')}  {subject}" for start, subject in sorted(events))


# ---------------------------------------------------------------------------
# COM work on a worker thread
# ---------------------------------------------------------------------------

def _with_com(fn: Callable[[], Any]) -> Any:
    import pythoncom  # type: ignore[import-not-found]
    pythoncom.CoInitialize()
    try:
        return fn()
    except BaseException as e:
        # A failed COM call (e.g. no audio device) leaves interface pointers in the traceback's frames. Released
        # after CoUninitialize, whenever the error is collected (even at exit), they crash the process with an
        # access violation. Drop them while COM is still up; the error and its message stay as they are.
        err: BaseException | None = e
        while err is not None:
            traceback.clear_frames(err.__traceback__)
            err = err.__context__
        gc.collect()
        raise
    finally:
        pythoncom.CoUninitialize()


def _set_volume(level: int, dry_run: bool) -> str:
    from pycaw.pycaw import AudioUtilities  # type: ignore[import-not-found]
    speakers = AudioUtilities.GetSpeakers()
    if speakers is None:
        raise ScriptError("this PC has no audio output device")
    endpoint = speakers.EndpointVolume
    before = round(endpoint.GetMasterVolumeLevelScalar() * 100)
    if dry_run:
        return f"volume {level} (dry run: the device '{speakers.FriendlyName}' stays at {before})"
    endpoint.SetMasterVolumeLevelScalar(level / 100.0, None)
    if level > 0 and endpoint.GetMute():
        endpoint.SetMute(0, None)
    return f"volume {level}"


def _get_volume() -> int:
    from pycaw.pycaw import AudioUtilities  # type: ignore[import-not-found]
    return round(AudioUtilities.GetSpeakers().EndpointVolume.GetMasterVolumeLevelScalar() * 100)


def _outlook():
    import win32com.client  # type: ignore[import-not-found]
    return win32com.client.Dispatch("Outlook.Application")


def _outlook_task(title: str, notes: str, when: dt.datetime | None) -> str:
    app = _outlook()
    task = app.CreateItem(3)   # olTaskItem
    task.Subject = title
    if notes:
        task.Body = notes
    if when is not None:
        task.DueDate = when
        task.ReminderSet = True
        task.ReminderTime = when
    task.Save()
    return "added to Outlook tasks" + (f" with a reminder at {when:%Y-%m-%d %H:%M}" if when else "")


def _outlook_today() -> str:
    app = _outlook()
    ns = app.GetNamespace("MAPI")
    start = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
    folders = []
    try:
        folders.append(ns.GetDefaultFolder(9))   # olFolderCalendar
    except Exception:  # noqa: BLE001, S110
        pass
    for store in ns.Stores:                       # other accounts' calendars
        try:
            f = store.GetDefaultFolder(9)
            if all(f.EntryID != g.EntryID for g in folders):
                folders.append(f)
        except Exception:  # noqa: BLE001, S112
            continue
    events: list[tuple[dt.datetime, str]] = []
    for folder in folders:
        items = folder.Items
        items.IncludeRecurrences = True
        items.Sort("[Start]")
        restriction = (f"[Start] >= '{start:%m/%d/%Y %I:%M %p}' AND [Start] < '{end:%m/%d/%Y %I:%M %p}'")
        try:
            found = items.Restrict(restriction)
        except Exception:  # noqa: BLE001
            found = items
        for item in found:
            try:
                s = dt.datetime(*item.Start.timetuple()[:6])
            except Exception:  # noqa: BLE001, S112
                continue
            if s >= end:
                break
            if s >= start:
                events.append((s, str(item.Subject or "")))
    return format_events(events)


# ---------------------------------------------------------------------------
# backend
# ---------------------------------------------------------------------------

class WindowsScriptBackend:
    def __init__(self, confirm: Confirm | None = None, *, notes_folder: Path | None = None,
                 dry_run_volume: bool = False):
        self.confirm = confirm
        self.notes_folder = notes_folder
        self.dry_run_volume = dry_run_volume

    async def _control(self, app: str) -> None:
        """One-time "Dictator wants to control <app>" (Windows has no Apple-Events consent prompt)."""
        if self.confirm is None:
            return
        result = await self.confirm(ConfirmRequest(
            kind="automation", title=l10n.tr("automation.control", app=app), key=f"automation\x1f{app.lower()}",
            remote_ok=True))
        if result.answer != "approved":
            raise ScriptError(f"the user doesn't let Dictator control {app}")

    async def run(self, name: str, values: dict[str, Any]) -> str:
        if sys.platform != "win32":
            raise ScriptError("Windows scripts run only on Windows")
        if name == "show_notification":
            await asyncio.to_thread(toast.show, values["title"], values["text"])
            return "shown"
        if name == "set_volume":
            return await asyncio.to_thread(_with_com, lambda: _set_volume(values["level"], self.dry_run_volume))
        if name == "add_reminder":
            when = values.get("remind_at") or None
            if outlook_installed():
                await self._control("Outlook")
                return await asyncio.to_thread(_with_com, lambda: _outlook_task(values["title"], values["notes"], when))
            if when is None:
                raise ScriptError("this PC has no reminders app (classic Outlook isn't installed); give remind_at and "
                                  "Windows will show a notification then")
            body = values["notes"] or values["title"]
            title = values["title"] if values["notes"] else l10n.tr("reminder.toast_title")
            await asyncio.to_thread(toast.schedule, title, body, when)
            return f"added: Windows will show a notification at {when:%Y-%m-%d %H:%M}"
        if name == "create_note":
            folder = self.notes_folder or documents_folder() / NOTES_FOLDER
            path = await asyncio.to_thread(write_note, folder, values["title"], values["text"])
            return f"created {path}"
        if name == "today_events":
            if not outlook_installed():
                raise ScriptError("no calendar is connected on this PC: classic Outlook isn't installed. The user can "
                                  "connect a calendar through a plugin (for example Google Calendar or Microsoft 365)")
            await self._control("Outlook")
            return await asyncio.to_thread(_with_com, _outlook_today)
        if name == "open_link":
            await asyncio.to_thread(os.startfile, values["url"])   # ShellExecuteW "open"
            return "opened"
        raise ScriptError(f"unknown Windows script {name}")


def current_volume() -> int:
    """For manual checks and the settings page."""
    return _with_com(_get_volume)
