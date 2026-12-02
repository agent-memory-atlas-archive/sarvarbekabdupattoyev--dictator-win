"""Telegram page: sign in to the user's account, the agent's Telegram permissions, and what the agent did there.

Uses only harness.components "telegram_account" (TelegramAccount), "telegram_permissions" (PermissionStore) and
"telegram_activity" (ActivityLog); the action titles and groups come from the package's public CATALOG.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.harness import Harness
from ..bridge import Bridge
from ..i18n import language, tr
from ..window import page_title
from .common import (
    alive,
    confirm,
    error_text,
    hint,
    local_time,
    note_label,
    run,
    scrolled,
    section,
    show_note,
    unavailable,
)

RULES = ("allow", "confirm", "deny")
ACTION_ROLE = Qt.ItemDataRole.UserRole


def _catalog() -> Any:
    try:
        from ...telegram import CATALOG

        return CATALOG
    except Exception:  # noqa: BLE001 - titles fall back to action names
        return None


def qr_pixmap(url: str, size: int = 240) -> QPixmap | None:
    """The tg://login link as a QR image, when the optional `qrcode` package is installed."""
    try:
        import qrcode  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        qr = qrcode.QRCode(border=2)
        qr.add_data(url)
        qr.make(fit=True)
        matrix = qr.get_matrix()
    except Exception:  # noqa: BLE001
        return None
    n = len(matrix)
    scale = max(3, size // max(n, 1))
    pm = QPixmap(n * scale, n * scale)
    pm.fill(QColor("white"))
    p = QPainter(pm)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("black"))
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                p.drawRect(x * scale, y * scale, scale, scale)
    p.end()
    return pm


# ---------------------------------------------------------------------------------------------------------------------
# Account


