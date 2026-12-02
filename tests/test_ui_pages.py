"""The area settings pages build against a real harness (offscreen Qt), and degrade when a component is missing."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

PAGES = {
    "ui.telegram": ("telegram_account", "telegram_permissions", "telegram_activity"),
    "ui.bot": ("bot",),
    "ui.dictation": ("dictation",),
    "ui.winctl": ("winctl",),
    "ui.memory": ("memory",),
}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def harness(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv("DICTATOR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    from dictator.app import pages
    from dictator.app.wiring import build_harness

    h = build_harness(headless=True)
    pages.register(h)
    return h


@pytest.fixture
def bridge(harness):
    from dictator.app.bridge import Bridge

    return Bridge(harness)


def _texts(widget: QWidget) -> str:
    return "\n".join(lbl.text() for lbl in widget.findChildren(QLabel))


def test_register_sets_every_factory(harness):
    for key in PAGES:
        assert callable(harness.components[key])


def test_register_keeps_an_area_page(harness):
    from dictator.app import pages

    own = object()
    harness.components["ui.bot"] = own
    pages.register(harness)
    assert harness.components["ui.bot"] is own


@pytest.mark.parametrize("key", list(PAGES))
def test_page_builds(harness, bridge, qapp, key):
    for component in PAGES[key]:
        assert harness.components.get(component) is not None, f"{component} not installed"
    page = harness.components[key](harness, bridge)
    assert isinstance(page, QWidget)
    page.resize(900, 700)
    page.show()
    qapp.processEvents()
    page.close()
    page.deleteLater()
    qapp.processEvents()


@pytest.mark.parametrize("key", list(PAGES))
def test_page_without_component(harness, bridge, qapp, key):
    from dictator.app.i18n import tr

    for component in PAGES[key]:
        harness.components.pop(component, None)
    page = harness.components[key](harness, bridge)
    assert tr("area.unavailable") in _texts(page)
    page.deleteLater()
    qapp.processEvents()


def test_main_window_shows_area_pages(harness, bridge, qapp):
    from dictator.app.i18n import tr
    from dictator.app.window import MainWindow

    win = MainWindow(harness, bridge)
    for key in ("telegram", "bot", "dictation", "windows", "memory"):
        win.nav.setCurrentRow(win.keys.index(key))
        qapp.processEvents()
        assert tr("area.unavailable") not in _texts(win.stack.currentWidget()), key
    win.deleteLater()
    qapp.processEvents()


def test_telegram_permission_tightening_saves_without_asking(harness, bridge):
    from dictator.app.pages.telegram import PermissionsTab

    store = harness.components["telegram_permissions"]
    tab = PermissionsTab(harness, store)
    action = next(a for a, r in store.load().actions.items() if r == "allow")
    assert tab.apply(["set", action, "deny"])
    assert store.load().rule(action) == "deny"
    assert tab.apply(["block", "@someone"])
    assert "@someone" in store.load().blockedChats
    tab.deleteLater()


def test_memory_page_lists_items(harness, bridge, qapp):
    from dictator.app.pages.memory import MemoryPage

    memory = harness.components["memory"]
    memory.remember("Likes green tea", "preference", "test")
    page = MemoryPage(harness, bridge, memory)
    texts = [page.tree.topLevelItem(i).text(0) for i in range(page.tree.topLevelItemCount())]
    assert "Likes green tea" in texts
    page.deleteLater()
    qapp.processEvents()
