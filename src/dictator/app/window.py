"""The main window: a sidebar of pages (port of AgentHarnessApp's settings window + the AI Assistant chat)."""
from __future__ import annotations

import base64
import mimetypes
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..contracts import LOCAL_CHAT
from ..core.harness import Harness, Status
from .bridge import Bridge
from .i18n import tr
from .keys import has_model_key

PROVIDERS = [
    # id, title, default base URL, default model
    ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "anthropic/claude-sonnet-5.5"),
    ("anthropic", "Anthropic", "https://api.anthropic.com/v1", "claude-sonnet-5-5"),
    ("openai", "OpenAI", "https://api.openai.com/v1", "gpt-5.5"),
    ("chatgpt", "ChatGPT (obuna)", "https://chatgpt.com/backend-api/codex", "gpt-5.5"),
    ("xai", "xAI", "https://api.x.ai/v1", "grok-5"),
    ("ollama", "Ollama (lokal)", "http://localhost:11434/v1", "qwen3:32b"),
    ("lmstudio", "LM Studio (lokal)", "http://localhost:1234/v1", "local-model"),
    ("custom", "Boshqa (OpenAI-mos)", "", ""),
]


def provider_rows() -> list[tuple[str, str, str, str, str]]:
    """(id, title, base URL, default model, key page) from the proxy's catalog, or the built-in list."""
    try:
        from ..proxy.providers import PROVIDERS as CATALOG

        return [(p.id, p.title, p.base_url, p.default_model, p.key_page) for p in CATALOG.values()]
    except ImportError:
        return [(pid, title, url, model, "") for pid, title, url, model in PROVIDERS]



def page_title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet("font-size: 20px; font-weight: 600; margin-bottom: 8px;")
    return lbl


class HomePage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        self.h, self.bridge = h, bridge
        lay = QVBoxLayout(self)
        lay.addWidget(page_title(tr("home.title")))
        self.state = QLabel()
        self.state.setStyleSheet("font-size: 15px;")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        row = QHBoxLayout()
        self.start_btn = QPushButton(tr("btn.start"))
        self.stop_btn = QPushButton(tr("btn.stop"))
        self.restart_btn = QPushButton(tr("btn.restart"))
        for b in (self.start_btn, self.stop_btn, self.restart_btn):
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.steps = QLabel()
        self.steps.setTextFormat(Qt.TextFormat.RichText)
        self.steps.setStyleSheet("font-size: 14px; line-height: 160%; margin-top: 16px;")
        lay.addWidget(self.steps)
        lay.addStretch()
        rt = lambda: h.components.get("runtime")  # noqa: E731
        self.start_btn.clicked.connect(lambda: bridge.run_async(rt().start()))
        self.stop_btn.clicked.connect(lambda: bridge.run_async(rt().stop()))
        self.restart_btn.clicked.connect(lambda: bridge.run_async(rt().restart()))
        bridge.status_changed.connect(self.show_status)
        self.show_status(h.status)

    def show_status(self, st: Status) -> None:
        self.state.setText(f"<b>{tr('phase.' + st.phase)}</b> — {st.detail}")
        running = st.phase in ("starting", "ready", "provisioning")
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        cfg = self.h.config
        tg = self.h.telegram
        bot = self.h.components.get("bot")
        steps = [
            (cfg.providerConfigured or bool(self._has_key()), tr("home.step.model")),
            (st.phase == "ready", tr("home.step.agent")),
            (bool(tg and tg.connected), tr("home.step.telegram")),
            (bool(bot and (bot.identity() or {}).get("paired")), tr("home.step.bot")),
        ]
        self.steps.setText("<br>".join(f"{'✅' if ok else '⬜'} {text}" for ok, text in steps))

    def _has_key(self) -> bool:
        return has_model_key(self.h)


class ChatInput(QPlainTextEdit):
    def __init__(self, on_send):
        super().__init__()
        self.on_send = on_send
        self.setPlaceholderText(tr("chat.placeholder"))
        self.setMaximumHeight(110)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.on_send()
            return
        super().keyPressEvent(e)


