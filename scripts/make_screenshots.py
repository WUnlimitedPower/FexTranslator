#!/usr/bin/env python3
"""Generate deterministic GUI screenshots (off by default, offscreen safe).

Screenshots use :class:`fex.gui.demo.DemoService` so the layout can be reviewed
without touching the user's database or waiting for the engine.  Demo values
are illustrative fixtures, not benchmarks; real measurements live in
docs/PERFORMANCE.md.

Usage::

    QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/make_screenshots.py
    QT_QPA_PLATFORM=xcb .venv/bin/python scripts/make_screenshots.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QCoreApplication  # noqa: E402

from fex.gui.animations.motion import set_motion_enabled  # noqa: E402
from fex.gui.app import create_application  # noqa: E402
from fex.gui.demo import DemoService  # noqa: E402
from fex.gui.main_window import MainWindow  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
STYLE_TEXT = (
    "سلام! حالت چطوره؟ خیلی خوبم، مرسی. راستی، اون کتابی که گفتی رو خوندم؛ "
    "واقعاً قشنگ بود. تو هم اگه وقت کردی بخونش."
)
SOURCE_TEXT = (
    "Welcome to the guild, traveler. Your first quest begins at dawn, and the old "
    "blacksmith has a new sword waiting for you."
)
TRANSLATION_TEXT = (
    "به صنف خوش اومدی، مسافر. اولین مأموریتت سپیده‌دم شروع می‌شه و آهنگر پیر "
    "یه شمشیر تازه برات آماده کرده."
)


def pump(app, seconds: float = 0.25) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)


def wait_until(app, predicate, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
        if predicate():
            return True
    return False


def capture(window: MainWindow, app, name: str) -> Path:
    window.navigate(name, animate=False)
    pump(app, 0.35)
    path = OUT / f"{name}-{window._resolved_mode}.png"
    pixmap = window.grab()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not pixmap.save(str(path)):
        raise RuntimeError(f"could not save screenshot {path}")
    print(f"wrote {path.relative_to(ROOT)} ({pixmap.width()}x{pixmap.height()})")
    return path


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    set_motion_enabled(False)
    app = create_application(["fex-screenshots"])
    service = DemoService()
    window = MainWindow(service)
    window.resize(1440, 900)
    window.show()
    pump(app, 0.5)

    # Translator: run one demo translation so the quality badge and counts are real
    # for the demo data.
    window.navigate("translator", animate=False)
    translator = window.pages["translator"]
    translator.set_source_text(SOURCE_TEXT)
    translator.translate_button.click()
    wait_until(app, lambda: not translator._translating and bool(translator.target_edit.toPlainText().strip()))
    pump(app, 0.4)

    # Style analyzer: run the demo analyzer.
    window.navigate("style", animate=False)
    style_page = window.pages["style"]
    style_page.input_edit.setPlainText(STYLE_TEXT)
    style_page.analyze_button.click()
    wait_until(app, lambda: not style_page._busy and style_page._result is not None)
    pump(app, 0.4)

    # Quality checker: run with the demo pair.
    window.navigate("quality", animate=False)
    quality_page = window.pages["quality"]
    quality_page.source_edit.setPlainText(SOURCE_TEXT)
    quality_page.translation_edit.setPlainText(TRANSLATION_TEXT)
    quality_page.check_button.click()
    wait_until(app, lambda: not quality_page._busy and quality_page._result is not None)
    pump(app, 0.4)

    # Dashboard needs a moment for the metrics poll and chart animation.
    window.navigate("dashboard", animate=False)
    pump(app, 1.5)

    for mode in ("dark", "light"):
        service.update_settings({"appearance.theme": mode})
        window.apply_appearance(service.settings.all())
        pump(app, 0.5)
        for name in ("translator", "style", "quality", "terminology", "history", "dashboard", "settings", "about"):
            capture(window, app, name)

    window.close()
    pump(app, 0.2)
    try:
        service.shutdown()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
