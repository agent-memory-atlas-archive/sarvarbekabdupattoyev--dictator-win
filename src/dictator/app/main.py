"""dictator-app: the tray application (port of AgentHarnessApp: menu bar item + window).

One copy per Windows user (named mutex). Closing the window hides it to the tray; Quit stops the agent
(up to 45 s, as upstream's graceful shutdown) and exits.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from ..core.harness import Harness, Status
from . import pages
from .approvals import UiDesk
from .bridge import Bridge
from .i18n import set_language, tr
from .window import MainWindow

PHASE_COLORS = {"ready": "#2f9e44", "starting": "#f08c00", "provisioning": "#f08c00", "failed": "#e03131",
                "stopping": "#868e96", "stopped": "#868e96"}


def make_icon(color: str = "#3b82f6", dot: str | None = None) -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setPen(QColor("white"))
    f = QFont("Segoe UI", 30, QFont.Weight.Bold)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "D")
    if dot:
        p.setBrush(QColor(dot))
        p.setPen(QColor("white"))
        p.drawEllipse(40, 40, 20, 20)
    p.end()
    return QIcon(pm)


class TrayApp:
    def __init__(self, app: QApplication, harness: Harness):
        self.app, self.h = app, harness
        self.bridge = Bridge(harness)
        harness.approvals.add_desk(UiDesk(self.bridge))
        pages.register(harness)               # idempotent; main() registers right after build_harness too
        self.hud = self._attach_dictation_hud()
        self.window = MainWindow(harness, self.bridge)
        self.tray = QSystemTrayIcon(make_icon(), app)
        menu = QMenu()
        self.status_action = QAction("", menu, enabled=False)
        menu.addAction(self.status_action)
        menu.addSeparator()
        for text, page in ((tr("tray.open"), "home"), (tr("tray.chat"), "chat")):
            act = QAction(text, menu)
            act.triggered.connect(lambda _=False, p=page: self.window.show_page(p))
            menu.addAction(act)
        self.start_action = QAction(tr("tray.start"), menu)
        self.start_action.triggered.connect(self.toggle_agent)
        menu.addAction(self.start_action)
        menu.addSeparator()
        quit_action = QAction(tr("tray.quit"), menu)
        quit_action.triggered.connect(self.quit)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_tray)
        self.tray.setToolTip("Dictator")
        self.tray.show()
        self.bridge.status_changed.connect(self.on_status)
        self.on_status(harness.status)

    def _attach_dictation_hud(self):
        """The dictation HUD lives on the Qt main thread; the service calls it from its own threads."""
        service = self.h.components.get("dictation")
        if service is None:
            return None
        try:
            from ..dictation.hud import DictationHUD

            hud = DictationHUD()
            service.attach_hud(hud)
            return hud
        except Exception as e:  # noqa: BLE001 - dictation without a HUD still works
            self.h.log("ui", f"dictation HUD unavailable: {e!r}")
            return None

    def on_tray(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.window.show_page("chat" if self.h.status.phase == "ready" else "home")

    def on_status(self, st: Status) -> None:
        self.status_action.setText(f"{tr('phase.' + st.phase)} — {st.detail}"[:80])
        running = st.phase in ("starting", "ready", "provisioning")
        self.start_action.setText(tr("tray.stop") if running else tr("tray.start"))
        self.tray.setIcon(make_icon(dot=PHASE_COLORS.get(st.phase)))
        self.tray.setToolTip(f"Dictator — {tr('phase.' + st.phase)}")
        if st.phase == "failed":
            self.tray.showMessage("Dictator", st.detail or tr("phase.failed"), QSystemTrayIcon.MessageIcon.Warning)

    def toggle_agent(self) -> None:
        rt = self.h.components.get("runtime")
        if rt is None:
            return
        running = self.h.status.phase in ("starting", "ready", "provisioning")
        self.bridge.run_async(rt.stop() if running else rt.start())

    def quit(self) -> None:
        self.tray.hide()
        rt = self.h.components.get("runtime")
        if rt is not None:
            try:
                self.h.submit(rt.stop()).result(45)
            except Exception:  # noqa: BLE001 - quitting anyway
                pass
        self.h.stop_thread()
        if self.hud is not None:
            self.hud.close()
        self.app.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Dictator")
    app.setStyle("Fusion")
    from ..app.wiring import build_harness

    harness = Harness()
    lock = QLockFile(str(harness.paths.home / "app.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "Dictator", "Dictator allaqachon ishlayapti (tray'ga qarang).")
        return 0
    set_language(harness.config.language)
    build_harness(harness=harness)
    pages.register(harness)
    harness.start_in_thread()
    tray = TrayApp(app, harness)
    cfg = harness.config
    has_key = False
    try:
        from .window import has_model_key

        has_key = has_model_key(harness) and cfg.providerConfigured
    except Exception:  # noqa: BLE001
        pass
    if has_key and harness.components.get("runtime") is not None:
        tray.bridge.run_async(harness.components["runtime"].start())
        tray.window.show_page("home")
    else:
        tray.window.show_page("model")
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
