"""Render every logo file from the one drawing in dictator.app.logo (the same one the tray icon and Settings use).
Run after changing the look; the outputs are committed, so building the installer or the website (locally or in
CI) doesn't need Qt rendering.

    uv run python scripts/make_installer_art.py

Writes: assets/dictator.ico, assets/dictator-512.png, assets/logo.svg, installer/art/wizard-*.png and small-*.png,
and the website's site/assets/ (logo.svg, icon-512.png, apple-touch-icon.png, favicon.ico, og.png, memory-graph.webp).
Use --site-only to regenerate just the website's assets.
"""
from __future__ import annotations

import argparse
import os
import struct
import sys
from itertools import pairwise
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication  # noqa: E402

from dictator.app import logo, theme  # noqa: E402
from dictator.app.graph_view import GraphView  # noqa: E402

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
FAVICON_SIZES = (16, 32, 48)
WIZARD_SIZES = ((202, 386), (269, 515), (336, 643), (403, 772), (534, 1022))
SMALL_SIZES = (58, 73, 87, 116, 145)
NAVY_TOP, NAVY_BOTTOM = "#14306A", "#0A1733"     # backdrop of the wizard banner and the social card


def new_image(w: int, h: int) -> QImage:
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    return img


def painter(img: QImage) -> QPainter:
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    return p


def icon_image(size: int, *, margin: bool = True, full_bleed: bool = False) -> QImage:
    """The tile logo. `margin` leaves the usual 1/32 transparent edge of Windows icons; `full_bleed` paints a square
    without rounded corners (Apple touch icons, which iOS rounds itself)."""
    img = new_image(size, size)
    p = painter(img)
    if full_bleed:
        grad = QLinearGradient(QPointF(0, 0), QPointF(size, size))
        grad.setColorAt(0, QColor(logo.TOP))
        grad.setColorAt(1, QColor(logo.BOTTOM))
        p.fillRect(0, 0, size, size, grad)
        logo.paint(p, QRectF(0, 0, size, size), tile=False)
    else:
        m = size / 32 if margin else 0
        logo.paint(p, QRectF(m, m, size - 2 * m, size - 2 * m))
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


def backdrop(p: QPainter, w: float, h: float, glow: QPointF, glow_r: float) -> None:
    """Deep navy gradient with a soft brand-blue glow behind the logo."""
    grad = QLinearGradient(QPointF(0, 0), QPointF(w * 0.35, h))
    grad.setColorAt(0, QColor(NAVY_TOP))
    grad.setColorAt(1, QColor(NAVY_BOTTOM))
    p.fillRect(QRectF(0, 0, w, h), grad)
    rad = QRadialGradient(glow, glow_r)
    c = QColor(logo.TOP)
    c.setAlpha(110)
    rad.setColorAt(0, c)
    c.setAlpha(0)
    rad.setColorAt(1, c)
    p.fillRect(QRectF(0, 0, w, h), rad)


def font(px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont("Segoe UI Variable Display", 10, weight)
    f.setFamilies(["Segoe UI Variable Display", "Segoe UI"])
    f.setPixelSize(max(6, round(px)))
    return f


def wizard_image(w: int, h: int) -> QImage:
    """Welcome/Finished page banner: navy backdrop, the logo, the name and a short line."""
    img = new_image(w, h)
    p = painter(img)
    cx, cy = w / 2, h * 0.37
    backdrop(p, w, h, QPointF(cx, cy), w * 0.85)
    badge = w * 0.5
    logo.paint(p, QRectF(cx - badge / 2, cy - badge / 2, badge, badge))
    p.setFont(font(w * 0.15, QFont.Weight.DemiBold))
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, h * 0.58, w, h * 0.1), Qt.AlignmentFlag.AlignCenter, "Dictator")
    p.setFont(font(w * 0.062))
    p.setPen(QColor(255, 255, 255, 200))
    p.drawText(QRectF(w * 0.08, h * 0.68, w * 0.84, h * 0.14),
               Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
               "AI agent · Telegram · dictation")
    p.end()
    return img


