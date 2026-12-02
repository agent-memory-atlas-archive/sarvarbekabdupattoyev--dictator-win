"""Standalone dictation demo: `python -m dictator.dictation [--model small] [--device cpu] [--locale uz]`.

Creates its own QApplication and HUD, starts the hook, the microphone policy and the Whisper worker. Hold the
shortcut (default Ctrl+Win), speak, release: the text is pasted into the focused app. Ctrl+C quits.
"""
from __future__ import annotations

import argparse
import signal
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m dictator.dictation", description=__doc__)
    parser.add_argument("--model", help="Whisper model: auto, tiny, base, small, medium, large-v3, large-v3-turbo")
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--locale", help="force one language (uz, ru, en, ...); default: automatic")
    parser.add_argument("--mode", choices=["holdOrDoubleTap", "hold", "tap", "doubleTap"])
    parser.add_argument("--hud", choices=["top", "bottom", "hidden"])
    parser.add_argument("--language", choices=["uz", "en", "ru"], help="UI language")
    parser.add_argument("--check-mic", action="store_true", help="only run the onboarding microphone check")
    parser.add_argument("--home", help="Dictator home folder (default %%LOCALAPPDATA%%\\Dictator)")
    args = parser.parse_args(argv)

    from dictator.core.paths import Paths

    from . import l10n
    from .service import DictationService
    l10n.set_language(args.language or "")
    paths = Paths(__import__("pathlib").Path(args.home)).ensure() if args.home else Paths.default().ensure()

    def log(message: str) -> None:
        print(message, flush=True)
    service = DictationService(state_dir=paths.state, cache_dir=paths.cache, log=log)
    if args.check_mic:
        result = service.check_microphone()
        print(f"{result.state}: {result.message} ({result.device}, loudest {result.loudest_dbfs:.1f} dBFS)")
        return 0 if result.ok else 1

    changes: dict[str, object] = {"enabled": True}
    if args.model:
        changes["whisper_model"] = args.model
    if args.device:
        changes["whisper_device"] = args.device
    if args.locale is not None:
        changes["locale"] = args.locale or None
    if args.mode:
        changes["mode"] = args.mode
    if args.hud:
        changes["hud_position"] = args.hud
    service.update_settings(**changes)

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .hud import DictationHUD
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    hud = DictationHUD()
    service.attach_hud(hud)
    service.on_status(lambda s: print(f"[status] {s.line}" + (f" — {s.detail}" if s.detail else ""), flush=True))
    service.start()
    print(f"{l10n.tr('demo.title')}: {service.status.line}", flush=True)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)     # lets Python see Ctrl+C while Qt runs
    keepalive.start(200)
    try:
        return app.exec()
    finally:
        service.stop()
        hud.close()


if __name__ == "__main__":
    sys.exit(main())