class AccountTab(QWidget):
    def __init__(self, h: Harness, bridge: Bridge, account: Any):
        super().__init__()
        self.h, self.bridge, self.account = h, bridge, account
        self.busy = False
        self._qr_url = ""
        inner = QWidget()
        lay = QVBoxLayout(inner)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setStyleSheet("font-size: 15px;")
        lay.addWidget(self.state)
        self.message = note_label()
        lay.addWidget(self.message)

        # api_id / api_hash
        self.api_box = QGroupBox(tr("tg.api.title"))
        api_lay = QVBoxLayout(self.api_box)
        api_lay.addWidget(hint(tr("tg.api.hint")))
        form = QFormLayout()
        self.api_id = QLineEdit()
        self.api_id.setMaximumWidth(220)
        self.api_hash = QLineEdit()
        self.api_hash.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_hash.setMaxLength(32)
        form.addRow("api_id", self.api_id)
        form.addRow("api_hash", self.api_hash)
        api_lay.addLayout(form)
        row = QHBoxLayout()
        self.api_save = QPushButton(tr("btn.save"))
        self.api_save.clicked.connect(self.save_api)
        row.addWidget(self.api_save)
        row.addStretch()
        api_lay.addLayout(row)
        lay.addWidget(self.api_box)

        # sign in
        self.login_box = QGroupBox(tr("tg.login.title"))
        login_lay = QVBoxLayout(self.login_box)
        login_lay.addWidget(hint(tr("tg.login.hint")))
        self.phone_row = QWidget()
        pr = QHBoxLayout(self.phone_row)
        pr.setContentsMargins(0, 0, 0, 0)
        self.phone = QLineEdit()
        self.phone.setPlaceholderText("+998 90 123 45 67")
        self.phone.returnPressed.connect(self.send_code)
        self.send_btn = QPushButton(tr("tg.login.send_code"))
        self.send_btn.clicked.connect(self.send_code)
        self.qr_btn = QPushButton(tr("tg.login.qr"))
        self.qr_btn.clicked.connect(self.begin_qr)
        pr.addWidget(QLabel(tr("tg.login.phone")))
        pr.addWidget(self.phone, 1)
        pr.addWidget(self.send_btn)
        pr.addWidget(self.qr_btn)
        login_lay.addWidget(self.phone_row)

        self.code_row = QWidget()
        cr = QHBoxLayout(self.code_row)
        cr.setContentsMargins(0, 0, 0, 0)
        self.code = QLineEdit()
        self.code.setMaximumWidth(160)
        self.code.returnPressed.connect(self.submit_code)
        self.code_btn = QPushButton(tr("tg.login.confirm"))
        self.code_btn.clicked.connect(self.submit_code)
        cr.addWidget(QLabel(tr("tg.login.code")))
        cr.addWidget(self.code)
        cr.addWidget(self.code_btn)
        cr.addStretch()
        login_lay.addWidget(self.code_row)

        self.password_row = QWidget()
        pw = QHBoxLayout(self.password_row)
        pw.setContentsMargins(0, 0, 0, 0)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.returnPressed.connect(self.submit_password)
        self.password_btn = QPushButton(tr("tg.login.sign_in"))
        self.password_btn.clicked.connect(self.submit_password)
        pw.addWidget(QLabel(tr("tg.login.password")))
        pw.addWidget(self.password, 1)
        pw.addWidget(self.password_btn)
        login_lay.addWidget(self.password_row)

        self.qr_row = QWidget()
        qr_lay = QVBoxLayout(self.qr_row)
        qr_lay.setContentsMargins(0, 0, 0, 0)
        qr_lay.addWidget(hint(tr("tg.login.qr_hint")))
        self.qr_image = QLabel()
        self.qr_image.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.qr_image.setWordWrap(True)
        qr_lay.addWidget(self.qr_image)
        qbtns = QHBoxLayout()
        self.qr_again = QPushButton(tr("tg.login.qr_refresh"))
        self.qr_again.clicked.connect(self.recreate_qr)
        qbtns.addWidget(self.qr_again)
        qbtns.addStretch()
        qr_lay.addLayout(qbtns)
        login_lay.addWidget(self.qr_row)

        crow = QHBoxLayout()
        self.cancel_btn = QPushButton(tr("tg.login.cancel"))
        self.cancel_btn.clicked.connect(self.cancel)
        crow.addWidget(self.cancel_btn)
        crow.addStretch()
        login_lay.addLayout(crow)
        lay.addWidget(self.login_box)

        # signed in
        self.ready_box = QGroupBox(tr("tg.ready.title"))
        rl = QHBoxLayout(self.ready_box)
        self.who = QLabel()
        self.who.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rl.addWidget(self.who, 1)
        self.logout_btn = QPushButton(tr("tg.ready.logout"))
        self.logout_btn.clicked.connect(self.logout)
        rl.addWidget(self.logout_btn)
        lay.addWidget(self.ready_box)
        lay.addStretch()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolled(inner))
        self.timer = QTimer(self, interval=1500)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.render(self._status())

    def _status(self) -> dict[str, Any]:
        try:
            return self.account.status()
        except Exception as e:  # noqa: BLE001
            return {"state": "no_api", "message": error_text(e), "error": "status"}

    def poll(self) -> None:
        if self.isVisible() and not self.busy:
            self.render(self._status())

    def render(self, st: dict[str, Any]) -> None:
        state = st.get("state", "no_api")
        self.state.setText(f"<b>{tr('tg.state.' + state)}</b>")
        text = st.get("message") or ""
        if st.get("phone") and state == "code_sent":
            text = f"{text} ({st['phone']})".strip()
        show_note(self.message, text, False if st.get("error") else None)
        configured = bool(st.get("api_configured"))
        self.api_box.setVisible(state != "ready")
        self.api_id.setPlaceholderText(tr("tg.api.saved") if configured else "12345678")
        self.api_hash.setPlaceholderText(tr("tg.api.saved") if configured else "0123456789abcdef…")
        self.login_box.setVisible(configured and state != "ready")
        self.phone_row.setVisible(state == "signed_out")
        self.code_row.setVisible(state == "code_sent")
        self.password_row.setVisible(state == "password_needed")
        self.qr_row.setVisible(state == "qr_waiting")
        self.cancel_btn.setVisible(state in ("code_sent", "password_needed", "qr_waiting"))
        self.ready_box.setVisible(state == "ready")
        if state == "ready":
            user = st.get("user") or {}
            name = user.get("name") or ""
            if user.get("username"):
                name += f" (@{user['username']})"
            self.who.setText(tr("tg.ready.as", name=name))
        url = st.get("qr_url") or ""
        if state == "qr_waiting" and url != self._qr_url:
            self._qr_url = url
            pm = qr_pixmap(url)
            if pm is not None:
                self.qr_image.setPixmap(pm)
            else:
                self.qr_image.setText(f"{tr('tg.login.qr_no_image')}<br><code>{url}</code>")
        for b in (self.api_save, self.send_btn, self.qr_btn, self.code_btn, self.password_btn, self.qr_again,
                  self.cancel_btn, self.logout_btn):
            b.setEnabled(not self.busy)

    def _call(self, coro: Any) -> None:
        self.busy = True
        self.render(self._status())

        def done(result: Any) -> None:
            self.busy = False
            if isinstance(result, BaseException):
                st = self._status()
                st["message"], st["error"] = error_text(result), "call"
                self.render(st)
            else:
                self.render(result if isinstance(result, dict) else self._status())

        run(self.bridge, self, coro, done)

    def save_api(self) -> None:
        api_id, api_hash = self.api_id.text().strip(), self.api_hash.text().strip()
        if not api_id or not api_hash:
            return
        try:
            st = self.account.set_api(api_id, api_hash)
        except Exception as e:  # noqa: BLE001
            st = {**self._status(), "message": error_text(e), "error": "api"}
        if not st.get("error"):
            self.api_id.clear()
            self.api_hash.clear()
        self.render(st)

    def send_code(self) -> None:
        if self.phone.text().strip():
            self._call(self.account.begin_login(self.phone.text().strip()))

    def submit_code(self) -> None:
        code = self.code.text().strip()
        if code:
            self.code.clear()
            self._call(self.account.submit_code(code))

    def submit_password(self) -> None:
        password = self.password.text()
        if password:
            self.password.clear()
            self._call(self.account.submit_password(password))

    def begin_qr(self) -> None:
        self._qr_url = ""
        self._call(self.account.begin_qr_login())

    def recreate_qr(self) -> None:
        self._qr_url = ""
        self._call(self.account.recreate_qr())

    def cancel(self) -> None:
        self._qr_url = ""
        self._call(self.account.cancel_login())

    def logout(self) -> None:
        if confirm(self, tr("tg.ready.logout_confirm")):
            self._call(self.account.logout())


