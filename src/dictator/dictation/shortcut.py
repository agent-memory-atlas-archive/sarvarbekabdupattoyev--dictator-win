"""Shortcut bindings (port of ShortcutBinding.swift) with Windows virtual-key codes.

Modifier state is a bitset like the macOS CGEventFlags the gesture machine was written against:
one "general" bit per modifier plus one bit per physical side. The keyboard hook builds it from
key-down/up events (Windows has no flagsChanged). macOS ⌥ maps to Alt and ⌘ to Win; fn does not
exist on Windows (invisible to the OS) and is dropped.

JSON (inside dictation.json), versioned with "keys": "win-vk":
    {"control": "either", "alt": null, "shift": null, "win": "either", "keyCode": null, "keyLabel": "", "keys": "win-vk"}
Each modifier is null | "left" | "right" | "either" | "both"; legacy true/false and the macOS names
"option"/"command" are accepted when reading.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal

from . import l10n

Side = Literal["left", "right", "either", "both"]
SIDES: tuple[str, ...] = ("left", "right", "either", "both")


class Flags:
    SHIFT = 1 << 17
    CONTROL = 1 << 18
    ALT = 1 << 19
    WIN = 1 << 20
    MODIFIERS = SHIFT | CONTROL | ALT | WIN
    LEFT_CONTROL = 0x1
    LEFT_SHIFT = 0x2
    RIGHT_SHIFT = 0x4
    LEFT_WIN = 0x8
    RIGHT_WIN = 0x10
    LEFT_ALT = 0x20
    RIGHT_ALT = 0x40
    RIGHT_CONTROL = 0x2000
    SIDES = (LEFT_CONTROL, RIGHT_CONTROL, LEFT_ALT, RIGHT_ALT, LEFT_SHIFT, RIGHT_SHIFT, LEFT_WIN, RIGHT_WIN)


class VK:
    """Windows virtual-key codes used by the dictation code."""
    BACK = 0x08
    TAB = 0x09
    RETURN = 0x0D
    SHIFT = 0x10
    CONTROL = 0x11
    MENU = 0x12
    PAUSE = 0x13
    CAPITAL = 0x14
    ESCAPE = 0x1B
    SPACE = 0x20
    PRIOR = 0x21
    NEXT = 0x22
    END = 0x23
    HOME = 0x24
    LEFT = 0x25
    UP = 0x26
    RIGHT = 0x27
    DOWN = 0x28
    INSERT = 0x2D
    DELETE = 0x2E
    V = 0x56
    Q = 0x51
    LWIN = 0x5B
    RWIN = 0x5C
    APPS = 0x5D
    F1 = 0x70
    F24 = 0x87
    LSHIFT = 0xA0
    RSHIFT = 0xA1
    LCONTROL = 0xA2
    RCONTROL = 0xA3
    LMENU = 0xA4
    RMENU = 0xA5
    MASK = 0xE8          # unassigned: the "menu mask key" (AutoHotkey) used as the chord breaker
    PACKET = 0xE7


# vk -> (general flag, side flag)
MODIFIER_KEYS: dict[int, tuple[int, int]] = {
    VK.LSHIFT: (Flags.SHIFT, Flags.LEFT_SHIFT),
    VK.RSHIFT: (Flags.SHIFT, Flags.RIGHT_SHIFT),
    VK.LCONTROL: (Flags.CONTROL, Flags.LEFT_CONTROL),
    VK.RCONTROL: (Flags.CONTROL, Flags.RIGHT_CONTROL),
    VK.LMENU: (Flags.ALT, Flags.LEFT_ALT),
    VK.RMENU: (Flags.ALT, Flags.RIGHT_ALT),
    VK.LWIN: (Flags.WIN, Flags.LEFT_WIN),
    VK.RWIN: (Flags.WIN, Flags.RIGHT_WIN),
}
# Generic codes some injected events use; mapped to the left side.
GENERIC_MODIFIERS = {VK.SHIFT: VK.LSHIFT, VK.CONTROL: VK.LCONTROL, VK.MENU: VK.LMENU}


def flags_for_keys(down: set[int] | frozenset[int]) -> int:
    """Modifier bitset for a set of held modifier vks (sides kept)."""
    flags = 0
    for vk in down:
        vk = GENERIC_MODIFIERS.get(vk, vk)
        general, side = MODIFIER_KEYS.get(vk, (0, 0))
        flags |= general | side
    return flags


def _side(flags: int, general: int, left: int, right: int) -> str | None:
    lft, rgt = bool(flags & left), bool(flags & right)
    if lft and not rgt:
        return "left"
    if rgt and not lft:
        return "right"
    if lft and rgt:
        return "both"
    return "either" if flags & general else None


def _covers(held: str | None, required: str | None) -> bool:
    if required is None:
        return True
    if held is None:
        return False
    if required == "either":
        return True
    if held == "both" and required in ("left", "right"):
        return True
    return held == required


def _exact(held: str | None, required: str | None) -> bool:
    if held is None and required is None:
        return True
    if held is not None and required == "either":
        return True
    if held is not None and required is not None:
        return held == required
    return False


def _overlap(a: str | None, b: str | None) -> bool:
    if a is None and b is None:
        return True
    if (a == "either" and b is not None) or (b == "either" and a is not None):
        return True
    if a is not None and b is not None:
        return a == b
    return False


@dataclass(frozen=True)
class ShortcutModifiers:
    control: str | None = None
    alt: str | None = None
    shift: str | None = None
    win: str | None = None

    @classmethod
    def from_flags(cls, flags: int) -> ShortcutModifiers:
        return cls(
            control=_side(flags, Flags.CONTROL, Flags.LEFT_CONTROL, Flags.RIGHT_CONTROL),
            alt=_side(flags, Flags.ALT, Flags.LEFT_ALT, Flags.RIGHT_ALT),
            shift=_side(flags, Flags.SHIFT, Flags.LEFT_SHIFT, Flags.RIGHT_SHIFT),
            win=_side(flags, Flags.WIN, Flags.LEFT_WIN, Flags.RIGHT_WIN),
        )

    @property
    def sided(self) -> tuple[str | None, ...]:
        return (self.control, self.alt, self.shift, self.win)

    @property
    def is_empty(self) -> bool:
        return all(s is None for s in self.sided)

    @property
    def count(self) -> int:
        return sum(0 if s is None else 2 if s == "both" else 1 for s in self.sided)

    @property
    def mask(self) -> int:
        mask = 0
        if self.control is not None:
            mask |= Flags.CONTROL
        if self.alt is not None:
            mask |= Flags.ALT
        if self.shift is not None:
            mask |= Flags.SHIFT
        if self.win is not None:
            mask |= Flags.WIN
        return mask

    @property
    def recorded_sides(self) -> ShortcutModifiers:
        if self.count == 1:
            return self

        def keep(s: str | None) -> str | None:
            return None if s is None else "both" if s == "both" else "either"
        return ShortcutModifiers(keep(self.control), keep(self.alt), keep(self.shift), keep(self.win))

    @property
    def without_side_constraints(self) -> ShortcutModifiers:
        def either(s: str | None) -> str | None:
            return None if s is None else "either"
        return ShortcutModifiers(either(self.control), either(self.alt), either(self.shift), either(self.win))

    def contains(self, required: ShortcutModifiers) -> bool:
        return all(_covers(h, r) for h, r in zip(self.sided, required.sided, strict=False))

    def holds_exactly(self, required: ShortcutModifiers) -> bool:
        return all(_exact(h, r) for h, r in zip(self.sided, required.sided, strict=False))

    def overlaps(self, other: ShortcutModifiers) -> bool:
        return all(_overlap(a, b) for a, b in zip(self.sided, other.sided, strict=False))

    @property
    def keycaps(self) -> list[str]:
        caps: list[str] = []
        for side, name in ((self.control, "Ctrl"), (self.alt, "Alt"), (self.shift, "Shift"), (self.win, "Win")):
            if side is None:
                continue
            if side == "left":
                caps.append("L" + name)
            elif side == "right":
                caps.append("R" + name)
            elif side == "either":
                caps.append(name)
            else:
                caps += ["L" + name, "R" + name]
        return caps


@dataclass(frozen=True)
class ShortcutBinding:
    modifiers: ShortcutModifiers = field(default_factory=ShortcutModifiers)
    key_code: int | None = None
    key_label: str = ""

    @property
    def is_empty(self) -> bool:
        return self.modifiers.is_empty and self.key_code is None

    @property
    def display(self) -> str:
        return "+".join(self.modifiers.keycaps + ([] if self.key_code is None else [self.key_label]))

    def exact_modifiers(self, flags: int) -> bool:
        return ShortcutModifiers.from_flags(flags).holds_exactly(self.modifiers)

    def required_modifiers_down(self, flags: int) -> bool:
        return ShortcutModifiers.from_flags(flags).contains(self.modifiers)

    def matches_key_press(self, code: int, flags: int) -> bool:
        return self.key_code == code and self.exact_modifiers(flags)

    @property
    def both_sides_masks(self) -> list[tuple[int, int]]:
        table = (
            (self.modifiers.control, Flags.LEFT_CONTROL, Flags.RIGHT_CONTROL),
            (self.modifiers.alt, Flags.LEFT_ALT, Flags.RIGHT_ALT),
            (self.modifiers.shift, Flags.LEFT_SHIFT, Flags.RIGHT_SHIFT),
            (self.modifiers.win, Flags.LEFT_WIN, Flags.RIGHT_WIN),
        )
        return [(left, right) for side, left, right in table if side == "both"]

    def overlaps(self, other: ShortcutBinding) -> bool:
        return self.key_code == other.key_code and self.modifiers.overlaps(other.modifiers)

    @property
    def standalone_side(self) -> str | None:
        if self.key_code is not None or self.modifiers.count != 1:
            return None
        return next(s for s in self.modifiers.sided if s is not None)

    def with_standalone_side(self, side: str) -> ShortcutBinding:
        if self.standalone_side is None or side == "both":
            return self
        m = self.modifiers
        return replace(self, modifiers=ShortcutModifiers(
            control=side if m.control else None, alt=side if m.alt else None,
            shift=side if m.shift else None, win=side if m.win else None))

    @property
    def masks_start_or_menu(self) -> bool:
        """Modifier-only binding containing Alt or Win: needs the vkE8 mask key (menu bar / Start)."""
        return self.key_code is None and (self.modifiers.alt is not None or self.modifiers.win is not None)

    # --- JSON ---
    def to_json(self) -> dict[str, Any]:
        m = self.modifiers
        return {"control": m.control, "alt": m.alt, "shift": m.shift, "win": m.win,
                "keyCode": self.key_code, "keyLabel": self.key_label, "keys": "win-vk"}

    @classmethod
    def from_json(cls, data: Any) -> ShortcutBinding:
        if not isinstance(data, dict):
            raise TypeError("binding must be an object")

        def side(*keys: str) -> str | None:
            for key in keys:
                if key not in data:
                    continue
                value = data[key]
                if isinstance(value, bool):
                    return "either" if value else None
                if value is None:
                    return None
                if isinstance(value, str):
                    return value if value in SIDES else "either"
            return None

        code = data.get("keyCode")
        if isinstance(code, bool) or not isinstance(code, int) or not 0 < code < 256:
            code = None
        label = data.get("keyLabel")
        if not isinstance(label, str):
            label = ""
        if code is not None and not label:
            label = key_label(code) or f"0x{code:02X}"
        return cls(ShortcutModifiers(control=side("control"), alt=side("alt", "option"),
                                     shift=side("shift"), win=side("win", "command")), code, label)


CTRL_WIN = ShortcutBinding(ShortcutModifiers(control="either", win="either"))
"""Default: hold Ctrl+Win (study 05 §5.1: Right Alt is AltGr on many layouts, Alt alone opens the
menu bar, Win alone opens Start, Win+H is Windows' own voice typing)."""
RIGHT_CTRL = ShortcutBinding(ShortcutModifiers(control="right"))
CANCEL_DEFAULT = ShortcutBinding(key_code=VK.ESCAPE, key_label="Esc")


class ShortcutKeys:
    escape = VK.ESCAPE
    space = VK.SPACE
    tab = VK.TAB
    function_keys = tuple(range(VK.F1, VK.F24 + 1))

    @staticmethod
    def is_function_key(code: int) -> bool:
        return VK.F1 <= code <= VK.F24


_LABELS: dict[int, str] = {
    VK.SPACE: "Space", VK.RETURN: "Enter", VK.TAB: "Tab", VK.BACK: "Backspace", VK.ESCAPE: "Esc",
    VK.DELETE: "Del", VK.INSERT: "Ins", VK.HOME: "Home", VK.END: "End", VK.PRIOR: "PgUp", VK.NEXT: "PgDn",
    VK.LEFT: "←", VK.RIGHT: "→", VK.UP: "↑", VK.DOWN: "↓", VK.PAUSE: "Pause", VK.APPS: "Menu",
    VK.CAPITAL: "CapsLock",
}
_LABELS.update({VK.F1 + i: f"F{i + 1}" for i in range(24)})
_LABELS.update({c: chr(c) for c in range(0x30, 0x3A)})
_LABELS.update({c: chr(c) for c in range(0x41, 0x5B)})


def key_label(code: int, characters: str | None = None) -> str | None:
    if code in _LABELS:
        return _LABELS[code]
    if characters:
        text = characters.strip().upper()
        if text and all(ch.isprintable() for ch in text):
            return text
    return None


# --- recorder (ShortcutCapture) ---

@dataclass(frozen=True)
class CaptureEvent:
    kind: Literal["held", "captured", "rejected", "cancelled"]
    modifiers: ShortcutModifiers | None = None
    binding: ShortcutBinding | None = None
    message: str = ""


class ShortcutCapture:
    def __init__(self) -> None:
        self.peak = ShortcutModifiers()
        self._keyed = False

    def key_down(self, code: int, is_repeat: bool, characters: str | None, flags: int) -> CaptureEvent | None:
        if is_repeat:
            return None
        if code == VK.ESCAPE:
            return CaptureEvent("cancelled")
        modifiers = ShortcutModifiers.from_flags(flags).without_side_constraints
        self._keyed = not modifiers.is_empty
        self.peak = ShortcutModifiers()
        label = key_label(code, characters)
        if label is None:
            return CaptureEvent("rejected", message=l10n.tr("shortcut.unsupported"))
        if modifiers.is_empty and not ShortcutKeys.is_function_key(code):
            return CaptureEvent("rejected", message=l10n.tr("shortcut.addModifier"))
        return CaptureEvent("captured", binding=ShortcutBinding(modifiers, code, label))

    def flags_changed(self, flags: int) -> CaptureEvent | None:
        current = ShortcutModifiers.from_flags(flags).recorded_sides
        if not current.is_empty:
            if self._keyed:
                return None
            if current.count >= self.peak.count:
                self.peak = current
            return CaptureEvent("held", modifiers=self.peak)
        was_keyed, recorded = self._keyed, self.peak
        self._keyed = False
        self.peak = ShortcutModifiers()
        if was_keyed or recorded.is_empty:
            return None
        return CaptureEvent("captured", binding=ShortcutBinding(recorded))


# --- validation (ShortcutValidation) ---

RESERVED: tuple[ShortcutBinding, ...] = (
    ShortcutBinding(ShortcutModifiers(alt="either"), VK.TAB, "Tab"),
    ShortcutBinding(ShortcutModifiers(alt="either"), 0x73, "F4"),
    ShortcutBinding(ShortcutModifiers(win="either"), VK.V, "V"),
    ShortcutBinding(ShortcutModifiers(win="either"), 0x48, "H"),
    ShortcutBinding(ShortcutModifiers(win="either"), 0xBE, "."),
    ShortcutBinding(ShortcutModifiers(win="either"), VK.SPACE, "Space"),
    ShortcutBinding(ShortcutModifiers(control="either"), VK.SPACE, "Space"),       # IME toggle (CJK)
    ShortcutBinding(ShortcutModifiers(control="either"), VK.ESCAPE, "Esc"),        # Start
    ShortcutBinding(ShortcutModifiers(control="either", shift="either"), VK.ESCAPE, "Esc"),  # Task Manager
)


def validation_error(binding: ShortcutBinding, role: Literal["dictation", "cancel"],
                     others: list[ShortcutBinding]) -> str | None:
    if role == "cancel" and binding.key_code is None:
        return l10n.tr("shortcut.addKey")
    if any(o.overlaps(binding) for o in others):
        return l10n.tr("shortcut.inUse")
    return None


def validation_warnings(binding: ShortcutBinding, system: list[ShortcutBinding] | None = None) -> list[str]:
    warnings: list[str] = []
    taken = any(s.key_code is not None and s.key_code == binding.key_code and s.modifiers.mask == binding.modifiers.mask
                for s in (*RESERVED, *(system or [])))
    if taken:
        warnings.append(l10n.tr("shortcut.windowsUses"))
    if binding.key_code is None and binding.modifiers.alt == "right":
        warnings.append(l10n.tr("shortcut.altGr"))
    return warnings
