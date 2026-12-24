"""The Fex Translator main window: sidebar, top bar and the eight pages."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fex.gui import adapters, icons
from fex.gui.animations.motion import effective_motion, page_transition, set_motion_enabled
from fex.gui.fonts import apply_application_font, ensure_fonts
from fex.gui.pages import (
    AboutPage,
    DashboardPage,
    HistoryPage,
    QualityCheckerPage,
    SettingsPage,
    StyleAnalyzerPage,
    TerminologyPage,
    TranslatorPage,
)
from fex.gui.sidebar import Sidebar
from fex.gui.themes.state import apply_theme, current_tokens, resolve_mode
from fex.gui.themes.tokens import valid_hex
from fex.gui.topbar import TopBar
from fex.gui.widgets import ToastManager
from fex.version import APP_NAME

_PAGE_CLASSES: tuple[tuple[str, type], ...] = (
    ("translator", TranslatorPage),
    ("style", StyleAnalyzerPage),
    ("quality", QualityCheckerPage),
    ("terminology", TerminologyPage),
    ("history", HistoryPage),
    ("dashboard", DashboardPage),
    ("settings", SettingsPage),
    ("about", AboutPage),
)


class MainWindow(QMainWindow):
    def __init__(self, service: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self._current_key = ""
        self._shutdown_done = False
        self._status_timer: QTimer | None = None
        self._style_hints: Any = None
        self._resolved_mode = "dark"
        ensure_fonts()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(1000, 640)
        self.resize(1400, 900)
        self._build_ui()
        self.toasts = ToastManager(self)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(4000)
        self._status_timer.timeout.connect(self.refresh_status)
        self._status_timer.start()
        self._shortcut_sidebar = QShortcut(QKeySequence("Ctrl+B"), self)
        self._shortcut_sidebar.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_sidebar.activated.connect(self._toggle_sidebar_shortcut)
        self._connect_system_theme()
        self.apply_appearance(adapters.settings_snapshot(self.service))
        self.navigate("translator", animate=False)
        self.refresh_status()
        self._center_on_screen()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("AppRoot")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.sidebar = Sidebar()
        root_layout.addWidget(self.sidebar)

        self.content_area = QWidget()
        self.content_area.setObjectName("ContentArea")
        content_layout = QVBoxLayout(self.content_area)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        self.topbar = TopBar()
        content_layout.addWidget(self.topbar)
        page_host = QWidget()
        page_host.setObjectName("Transparent")
        host_layout = QVBoxLayout(page_host)
        host_layout.setContentsMargins(28, 18, 28, 18)
        host_layout.setSpacing(0)
        self.stack = QStackedWidget()
        self.stack.setObjectName("PageStack")
        host_layout.addWidget(self.stack)
        content_layout.addWidget(page_host, 1)
        root_layout.addWidget(self.content_area, 1)
        self.setCentralWidget(root)

        self.pages: dict[str, Any] = {}
        for key, page_class in _PAGE_CLASSES:
            page = page_class(self.service, host=self)
            self.pages[key] = page
            self.stack.addWidget(page)
        self.translator_page = self.pages["translator"]
        self.style_page = self.pages["style"]
        self.quality_page = self.pages["quality"]
        self.terminology_page = self.pages["terminology"]
        self.history_page = self.pages["history"]
        self.dashboard_page = self.pages["dashboard"]
        self.settings_page = self.pages["settings"]
        self.about_page = self.pages["about"]

        self.sidebar.navigate.connect(self.navigate)
        self.sidebar.themeToggleRequested.connect(self.quick_toggle_theme)
        self.sidebar.collapsedChanged.connect(self._on_sidebar_collapsed)

    # -------------------------------------------------------------- appearance
    def apply_appearance(self, settings: Any = None) -> None:
        """Apply theme, accent, font scale and motion from a settings snapshot."""
        settings = settings if isinstance(settings, dict) else adapters.settings_snapshot(self.service)
        appearance = settings.get("appearance", {}) if isinstance(settings, dict) else {}
        if not isinstance(appearance, dict):
            appearance = {}
        mode = resolve_mode(str(appearance.get("theme", "system")))
        accent = valid_hex(appearance.get("accent"), "#22d3ee")
        try:
            scale = float(appearance.get("font_scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, mode, accent, scale)
            apply_application_font(app, scale)
        set_motion_enabled(
            effective_motion(
                bool(appearance.get("animations", True)),
                bool(appearance.get("reduced_motion", False)),
            )
        )
        self._resolved_mode = mode
        if hasattr(self, "sidebar"):
            self.sidebar.set_resolved_theme(mode)

    def _connect_system_theme(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        try:
            hints = app.styleHints()
        except Exception:
            return
        signal = getattr(hints, "colorSchemeChanged", None)
        if signal is None:
            return
        try:
            signal.connect(self._on_color_scheme_changed)
            self._style_hints = hints
        except Exception:
            self._style_hints = None

    def _on_color_scheme_changed(self, *_: Any) -> None:
        try:
            if adapters.setting(self.service, "appearance.theme", "system") == "system":
                self.apply_appearance(adapters.settings_snapshot(self.service))
        except Exception:
            pass

    def quick_toggle_theme(self) -> None:
        current = current_tokens().mode
        target = "light" if current == "dark" else "dark"
        try:
            adapters.update_setting(self.service, "appearance.theme", target)
        except Exception as exc:
            self.notify(f"Could not switch the theme: {exc}", "error")
            return
        self.apply_appearance(adapters.settings_snapshot(self.service))
        if self._current_key == "settings":
            self.settings_page.refresh_from_settings()

    # -------------------------------------------------------------- navigation
    @property
    def current_page_key(self) -> str:
        return self._current_key

    def current_page(self) -> Any:
        return self.pages.get(self._current_key)

    def navigate(self, key: str, *, animate: bool = True) -> None:
        key = str(key)
        if key not in self.pages:
            return
        if key == self._current_key:
            return
        previous = self.pages.get(self._current_key)
        if previous is not None:
            try:
                previous.on_hide()
            except Exception:
                pass
        self._current_key = key
        page = self.pages[key]
        self.stack.setCurrentWidget(page)
        self.sidebar.set_active(key)
        self.topbar.set_page(getattr(page, "title", key.title()), getattr(page, "subtitle", ""))
        try:
            page.on_show()
        except Exception:
            pass
        if animate and self.isVisible():
            page_transition(page, ms=210, offset=16)

    # ------------------------------------------------------------------ host
    def notify(self, message: str, kind: str = "info") -> None:
        try:
            self.toasts.show(str(message), str(kind))
        except Exception:
            pass

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        self.sidebar.set_collapsed(bool(collapsed), animate=True, notify=False)

    def _on_sidebar_collapsed(self, collapsed: bool) -> None:
        try:
            adapters.update_setting(self.service, "appearance.sidebar_collapsed", bool(collapsed))
        except Exception as exc:
            self.notify(f"Could not save the sidebar state: {exc}", "error")
        if self._current_key == "settings":
            try:
                self.settings_page.refresh_from_settings()
            except Exception:
                pass

    def _toggle_sidebar_shortcut(self) -> None:
        self.sidebar.toggle()

    def open_quality_checker(self, source: str, translation: str, style: str = "natural") -> None:
        self.navigate("quality")
        try:
            self.quality_page.set_inputs(source, translation, style, run=True)
        except Exception as exc:
            self.notify(f"Could not open the quality checker: {exc}", "error")

    def refresh_status(self) -> None:
        try:
            info = adapters.engine_dict(self.service)
        except Exception:
            info = {}
        try:
            self.sidebar.set_engine_info(info)
        except Exception:
            pass
        for page in self.pages.values():
            try:
                page.refresh_engine_info(info)
            except Exception:
                pass

    # --------------------------------------------------------------- geometry
    def _center_on_screen(self) -> None:
        try:
            screen = QGuiApplication.primaryScreen()
        except Exception:
            screen = None
        if screen is None:
            return
        try:
            available = screen.availableGeometry()
            if available.width() > 0:
                width = max(self.minimumWidth(), min(1400, available.width() - 60))
                height = max(self.minimumHeight(), min(900, available.height() - 80))
                self.resize(width, height)
                x = available.x() + max(0, (available.width() - width) // 2)
                y = available.y() + max(0, (available.height() - height) // 2)
                self.move(x, y)
        except Exception:
            pass

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toasts"):
            try:
                self.toasts.reposition(animate=False)
            except Exception:
                pass

    # --------------------------------------------------------------- lifecycle
    @property
    def is_busy(self) -> bool:
        try:
            if self.translator_page.is_translating:
                return True
        except Exception:
            pass
        for page in self.pages.values():
            if getattr(page, "_busy", False):
                return True
            if getattr(page, "_tg_testing", False):
                return True
        return False

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self.is_busy:
            self.notify("A background task is still running — wait for it to finish before closing.", "warning")
            event.ignore()
            return
        self.shutdown()
        event.accept()

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self._status_timer is not None:
            self._status_timer.stop()
        if self._style_hints is not None:
            try:
                self._style_hints.colorSchemeChanged.disconnect(self._on_color_scheme_changed)
            except Exception:
                pass
            self._style_hints = None
        try:
            self.sidebar.shutdown()
        except Exception:
            pass
        for page in self.pages.values():
            try:
                page.shutdown()
            except Exception:
                pass
        try:
            self.toasts.clear()
        except Exception:
            pass