# ---------------------------------------------------------------------------------------------------------------------
# Permissions


class PermissionsTab(QWidget):
    def __init__(self, h: Harness, store: Any):
        super().__init__()
        self.h, self.store = h, store
        self.catalog = _catalog()
        self.lang = language()
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.enabled = QCheckBox(tr("tg.perm.enabled"))
        self.enabled.toggled.connect(lambda on: self.apply(["enable" if on else "disable"]))
        lay.addWidget(self.enabled)
        self.full = QCheckBox(tr("tg.perm.full"))
        self.full.toggled.connect(lambda on: self.apply(["full-access", "on" if on else "off"]))
        lay.addWidget(self.full)
        lay.addWidget(hint(tr("tg.perm.full_hint")))
        mm = QHBoxLayout()
        mm.addWidget(QLabel(tr("tg.perm.max_messages")))
        self.max_messages = QSpinBox(minimum=1, maximum=100)
        self.max_messages.editingFinished.connect(
            lambda: self.apply(["max-messages", str(self.max_messages.value())]))
        mm.addWidget(self.max_messages)
        mm.addStretch()
        lay.addLayout(mm)

        lay.addWidget(section(tr("tg.perm.actions")))
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("tg.perm.search"))
        self.search.textChanged.connect(self.filter)
        top.addWidget(self.search, 1)
        lay.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels([tr("tg.perm.action"), tr("tg.perm.rule")])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setMinimumHeight(220)
        lay.addWidget(self.tree, 1)
        rules_row = QHBoxLayout()
        rules_row.addWidget(QLabel(tr("tg.perm.set_selected")))
        for rule in RULES:
            b = QPushButton(tr("rule." + rule))
            b.clicked.connect(lambda _=False, r=rule: self.set_selected(r))
            rules_row.addWidget(b)
        rules_row.addStretch()
        lay.addLayout(rules_row)

        lay.addWidget(section(tr("tg.perm.blocked")))
        lay.addWidget(hint(tr("tg.perm.blocked_hint")))
        self.blocked = QListWidget()
        self.blocked.setMaximumHeight(80)
        lay.addWidget(self.blocked)
        brow = QHBoxLayout()
        add = QPushButton(tr("tg.perm.block"))
        add.clicked.connect(self.block)
        rm = QPushButton(tr("tg.perm.unblock"))
        rm.clicked.connect(self.unblock)
        brow.addWidget(add)
        brow.addWidget(rm)
        brow.addStretch()
        lay.addLayout(brow)
        self.note = note_label()
        lay.addWidget(self.note)
        self._build_tree()
        self.refresh()

    # --- data ---
    def _title(self, action: str) -> str:
        tool = self.catalog.get(action) if self.catalog is not None else None
        return tool.title(self.lang) if tool is not None else action

    def _build_tree(self) -> None:
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        if self.catalog is not None:
            for gid in self.catalog.groups:
                item = QTreeWidgetItem([self.catalog.group_title(gid, self.lang), ""])
                f = item.font(0)
                f.setBold(True)
                item.setFont(0, f)
                groups[gid] = item
                self.tree.addTopLevelItem(item)
            tools = list(self.catalog.tools.values())
        else:
            tools = []
        names = {t.name for t in tools}
        p = self.store.load()
        other: QTreeWidgetItem | None = None
        for tool in tools:
            child = QTreeWidgetItem([self._title(tool.name), ""])
            child.setData(0, ACTION_ROLE, tool.name)
            child.setToolTip(0, f"{tool.name}\n{tool.subtitle(self.lang)}".strip())
            groups[tool.group].addChild(child)
        for action in sorted(set(p.actions) - names):
            if other is None:
                other = QTreeWidgetItem([tr("tg.perm.other"), ""])
                self.tree.addTopLevelItem(other)
            child = QTreeWidgetItem([action, ""])
            child.setData(0, ACTION_ROLE, action)
            other.addChild(child)

    def _children(self):
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                yield group, group.child(j)

    def refresh(self) -> None:
        try:
            p = self.store.load()
        except Exception as e:  # noqa: BLE001
            show_note(self.note, error_text(e), False)
            return
        self._loading = True
        try:
            self.enabled.setChecked(p.enabled)
            self.full.setChecked(p.fullAccess)
            self.max_messages.setValue(p.maxMessages)
            colors = {"allow": "#2f9e44", "confirm": "#e67700", "deny": "#e03131"}
            counts: dict[int, dict[str, int]] = {}
            for group, child in self._children():
                rule = p.rule(child.data(0, ACTION_ROLE))
                child.setText(1, tr("rule." + rule))
                child.setForeground(1, QColor(colors.get(rule, "black")))
                c = counts.setdefault(id(group), {})
                c[rule] = c.get(rule, 0) + 1
            for i in range(self.tree.topLevelItemCount()):
                group = self.tree.topLevelItem(i)
                c = counts.get(id(group), {})
                group.setText(1, " · ".join(f"{tr('rule.' + r)} {c[r]}" for r in RULES if c.get(r)))
            self.blocked.clear()
            for chat in p.blockedChats:
                self.blocked.addItem(chat)
        finally:
            self._loading = False

    def filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            shown = 0
            for j in range(group.childCount()):
                child = group.child(j)
                hit = not needle or needle in child.text(0).lower() or needle in str(child.data(0, ACTION_ROLE))
                child.setHidden(not hit)
                shown += hit
            group.setHidden(shown == 0)
            group.setExpanded(bool(needle) and shown > 0)

    # --- edits ---
    def apply(self, *commands: list[str]) -> bool:
        """Apply CLI-style verbs (TelegramPermissions.applied); loosening asks first, tightening never asks."""
        if self._loading or not commands:
            return False
        try:
            current = self.store.load()
            new = current
            for args in commands:
                new = new.applied(args)
        except ValueError as e:
            show_note(self.note, str(e), False)
            self.refresh()
            return False
        if new.to_json() == current.to_json():
            return False
        if current.loosens(new) and not confirm(self, tr("loosen.confirm")):
            self.refresh()
            return False
        try:
            self.store.change(lambda cur: _apply_all(cur, commands))
        except Exception as e:  # noqa: BLE001 - e.g. the seal refuses while locked
            show_note(self.note, error_text(e), False)
            self.refresh()
            return False
        self.h.log("settings", "telegram permissions: " + "; ".join(" ".join(a) for a in commands))
        show_note(self.note, tr("ui.saved"), True)
        self.refresh()
        return True

    def set_selected(self, rule: str) -> None:
        actions: list[str] = []
        for item in self.tree.selectedItems():
            if item.childCount():
                actions += [item.child(j).data(0, ACTION_ROLE) for j in range(item.childCount())
                            if not item.child(j).isHidden()]
            elif item.data(0, ACTION_ROLE):
                actions.append(item.data(0, ACTION_ROLE))
        if not actions:
            show_note(self.note, tr("tg.perm.select_first"), False)
            return
        self.apply(*[["set", a, rule] for a in dict.fromkeys(actions)])

    def block(self) -> None:
        chat, ok = QInputDialog.getText(self, tr("tg.perm.block"), tr("tg.perm.block_prompt"))
        if ok and chat.strip():
            self.apply(["block", chat.strip()])

    def unblock(self) -> None:
        item = self.blocked.currentItem()
        if item is not None:
            self.apply(["unblock", item.text()])


