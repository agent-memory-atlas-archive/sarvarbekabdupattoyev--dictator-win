"""SendInput: Ctrl+V, the vkE8 chord breaker, Unicode typing. Every event carries the VOICE marker."""
from __future__ import annotations

import ctypes
import time

from ..paste_rules import MODIFIER_LIMIT, MODIFIER_POLL, typing_chunks
from ..shortcut import VK
from . import api

_MODIFIERS = (VK.LSHIFT, VK.RSHIFT, VK.LCONTROL, VK.RCONTROL, VK.LMENU, VK.RMENU, VK.LWIN, VK.RWIN)


def _key(vk: int, up: bool = False, scan: int = 0, flags: int = 0) -> api.INPUT:
    event = api.INPUT()
    event.type = api.INPUT_KEYBOARD
    event.ki = api.KEYBDINPUT(vk, scan, flags | (api.KEYEVENTF_KEYUP if up else 0), 0, api.MARKER)
    return event


def _send(events: list[api.INPUT]) -> None:
    if not events:
        return
    array = (api.INPUT * len(events))(*events)
    sent = api.SendInput(len(events), array, ctypes.sizeof(api.INPUT))
    if sent != len(events):
        raise OSError(f"SendInput sent {sent} of {len(events)} events (error {ctypes.get_last_error()})")


def ctrl_v_events() -> list[api.INPUT]:
    """VK_CONTROL down, V down, V up, VK_CONTROL up. VK_V is the same on Latin and Cyrillic layouts."""
    return [_key(VK.CONTROL), _key(VK.V), _key(VK.V, up=True), _key(VK.CONTROL, up=True)]


def press_ctrl_v() -> None:
    _send(ctrl_v_events())


def press_shift_insert() -> None:
    _send([_key(VK.SHIFT), _key(VK.INSERT, flags=api.KEYEVENTF_EXTENDEDKEY),
           _key(VK.INSERT, up=True, flags=api.KEYEVENTF_EXTENDEDKEY), _key(VK.SHIFT, up=True)])


def chord_breaker() -> None:
    """The AutoHotkey "menu mask key": an unassigned vkE8 down+up so a released Alt doesn't open the menu bar and
    a released Win doesn't open Start."""
    _send([_key(VK.MASK), _key(VK.MASK, up=True)])


def unicode_events(text: str) -> list[list[api.INPUT]]:
    """Batches of KEYEVENTF_UNICODE down/up pairs (≤ 20 UTF-16 units per batch); a newline is Shift+Enter."""
    batches: list[list[api.INPUT]] = []
    for chunk in typing_chunks(text):
        if chunk.kind == "newline":
            batches.append([_key(VK.SHIFT), _key(VK.RETURN), _key(VK.RETURN, up=True), _key(VK.SHIFT, up=True)])
            continue
        events: list[api.INPUT] = []
        for unit in chunk.units:
            events.append(_key(0, scan=unit, flags=api.KEYEVENTF_UNICODE))
            events.append(_key(0, up=True, scan=unit, flags=api.KEYEVENTF_UNICODE))
        batches.append(events)
    return batches


def type_text(text: str) -> None:
    for batch in unicode_events(text):
        _send(batch)


def modifiers_held() -> bool:
    return any(api.key_down(vk) for vk in _MODIFIERS)


def wait_for_modifier_release(limit_ns: int = MODIFIER_LIMIT, poll_ns: int = MODIFIER_POLL) -> bool:
    """Wait until Ctrl/Alt/Shift/Win are physically up (Alt held turns Ctrl+V into AltGr+V, Win+V opens the
    clipboard history). Returns False when they were still held at the limit."""
    deadline = time.perf_counter_ns() + limit_ns
    while modifiers_held():
        if time.perf_counter_ns() >= deadline:
            return False
        time.sleep(poll_ns / 1e9)
    return True
