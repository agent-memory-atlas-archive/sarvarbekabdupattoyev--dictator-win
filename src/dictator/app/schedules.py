"""Scheduled tasks page: the automations store (scheduled jobs and Telegram watches) as a list you can add to,
edit, pause, run now and delete. Results are posted to the chosen chat (a desktop chat or the Telegram bot)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..contracts import BOT_CHAT
from ..core.harness import Harness
from . import icons, theme
from .bridge import Bridge
from .i18n import tr

# (label key, minutes; None = custom)
REPEATS = [("sched.once", 0), ("sched.hourly", 60), ("sched.daily", 1440), ("sched.weekly", 10080),
           ("sched.every", None)]


def every_text(minutes: int) -> str:
    if not minutes:
        return tr("sched.once")
    for key, value in REPEATS:
        if value == minutes:
            return tr(key)
    if minutes % 1440 == 0:
        return tr("sched.every_days", n=minutes // 1440)
    if minutes % 60 == 0:
        return tr("sched.every_hours", n=minutes // 60)
    return tr("sched.every_minutes", n=minutes)


def local(iso_text: str | None) -> str:
    if not iso_text:
        return "—"
    try:
        when = dt.datetime.fromisoformat(iso_text.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return iso_text
    return when.strftime("%d.%m %H:%M")


class ScheduleDialog(QDialog):
    """New or edited job: name, what to do, first run, repeat, where the result goes."""

    def __init__(self, parent: QWidget, targets: list[tuple[str, str]], item: Any = None,
                 default_target: str | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("sched.edit") if item else tr("sched.new"))
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 16, 12)
        title = QLabel(tr("sched.edit") if item else tr("sched.new"))
        title.setObjectName("BigTitle")
        lay.addWidget(title)
        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(18)
        self.name = QLineEdit(item.title if item else "")
        self.name.setPlaceholderText(tr("sched.name.hint"))
        self.prompt = QPlainTextEdit(item.instructions if item else "")
        self.prompt.setPlaceholderText(tr("sched.prompt.hint"))
        self.prompt.setMinimumHeight(110)
        self.when = QDateTimeEdit()
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("dd.MM.yyyy  HH:mm")
        start = QDateTime.currentDateTime().addSecs(5 * 60)
        if item and item.nextRun:
            try:
                start = QDateTime(dt.datetime.fromisoformat(item.nextRun.replace("Z", "+00:00")).astimezone()
                                  .replace(tzinfo=None))
            except ValueError:
                pass
        self.when.setDateTime(start)
        rep = QHBoxLayout()
        self.repeat = QComboBox()
        for key, minutes in REPEATS:
            self.repeat.addItem(tr(key), minutes)
        self.minutes = QSpinBox(minimum=1, maximum=31 * 24 * 60, value=30)
        self.minutes.setSuffix(" " + tr("sched.min"))
        rep.addWidget(self.repeat, 1)
        rep.addWidget(self.minutes)
        self.target = QComboBox()
        for chat, label in targets:
            self.target.addItem(label, chat)
        form.addRow(tr("sched.name"), self.name)
        form.addRow(tr("sched.prompt"), self.prompt)
        form.addRow(tr("sched.when"), self.when)
        form.addRow(tr("sched.repeat"), rep)
        form.addRow(tr("sched.target"), self.target)
        lay.addLayout(form)
        if item:
            every = item.everyMinutes
            idx = self.repeat.findData(every)
            self.repeat.setCurrentIndex(idx if idx >= 0 else len(REPEATS) - 1)
            if every:
                self.minutes.setValue(every)
            idx = self.target.findData(item.reportTo)
            if idx < 0:
                self.target.addItem(item.reportTo, item.reportTo)
                idx = self.target.count() - 1
            self.target.setCurrentIndex(idx)
            self.target.setEnabled(False)          # the store can't move a job to another chat
        elif default_target:
            idx = self.target.findData(default_target)
            if idx >= 0:
                self.target.setCurrentIndex(idx)
        self.repeat.currentIndexChanged.connect(self._repeat_changed)
        self._repeat_changed()
        buttons = QDialogButtonBox()
        ok = buttons.addButton(tr("btn.save"), QDialogButtonBox.ButtonRole.AcceptRole)
        theme.mark(ok, primary=True)
        buttons.addButton(tr("btn.cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        theme.dark_title_bar(self, theme.current().night)

    def _repeat_changed(self) -> None:
        self.minutes.setVisible(self.repeat.currentData() is None)

    def _check(self) -> None:
        if not self.name.text().strip() or not self.prompt.toPlainText().strip():
            QMessageBox.information(self, tr("app.name"), tr("sched.need_fields"))
            return
        self.accept()

    def values(self) -> dict[str, Any]:
        minutes = self.repeat.currentData()
        if minutes is None:
            minutes = self.minutes.value()
        at = self.when.dateTime().toPython().astimezone()
        return {"title": self.name.text().strip(), "prompt": self.prompt.toPlainText().strip(), "at": at,
                "every": int(minutes), "target": self.target.currentData()}


class SchedulesPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge, hub: Any, window: Any = None):
        super().__init__()
        self.h, self.bridge, self.hub, self.main = h, bridge, hub, window
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 12)
        from .window import card, muted_label

        box, bl = card(tr("page.schedules"))
        bl.addWidget(muted_label(tr("sched.hint")))
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels([tr("sched.col.name"), tr("sched.col.next"), tr("sched.col.repeat"),
                                   tr("sched.col.state"), tr("sched.col.runs")])
        self.tree.setColumnWidth(0, 260)
        self.tree.setColumnWidth(1, 110)
        self.tree.setColumnWidth(2, 130)
        self.tree.setColumnWidth(3, 90)
        self.tree.setIconSize(icons.pixmap("clock", "#000", 20).size())
        self.tree.itemDoubleClicked.connect(lambda _i, _c: self.edit())
        self.tree.itemSelectionChanged.connect(self._selection)
        bl.addWidget(self.tree, 1)
        self.empty = muted_label(tr("sched.empty"))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(self.empty, 1)          # takes the tree's room when there are no jobs (hint stays on top)
        row = QHBoxLayout()
        self.remove_btn = theme.mark(QPushButton(tr("btn.remove")), danger=True)
        self.remove_btn.clicked.connect(self.remove)
        self.pause_btn = QPushButton(tr("sched.pause"))
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.run_btn = QPushButton(tr("sched.run_now"))
        self.run_btn.clicked.connect(self.run_now)
        self.edit_btn = QPushButton(tr("sched.edit"))
        self.edit_btn.clicked.connect(self.edit)
        self.calm_btn = QPushButton(tr("sched.stop_acting"))   # an acting watch back to reporting only
        self.calm_btn.clicked.connect(self.stop_acting)
        add = theme.mark(QPushButton(tr("sched.new")), primary=True)
        add.clicked.connect(self.add)
        for b in (self.remove_btn, self.pause_btn, self.run_btn, self.edit_btn, self.calm_btn):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(add)
        bl.addLayout(row)
        self.note = muted_label()
        bl.addWidget(self.note)
        lay.addWidget(box, 1)
        self._timer = QTimer(self, interval=5000)           # runs only while the page shows (showEvent)
        self._timer.timeout.connect(lambda: self.isVisible() and self.refresh())
        theme.on_change(self, lambda _c: self.refresh())
        self.refresh()

    # data ------------------------------------------------------------------------------------------------------------
    @property
    def store(self) -> Any:
        return self.hub.automations

    def targets(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if self.main is not None:
            from .window import chat_title

            for chat in self.main.chat_ids():
                out.append((chat, "💬 " + chat_title(self.main._messages(chat))))
        if self.h.components.get("bot") is not None:
            out.append((BOT_CHAT, "🤖 " + tr("page.bot")))
        return out or [("local-1", tr("app.name"))]

    def selected(self) -> Any:
        item = self.tree.currentItem()
        if item is None:
            return None
        found = [a for a in self.store.all if a.id == item.data(0, Qt.ItemDataRole.UserRole)]
        return found[0] if found else None

    def showEvent(self, e) -> None:  # noqa: N802 - jobs may have run or been added from a chat meanwhile
        super().showEvent(e)
        self.refresh()
        self._timer.start()

    def hideEvent(self, e) -> None:  # noqa: N802
        super().hideEvent(e)
        self._timer.stop()

    def refresh(self) -> None:
        c = theme.current()
        keep = self.selected()
        scroll = self.tree.verticalScrollBar().value()
        self.tree.clear()
        items = self.store.all
        for a in items:
            name = a.title if a.kind == "schedule" else f"{'⚡' if a.act else '👁'} {a.title}"
            state = tr("sched.paused") if a.paused else tr("sched.active")
            row = QTreeWidgetItem([name, "—" if a.paused else local(a.nextRun),
                                   every_text(a.everyMinutes) if a.kind == "schedule"
                                   else tr("sched.watch_every", n=a.everyMinutes), state, str(a.runs)])
            row.setData(0, Qt.ItemDataRole.UserRole, a.id)
            row.setIcon(0, icons.icon("pause" if a.paused else "clock", c.muted if a.paused else c.accent, 20))
            tip = a.instructions[:600]
            if a.kind == "watch" and a.act:
                tip = tr("sched.acts_tip") + "\n\n" + tip
            if a.lastResult:
                tip += f"\n\n{tr('sched.last')} ({local(a.lastRun)}):\n{a.lastResult[:600]}"
            for col in range(5):
                row.setToolTip(col, tip)
            self.tree.addTopLevelItem(row)
            if keep is not None and keep.id == a.id:
                self.tree.setCurrentItem(row)
        self.tree.verticalScrollBar().setValue(scroll)       # a 5 s refresh must not jump the list to the top
        self.tree.setVisible(bool(items))
        self.empty.setVisible(not items)
        if self.h.status.phase != "ready" and items:
            self.note.setText(tr("sched.agent_off"))
        elif not self.note.property("sticky"):
            self.note.setText("")
        self._selection()

    def _selection(self) -> None:
        a = self.selected()
        for b in (self.remove_btn, self.pause_btn, self.run_btn, self.edit_btn):
            b.setEnabled(a is not None)
        self.calm_btn.setVisible(a is not None and a.kind == "watch" and a.act)
        if a is not None:
            self.pause_btn.setText(tr("sched.resume") if a.paused else tr("sched.pause"))
            self.edit_btn.setEnabled(a.kind == "schedule")

    def _try(self, fn, done: str = "") -> bool:
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - AutomationError and friends: show the reason
            QMessageBox.warning(self, tr("app.name"), str(e) or e.__class__.__name__)
            return False
        if done:
            self.note.setText(done)
        self.refresh()
        if self.main is not None:
            self.main.refresh_rows()
        return True

    # actions ---------------------------------------------------------------------------------------------------------
    def add(self) -> None:
        current = None
        if self.main is not None and self.main.chat_ids():
            current = self.main.chat_ids()[0]
        dlg = ScheduleDialog(self, self.targets(), default_target=current)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        v = dlg.values() if accepted else None
        dlg.deleteLater()
        if v is None:
            return
        if self._try(lambda: self.store.schedule(v["title"], v["prompt"], at=v["at"],
                                                 every_minutes=v["every"] or None, report_to=v["target"]),
                     tr("sched.added", when=v["at"].strftime("%d.%m %H:%M"))):
            self.h.log("schedules", f"added from the app: {v['title']}")

    def edit(self) -> None:
        a = self.selected()
        if a is None or a.kind != "schedule":
            return
        dlg = ScheduleDialog(self, self.targets(), item=a)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        v = dlg.values() if accepted else None
        dlg.deleteLater()
        if v is None:
            return
        self._try(lambda: self.store.update(a.id, title=v["title"], instructions=v["prompt"],
                                            every_minutes=v["every"], at=v["at"]), tr("sched.saved"))

    def stop_acting(self) -> None:
        a = self.selected()
        if a is not None and a.kind == "watch" and a.act:
            self._try(lambda: self.store.update(a.id, act=False), tr("sched.stopped_acting"))

    def toggle_pause(self) -> None:
        a = self.selected()
        if a is not None:
            self._try(lambda: self.store.pause(a.id, not a.paused))

    def run_now(self) -> None:
        a = self.selected()
        if a is None:
            return

        def go() -> None:
            if a.paused:
                self.store.pause(a.id, False)
            self.store.update(a.id, at=dt.datetime.now().astimezone())
        self._try(go, tr("sched.run_soon"))

    def remove(self) -> None:
        a = self.selected()
        if a is None:
            return
        from .window import confirm_box

        if confirm_box(self, tr("sched.remove_confirm", title=a.title), tr("btn.remove"), danger=True):
            self._try(lambda: self.store.remove(a.id))


def build(h: Harness, bridge: Bridge, window: Any = None) -> QWidget:
    hub = h.components.get("automation")
    if hub is None:
        from .window import card, muted_label

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        box, bl = card()
        bl.addWidget(muted_label(tr("area.unavailable")))
        lay.addWidget(box)
        lay.addStretch()
        return w
    return SchedulesPage(h, bridge, hub, window)