def _apply_all(p: Any, commands: tuple[list[str], ...]) -> Any:
    for args in commands:
        p = p.applied(args)
    return p


# ---------------------------------------------------------------------------------------------------------------------
# Activity


class ActivityTab(QWidget):
    def __init__(self, h: Harness, bridge: Bridge, activity: Any):
        super().__init__()
        self.h, self.bridge, self.activity = h, bridge, activity
        self.catalog = _catalog()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(hint(tr("tg.act.hint")))
        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels([tr("tg.act.time"), tr("tg.perm.action"), tr("tg.act.chat"), tr("tg.act.outcome"),
                                   tr("tg.act.detail")])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        for col in range(4):
            self.tree.header().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.count = QLabel()
        row.addWidget(self.count)
        row.addStretch()
        refresh = QPushButton(tr("ui.refresh"))
        refresh.clicked.connect(self.refresh)
        clear = QPushButton(tr("tg.act.clear"))
        clear.clicked.connect(self.clear)
        row.addWidget(refresh)
        row.addWidget(clear)
        lay.addLayout(row)
        try:
            activity.on_change(lambda _e: bridge.ui(lambda: self.refresh() if alive(self) else None))
        except Exception:  # noqa: BLE001
            pass
        self.refresh()

    def _title(self, action: str) -> str:
        if action == "bot_ignored":
            return tr("tg.act.bot_ignored")
        tool = self.catalog.get(action) if self.catalog is not None else None
        return tool.title(language()) if tool is not None else action

    def refresh(self) -> None:
        try:
            data = self.activity.read(300)
        except Exception as e:  # noqa: BLE001
            self.count.setText(error_text(e))
            return
        self.tree.clear()
        colors = {"done": "#2f9e44", "declined": "#e67700", "blocked": "#e03131", "failed": "#e03131"}
        for e in data.get("entries", []):
            detail = e.get("detail") or ""
            if e.get("error"):
                detail = f"{detail} — {e['error']}" if detail else e["error"]
            item = QTreeWidgetItem([local_time(e.get("date")), self._title(e.get("action", "")), e.get("chat", ""),
                                    tr("tg.outcome." + e.get("outcome", "failed")), detail])
            item.setForeground(3, QColor(colors.get(e.get("outcome"), "black")))
            item.setToolTip(4, detail)
            self.tree.addTopLevelItem(item)
        total = data.get("total", 0)
        self.count.setText(tr("tg.act.count", n=total) if total else tr("tg.act.empty"))

    def clear(self) -> None:
        if confirm(self, tr("tg.act.clear_confirm")):
            self.activity.clear()
            self.refresh()


# ---------------------------------------------------------------------------------------------------------------------


class TelegramPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.telegram")))
        tabs = QTabWidget()
        account = h.components.get("telegram_account")
        store = h.components.get("telegram_permissions")
        activity = h.components.get("telegram_activity")
        tabs.addTab(AccountTab(h, bridge, account) if account is not None else _missing(), tr("tg.tab.account"))
        tabs.addTab(PermissionsTab(h, store) if store is not None else _missing(), tr("tg.tab.permissions"))
        tabs.addTab(ActivityTab(h, bridge, activity) if activity is not None else _missing(), tr("tg.tab.activity"))
        lay.addWidget(tabs, 1)


def _missing() -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.addWidget(QLabel(tr("area.unavailable")))
    lay.addStretch()
    return w


def build(h: Harness, bridge: Bridge) -> QWidget:
    if not any(h.components.get(k) is not None
               for k in ("telegram_account", "telegram_permissions", "telegram_activity")):
        return unavailable(tr("page.telegram"))
    return TelegramPage(h, bridge)