class ChatPage(QWidget):
    """The desktop "AI Assistant" chat (chat id local-1)."""

    def __init__(self, h: Harness, bridge: Bridge, chat: str = LOCAL_CHAT):
        super().__init__()
        self.h, self.bridge, self.chat = h, bridge, chat
        self.messages: list[dict] = []
        self.live = ""
        self.progress = ""
        self.busy = False
        self.attachments: list[dict] = []
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(page_title(tr("page.chat")))
        top.addStretch()
        new_btn = QPushButton(tr("btn.new_chat"))
        new_btn.clicked.connect(self.new_chat)
        top.addWidget(new_btn)
        lay.addLayout(top)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        lay.addWidget(self.view, 1)
        self.status = QLabel()
        self.status.setStyleSheet("color: gray;")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.input = ChatInput(self.send)
        row.addWidget(self.input, 1)
        col = QVBoxLayout()
        self.send_btn = QPushButton(tr("btn.send"))
        self.send_btn.clicked.connect(self.send)
        attach = QPushButton(tr("btn.attach"))
        attach.clicked.connect(self.attach)
        col.addWidget(self.send_btn)
        col.addWidget(attach)
        row.addLayout(col)
        lay.addLayout(row)
        self._render_timer = QTimer(self, interval=80, singleShot=True)
        self._render_timer.timeout.connect(self.render)
        hist = h.components.get("history")
        if hist:
            self.messages = hist.messages(chat)[-100:]
        self.render()

    def render(self) -> None:
        md: list[str] = []
        for m in self.messages[-100:]:
            who = "**Siz**" if m.get("role") == "user" else "**Dictator**"
            md.append(f"{who}  \n{m.get('text', '')}")
        if self.busy:
            md.append("**Dictator**  \n" + (self.live or "…"))
        self.view.setMarkdown("\n\n---\n\n".join(md))
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
        self.status.setText(self.progress)

    def attach(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("btn.attach"))
        for p in paths[:10]:
            data = Path(p).read_bytes()
            self.attachments.append({"name": Path(p).name, "mime_type": mimetypes.guess_type(p)[0] or "",
                                     "data": base64.b64encode(data).decode()})
        if self.attachments:
            self.status.setText(", ".join(a["name"] for a in self.attachments))

    def new_chat(self) -> None:
        if self.h.turns:
            self.bridge.run_async(self.h.turns.reset(self.chat))
        self.messages = []
        self.render()

    def send(self) -> None:
        if self.busy:
            if self.h.turns:
                self.bridge.run_async(self.h.turns.cancel(self.chat))
            return
        text = self.input.toPlainText().strip()
        if not text and not self.attachments:
            return
        if self.h.turns is None or self.h.status.phase != "ready":
            if not text.startswith("/"):
                QMessageBox.information(self, tr("app.name"), tr("chat.not_ready"))
                return
        files, self.attachments = self.attachments, []
        self.input.clear()
        self.messages.append({"role": "user", "text": text, "at": time.time()})
        self.busy, self.live, self.progress = True, "", ""
        self.send_btn.setText(tr("btn.stop"))
        self.render()
        self.bridge.run_async(self._consume(text, files), lambda _r: self._finished())

    async def _consume(self, text: str, files: list[dict]) -> None:
        async for line in self.h.turns.message(self.chat, text, files=files or None):
            self.bridge.ui(lambda line=line: self._line(line))

    def _line(self, line: dict) -> None:
        if "delta" in line:
            self.live += line["delta"]
        elif "progress" in line:
            p = line["progress"]
            self.progress = f"{p.get('emoji', '')} {p.get('label') or p.get('text') or p.get('tool', '')}".strip()
        elif "reply" in line:
            if line["reply"]:
                self.messages.append({"role": "assistant", "text": line["reply"]})
        elif "error" in line:
            self.messages.append({"role": "assistant", "text": f"⚠️ {line['error']}"})
        elif line.get("stopped"):
            self.messages.append({"role": "assistant", "text": (line.get("partial") or "") + "\n\n_(to'xtatildi)_"})
        self._render_timer.start()

    def _finished(self) -> None:
        self.busy, self.live, self.progress = False, "", ""
        self.send_btn.setText(tr("btn.send"))
        self.render()


class ModelPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        self.h, self.bridge = h, bridge
        lay = QVBoxLayout(self)
        lay.addWidget(page_title(tr("page.model")))
        form = QFormLayout()
        self.provider = QComboBox()
        for pid, title, _url, _m, _page in provider_rows():
            self.provider.addItem(tr("chatgpt.title") if pid == "chatgpt" else title, pid)
        self.model = QLineEdit(h.config.model)
        self.base = QLineEdit(h.config.llmBaseURL)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText(tr("model.key_saved") if self._has_key() else "")
        form.addRow(tr("model.provider"), self.provider)
        form.addRow(tr("model.model"), self.model)
        form.addRow(tr("model.base_url"), self.base)
        form.addRow(tr("model.key"), self.key)
        lay.addLayout(form)
        row = QHBoxLayout()
        save = QPushButton(tr("btn.save"))
        save.clicked.connect(self.save)
        row.addWidget(save)
        self.chatgpt = QPushButton(tr("chatgpt.sign_in"))
        self.chatgpt.clicked.connect(self.chatgpt_sign_in)
        row.addWidget(self.chatgpt)
        row.addStretch()
        lay.addLayout(row)
        self.note = QLabel()
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        lay.addStretch()
        idx = max(0, self.provider.findData(h.config.provider))
        self.provider.setCurrentIndex(idx)
        self.provider.currentIndexChanged.connect(self.provider_changed)
        self.provider_changed()

    def _has_key(self) -> bool:
        return has_model_key(self.h)

    def provider_changed(self) -> None:
        pid = self.provider.currentData()
        for p, _t, url, model, key_page in provider_rows():
            if p == pid:
                if pid != self.h.config.provider:
                    self.base.setText(url)
                    if model:
                        self.model.setText(model)
                self.note.setText(f'<a href="{key_page}">{key_page}</a>' if key_page else "")
                self.note.setOpenExternalLinks(True)
        self.chatgpt.setVisible(pid == "chatgpt")
        self.key.setEnabled(pid != "chatgpt")

    def save(self) -> None:
        pid = self.provider.currentData()
        key = self.key.text().strip()
        if key:
            try:
                from ..proxy.providers import key_account

                account = key_account(pid)
            except ImportError:
                account = "llm"
            self.h.secrets.set(account, key)
            self.key.clear()
            self.key.setPlaceholderText(tr("model.key_saved"))
        self.h.config_store.set(provider=pid, model=self.model.text().strip() or self.h.config.model,
                                llmBaseURL=self.base.text().strip(), providerConfigured=True)
        self.h.log("settings", f"provider {pid}, model {self.h.config.model}")
        runtime = self.h.components.get("runtime")
        if runtime is not None and self.h.status.phase == "ready":
            self.note.setText(tr("phase.starting") + "…")
            self.bridge.run_async(runtime.restart())
        elif runtime is not None and self.h.status.phase in ("stopped", "failed") and has_model_key(self.h):
            self.bridge.run_async(runtime.start())
        else:
            self.note.setText(tr("agent.restart_needed"))

    def chatgpt_sign_in(self) -> None:
        """Codex device sign-in: show the code, open auth.openai.com/codex/device, wait for the approval."""
        import webbrowser

        proxy = self.h.components.get("proxy")
        account = getattr(proxy, "chatgpt", None)
        if account is None:
            self.note.setText(tr("area.unavailable"))
            return
        self.chatgpt.setEnabled(False)

        def failed(error: BaseException) -> None:
            self.chatgpt.setEnabled(True)
            self.note.setText(tr("chatgpt.failed").format(error=error))

        def switched(model) -> None:
            self.chatgpt.setEnabled(True)
            if isinstance(model, BaseException):
                failed(model)
                return
            self.provider.setCurrentIndex(max(0, self.provider.findData("chatgpt")))
            if model:
                self.model.setText(model)
            self.note.setText(tr("chatgpt.done").format(model=model or "—"))
            runtime = self.h.components.get("runtime")
            if runtime is not None and self.h.status.phase == "ready":
                self.bridge.run_async(runtime.restart())
            elif runtime is not None and self.h.status.phase in ("stopped", "failed"):
                self.bridge.run_async(runtime.start())

        def signed_in(result) -> None:
            if isinstance(result, BaseException):
                failed(result)
                return
            self.note.setText(tr("chatgpt.connecting"))
            self.bridge.run_async(proxy.use_chatgpt(), switched)

        if not hasattr(account, "start_sign_in"):     # upstream plan sign-in: loopback browser flow
            self.note.setText(tr("chatgpt.browser"))
            self.bridge.run_async(account.sign_in(open_url=webbrowser.open), signed_in)
            return

        def got_code(code) -> None:
            if isinstance(code, BaseException):
                failed(code)
                return
            QApplication.clipboard().setText(code.user_code)
            self.note.setTextFormat(Qt.TextFormat.RichText)
            self.note.setText(tr("chatgpt.code").format(
                code=f"<b style='font-size:18px'>{code.user_code}</b>", url=f'<a href="{code.url}">{code.url}</a>'))
            self.note.setOpenExternalLinks(True)
            webbrowser.open(code.url)
            self.bridge.run_async(account.finish_sign_in(code), signed_in)

        self.note.setText(tr("chatgpt.starting"))
        self.bridge.run_async(account.start_sign_in(), got_code)


class AgentPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        self.h, self.bridge = h, bridge
        cfg = h.config
        lay = QVBoxLayout(self)
        lay.addWidget(page_title(tr("page.agent")))
        lay.addWidget(QLabel(f"<b>{tr('agent.mode')}</b>"))
        self.native = QRadioButton(tr("agent.mode.native"))
        self.docker = QRadioButton(tr("agent.mode.docker"))
        (self.native if cfg.runMode == "native" else self.docker).setChecked(True)
        lay.addWidget(self.native)
        warn = QLabel(tr("agent.mode.native_warning"))
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #b06000; margin-left: 22px;")
        lay.addWidget(warn)
        lay.addWidget(self.docker)
        form = QFormLayout()
        self.internet = QCheckBox()
        self.internet.setChecked(cfg.internet)
        self.auto = QCheckBox()
        self.auto.setChecked(cfg.autoApprove)
        self.cpus = QSpinBox(minimum=1, maximum=64, value=cfg.cpus)
        self.mem = QSpinBox(minimum=2048, maximum=65536, singleStep=512, value=cfg.memoryMB)
        form.addRow(tr("agent.internet"), self.internet)
        form.addRow(tr("agent.auto_approve"), self.auto)
        form.addRow(tr("agent.cpus"), self.cpus)
        form.addRow(tr("agent.memory"), self.mem)
        lay.addLayout(form)
        row = QHBoxLayout()
        save = QPushButton(tr("btn.save"))
        save.clicked.connect(self.save)
        reset = QPushButton(tr("btn.reset_agent"))
        reset.clicked.connect(self.reset)
        row.addWidget(save)
        row.addWidget(reset)
        row.addStretch()
        lay.addLayout(row)
        self.note = QLabel()
        lay.addWidget(self.note)
        lay.addStretch()

    def save(self) -> None:
        cfg = self.h.config
        mode = "native" if self.native.isChecked() else "docker"
        loosening = ((self.internet.isChecked() and not cfg.internet) or (self.auto.isChecked() and not cfg.autoApprove)
                     or (mode == "native" and cfg.runMode != "native"))
        if loosening and QMessageBox.question(self, tr("app.name"), tr("loosen.confirm")) != \
                QMessageBox.StandardButton.Yes:
            return
        self.h.config_store.set(runMode=mode, internet=self.internet.isChecked(), autoApprove=self.auto.isChecked(),
                                cpus=self.cpus.value(), memoryMB=self.mem.value())
        self.h.log("settings", f"agent: mode {mode}, internet {self.internet.isChecked()}, "
                               f"autoApprove {self.auto.isChecked()}")
        note = tr("agent.restart_needed")
        if mode != getattr(self.h.components.get("runtime"), "mode", mode):
            note += " (Rejim almashishi uchun Dictator'ni qayta oching.)"
        self.note.setText(note)

    def reset(self) -> None:
        if QMessageBox.question(self, tr("app.name"), tr("btn.reset_agent") + "?") == QMessageBox.StandardButton.Yes:
            self.bridge.run_async(self.h.components["runtime"].reset())


