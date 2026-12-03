"""The Windows driver of desktop control: UI Automation through the `uiautomation` package (study 07 §5.7 table).

Everything runs on one dedicated COM thread (UIA elements are tied to the apartment that created them).
Snapshots fetch the whole ControlView subtree in one cross-process call (CacheRequest + BuildUpdatedCache), so a
snapshot of a normal window takes tens of milliseconds.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import os
import re
import secrets
import tempfile
import time
from collections import OrderedDict
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .desktop import DesktopError, Parsed, Target
from .winutil import process_elevated, process_path

VERSION = "1.0"
MAX_SNAPSHOTS = 6
SCREENSHOT_DIR = "Dictator-screenshots"
_ELEMENT_GONE = -2147220991   # UIA_E_ELEMENTNOTAVAILABLE

# ControlType ids we look for by number
CT_MENUBAR, CT_MENU, CT_COMBOBOX, CT_WINDOW = 50010, 50009, 50003, 50032

_SKIP_CLASSES = {"Progman", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "WorkerW"}


def _short(text: Any, limit: int = 160) -> str:
    s = "" if text is None else str(text)
    s = s.replace("\r", " ").replace("\n", " ⏎ ")
    return s if len(s) <= limit else s[:limit] + "…"


class UIADriver:
    def __init__(self, *, screenshot_dir: Path | None = None):
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="winctl-uia",
                                                               initializer=self._init_thread)
        self._snapshots: OrderedDict[str, dict[int, Any]] = OrderedDict()
        self._descriptions: dict[str, str] = {}
        self.screenshot_dir = screenshot_dir or Path(tempfile.gettempdir()) / SCREENSHOT_DIR

    # ------------------------------------------------------------------ thread
    def _init_thread(self) -> None:
        import uiautomation as auto
        self._com = auto.UIAutomationInitializerInThread(debug=False)

    async def submit(self, fn: Callable[[], Any]) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ windows
    @staticmethod
    def _cloaked(hwnd: int) -> bool:
        value = wintypes.DWORD()
        try:
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(value),
                                                       ctypes.sizeof(value))
        except Exception:  # noqa: BLE001
            return False
        return bool(value.value)

    def _app_name(self, path: str) -> str:
        if not path:
            return "unknown"
        if path in self._descriptions:
            return self._descriptions[path]
        name = os.path.splitext(os.path.basename(path))[0]
        try:
            import win32api  # type: ignore[import-not-found]
            lang, cp = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
            desc = win32api.GetFileVersionInfo(path, rf"\StringFileInfo\{lang:04x}{cp:04x}\FileDescription")
            if desc and len(desc) <= 60:
                name = desc.strip()
        except Exception:  # noqa: BLE001, S110
            pass
        self._descriptions[path] = name
        return name

    def windows(self) -> list[dict[str, Any]]:
        import win32con  # type: ignore[import-not-found]
        import win32gui  # type: ignore[import-not-found]
        import win32process  # type: ignore[import-not-found]
        found: list[dict[str, Any]] = []

        def visit(hwnd: int, _: Any) -> bool:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                return True
            title = win32gui.GetWindowText(hwnd)
            cls = win32gui.GetClassName(hwnd)
            if not title or cls in _SKIP_CLASSES or self._cloaked(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if cls == "ApplicationFrameWindow":   # packaged app: the real process owns the CoreWindow child
                children: list[int] = []
                win32gui.EnumChildWindows(hwnd, lambda h, acc: acc.append(h) or True, children)
                for child in children:
                    _, child_pid = win32process.GetWindowThreadProcessId(child)
                    if child_pid != pid:
                        pid = child_pid
                        break
            path = process_path(pid)
            rect = win32gui.GetWindowRect(hwnd)
            found.append({"hwnd": hwnd, "title": title, "pid": pid, "exe": os.path.basename(path).lower() or "?",
                          "app": self._app_name(path), "class": cls,
                          "rect": [rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]],
                          "minimized": bool(win32gui.IsIconic(hwnd))})
            return True

        win32gui.EnumWindows(visit, None)
        return found

    def running(self, exe: str) -> bool:
        import win32process  # type: ignore[import-not-found]
        exe = exe.lower()
        for pid in win32process.EnumProcesses():
            if os.path.basename(process_path(pid)).lower() == exe:
                return True
        return False

    def _match(self, app: str) -> list[dict[str, Any]]:
        key = app.strip().lower()
        if not key:
            raise DesktopError("--app needs a name")
        wins = self.windows()
        stem = key.removesuffix(".exe")
        exact = [w for w in wins if w["exe"] in (key, stem + ".exe") or w["app"].lower() == key]
        return exact or [w for w in wins if key in w["title"].lower()]

    def _window_by_handle(self, raw: str) -> dict[str, Any]:
        try:
            hwnd = int(raw, 0)
        except ValueError:
            raise DesktopError("--window takes a window handle from list-windows") from None
        for w in self.windows():
            if w["hwnd"] == hwnd:
                return w
        raise DesktopError(f"no visible window {raw}; run list-windows", retry="safe")

    def _foreground(self) -> dict[str, Any]:
        import win32gui  # type: ignore[import-not-found]
        fg = win32gui.GetForegroundWindow()
        for w in self.windows():
            if w["hwnd"] == fg:
                return w
        raise DesktopError("no app window is in front; pass --app", retry="safe")

    def _target_windows(self, parsed: Parsed, *, required: bool = True) -> list[dict[str, Any]]:
        if parsed.get("window"):
            return [self._window_by_handle(str(parsed.get("window")))]
        if parsed.get("app"):
            wins = self._match(str(parsed.get("app")))
            if not wins:
                raise DesktopError(f"no open window of {parsed.get('app')}; launch it or run list-apps", retry="safe")
            return wins
        if required:
            return [self._foreground()]
        return []

    @staticmethod
    def _target_of(wins: list[dict[str, Any]]) -> Target:
        first = wins[0]
        pids = sorted({w["pid"] for w in wins})
        elevated: bool | None = False
        for pid in pids:
            e = process_elevated(pid)
            if e is None or e:
                elevated = e
                break
        return Target(app=first["app"], exe=first["exe"], pids=pids, elevated=elevated, title=first["title"])

    # ------------------------------------------------------------------ refs
    def _element(self, ref: str) -> Any:
        m = re.fullmatch(r"@(s[a-z0-9]{6,12}):e(\d{1,6})", ref)
        if not m:
            raise DesktopError(f"{ref} isn't a ref; refs look like @s1a2b3c4:e12")
        snap = self._snapshots.get(m[1])
        if snap is None:
            raise DesktopError(f"{ref} belongs to an old snapshot; take a new snapshot", retry="safe")
        el = snap.get(int(m[2]))
        if el is None:
            raise DesktopError(f"{ref} isn't in that snapshot", retry="safe")
        return el

    def _control(self, ref: str):
        import uiautomation as auto
        return auto.Control.CreateControlFromElement(self._element(ref))

    def _new_snapshot(self) -> tuple[str, dict[int, Any]]:
        sid = "s" + secrets.token_hex(4)
        table: dict[int, Any] = {}
        self._snapshots[sid] = table
        while len(self._snapshots) > MAX_SNAPSHOTS:
            self._snapshots.popitem(last=False)
        return sid, table

    # ------------------------------------------------------------------ target
    def target(self, command: str, parsed: Parsed) -> Target | None:
        if command in ("list-apps", "list-windows", "list-displays", "status", "permissions", "version",
                       "clipboard-get", "clipboard-set", "clipboard-clear", "launch", "list-notifications",
                       "dismiss-notification", "dismiss-all-notifications", "notification-action"):
            return None
        if command == "open-system-surface":
            return Target(app="Taskbar", exe="explorer.exe", pids=[], elevated=False)
        if command == "wait" and not parsed.get("app") and not parsed.get("window"):
            return None
        refs = parsed.refs
        if refs or parsed.get("root"):
            ctl = self._wrap(lambda: self._control(refs[0] if refs else str(parsed.get("root"))))
            pid = self._wrap(lambda: ctl.ProcessId)
            path = process_path(pid)
            return Target(app=self._app_name(path), exe=os.path.basename(path).lower() or "?", pids=[pid],
                          elevated=process_elevated(pid))
        if command in ("list-surfaces", "find") and not (parsed.get("app") or parsed.get("window")):
            raise DesktopError(f"{command} needs --app or --window")
        return self._target_of(self._target_windows(parsed))

    # ------------------------------------------------------------------ run
    def run(self, command: str, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        handler = getattr(self, "_cmd_" + command.replace("-", "_"), None)
        if handler is None:
            raise DesktopError(f"{command} isn't available on Windows")
        return self._wrap(lambda: handler(parsed, stdin))

    @staticmethod
    def _wrap(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except DesktopError:
            raise
        except Exception as e:  # noqa: BLE001 - COMError and friends
            hresult = getattr(e, "hresult", None) or (e.args[0] if e.args and isinstance(e.args[0], int) else None)
            if hresult == _ELEMENT_GONE:
                raise DesktopError("that element is gone; take a new snapshot", retry="safe") from None
            raise DesktopError(f"UI Automation failed: {_short(e, 300)}") from None

    # --- observation ---------------------------------------------------
    def _cmd_list_apps(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        apps: dict[str, dict[str, Any]] = {}
        for w in self.windows():
            entry = apps.setdefault(w["exe"], {"app": w["app"], "exe": w["exe"], "pids": [], "windows": 0,
                                               "titles": []})
            entry["windows"] += 1
            if w["pid"] not in entry["pids"]:
                entry["pids"].append(w["pid"])
            if len(entry["titles"]) < 3:
                entry["titles"].append(_short(w["title"], 80))
        for entry in apps.values():
            elevated = [process_elevated(p) for p in entry["pids"]]
            entry["elevated"] = any(e is None or e for e in elevated)
        return {"apps": list(apps.values())}

    def _cmd_list_windows(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        wins = self._match(str(parsed.get("app"))) if parsed.get("app") else self.windows()
        return {"windows": [{**w, "hwnd": hex(w["hwnd"]), "title": _short(w["title"], 120)} for w in wins]}

    def _cmd_list_displays(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32api  # type: ignore[import-not-found]
        out = []
        for handle, _, rect in win32api.EnumDisplayMonitors():
            info = win32api.GetMonitorInfo(handle)
            dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
            try:
                ctypes.windll.shcore.GetDpiForMonitor(wintypes.HMONITOR(int(handle)), 0, ctypes.byref(dpi_x),
                                                      ctypes.byref(dpi_y))
            except Exception:  # noqa: BLE001
                dpi_x.value = 96
            out.append({"device": info.get("Device"), "primary": bool(info.get("Flags", 0) & 1),
                        "rect": [rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]],
                        "work_area": list(info.get("Work", ())), "scale": round(dpi_x.value / 96, 2)})
        return {"displays": out}

    def _cmd_status(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        from .winutil import is_elevated, secure_desktop_active, session_locked
        return {"platform": "windows", "backend": "UI Automation", "version": VERSION,
                "dictator_elevated": is_elevated(), "secure_desktop": secure_desktop_active(), "pc_locked": session_locked(),
                "physical_mouse": False}

    def _cmd_permissions(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return {"accessibility": "granted (Windows needs no permission for UI Automation)",
                "elevated_apps": "refused: Dictator never elevates",
                "secure_surfaces": "refused: UAC, sign-in and credential prompts"}

    def _cmd_version(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        return {"name": "dictator-winctl", "version": VERSION, "uiautomation": auto.VERSION}

    def _cache_request(self):
        import uiautomation as auto
        ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
        cr = ia.CreateCacheRequest()
        for name in _CACHED_NAMES:
            cr.AddProperty(_P[name])
        cr.TreeScope = 7          # Element | Children | Descendants
        cr.TreeFilter = ia.ControlViewCondition
        cr.AutomationElementMode = 1   # Full: cached elements stay usable for patterns
        return cr

    def _roots(self, parsed: Parsed) -> list[tuple[Any, dict[str, Any] | None]]:
        import uiautomation as auto
        ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
        if parsed.get("root"):
            return [(self._element(str(parsed.get("root"))), None)]
        surface = str(parsed.get("surface") or "window")
        if surface not in ("window", "menubar", "menu"):
            raise DesktopError("--surface must be window, menubar or menu")
        wins = self._target_windows(parsed)
        if surface == "menu":
            pids = {w["pid"] for w in wins}
            root = ia.GetRootElement()
            cond = ia.CreateOrCondition(ia.CreatePropertyCondition(_P["ControlType"], CT_MENU),
                                        ia.CreatePropertyCondition(_P["ClassName"], "#32768"))
            found = root.FindAll(2, cond)   # children of the desktop
            menus = [found.GetElement(i) for i in range(found.Length)]
            menus = [m for m in menus if m.CurrentProcessId in pids] or menus
            if not menus:
                raise DesktopError("no menu is open; expand or click a menu first", retry="safe")
            return [(m, None) for m in menus]
        roots = [(ia.ElementFromHandle(w["hwnd"]), w) for w in wins]
        if surface == "menubar":
            bars = []
            for el, w in roots:
                found = el.FindAll(4, ia.CreatePropertyCondition(_P["ControlType"], CT_MENUBAR))
                items = [found.GetElement(i) for i in range(found.Length)]
                items = [b for b in items if (b.CurrentAutomationId or "") != "SystemMenuBar"] or items
                bars.extend((b, w) for b in items[:1])
            if not bars:
                raise DesktopError("this app has no classic menu bar; use snapshot -i and its toolbar/menu buttons")
            return bars
        return roots

    def _cmd_snapshot(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        interactive = bool(parsed.get("interactive"))
        compact = bool(parsed.get("compact"))
        max_depth = parsed.int("max_depth", 12, 1, 40)
        limit = parsed.int("limit", 400, 1, 3000)
        sid, table = self._new_snapshot()
        lines: list[str] = []
        count = 0
        truncated = False
        cr = self._cache_request()
        windows_out = []
        for root, win in self._roots(parsed):
            if win:
                windows_out.append({"hwnd": hex(win["hwnd"]), "title": _short(win["title"], 120), "app": win["app"],
                                    "pid": win["pid"]})
                lines.append(f"window \"{_short(win['title'], 120)}\" app={win['app']} hwnd={hex(win['hwnd'])}")
            cached = root.BuildUpdatedCache(cr)
            stack: list[tuple[Any, int]] = [(cached, 0)]
            while stack:
                el, depth = stack.pop()
                info = _info(el)
                shown = not interactive or info["interactive"]
                if shown:
                    if count >= limit:
                        truncated = True
                        break
                    count += 1
                    table[count] = el
                    lines.append("  " * depth + _line(f"@{sid}:e{count}", info, compact))
                if depth + 1 < max_depth:
                    kids = _children(el)
                    for kid in reversed(kids):
                        stack.append((kid, depth + 1 if shown or not interactive else depth))
            if truncated:
                break
        tree = "\n".join(lines)
        return {"snapshot": sid, "windows": windows_out, "elements": count, "truncated": truncated, "tree": tree}

    def _cmd_find(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        name = str(parsed.get("name") or "").lower()
        role = str(parsed.get("role") or "").lower().removesuffix("control")
        aid = str(parsed.get("id") or "")
        text = str(parsed.get("text") or "").lower()
        if not (name or role or aid or text):
            raise DesktopError("find needs --name, --role, --id or --text")
        limit = 1 if parsed.get("first") else parsed.int("limit", 50, 1, 500)
        sid, table = self._new_snapshot()
        cr = self._cache_request()
        matches = []
        for root, _ in self._roots(parsed):
            stack = [root.BuildUpdatedCache(cr)]
            while stack and len(matches) < limit:
                el = stack.pop()
                info = _info(el)
                if ((not name or name in info["name"].lower()) and (not role or info["role"].lower() == role)
                        and (not aid or info["automation_id"] == aid)
                        and (not text or text in (info["name"] + " " + info.get("value", "")).lower())):
                    n = len(table) + 1
                    table[n] = el
                    matches.append({"ref": f"@{sid}:e{n}", "role": info["role"], "name": _short(info["name"], 120),
                                    **({"value": _short(info["value"], 120)} if info.get("value") else {}),
                                    "states": info["states"], "rect": info["rect"]})
                stack.extend(reversed(_children(el)))
        return {"snapshot": sid, "matches": matches}

    def _props(self, ctl) -> dict[str, Any]:
        import uiautomation as auto
        rect = ctl.BoundingRectangle
        out: dict[str, Any] = {
            "name": ctl.Name, "role": ctl.ControlTypeName.removesuffix("Control"), "automation_id": ctl.AutomationId,
            "class": ctl.ClassName, "enabled": ctl.IsEnabled, "focused": ctl.HasKeyboardFocus,
            "offscreen": ctl.IsOffscreen, "rect": [rect.left, rect.top, rect.width(), rect.height()],
        }
        value = ctl.GetPattern(auto.PatternId.ValuePattern)
        if value is not None:
            out["value"] = "[hidden]" if ctl.IsPassword else _short(value.Value, 2000)
            out["readonly"] = value.IsReadOnly
        toggle = ctl.GetPattern(auto.PatternId.TogglePattern)
        if toggle is not None:
            out["checked"] = {0: False, 1: True}.get(toggle.ToggleState, "mixed")
        ec = ctl.GetPattern(auto.PatternId.ExpandCollapsePattern)
        if ec is not None:
            out["expanded"] = ec.ExpandCollapseState in (1, 2)
        sel = ctl.GetPattern(auto.PatternId.SelectionItemPattern)
        if sel is not None:
            out["selected"] = bool(sel.IsSelected)
        rng = ctl.GetPattern(auto.PatternId.RangeValuePattern)
        if rng is not None:
            out["range"] = {"value": rng.Value, "min": rng.Minimum, "max": rng.Maximum}
        return out

    def _cmd_get(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        ref = self._one_ref(parsed)
        props = self._props(self._control(ref))
        wanted = [p for p in parsed.positional if not p.startswith("@")]
        return {k: props.get(k) for k in wanted} if wanted else props

    def _cmd_is(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        ref = self._one_ref(parsed)
        states = [p for p in parsed.positional if not p.startswith("@")]
        if len(states) != 1:
            raise DesktopError("is takes a ref and one state: enabled, visible, focused, checked, selected, expanded, "
                               "offscreen")
        p = self._props(self._control(ref))
        state = states[0]
        value = {"enabled": p["enabled"], "visible": not p["offscreen"], "offscreen": p["offscreen"],
                 "focused": p["focused"], "checked": p.get("checked") is True, "selected": p.get("selected") is True,
                 "expanded": p.get("expanded") is True}.get(state)
        if value is None:
            raise DesktopError(f"unknown state {state}")
        return {"ref": ref, "state": state, "value": value}

    def _cmd_list_surfaces(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
        out = []
        for w in self._target_windows(parsed):
            el = ia.ElementFromHandle(w["hwnd"])
            bars = el.FindAll(4, ia.CreatePropertyCondition(_P["ControlType"], CT_MENUBAR))
            has_bar = any((bars.GetElement(i).CurrentAutomationId or "") != "SystemMenuBar"
                          for i in range(bars.Length))
            out.append({"hwnd": hex(w["hwnd"]), "title": _short(w["title"], 120), "surfaces":
                        ["window"] + (["menubar"] if has_bar else [])})
        try:
            self._roots(Parsed(flags={**parsed.flags, "surface": "menu"}))
            menu_open = True
        except DesktopError:
            menu_open = False
        return {"windows": out, "menu_open": menu_open}

    def _cmd_wait(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        if parsed.positional and not (parsed.get("app") or parsed.get("window")):
            try:
                ms = int(parsed.positional[0])
            except ValueError:
                raise DesktopError("wait takes milliseconds, or --app with --name/--role") from None
            if not 0 <= ms <= 30_000:
                raise DesktopError("wait is at most 30000 ms")
            time.sleep(ms / 1000)
            return {"waited_ms": ms}
        timeout = parsed.int("timeout", 10_000, 0, 30_000) / 1000
        gone = bool(parsed.get("gone"))
        deadline = time.monotonic() + timeout
        probe = Parsed(flags={k: v for k, v in parsed.flags.items() if k in ("app", "window", "name", "role", "id",
                                                                               "text")} | {"first": True})
        while True:
            try:
                if probe.get("name") or probe.get("role") or probe.get("id") or probe.get("text"):
                    found = bool(self._cmd_find(probe, None)["matches"])
                else:
                    found = bool(self._target_windows(probe))
            except DesktopError:
                found = False
            if found != gone:
                return {"met": True, "waited_ms": int((timeout - max(0.0, deadline - time.monotonic())) * 1000)}
            if time.monotonic() >= deadline:
                raise DesktopError("the condition wasn't met in time", retry="safe")
            time.sleep(0.25)

    def _cmd_screenshot(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        from .capture import capture_window
        if parsed.refs:
            hwnd = self._control(parsed.refs[0]).GetTopLevelControl().NativeWindowHandle
            title = ""
        else:
            win = self._target_windows(parsed)[0]
            hwnd, title = win["hwnd"], win["title"]
        width, height, png = capture_window(hwnd)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"window-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.png"
        path.write_bytes(png)
        return {"path": str(path), "width": width, "height": height, "bytes": len(png), "title": _short(title, 120),
                "note": "Saved on the PC. In docker mode copy it with mcp__macmcp__get_mac_file."}

    # --- interaction ---------------------------------------------------
    def _one_ref(self, parsed: Parsed) -> str:
        if not parsed.refs:
            raise DesktopError("pass a ref from the latest snapshot, e.g. @s1a2b3c4:e12")
        return parsed.refs[0]

    def _text_arg(self, parsed: Parsed, stdin: str | None) -> str:
        if stdin is not None:
            return stdin
        words = [p for p in parsed.positional if not p.startswith("@")]
        if parsed.get("text") is not None:
            return str(parsed.get("text"))
        return " ".join(words)

    def _cmd_click(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        ctl = self._control(ref)
        if not ctl.IsEnabled:
            raise DesktopError("that element is disabled", retry="safe")
        for pattern_id, act, how in (
                (auto.PatternId.InvokePattern, lambda p: p.Invoke(), "invoke"),
                (auto.PatternId.LegacyIAccessiblePattern, lambda p: p.DoDefaultAction(), "default-action"),
                (auto.PatternId.SelectionItemPattern, lambda p: p.Select(), "select"),
                (auto.PatternId.TogglePattern, lambda p: p.Toggle(), "toggle"),
                (auto.PatternId.ExpandCollapsePattern,
                 lambda p: p.Collapse() if p.ExpandCollapseState in (1, 2) else p.Expand(), "expand-collapse")):
            pattern = ctl.GetPattern(pattern_id)
            if pattern is None:
                continue
            if how == "default-action" and not (pattern.DefaultAction or ""):
                continue
            act(pattern)
            return {"ref": ref, "clicked": True, "via": how}
        raise DesktopError("that element has no click action in UI Automation (the physical mouse stays off); try "
                           "focus and press enter")

    def _cmd_right_click(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        ref = self._one_ref(parsed)
        ctl = self._control(ref)
        self._front(ctl.GetTopLevelControl().NativeWindowHandle)
        ctl.SetFocus()
        send_chord("shift+f10")
        return {"ref": ref, "menu": "requested", "input": "keyboard",
                "next": "snapshot --surface menu to see the context menu"}

    def _cmd_focus(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        ref = self._one_ref(parsed)
        self._control(ref).SetFocus()
        return {"ref": ref, "focused": True}

    def _cmd_set_value(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        ctl = self._control(ref)
        text = self._text_arg(parsed, stdin)
        value = ctl.GetPattern(auto.PatternId.ValuePattern)
        if value is not None and not value.IsReadOnly:
            value.SetValue(text)
            return {"ref": ref, "set": True, "chars": len(text)}
        rng = ctl.GetPattern(auto.PatternId.RangeValuePattern)
        if rng is not None and not rng.IsReadOnly:
            try:
                rng.SetValue(float(text))
            except ValueError:
                raise DesktopError("this element takes a number") from None
            return {"ref": ref, "set": True, "value": float(text)}
        raise DesktopError("that element has no editable value; use type")

    def _cmd_clear(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._cmd_set_value(parsed, "")

    def _cmd_type(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        ctl = self._control(ref)
        text = self._text_arg(parsed, stdin)
        value = ctl.GetPattern(auto.PatternId.ValuePattern)
        if value is not None and not value.IsReadOnly and not ctl.IsPassword:
            value.SetValue((value.Value or "") + text)
            return {"ref": ref, "typed": len(text), "via": "value"}
        self._front(ctl.GetTopLevelControl().NativeWindowHandle)
        ctl.SetFocus()
        send_text(text)
        return {"ref": ref, "typed": len(text), "via": "keyboard", "input": "keyboard"}

    def _cmd_select(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        ctl = self._control(ref)
        item_name = " ".join(p for p in parsed.positional if not p.startswith("@"))
        if item_name:
            ec = ctl.GetPattern(auto.PatternId.ExpandCollapsePattern)
            if ec is not None:
                ec.Expand()
                time.sleep(0.2)
            item = ctl.Control(searchDepth=4, Name=item_name)
            if not item.Exists(1, 0.1):
                raise DesktopError(f"no item named {item_name} in that list", retry="safe")
            sel = item.GetPattern(auto.PatternId.SelectionItemPattern)
            if sel is None:
                raise DesktopError("that item can't be selected")
            sel.Select()
            if ec is not None and ec.ExpandCollapseState in (1, 2):
                ec.Collapse()
            return {"ref": ref, "selected": item_name}
        sel = ctl.GetPattern(auto.PatternId.SelectionItemPattern)
        if sel is None:
            raise DesktopError("that element can't be selected; pass the item name for a list or combo box")
        sel.Select()
        return {"ref": ref, "selected": True}

    def _toggle_to(self, parsed: Parsed, want: bool | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        toggle = self._control(ref).GetPattern(auto.PatternId.TogglePattern)
        if toggle is None:
            raise DesktopError("that element isn't a checkbox or toggle")
        if want is None:
            toggle.Toggle()
        else:
            for _ in range(3):
                if toggle.ToggleState == (1 if want else 0):
                    break
                toggle.Toggle()
        return {"ref": ref, "checked": {0: False, 1: True}.get(toggle.ToggleState, "mixed")}

    def _cmd_toggle(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._toggle_to(parsed, None)

    def _cmd_check(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._toggle_to(parsed, True)

    def _cmd_uncheck(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._toggle_to(parsed, False)

    def _expand(self, parsed: Parsed, expand: bool) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        ec = self._control(ref).GetPattern(auto.PatternId.ExpandCollapsePattern)
        if ec is None:
            raise DesktopError("that element can't expand or collapse")
        ec.Expand() if expand else ec.Collapse()
        return {"ref": ref, "expanded": expand}

    def _cmd_expand(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._expand(parsed, True)

    def _cmd_collapse(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._expand(parsed, False)

    def _cmd_scroll(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        words = [p for p in parsed.positional if not p.startswith("@")]
        direction = words[0] if words else "down"
        if direction not in ("up", "down", "left", "right"):
            raise DesktopError("scroll direction is up, down, left or right")
        amount = parsed.int("amount", 3, 1, 50)
        ctl = self._control(ref)
        scroll = None
        while ctl is not None and scroll is None:
            scroll = ctl.GetPattern(auto.PatternId.ScrollPattern)
            if scroll is None:
                ctl = ctl.GetParentControl()
        if scroll is None:
            raise DesktopError("nothing scrollable there")
        small_dec, none_, small_inc = 1, 2, 4   # ScrollAmount
        h = {"left": small_dec, "right": small_inc}.get(direction, none_)
        v = {"up": small_dec, "down": small_inc}.get(direction, none_)
        for _ in range(amount):
            scroll.Scroll(h, v)
        return {"ref": ref, "scrolled": direction, "amount": amount,
                "vertical_percent": scroll.VerticalScrollPercent}

    def _cmd_scroll_to(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import uiautomation as auto
        ref = self._one_ref(parsed)
        item = self._control(ref).GetPattern(auto.PatternId.ScrollItemPattern)
        if item is None:
            raise DesktopError("that element can't scroll itself into view")
        item.ScrollIntoView()
        return {"ref": ref, "visible": True}

    def _cmd_press(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        keys = [p for p in parsed.positional if not p.startswith("@")]
        if len(keys) != 1:
            raise DesktopError("press takes one key chord, e.g. ctrl+s, enter, alt+f")
        chord = keys[0]
        parse_chord(chord)   # validate before touching the window
        if parsed.refs:
            ctl = self._control(parsed.refs[0])
            self._front(ctl.GetTopLevelControl().NativeWindowHandle)
            ctl.SetFocus()
        else:
            self._front(self._target_windows(parsed)[0]["hwnd"])
        send_chord(chord)
        return {"pressed": chord, "input": "keyboard"}

    def _front(self, hwnd: int) -> None:
        from .winutil import session_locked
        if session_locked():
            raise DesktopError(LOCKED_KEYBOARD, retry="safe")
        import win32con  # type: ignore[import-not-found]
        import win32gui  # type: ignore[import-not-found]
        if win32gui.GetForegroundWindow() == hwnd:
            return
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001, S110
            pass
        if win32gui.GetForegroundWindow() != hwnd:
            import uiautomation as auto
            try:
                auto.ControlFromHandle(hwnd).SetFocus()
            except Exception:  # noqa: BLE001, S110
                pass
        time.sleep(0.05)
        if win32gui.GetForegroundWindow() != hwnd:
            raise DesktopError("Windows didn't let Dictator bring that window to the front, so keys weren't sent; "
                               "ask the user to click the window once", retry="safe")

    def _window_cmd(self, parsed: Parsed, action: Callable[[int], Any], name: str) -> dict[str, Any]:
        wins = self._target_windows(parsed)
        for w in wins[:1] if name != "close-app" else wins:
            action(w["hwnd"])
        return {name: True, "windows": [hex(w["hwnd"]) for w in (wins if name == "close-app" else wins[:1])]}

    def _cmd_focus_window(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._window_cmd(parsed, self._front, "focused")

    def _show(self, flag: int) -> Callable[[int], Any]:
        import win32gui  # type: ignore[import-not-found]
        return lambda hwnd: win32gui.ShowWindow(hwnd, flag)

    def _cmd_minimize(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._window_cmd(parsed, self._show(6), "minimized")      # SW_MINIMIZE

    def _cmd_maximize(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._window_cmd(parsed, self._show(3), "maximized")      # SW_MAXIMIZE

    def _cmd_restore(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._window_cmd(parsed, self._show(9), "restored")       # SW_RESTORE

    def _move(self, parsed: Parsed, *, size: bool) -> dict[str, Any]:
        import win32con  # type: ignore[import-not-found]
        import win32gui  # type: ignore[import-not-found]
        win = self._target_windows(parsed)[0]
        x, y, w, h = win["rect"]
        if size:
            w, h = parsed.int("width", w, 100, 20000), parsed.int("height", h, 100, 20000)
            flags = win32con.SWP_NOMOVE
        else:
            x, y = parsed.int("x", x, -20000, 20000), parsed.int("y", y, -20000, 20000)
            flags = win32con.SWP_NOSIZE
        win32gui.SetWindowPos(win["hwnd"], 0, x, y, w, h, flags | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        return {"hwnd": hex(win["hwnd"]), "rect": [x, y, w, h]}

    def _cmd_move_window(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._move(parsed, size=False)

    def _cmd_resize_window(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        return self._move(parsed, size=True)

    def _cmd_close_app(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32con  # type: ignore[import-not-found]
        import win32gui  # type: ignore[import-not-found]
        if not parsed.get("app") and not parsed.get("window") and parsed.positional:
            parsed = Parsed(flags={**parsed.flags, "app": parsed.positional[0]})
        if not parsed.get("app") and not parsed.get("window"):
            raise DesktopError("close-app needs --app or --window")
        return self._window_cmd(parsed, lambda h: win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0), "close-app")

    def _cmd_launch(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32api  # type: ignore[import-not-found]
        names = [p for p in parsed.positional]
        if len(names) != 1:
            raise DesktopError("launch takes one app: a name like notepad, a full .exe path, or "
                               "shell:AppsFolder\\<AppUserModelId>; no arguments")
        target = validate_launch_target(names[0])
        before = {w["hwnd"] for w in self.windows()}
        system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        win32api.ShellExecute(0, "open", target, None, system32, 1)
        deadline = time.monotonic() + 8
        new: list[dict[str, Any]] = []
        while time.monotonic() < deadline and not new:
            time.sleep(0.3)
            new = [w for w in self.windows() if w["hwnd"] not in before]
        return {"launched": names[0], "new_windows": [{"hwnd": hex(w["hwnd"]), "app": w["app"], "exe": w["exe"],
                                                       "title": _short(w["title"], 120)} for w in new]}

    def _cmd_clipboard_get(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32clipboard  # type: ignore[import-not-found]
        win32clipboard.OpenClipboard()
        try:
            if not win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                return {"text": None, "note": "the clipboard holds no text"}
            text = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return {"text": text[:60_000], "chars": len(text)}

    def _cmd_clipboard_set(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32clipboard  # type: ignore[import-not-found]
        text = self._text_arg(parsed, stdin)
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()
        return {"set": True, "chars": len(text)}

    def _cmd_clipboard_clear(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32clipboard  # type: ignore[import-not-found]
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
        finally:
            win32clipboard.CloseClipboard()
        return {"cleared": True}

    def _unsupported_notifications(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        raise DesktopError("Windows lets only packaged apps read or dismiss notifications; open the notification "
                           "center with press win+n and use snapshot instead")

    _cmd_list_notifications = _unsupported_notifications
    _cmd_dismiss_notification = _unsupported_notifications
    _cmd_dismiss_all_notifications = _unsupported_notifications
    _cmd_notification_action = _unsupported_notifications

    def _cmd_open_system_surface(self, parsed: Parsed, stdin: str | None) -> dict[str, Any]:
        import win32gui  # type: ignore[import-not-found]
        surface = {"dock": "taskbar", "menu-bar-extras": "tray"}.get(str(parsed.get("surface") or ""),
                                                                    str(parsed.get("surface") or ""))
        if surface not in ("taskbar", "tray"):
            raise DesktopError("--surface must be taskbar or tray")
        hwnd = 0
        if surface == "tray":
            for cls in ("TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow"):
                h = win32gui.FindWindow(cls, None)
                if h and win32gui.IsWindowVisible(h):
                    hwnd = h
                    break
        if not hwnd:
            hwnd = win32gui.FindWindow("Shell_TrayWnd", None)
        if not hwnd:
            raise DesktopError("the taskbar isn't available")
        data = self._snapshot_hwnd(hwnd)
        if surface == "tray" and win32gui.GetClassName(hwnd) == "Shell_TrayWnd":
            data["note"] = "Hidden tray icons are behind the taskbar's 'Show hidden icons' button: click it, then run "\
                           "open-system-surface --surface tray again."
        return data

    def _snapshot_hwnd(self, hwnd: int) -> dict[str, Any]:
        import uiautomation as auto
        ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
        sid, table = self._new_snapshot()
        cached = ia.ElementFromHandle(hwnd).BuildUpdatedCache(self._cache_request())
        lines, stack, count = [], [(cached, 0)], 0
        while stack and count < 400:
            el, depth = stack.pop()
            info = _info(el)
            if info["interactive"]:
                count += 1
                table[count] = el
                lines.append("  " * depth + _line(f"@{sid}:e{count}", info, True))
            if depth < 12:
                stack.extend((k, depth + 1) for k in reversed(_children(el)))
        return {"snapshot": sid, "elements": count, "tree": "\n".join(lines)}


# ---------------------------------------------------------------------------
# cached element helpers
# ---------------------------------------------------------------------------

def _pid(name: str) -> int:
    import uiautomation as auto
    return getattr(auto.PropertyId, name + "Property")


class _PropIds(dict):
    def __missing__(self, key: str) -> int:
        value = _pid(key)
        self[key] = value
        return value


_P = _PropIds()
_CACHED_NAMES = ("Name", "ControlType", "AutomationId", "ClassName", "BoundingRectangle", "IsEnabled", "IsOffscreen",
                 "HasKeyboardFocus", "IsKeyboardFocusable", "IsPassword", "ProcessId",
                 "IsInvokePatternAvailable", "IsTogglePatternAvailable", "IsValuePatternAvailable",
                 "IsSelectionItemPatternAvailable", "IsExpandCollapsePatternAvailable", "IsScrollPatternAvailable",
                 "IsRangeValuePatternAvailable", "ValueValue", "ValueIsReadOnly", "ToggleToggleState",
                 "ExpandCollapseExpandCollapseState", "SelectionItemIsSelected")


def _get(el: Any, name: str) -> Any:
    try:
        return el.GetCachedPropertyValue(_P[name])
    except Exception:  # noqa: BLE001
        return None


def _children(el: Any) -> list[Any]:
    try:
        arr = el.GetCachedChildren()
    except Exception:  # noqa: BLE001
        return []
    if not arr:
        return []
    return [arr.GetElement(i) for i in range(arr.Length)]


def _info(el: Any) -> dict[str, Any]:
    import uiautomation as auto
    ct = _get(el, "ControlType") or 0
    role = auto.ControlTypeNames.get(ct, "Unknown").removesuffix("Control")
    patterns = [label for flag, label in (("IsInvokePatternAvailable", "invoke"), ("IsTogglePatternAvailable", "toggle"),
                                          ("IsValuePatternAvailable", "value"),
                                          ("IsSelectionItemPatternAvailable", "select"),
                                          ("IsExpandCollapsePatternAvailable", "expand"),
                                          ("IsRangeValuePatternAvailable", "range"),
                                          ("IsScrollPatternAvailable", "scroll")) if _get(el, flag) is True]
    states = []
    if _get(el, "HasKeyboardFocus") is True:
        states.append("focused")
    if _get(el, "IsEnabled") is False:
        states.append("disabled")
    if _get(el, "IsOffscreen") is True:
        states.append("offscreen")
    value = ""
    if "value" in patterns:
        if _get(el, "IsPassword") is True:
            value = "[hidden]"
            states.append("password")
        else:
            v = _get(el, "ValueValue")
            value = v if isinstance(v, str) else ""
        if _get(el, "ValueIsReadOnly") is True:
            states.append("readonly")
    if "toggle" in patterns:
        states.append({0: "unchecked", 1: "checked"}.get(_get(el, "ToggleToggleState"), "mixed"))
    if "expand" in patterns:
        ecs = _get(el, "ExpandCollapseExpandCollapseState")
        if ecs in (0, 1, 2):
            states.append("collapsed" if ecs == 0 else "expanded")
    if "select" in patterns and _get(el, "SelectionItemIsSelected") is True:
        states.append("selected")
    rect = _get(el, "BoundingRectangle")
    try:
        rect = [int(v) for v in rect][:4] if rect is not None else []
    except TypeError:
        rect = []
    interactive = bool(set(patterns) - {"scroll"}) or (_get(el, "IsKeyboardFocusable") is True
                                                       and _get(el, "IsEnabled") is not False)
    name = _get(el, "Name")
    return {"role": role, "name": name if isinstance(name, str) else "", "automation_id": _get(el, "AutomationId") or "",
            "class": _get(el, "ClassName") or "", "patterns": patterns, "states": states, "value": value,
            "rect": rect, "interactive": interactive}


def _line(ref: str, info: dict[str, Any], compact: bool) -> str:
    parts = [ref, info["role"]]
    if info["name"]:
        parts.append(f"\"{_short(info['name'], 100)}\"")
    if info["value"] and info["value"] != info["name"]:
        parts.append(f"value=\"{_short(info['value'], 100)}\"")
    if not compact and info["automation_id"]:
        parts.append(f"id={_short(info['automation_id'], 60)}")
    if info["patterns"]:
        parts.append("[" + ",".join(info["patterns"]) + "]")
    if info["states"]:
        parts.append("{" + ",".join(info["states"]) + "}")
    if not compact and info["rect"]:
        parts.append("(" + ",".join(str(v) for v in info["rect"]) + ")")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# launch targets and keyboard input
# ---------------------------------------------------------------------------

_SCRIPT_EXTS = {".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp",
                ".reg", ".lnk", ".url", ".scr", ".hta", ".cpl", ".com", ".pif", ".py", ".pyw", ".jar"}


def validate_launch_target(raw: str) -> str:
    text = raw.strip()
    if not text or len(text) > 260 or any(c in text for c in '"<>|*?\r\n\t'):
        raise DesktopError("launch takes an app name, a full .exe path or shell:AppsFolder\\<AppUserModelId>")
    if text.lower().startswith("shell:appsfolder\\"):
        aumid = text.split("\\", 1)[1]
        if not re.fullmatch(r"[\w.!{}\-]{1,200}", aumid):
            raise DesktopError("that isn't an AppUserModelId")
        return "shell:AppsFolder\\" + aumid
    if "://" in text or text.lower().startswith(("shell:", "ms-", "file:")):
        raise DesktopError("launch opens apps only; open links with open_link")
    ext = os.path.splitext(text)[1].lower()
    if re.match(r"^[A-Za-z]:\\", text):
        if ext != ".exe":
            raise DesktopError("launch runs .exe apps only, never scripts or installers")
        if not os.path.isfile(text):
            raise DesktopError(f"no app at {text}")
        return text
    if "\\" in text or "/" in text:
        raise DesktopError("give an app name (notepad) or a full path starting with a drive letter")
    if ext in _SCRIPT_EXTS:
        raise DesktopError("launch runs .exe apps only, never scripts or installers")
    if not re.fullmatch(r"[\w .\-]{1,80}", text):
        raise DesktopError("that isn't an app name")
    return text


_VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "cmd": 0x5B, "enter": 0x0D,
       "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
       "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26,
       "down": 0x28, "left": 0x25, "right": 0x27, "apps": 0x5D, "menu": 0x5D, "printscreen": 0x2C}
_VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
_MODIFIERS = {0x11, 0x10, 0x12, 0x5B}
# Chords that reach the secure desktop or the shell's lock/sign-out paths: never sent.
_FORBIDDEN_CHORDS = {frozenset({0x11, 0x12, 0x2E}), frozenset({0x5B, ord("L")})}


def parse_chord(chord: str) -> list[int]:
    parts = chord.lower().replace(" ", "").split("+")
    if not all(parts) or len(parts) > 4:
        raise DesktopError("a key chord looks like ctrl+s, alt+f4, enter or shift+tab")
    codes = []
    for p in parts:
        if p in _VK:
            codes.append(_VK[p])
        elif len(p) == 1 and (p.isalnum()):
            codes.append(ord(p.upper()))
        else:
            raise DesktopError(f"unknown key {p}")
    if any(c not in _MODIFIERS for c in codes[:-1]) or (len(codes) > 1 and codes[-1] in _MODIFIERS):
        raise DesktopError("put modifiers first and one key last, e.g. ctrl+shift+s")
    if frozenset(codes) in _FORBIDDEN_CHORDS:
        raise DesktopError("that key chord isn't sent by Dictator")
    return codes


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


LOCKED_KEYBOARD = ("the PC is locked, so keyboard input is off (keys would go to the lock screen); use UI "
                   "Automation actions instead (click, set-value, type into a value field, select, toggle, "
                   "expand, scroll), or Chrome, PowerShell and files")


def _send(inputs: list[_INPUT]) -> None:
    from .winutil import session_locked
    if session_locked():   # keys would land in the lock screen's password box
        raise DesktopError(LOCKED_KEYBOARD, retry="safe")
    arr = (_INPUT * len(inputs))(*inputs)
    sent = ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))
    if sent != len(inputs):
        raise DesktopError("Windows blocked the key input (a higher-privilege window may be in front)", retry="safe")


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    return _INPUT(type=1, u=_INPUTUNION(ki=_KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)))


def send_chord(chord: str) -> None:
    codes = parse_chord(chord)
    keyup = 0x0002
    _send([_key(vk=c) for c in codes] + [_key(vk=c, flags=keyup) for c in reversed(codes)])


def send_text(text: str) -> None:
    unicode_flag, keyup = 0x0004, 0x0002
    inputs = []
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            inputs += [_key(vk=0x0D), _key(vk=0x0D, flags=keyup)]
            continue
        data = ch.encode("utf-16-le")
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i:i + 2], "little")
            inputs += [_key(scan=unit, flags=unicode_flag), _key(scan=unit, flags=unicode_flag | keyup)]
    for start in range(0, len(inputs), 200):
        _send(inputs[start:start + 200])
