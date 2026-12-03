"""Render the app icon (assets/dictator.ico) and the Setup wizard images (installer/art/*.png) from the same drawing
as the tray icon (dictator.app.main.make_icon). Run after changing the look; the outputs are committed, so building
the installer (locally or in CI) doesn't need Qt rendering.

    uv run python scripts/make_installer_art.py
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPen

ROOT = Path(__file__).resolve().parents[1]
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
WIZARD_SIZES = ((202, 386), (269, 515), (336, 643), (403, 772), (534, 1022))
SMALL_SIZES = (58, 73, 87, 116, 145)
TOP, BOTTOM = "#5fb8f5", "#2a8fe0"


def draw_logo(p: QPainter, rect: QRectF) -> None:
    """The round blue badge with a white "D" (same proportions as the tray icon)."""
    grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
    grad.setColorAt(0, QColor(TOP))
    grad.setColorAt(1, QColor(BOTTOM))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(rect)
    font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
    font.setPixelSize(max(6, round(rect.height() * 0.47)))
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "D")


def icon_image(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    margin = max(0.5, size / 32)
    draw_logo(p, QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(data)


def write_ico(path: Path, sizes: tuple[int, ...]) -> None:
    """ICO container with PNG entries (Windows Vista and later read them at every size)."""
    blobs = [png_bytes(icon_image(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = b""
    for size, blob in zip(sizes, blobs, strict=True):
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + entries + b"".join(blobs))


def wizard_image(w: int, h: int) -> QImage:
    """Welcome/Finished page banner: brand gradient, the badge, the name and a short line."""
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    grad = QLinearGradient(0, 0, w * 0.4, h)
    grad.setColorAt(0, QColor("#3ea6ee"))
    grad.setColorAt(1, QColor("#1e6fc2"))
    p.fillRect(0, 0, w, h, grad)
    # soft rings behind the badge
    p.setPen(QPen(QColor(255, 255, 255, 28), max(1.0, w / 120)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx, cy = w / 2, h * 0.36
    for r in (0.42, 0.62, 0.84):
        p.drawEllipse(QRectF(cx - w * r, cy - w * r, 2 * w * r, 2 * w * r))
    badge = w * 0.46
    p.setPen(QPen(QColor(255, 255, 255, 230), max(1.5, w / 70)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(cx - badge / 2 - w / 70, cy - badge / 2 - w / 70, badge + w / 35, badge + w / 35))
    draw_logo(p, QRectF(cx - badge / 2, cy - badge / 2, badge, badge))
    title = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
    title.setPixelSize(round(w * 0.15))
    p.setFont(title)
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, h * 0.58, w, h * 0.1), Qt.AlignmentFlag.AlignCenter, "Dictator")
    sub = QFont("Segoe UI", 10)
    sub.setPixelSize(round(w * 0.062))
    p.setFont(sub)
    p.setPen(QColor(255, 255, 255, 210))
    p.drawText(QRectF(w * 0.08, h * 0.68, w * 0.84, h * 0.14),
               Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
               "AI agent · Telegram · dictation")
    p.end()
    return img


def main() -> int:
    QGuiApplication(sys.argv)
    write_ico(ROOT / "assets" / "dictator.ico", ICON_SIZES)
    art = ROOT / "installer" / "art"
    art.mkdir(parents=True, exist_ok=True)
    for w, h in WIZARD_SIZES:
        wizard_image(w, h).save(str(art / f"wizard-{w}x{h}.png"), "PNG")
    for s in SMALL_SIZES:
        icon_image(s).save(str(art / f"small-{s}.png"), "PNG")
    icon_image(512).save(str(ROOT / "assets" / "dictator-512.png"), "PNG")
    print("wrote assets/dictator.ico, assets/dictator-512.png and installer/art/*.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