class SecretsPage(QWidget):
    def __init__(self, h: Harness):
        super().__init__()
        self.h = h
        lay = QVBoxLayout(self)
        lay.addWidget(page_title(tr("page.secrets")))
        hint = QLabel(tr("secrets.hint"))
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        add = QPushButton(tr("btn.add"))
        add.clicked.connect(self.add)
        rm = QPushButton(tr("btn.remove"))
        rm.clicked.connect(self.remove)
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch()
        lay.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        for name in self.h.secrets.env_names():
            self.list.addItem(name)

    def add(self) -> None:
        name, ok = QInputDialog.getText(self, tr("page.secrets"), tr("secrets.name"))
        name = name.strip().upper()
        if not ok or not name or not name.replace("_", "").isalnum():
            return
        value, ok = QInputDialog.getText(self, tr("page.secrets"), tr("secrets.value"), QLineEdit.EchoMode.Password)
        if ok and value:
            self.h.secrets.set("env:" + name, value)
            self.h.log("secrets", f"secret {name} saved")
            self.refresh()

    def remove(self) -> None:
        item = self.list.currentItem()
        if item and self.h.secrets.delete("env:" + item.text()):
            self.h.log("secrets", f"secret {item.text()} removed")
            self.refresh()


class ActivityPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addWidget(page_title(tr("page.activity")))
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(5000)
        self.view.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        lay.addWidget(self.view)
        for line in h.journal.tail(500):
            self.view.appendPlainText(line)
        bridge.journal_line.connect(self.view.appendPlainText)


class AreaPage(QWidget):
    """A page provided by an area: harness.components["ui.<key>"] = callable(harness, bridge) -> QWidget."""

    def __init__(self, h: Harness, bridge: Bridge, key: str, title: str):
        super().__init__()
        lay = QVBoxLayout(self)
        factory = h.components.get(f"ui.{key}")
        if factory is not None:
            try:
                lay.addWidget(factory(h, bridge))
                return
            except Exception as e:  # noqa: BLE001
                h.log("ui", f"{key} page failed: {e!r}")
        lay.addWidget(page_title(title))
        lay.addWidget(QLabel(tr("area.unavailable")))
        lay.addStretch()


class AboutPage(QWidget):
    def __init__(self, h: Harness):
        super().__init__()
        from .. import __version__

        lay = QVBoxLayout(self)
        lay.addWidget(page_title(tr("page.about")))
        text = QLabel(f"{tr('about.text')}<br><br>Versiya {__version__} · rejim: {h.config.runMode}"
                      f"<br>Ma'lumotlar: {h.paths.home}")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(text)
        lay.addStretch()


class MainWindow(QMainWindow):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        self.h = h
        self.setWindowTitle(tr("app.name"))
        self.resize(1100, 760)
        split = QSplitter()
        self.nav = QListWidget()
        self.nav.setMinimumWidth(190)
        self.nav.setMaximumWidth(240)
        self.nav.setStyleSheet("QListWidget { font-size: 14px; padding: 6px; } QListWidget::item { padding: 7px; }")
        self.stack = QStackedWidget()
        split.addWidget(self.nav)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([210, 890])
        self.setCentralWidget(split)
        pages = [
            ("home", tr("page.home"), HomePage(h, bridge)),
            ("chat", tr("page.chat"), ChatPage(h, bridge)),
            ("model", tr("page.model"), ModelPage(h, bridge)),
            ("agent", tr("page.agent"), AgentPage(h, bridge)),
            ("telegram", tr("page.telegram"), AreaPage(h, bridge, "telegram", tr("page.telegram"))),
            ("bot", tr("page.bot"), AreaPage(h, bridge, "bot", tr("page.bot"))),
            ("dictation", tr("page.dictation"), AreaPage(h, bridge, "dictation", tr("page.dictation"))),
            ("windows", tr("page.windows"), AreaPage(h, bridge, "winctl", tr("page.windows"))),
            ("memory", tr("page.memory"), AreaPage(h, bridge, "memory", tr("page.memory"))),
            ("secrets", tr("page.secrets"), SecretsPage(h)),
            ("activity", tr("page.activity"), ActivityPage(h, bridge)),
            ("about", tr("page.about"), AboutPage(h)),
        ]
        self.keys: list[str] = []
        for key, title, widget in pages:
            QListWidgetItem(title, self.nav)
            wrapper = QWidget()
            wl = QVBoxLayout(wrapper)
            wl.setContentsMargins(24, 16, 24, 16)
            wl.addWidget(widget)
            self.stack.addWidget(wrapper)
            self.keys.append(key)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    def show_page(self, key: str) -> None:
        if key in self.keys:
            self.nav.setCurrentRow(self.keys.index(key))
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e) -> None:  # noqa: N802 - hide to the tray, like the macOS menu bar app
        e.ignore()
        self.hide()
