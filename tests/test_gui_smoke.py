"""Offscreen PySide6 GUI smoke tests (no screenshots required)."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from fex.app.service import FexService
from fex.core.paths import AppPaths
from fex.engines.manager import EngineManager
from fex.gui.app import create_application
from fex.gui.demo import DemoService
from fex.gui.main_window import MainWindow
from fex.gui.themes.state import current_tokens

PAGE_KEYS = [
    "translator",
    "style",
    "quality",
    "terminology",
    "history",
    "dashboard",
    "settings",
    "about",
]


@pytest.fixture(scope="module")
def qapp():
    return create_application(["fex-gui-tests"])


@pytest.fixture()
def demo_window(qapp):
    service = DemoService()
    window = MainWindow(service)
    window.show()
    qapp.processEvents()
    try:
        yield window, service
    finally:
        window.close()
        qapp.processEvents()


def test_all_eight_pages_exist_and_navigate(qapp, demo_window):
    window, _service = demo_window
    assert window.windowTitle() == "Fex Translator"
    assert list(window.pages) == PAGE_KEYS
    assert window.stack.count() == 8
    for key in PAGE_KEYS:
        window.navigate(key, animate=False)
        qapp.processEvents()
        assert window.current_page_key == key


def test_english_ltr_and_persian_rtl(qapp, demo_window):
    window, _service = demo_window
    page = window.pages["translator"]
    assert page.source_edit.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert page.target_edit.layoutDirection() == Qt.LayoutDirection.RightToLeft
    page.set_source_text("Hello world.")
    page.target_edit.set_persian_text("سلام دنیا.")
    assert page.source_edit.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert page.target_edit.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert page.target_edit.toPlainText() == "سلام دنیا."
    # Target document base direction is explicitly RTL (not just the widget).
    assert page.target_edit.document().defaultTextOption().textDirection() == Qt.LayoutDirection.RightToLeft


def test_theme_switch_updates_tokens(qapp, demo_window):
    window, service = demo_window
    window.navigate("settings", animate=False)
    qapp.processEvents()
    service.update_settings({"appearance.theme": "light"})
    window.apply_appearance(service.settings.all())
    qapp.processEvents()
    assert current_tokens().mode == "light"
    service.update_settings({"appearance.theme": "dark"})
    window.apply_appearance(service.settings.all())
    qapp.processEvents()
    assert current_tokens().mode == "dark"


def test_demo_translation_worker_updates_editor_and_quality(qapp, demo_window):
    window, _service = demo_window
    window.navigate("translator", animate=False)
    page = window.pages["translator"]
    page.source_edit.setPlainText("The quick brown fox jumps over the lazy dog.")
    page.translate_button.click()
    deadline = time.time() + 10
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
        if not page._translating and page.target_edit.toPlainText().strip():
            break
    assert page.target_edit.toPlainText().strip()
    assert "روباه" in page.target_edit.toPlainText() or "fox" in page.target_edit.toPlainText().lower()
    assert page.quality_badge.text()
    assert "Acceptable" in page.quality_badge.text() or "Needs review" in page.quality_badge.text()


def test_sidebar_shortcut_collapses_and_restores(qapp, demo_window):
    window, _service = demo_window
    initial = window.sidebar.is_collapsed
    window.set_sidebar_collapsed(not initial)
    qapp.processEvents()
    assert window.sidebar.is_collapsed is (not initial)
    window.set_sidebar_collapsed(initial)
    qapp.processEvents()
    assert window.sidebar.is_collapsed is initial


@pytest.mark.integration
def test_real_service_translation_through_gui(qapp, tmp_path):
    manager = EngineManager()
    try:
        manager.resolve_name("auto")
    except Exception as exc:
        pytest.skip(f"LocalTranslate unavailable: {exc}")
    service = FexService(paths=AppPaths.for_root(tmp_path / "profile"), engine_manager=manager)
    window = MainWindow(service)
    window.show()
    qapp.processEvents()
    try:
        page = window.pages["translator"]
        page.source_edit.setPlainText("I can't do this. The guards are coming!")
        page.translate_button.click()
        deadline = time.time() + 25
        while time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
            if not page._translating and page.target_edit.toPlainText().strip():
                break
        assert page.target_edit.toPlainText().strip()
        assert any("\u0600" <= ch <= "\u06ff" for ch in page.target_edit.toPlainText())
        assert page.quality_badge.text().startswith(("Acceptable", "Needs review", "Not acceptable"))
        assert service.history.count() == 1
    finally:
        window.close()
        qapp.processEvents()
        service.shutdown()


def test_window_and_brand_use_the_official_icon(qapp, demo_window, tmp_path):
    from PySide6.QtGui import QImage

    from fex.gui import icons

    window, _service = demo_window
    expected_path = Path(__file__).resolve().parent.parent / "resources" / "icons" / "fex-256.png"
    expected = QImage(str(expected_path)).convertToFormat(QImage.Format.Format_ARGB32)
    sizes = {(size.width(), size.height()) for size in window.windowIcon().availableSizes()}
    assert {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256), (512, 512)} <= sizes
    rendered = window.windowIcon().pixmap(256, 256).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    assert rendered == expected
    brand = icons.brand_pixmap(256).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    assert brand == expected
    assert not window.sidebar.brand._pixmap.isNull()
    assert not window.pages["about"].hero._pixmap.isNull()
