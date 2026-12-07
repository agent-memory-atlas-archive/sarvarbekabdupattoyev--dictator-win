"""The settings of one chat, in its header: the model it runs on and its bypass permissions (core.chat_settings).

ChatModelButton  a pill with the model's name; its menu lists the provider's models (the Model page's catalog),
                 "Default — <model>" first, and "Another model…" for any id.
ChatBypassButton ⚡: follow the global switch, on or off for this chat alone. Red while the chat runs without
                 asking. Turning it on asks first, like the global switch.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QToolButton, QWidget

from ..core.harness import Harness
from . import theme
from .bridge import Bridge
from .i18n import tr

MENU_MODELS = 30          # models shown in the menu; the rest are in "Another model…"


def short_model(model: str) -> str:
    """"anthropic/claude-sonnet-5.5" -> "claude-sonnet-5.5" (the header has little room)."""
    name = model.rsplit("/", 1)[-1] or model
    return name if len(name) <= 28 else name[:27] + "…"


def _alive(widget: QWidget) -> bool:
    try:
        widget.objectName()
        return True
    except RuntimeError:
        return False


class _Pill(QToolButton):
    def __init__(self) -> None:
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setMenu(QMenu(self))
        self.menu().aboutToShow.connect(self._fill)

    def _fill(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def _style(self, fg: str, bg: str, border: str, bold: bool = False) -> None:
        self.setStyleSheet(f"QToolButton {{ color: {fg}; background: {bg}; border: 1px solid {border}; "
                           f"border-radius: 12px; padding: 3px 10px; font-size: 9pt; "
                           f"font-weight: {600 if bold else 500}; }}"
                           f"QToolButton::menu-indicator {{ image: none; width: 0; }}")


class ChatModelButton(_Pill):
    def __init__(self, h: Harness, bridge: Bridge, chat: str):
        super().__init__()
        self.h, self.bridge, self.chat = h, bridge, chat
        self._models: list[dict[str, Any]] = []
        self._loaded_for = ""
        self._error = ""
        self._loading = False
        self.setToolTip(tr("chat.model.tip"))
        self.refresh()

    # --- state ---
    def own_model(self) -> str:
        return self.h.chat_settings.model_for(self.chat, self.h.config.provider)

    def refresh(self) -> None:
        own = self.own_model()
        self.setText(short_model(own or self.h.config.model or "—"))
        self.setToolTip(f"{tr('chat.model.tip')}: {own or self.h.config.model}"
                        + ("" if own else f" ({tr('chat.model.default_word')})"))
        c = theme.current()
        if own:
            self._style(c.accent, c.accent_soft, c.accent_soft, bold=True)
        else:
            self._style(c.muted, "transparent", c.divider)

    # --- catalog ---
    def load(self, refresh: bool = False) -> None:
        provider = self.h.config.provider
        proxy = self.h.components.get("proxy")
        fetch = getattr(proxy, "model_catalog", None)
        if fetch is None or self._loading:
            return
        self._loading = True

        def done(result: Any) -> None:
            if not _alive(self):
                return
            self._loading = False
            if isinstance(result, BaseException):
                self._error = str(result) or result.__class__.__name__
                return
            self._loaded_for = provider
            self._error = str(result.get("error") or "") if not result.get("models") else ""
            self._models = [m for m in result.get("models") or [] if isinstance(m, dict) and m.get("id")]
            if self.menu().isVisible():
                self._fill()

        self.bridge.run_async(fetch(provider, "", None, refresh), done)

    def _fill(self) -> None:
        self.refresh()
        menu = self.menu()
        menu.clear()
        provider = self.h.config.provider
        if self._loaded_for != provider and not self._loading:
            self._models = []
            self.load()
        head = menu.addAction(tr("chat.model.head"))
        head.setEnabled(False)
        own = self.own_model()
        group = QActionGroup(menu)
        default = QAction(tr("chat.model.default", model=self.h.config.model or "—"), menu, checkable=True)
        default.setChecked(not own)
        default.triggered.connect(lambda: self.pick(""))
        group.addAction(default)
        menu.addAction(default)
        menu.addSeparator()
        ids = [m["id"] for m in self._models]
        shown = ids[:MENU_MODELS]
        if own and own not in shown:
            shown = [own, *shown]
        for mid in shown:
            info = next((m for m in self._models if m["id"] == mid), {})
            act = QAction(mid, menu, checkable=True)
            act.setChecked(mid == own)
            tip = " · ".join(x for x in (info.get("name"), info.get("description")) if x)
            if tip:
                act.setToolTip(tip)
            act.triggered.connect(lambda _=False, m=mid: self.pick(m))
            group.addAction(act)
            menu.addAction(act)
        if not shown:
            note = menu.addAction(tr("chat.model.loading") if self._loading or not self._error
                                  else tr("chat.model.failed", error=self._error[:120]))
            note.setEnabled(False)
        menu.addSeparator()
        menu.addAction(tr("chat.model.other"), self.ask_other)
        menu.addAction(tr("chat.model.refresh"), lambda: self.load(refresh=True))
        foot = menu.addAction(tr("chat.model.note"))
        foot.setEnabled(False)
        menu.setToolTipsVisible(True)

    def ask_other(self) -> None:
        ids = [m["id"] for m in self._models]
        current = self.own_model() or self.h.config.model
        items = ids if current in ids else [current, *ids]
        text, ok = QInputDialog.getItem(self, tr("chat.model.tip"), tr("chat.model.other.label"), items,
                                        items.index(current) if current in items else 0, True)
        if ok and text.strip():
            self.pick("" if text.strip() == self.h.config.model else text.strip())

    def pick(self, model: str) -> None:
        try:
            self.h.chat_settings.set_model(self.chat, model, self.h.config.provider)
        except ValueError as e:
            QMessageBox.warning(self, tr("chat.model.tip"), str(e))
        self.refresh()


class ChatBypassButton(_Pill):
    def __init__(self, h: Harness, chat: str):
        super().__init__()
        self.h, self.chat = h, chat
        self.refresh()

    def refresh(self) -> None:
        on = self.h.bypass_permissions(self.chat)
        own = self.h.chat_settings.bypass_choice(self.chat)
        c = theme.current()
        if on:
            self.setText("⚡ " + tr("bypass.badge"))
            self._style("white", c.danger, c.danger, bold=True)
            self.setToolTip(tr("chat.bypass.tip.on"))
        else:
            self.setText("⚡")
            self._style(c.danger if own == "off" else c.muted, "transparent", c.divider)
            self.setToolTip(tr("chat.bypass.lockdown") if self.h.config.lockdown else tr("chat.bypass.tip.off"))

    def _fill(self) -> None:
        menu = self.menu()
        menu.clear()
        head = menu.addAction(tr("chat.bypass.head"))
        head.setEnabled(False)
        own = self.h.chat_settings.bypass_choice(self.chat)
        state = tr("chat.bypass.state.on" if self.h.bypass_permissions() else "chat.bypass.state.off")
        group = QActionGroup(menu)
        for choice, text in (("default", tr("chat.bypass.default", state=state)), ("on", tr("chat.bypass.on")),
                             ("off", tr("chat.bypass.off"))):
            act = QAction(text, menu, checkable=True)
            act.setChecked(own == choice)
            act.triggered.connect(lambda _=False, ch=choice: self.choose(ch))
            group.addAction(act)
            menu.addAction(act)
        if self.h.config.lockdown:
            menu.addSeparator()
            note = menu.addAction(tr("chat.bypass.lockdown"))
            note.setEnabled(False)

    def choose(self, choice: str) -> None:
        # under Lockdown bypass is off everywhere: turning it on here also turns Lockdown off (said in the question)
        lockdown = choice == "on" and self.h.config.lockdown
        if choice == "on" and (self.h.chat_settings.bypass_choice(self.chat) != "on" or lockdown):
            from .window import confirm_box
            text = tr("chat.bypass.confirm") + ("\n\n" + tr("bypass.lockdown_off") if lockdown else "")
            if not confirm_box(self, text, tr("bypass.turn_on"), danger=True):
                return
        try:
            if lockdown:
                self.h.set_lockdown(False)
            self.h.set_chat_bypass(self.chat, choice)
        except Exception as e:  # noqa: BLE001 - e.g. the protected key can't be read right now
            QMessageBox.warning(self, tr("bypass.title"), str(e))
        if lockdown:
            theme.signals.changed.emit(theme.current())     # the settings toggles repaint too
        self.refresh()
