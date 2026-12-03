"""Memory page: what Dictator remembers about the user — list, add, edit, forget, clear; semantic search model,
deep memory pause/status, and running the memory review now.

Uses harness.components["memory"] (MemoryManager): list, remember, update, forget, clear, settings, set_settings,
deep_status, review. Writes run on the harness loop (the store debounces its saves there).
"""
from __future__ import annotations

from html import escape
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.harness import Harness
from .. import theme
from ..bridge import Bridge
from ..i18n import tr
from ..window import page_title
from .common import (
    FlowLayout,
    confirm,
    error_text,
    hint,
    local_time,
    note_label,
    on_loop,
    run,
    show_note,
    unavailable,
    wrapping_check,
)

KINDS = ("profile", "preference", "person", "project", "routine", "fact")
ID_ROLE = Qt.ItemDataRole.UserRole


class ItemDialog(QDialog):
    def __init__(self, parent: QWidget, title: str, text: str = "", kind: str = "fact"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(480, 220)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.text = QPlainTextEdit(text)
        self.kind = QComboBox()
        for k in KINDS:
            self.kind.addItem(tr("mem.kind." + k), k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(kind)))
        form.addRow(tr("mem.text"), self.text)
        form.addRow(tr("mem.kind"), self.kind)
        lay.addLayout(form)
        buttons = QDialogButtonBox()
        save = buttons.addButton(tr("btn.save"), QDialogButtonBox.ButtonRole.AcceptRole)
        theme.mark(save, primary=True)
        buttons.addButton(tr("btn.cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.text.setFocus()


class MemoryPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge, memory: Any):
        super().__init__()
        self.h, self.bridge, self.memory = h, bridge, memory
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.memory")))
        lay.addWidget(hint(tr("mem.hint")))
        top = QHBoxLayout()
        self.kind_filter = QComboBox()
        self.kind_filter.addItem(tr("mem.kind.all"), None)
        for k in KINDS:
            self.kind_filter.addItem(tr("mem.kind." + k), k)
        self.kind_filter.currentIndexChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("mem.search"))
        self.search.textChanged.connect(self.refresh)
        top.addWidget(self.kind_filter)
        top.addWidget(self.search, 1)
        lay.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels([tr("mem.text"), tr("mem.kind"), tr("mem.source"), tr("mem.updated")])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setWordWrap(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            self.tree.header().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemDoubleClicked.connect(lambda *_: self.edit())
        lay.addWidget(self.tree, 1)
        self.empty = QLabel()
        self.empty.setObjectName("Muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setMinimumHeight(120)
        lay.addWidget(self.empty, 1)

        row = FlowLayout()
        for text, fn in ((tr("btn.add"), self.add), (tr("mem.edit"), self.edit), (tr("mem.forget"), self.forget)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.add_stretch()
        self.count = QLabel()
        row.addWidget(self.count)
        clear = QPushButton(tr("mem.clear"))
        clear.clicked.connect(self.clear)
        row.addWidget(clear)
        lay.addLayout(row)
        self.note = note_label()
        lay.addWidget(self.note)

        box = QGroupBox(tr("mem.settings"))
        bl = QVBoxLayout(box)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        mrow = QHBoxLayout()
        self.model = QLineEdit()
        self.model.setPlaceholderText(tr("mem.model.placeholder"))
        save_model = QPushButton(tr("btn.save"))
        save_model.clicked.connect(self.save_model)
        mrow.addWidget(self.model, 1)
        mrow.addWidget(save_model)
        form.addRow(tr("mem.model"), mrow)
        bl.addLayout(form)
        self.stats = QLabel()
        self.stats.setObjectName("Muted")
        self.stats.setWordWrap(True)
        bl.addWidget(self.stats)
        self.deep_local = QCheckBox(tr("mem.deep.local"))
        self.deep_local.setChecked(bool(getattr(self.h.config, "deepMemoryLocal", True)))
        self.deep_local.toggled.connect(self.toggle_local)
        bl.addWidget(wrapping_check(self.deep_local))
        self.deep_paused = QCheckBox(tr("mem.deep.paused"))
        self.deep_paused.toggled.connect(self.toggle_deep)
        bl.addWidget(wrapping_check(self.deep_paused))
        self.deep = QLabel()
        self.deep.setObjectName("Muted")
        self.deep.setWordWrap(True)
        self.deep.setTextFormat(Qt.TextFormat.RichText)
        bl.addWidget(self.deep)
        drow = FlowLayout()
        deep_btn = QPushButton(tr("mem.deep.check"))
        deep_btn.clicked.connect(self.check_deep)
        self.deep_restart = QPushButton(tr("mem.deep.restart"))
        self.deep_restart.clicked.connect(self.restart_local)
        self._deep_timer = QTimer(self, interval=4000)
        self._deep_timer.timeout.connect(self.check_deep)
        self.review_btn = QPushButton(tr("mem.review"))
        self.review_btn.clicked.connect(self.review)
        drow.addWidget(deep_btn)
        drow.addWidget(self.deep_restart)
        drow.addWidget(self.review_btn)
        bl.addLayout(drow)
        lay.addWidget(box)

        self.refresh()
        self.load_settings()

    # --- list ---
    def refresh(self) -> None:
        try:
            items = self.memory.list(self.kind_filter.currentData())
        except Exception as e:  # noqa: BLE001
            show_note(self.note, error_text(e), False)
            return
        needle = self.search.text().strip().lower()
        if needle:
            items = [i for i in items if needle in str(i.get("text", "")).lower()]
        selected = self._selected_id()
        self.tree.clear()
        for i in sorted(items, key=lambda i: str(i.get("updated", "")), reverse=True):
            kind = str(i.get("kind", "fact"))
            item = QTreeWidgetItem([str(i.get("text", "")), tr("mem.kind." + kind) if kind in KINDS else kind,
                                    str(i.get("source", "")), local_time(i.get("updated"))])
            item.setData(0, ID_ROLE, i.get("id"))
            item.setData(1, ID_ROLE, kind)
            item.setToolTip(0, str(i.get("text", "")))
            self.tree.addTopLevelItem(item)
            if i.get("id") == selected:
                self.tree.setCurrentItem(item)
        self.count.setText(tr("mem.count", n=len(items)))
        filtered = bool(needle) or self.kind_filter.currentData() is not None
        self.empty.setText(tr("mem.empty_filtered") if filtered else tr("mem.empty"))
        self.tree.setVisible(bool(items))
        self.empty.setVisible(not items)

    def _selected_id(self) -> Any:
        item = self.tree.currentItem()
        return item.data(0, ID_ROLE) if item is not None else None

    def _write(self, fn: Any, *args: Any, ok: str = "", **kwargs: Any) -> None:
        def done(result: Any) -> None:
            if isinstance(result, BaseException):
                show_note(self.note, error_text(result), False)
            else:
                show_note(self.note, ok, True if ok else None)
            self.refresh()
            self.load_settings()

        run(self.bridge, self, on_loop(fn, *args, **kwargs), done)

    def add(self) -> None:
        dlg = ItemDialog(self, tr("mem.add"))
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.text.toPlainText().strip():
            self._write(self.memory.remember, dlg.text.toPlainText().strip(), dlg.kind.currentData(), "Dictator",
                        ok=tr("ui.saved"))

    def edit(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            show_note(self.note, tr("mem.select_first"), False)
            return
        dlg = ItemDialog(self, tr("mem.edit"), item.text(0), item.data(1, ID_ROLE))
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.text.toPlainText().strip():
            self._write(self.memory.update, item.data(0, ID_ROLE), dlg.text.toPlainText().strip(),
                        dlg.kind.currentData(), ok=tr("ui.saved"))

    def forget(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            show_note(self.note, tr("mem.select_first"), False)
            return
        if confirm(self, tr("mem.forget_confirm", text=item.text(0)[:120]), tr("mem.forget"), danger=True):
            self._write(self.memory.forget, item.data(0, ID_ROLE), ok=tr("mem.forgotten"))

    def clear(self) -> None:
        if not confirm(self, tr("mem.clear_confirm"), tr("mem.clear"), danger=True):
            return

        def done(result: Any) -> None:
            show_note(self.note, error_text(result) if isinstance(result, BaseException) else tr("mem.cleared"),
                      not isinstance(result, BaseException))
            self.refresh()
            self.load_settings()

        self.h.log("settings", "memory cleared by the user")
        run(self.bridge, self, self.memory.clear(), done)

    # --- settings ---
    def load_settings(self) -> None:
        try:
            s = self.memory.settings()
        except Exception as e:  # noqa: BLE001
            self.stats.setText(error_text(e))
            return
        self._loading = True
        if not self.model.hasFocus():
            self.model.setText(s.get("embedding_model") or "")
        self.deep_paused.setChecked(bool(s.get("deep_paused")))
        self.deep_paused.setVisible(bool(s.get("deep_configured")))
        self._loading = False
        semantic = tr("mem.semantic.on", model=s.get("model_in_use") or "") if s.get("semantic") \
            else tr("mem.semantic.off")
        review = local_time(s["last_review"]) if s.get("last_review") else tr("mem.never")
        self.stats.setText(tr("mem.stats", items=s.get("items", 0), turns=s.get("turns", 0),
                              vectors=s.get("vectors", 0), semantic=semantic, review=review))
        if not s.get("deep_configured"):
            QTimer.singleShot(0, self.check_deep)

    def save_model(self) -> None:
        model = self.model.text().strip()
        self.model.clearFocus()
        self._write(self.memory.set_settings, embedding_model=model, ok=tr("ui.saved"))

    def toggle_deep(self, paused: bool) -> None:
        if not self._loading:
            self._write(self.memory.set_settings, deep_paused=paused)

    # --- deep memory on this PC ---
    def _local(self) -> Any:
        return self.h.components.get("deep_memory_local")

    def toggle_local(self, on: bool) -> None:
        local = self._local()
        self.h.config_store.set(deepMemoryLocal=on)
        self.h.log("settings", f"deep memory on this PC {'on' if on else 'off'}")
        if local is not None:
            run(self.bridge, self, local.restart() if on else local.stop(), lambda _r: self.check_deep())

    def restart_local(self) -> None:
        local = self._local()
        if local is not None:
            self.deep.setText(tr("mem.deep.local.starting"))
            run(self.bridge, self, local.restart(), lambda _r: self.check_deep())

    def check_deep(self) -> None:
        if not self._deep_timer.isActive():
            self.deep.setText(tr("mem.deep.checking"))

        def done(result: Any) -> None:
            if isinstance(result, BaseException):
                self.deep.setText(error_text(result))
                return
            local = result.get("local") or {}
            busy = local.get("state") in ("installing", "starting")
            self._deep_timer.start() if busy else self._deep_timer.stop()
            self.deep_restart.setVisible(bool(local) and local.get("enabled", False))
            if not result.get("configured"):
                state = local.get("state", "off")
                if state in ("installing", "starting", "failed", "stopped"):
                    text = tr("mem.deep.local." + state)
                    if local.get("detail"):
                        color = "#e03131" if state == "failed" else "inherit"
                        text += f"<br><span style='color:{color}'>{local['detail']}</span>"
                    self.deep.setText(text)
                else:
                    self.deep.setText(tr("mem.deep.local.off") if local else tr("mem.deep.none"))
                return
            text = tr("mem.deep.status", state=tr("mem.deep.running") if result.get("running")
                      else tr("mem.deep.stopped"), facts=result.get("facts", 0),
                      observations=result.get("observations", 0), pending=result.get("pending_turns", 0))
            if result.get("last_sync"):
                text += " · " + tr("mem.deep.last_sync", when=local_time(result["last_sync"]))
            text = escape(text)
            if result.get("last_error"):
                text += f"<br><span style='color:#e03131'>{escape(str(result['last_error']))}</span>"
            self.deep.setText(text)

        run(self.bridge, self, self.memory.deep_status(), done)

    def review(self) -> None:
        self.review_btn.setEnabled(False)
        show_note(self.note, tr("mem.review.running"))

        def done(result: Any) -> None:
            self.review_btn.setEnabled(True)
            if isinstance(result, BaseException):
                show_note(self.note, error_text(result), False)
            else:
                show_note(self.note, tr("mem.review.done", n=result), True)
            self.refresh()
            self.load_settings()

        run(self.bridge, self, self.memory.review(force=True), done)


def build(h: Harness, bridge: Bridge) -> QWidget:
    memory = h.components.get("memory")
    if memory is None:
        return unavailable(tr("page.memory"))
    return MemoryPage(h, bridge, memory)