def sample_graph(app: QApplication) -> QImage:
    """Capture the app's graph renderer using fictional projects and notes."""
    theme.apply(app, night=True)
    view = GraphView()
    view.resize(960, 570)
    groups = {
        "Studio Atlas": ("person", "project", "fact", "routine", "preference", "fact", "project"),
        "Release plan": ("project", "fact", "routine", "fact", "preference", "project"),
        "Research": ("fact", "project", "fact", "person", "fact", "routine"),
        "Weekly review": ("fact", "routine", "preference", "fact", "project"),
        "Design notes": ("fact", "project", "preference", "fact", "person"),
    }
    names = list(groups)
    nodes = [{"id": name, "type": "page", "kind": "page", "label": name} for name in names]
    nodes.extend([
        {"id": "tag", "type": "tag", "kind": "tag", "label": "#planning"},
        {"id": "deep", "type": "deep", "kind": "deep", "label": "Decision"},
    ])
    edges = [
        {"source": first, "target": second, "type": "related"}
        for first, second in pairwise(names)
    ]
    for name, kinds in groups.items():
        for index, kind in enumerate(kinds):
            key = f"{name}:{index}"
            nodes.append({"id": key, "type": "note", "kind": kind, "label": ""})
            edges.append({"source": name, "target": key, "type": "link"})
    edges.extend([
        {"source": "Studio Atlas", "target": "tag", "type": "tag"},
        {"source": "Weekly review", "target": "tag", "type": "tag"},
        {"source": "Release plan", "target": "deep", "type": "deep"},
        {"source": "Design notes", "target": "deep", "type": "deep"},
    ])
    view.set_data(nodes, edges)
    for _ in range(220):
        view.sim.tick()
    view.fit(animated=False)
    view.scale *= 1.25
    return view.grab().toImage()


def social_card(graph: QImage, w: int = 1200, h: int = 630) -> QImage:
    """Link preview with the product mark and part of the sample memory graph."""
    img = new_image(w, h)
    p = painter(img)
    backdrop(p, w, h, QPointF(250, 260), 660)
    p.setOpacity(0.76)
    p.drawImage(QRectF(644, 0, 556, h), graph, QRectF(205, 0, 550, 570))
    p.setOpacity(1.0)
    logo.paint(p, QRectF(68, 68, 83, 83))
    p.setPen(QColor("white"))
    p.setFont(font(37, QFont.Weight.DemiBold))
    p.drawText(QRectF(171, 68, 460, 83), Qt.AlignmentFlag.AlignVCenter, "Dictator for Windows")
    p.setFont(font(84, QFont.Weight.Bold))
    p.drawText(QRectF(68, 190, 556, 230), Qt.TextFlag.TextWordWrap, "An AI agent for your PC")
    p.setFont(font(30, QFont.Weight.DemiBold))
    p.setPen(QColor("#b6d2ff"))
    p.drawText(QRectF(73, 455, 550, 60), Qt.AlignmentFlag.AlignVCenter, "Windows · Telegram · Deep Memory")
    p.setFont(font(24))
    p.setPen(QColor("#d9e7ff"))
    p.drawText(QRectF(73, 534, 550, 40), Qt.AlignmentFlag.AlignVCenter, "diktator.uz")
    p.end()
    return img


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-only", action="store_true")
    args = parser.parse_args()
    app = QApplication([])
    assets, art, site = ROOT / "assets", ROOT / "installer" / "art", ROOT / "site" / "assets"
    for d in (assets, art, site):
        d.mkdir(parents=True, exist_ok=True)

    if not args.site_only:
        write_ico(assets / "dictator.ico", ICON_SIZES)
        icon_image(512).save(str(assets / "dictator-512.png"), "PNG")
        (assets / "logo.svg").write_text(logo.svg(), encoding="utf-8", newline="\n")
        for w, h in WIZARD_SIZES:
            wizard_image(w, h).save(str(art / f"wizard-{w}x{h}.png"), "PNG")
        for s in SMALL_SIZES:
            icon_image(s).save(str(art / f"small-{s}.png"), "PNG")

    (site / "logo.svg").write_text(logo.svg(), encoding="utf-8", newline="\n")
    icon_image(512).save(str(site / "icon-512.png"), "PNG")
    icon_image(180, full_bleed=True).save(str(site / "apple-touch-icon.png"), "PNG")
    write_ico(site / "favicon.ico", FAVICON_SIZES)
    graph = sample_graph(app)
    if not graph.save(str(site / "memory-graph.webp"), "WEBP", 88):
        raise OSError("Could not write the memory graph")
    if not social_card(graph).save(str(site / "og.png"), "PNG"):
        raise OSError("Could not write the social card")
    print("wrote site/assets/" if args.site_only else "wrote assets/, installer/art/ and site/assets/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
