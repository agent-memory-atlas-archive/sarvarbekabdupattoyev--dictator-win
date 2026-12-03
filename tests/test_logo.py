"""The logo drawing: geometry stays inside the tile, small sizes get the heavier mark, the SVG and the icons render."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dictator.app import logo  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_small_sizes_use_the_heavy_mark():
    assert logo.mark_for(16) is logo.SMALL
    assert logo.mark_for(31.9) is logo.SMALL
    assert logo.mark_for(32) is logo.FULL
    assert len(logo.SMALL.bars) < len(logo.FULL.bars)
    assert logo.SMALL.stroke > logo.FULL.stroke


@pytest.mark.parametrize("size", [16, 24, 32, 256, 1024])
def test_mark_sits_inside_the_tile_and_bars_inside_the_counter(size):
    s = logo.shapes(0, 0, size)
    left, top, bottom, cx, r, _ = s.outer
    assert 0 < left and cx + r < size and 0 < top and bottom < size
    i_left, i_top, i_bottom, i_cx, i_r, _ = s.inner
    for b in s.bars:
        assert b.left() > i_left and b.right() < i_cx + i_r
        assert b.top() > i_top and b.bottom() < i_bottom
    # bars are symmetric around the middle bar
    heights = [round(b.height(), 6) for b in s.bars]
    assert heights == heights[::-1]


def test_svg_is_well_formed_and_carries_the_brand_colours():
    root = ET.fromstring(logo.svg())
    assert root.get("viewBox") == "0 0 1024 1024"
    text = logo.svg()
    assert logo.TOP in text and logo.BOTTOM in text
    ns = "{http://www.w3.org/2000/svg}"
    assert len(root.findall(f".//{ns}rect")) == 1 + len(logo.FULL.bars)     # tile + bars
    assert "Z" in root.find(f".//{ns}path").get("d")
    assert logo.TOP not in logo.svg(tile=False)


def test_paint_draws_white_mark_on_blue_tile(app):
    img = QImage(256, 256, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    logo.paint(p, QRectF(0, 0, 256, 256))
    p.end()
    assert img.pixelColor(0, 0).alpha() == 0                      # rounded corner stays clear
    centre_bar = logo.shapes(0, 0, 256).bars[len(logo.FULL.bars) // 2].center()
    assert img.pixelColor(int(centre_bar.x()), int(centre_bar.y())) == QColor("#ffffff")
    blue = img.pixelColor(128, 20)
    assert blue.blue() > blue.red() and blue.alpha() == 255


def test_app_icon_has_every_size_and_a_status_dot(app):
    from dictator.app.main import make_icon

    icon = make_icon()
    sizes = {(s.width(), s.height()) for s in icon.availableSizes()}
    assert {(16, 16), (24, 24), (32, 32), (256, 256)} <= sizes
    plain = icon.pixmap(64, 64).toImage()
    dotted = make_icon(dot="#e03131").pixmap(64, 64).toImage()
    assert plain.pixelColor(52, 52) != dotted.pixelColor(52, 52)


def test_logo_badge_has_a_fixed_size(app):
    badge = logo.LogoBadge(72)
    assert (badge.width(), badge.height()) == (72, 72)
    assert badge.grab().size().width() == 72
