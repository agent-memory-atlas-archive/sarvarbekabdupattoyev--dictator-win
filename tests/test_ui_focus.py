"""Focus rings show for the keyboard only (app/focus.py), never after a click or a programmatic focus; the chat
view reuses its layout and paint work instead of redoing it on every resize, scroll step and key press."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QCheckBox,
    QComboBox,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _delete_later(qapp):
    """Outside an event loop deleteLater() never runs: without this every test's windows pile up and the later
    tests build theirs next to thousands of old widgets."""
    yield
    from PySide6.QtCore import QCoreApplication, QEvent

    qapp.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _key(window, key) -> None:
    QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))


def _press(window) -> None:
    QApplication.sendEvent(window, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(5, 5),
                                               Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))


def test_focus_ring_follows_the_keyboard_only(qapp):
    from dictator.app import focus

    root = QWidget()
    lay = QVBoxLayout(root)
    field, button, box, combo = QLineEdit(), QPushButton("OK"), QCheckBox("On"), QComboBox()
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    box.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    combo.addItems(["a", "b"])
    for w in (field, button, box, combo):
        lay.addWidget(w)
    root.show()
    qapp.processEvents()
    fv = focus.install(qapp)
    assert focus.install(qapp) is fv                       # once per application
    window = root.windowHandle()
    fv.watch(window)

    button.setFocus(Qt.FocusReason.OtherFocusReason)      # a dialog's default button, a drawer handing focus back
    qapp.processEvents()
    assert not button.property(focus.PROPERTY)

    field.setFocus()
    _key(window, Qt.Key.Key_Tab)                          # Tab from the field to the button
    qapp.processEvents()
    assert button.hasFocus() and button.property(focus.PROPERTY)
    _key(window, Qt.Key.Key_Tab)
    qapp.processEvents()
    assert box.hasFocus() and box.property(focus.PROPERTY) and not button.property(focus.PROPERTY)

    _press(window)                                        # the mouse takes over: no ring, even where focus stays
    qapp.processEvents()
    assert not box.property(focus.PROPERTY)
    combo.setFocus(Qt.FocusReason.MouseFocusReason)
    qapp.processEvents()
    assert not combo.property(focus.PROPERTY)

    _key(window, Qt.Key.Key_Down)                         # an arrow on the focused widget brings the ring back
    assert combo.property(focus.PROPERTY)
    field.setFocus(Qt.FocusReason.TabFocusReason)         # a text field keeps its own :focus underline
    qapp.processEvents()
    assert not field.property(focus.PROPERTY) and not combo.property(focus.PROPERTY)
    assert focus.ringable(button) and focus.ringable(combo) and not focus.ringable(field)
    combo.setEditable(True)
    assert not focus.ringable(combo)
    root.close()
    root.deleteLater()
    qapp.processEvents()


def test_check_label_lights_up_for_keyboard_focus_only(qapp):
    from dictator.app import focus
    from dictator.app.pages.common import wrapping_check

    box = QCheckBox("Ovozli javob")
    holder = wrapping_check(box)
    label = next(w for w in holder.findChildren(QWidget) if w.objectName() == "CheckLabel")
    focus.set_visible(box, True)
    assert label.property("focused")
    focus.set_visible(box, False)
    assert not label.property("focused")
    holder.deleteLater()
    qapp.processEvents()


def test_chat_view_reuses_its_layout_work(qapp, monkeypatch):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter

    from dictator.app import chatview, icons, theme

    bubble = chatview.Bubble("**Salom**, bu uzun xabar " * 12, False, None)
    doc = bubble._doc
    bubble.fit(400)
    bubble.fit(300)
    assert bubble._doc is doc                             # resizing lays out again, it doesn't parse again
    width = bubble.label.width()
    bubble.fit(300)
    assert bubble.label.width() == width <= 300 - 24
    bubble.set_text("Qisqa")
    assert bubble._doc is not doc and bubble.label.width() < width

    wall = chatview.Wallpaper()
    wall.resize(320, 240)
    first = wall._pixmap()
    assert wall._pixmap() is first                        # same size and theme: the cached picture
    theme.signals.changed.emit(theme.current())
    assert wall._pixmap() is not first

    bar = chatview.InputBar(lambda: None, lambda: None)
    calls: list[str] = []
    monkeypatch.setattr(chatview, "recolor", lambda b, color=None: calls.append(b.property("glyph")))
    bar.input.setPlainText("a")
    bar.input.setPlainText("ab")
    bar.input.setPlainText("abc")
    assert calls.count("send") == 1                       # only empty -> typed recolours the send button
    bar.input.setPlainText("")
    assert calls.count("send") == 2

    img = QImage(40, 40, QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    icons.paint(p, "pin", "#ff0000", QRectF(4, 4, 24, 24))
    p.end()
    assert any(img.pixelColor(x, y).alpha() for x in range(40) for y in range(40))   # the cached pixmap is drawn
    for w in (bubble, wall, bar):
        w.deleteLater()
    qapp.processEvents()
