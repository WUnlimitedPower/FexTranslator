"""Settings page: appearance, translation, performance, history, privacy, Telegram."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import STYLE_DESCRIPTIONS, STYLE_LABELS, STYLE_PRESETS, normalize_style
from fex.core.settings_schema import (
    ACCENT_PRESETS,
    RETENTION_LABELS,
    RETENTION_OPTIONS,
    THEMES,
    get_setting,
)
from fex.gui import adapters
from fex.gui.animations.motion import effective_motion, set_motion_enabled
from fex.gui.dialogs import ConfirmDialog
from fex.gui.fonts import apply_application_font
from fex.gui.formatting import fmt_int, truncate
from fex.gui.themes.state import apply_theme, current_tokens, resolve_mode
from fex.gui.themes.tokens import valid_hex
from fex.gui.widgets import (
    Badge,
    Card,
    CollapsiblePanel,
    FexButton,
    FexComboBox,
    FexSpinBox,
    InfoBanner,
    SectionHeader,
    SegmentedControl,
    SettingRow,
    ToggleSwitch,
    label,
)
from fex.gui.widgets.base import watch_theme
from fex.gui.workers import CallWorker
from fex.gui.pages.base import ScrollPage

_RANGES = {
    "translation.cpu_threads": (1, 64),
    "translation.batch_size": (1, 32),
    "translation.max_input_length": (500, 200000),
    "translation.segment_max_chars": (80, 2000),
    "performance.ram_warning_mb": (128, 7000),
    "performance.unload_after_minutes": (0, 240),
    "performance.low_memory_batch_size": (1, 8),
}


class AccentSwatch(QWidget):
    """Small clickable colour swatch used in the Appearance card."""

    def __init__(self, colour: str, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._colour = valid_hex(colour)
        self._selected = False
        self._hover = False
        self._callback: Callable[[str], None] | None = None
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip(self._colour)
        self.setAccessibleName(f"Accent colour {self._colour}")
        watch_theme(self)

    def set_colour(self, colour: str) -> None:
        self._colour = valid_hex(colour)
        self.setToolTip(self._colour)
        self.update()

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self.update()

    def on_click(self, callback: Callable[[str], None]) -> None:
        self._callback = callback

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            if self._callback is not None:
                self._callback(self._colour)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        centre = self.rect().center()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._colour))
        painter.drawEllipse(centre, 8.0, 8.0)
        if self._selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens.text), 1.8))
            painter.drawEllipse(centre, 12.0, 12.0)
        elif self._hover:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens.border_strong), 1.4))
            painter.drawEllipse(centre, 12.0, 12.0)
        painter.end()


class SettingsPage(ScrollPage):
    page_key = "settings"
    title = "Settings"
    subtitle = "Appearance, translation behaviour, performance, history, privacy and Telegram reporting"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._loading = False
        self._tg_worker: CallWorker | None = None
        self._tg_testing = False
        self.appearance_toggles: dict[str, ToggleSwitch] = {}
        self.translation_toggles: dict[str, ToggleSwitch] = {}
        self.performance_toggles: dict[str, ToggleSwitch] = {}
        self.accent_swatches: dict[str, AccentSwatch] = {}
        self._build_ui()
        self.refresh_from_settings()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        self._build_appearance()
        self._build_translation()
        self._build_performance()
        self._build_history()
        self._build_privacy()
        self._build_telegram()
        self._build_reset()
        self.content.addStretch(1)

    def _section(self, title: str, subtitle: str) -> tuple[Card, QWidget]:
        card = Card()
        card.body.addWidget(SectionHeader(title, subtitle))
        holder = QWidget()
        holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(0)
        card.body.addWidget(holder)
        self.content.addWidget(card)
        return card, holder

    def _spin(self, dotted: str, *, width: int = 120) -> FexSpinBox:
        spin = FexSpinBox()
        low, high = _RANGES.get(dotted, (0, 1000000))
        spin.setRange(low, high)
        spin.setFixedWidth(width)
        spin.setKeyboardTracking(False)
        return spin

    def _bind_toggle(self, toggle: ToggleSwitch, dotted: str, *, appearance: bool = False) -> None:
        def handler(checked: bool) -> None:
            if self._loading:
                return
            if self._save(dotted, bool(checked)):
                if appearance:
                    self._apply_appearance_preview()
            else:
                self.refresh_from_settings()

        toggle.toggled.connect(handler)

    def _bind_spin(self, spin: FexSpinBox, dotted: str) -> None:
        def handler(value: int) -> None:
            if self._loading:
                return
            if not self._save(dotted, int(value)):
                self.refresh_from_settings()

        spin.valueChanged.connect(handler)

    # ------------------------------------------------------------ appearance
    def _build_appearance(self) -> None:
        _card, holder = self._section("Appearance", "Theme, accent colour and motion")
        layout: QVBoxLayout = holder.layout()  # type: ignore[assignment]

        self.theme_control = SegmentedControl(
            [("system", "System"), ("dark", "Dark"), ("light", "Light")],
            value="system",
        )
        self.theme_control.valueChanged.connect(self._on_theme_control)
        layout.addWidget(
            SettingRow("Theme", "Follow the desktop colour scheme, or force dark or light.", self.theme_control)
        )

        accent_row = QWidget()
        accent_layout = QHBoxLayout(accent_row)
        accent_layout.setContentsMargins(0, 0, 0, 0)
        accent_layout.setSpacing(3)
        for colour in ACCENT_PRESETS:
            swatch = AccentSwatch(colour)
            swatch.on_click(lambda value: self.set_accent(value))
            self.accent_swatches[colour.lower()] = swatch
            accent_layout.addWidget(swatch)
        self.custom_accent_button = FexButton("Custom…", "sparkles", kind="ghost", size="sm", tooltip="Pick any accent colour")
        self.custom_accent_button.clicked.connect(self.choose_custom_accent)
        accent_layout.addWidget(self.custom_accent_button)
        self.accent_label = label("", "caption")
        self.accent_label.setMinimumWidth(64)
        accent_layout.addWidget(self.accent_label)
        layout.addWidget(
            SettingRow("Accent colour", "Used for highlights, focus rings, charts and active navigation.", accent_row)
        )

        self.animations_toggle = ToggleSwitch(True)
        self.appearance_toggles["appearance.animations"] = self.animations_toggle
        self._bind_toggle(self.animations_toggle, "appearance.animations", appearance=True)
        layout.addWidget(
            SettingRow(
                "Animations",
                "Sidebar collapse, page transitions, hover feedback, progress and graph animations.",
                self.animations_toggle,
            )
        )
        self.reduced_motion_toggle = ToggleSwitch(False)
        self.appearance_toggles["appearance.reduced_motion"] = self.reduced_motion_toggle
        self._bind_toggle(self.reduced_motion_toggle, "appearance.reduced_motion", appearance=True)
        layout.addWidget(
            SettingRow(
                "Reduced motion",
                "Disable non-essential animation everywhere. This takes precedence over Animations.",
                self.reduced_motion_toggle,
            )
        )

        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        font_layout.setSpacing(10)
        self.font_scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.font_scale_slider.setRange(85, 140)
        self.font_scale_slider.setSingleStep(5)
        self.font_scale_slider.setPageStep(5)
        self.font_scale_slider.setFixedWidth(190)
        self.font_scale_slider.setToolTip("Scale the interface and editor text (85%–140%)")
        self.font_scale_slider.setAccessibleName("Font size")
        self.font_scale_label = label("100%", "small")
        self.font_scale_label.setMinimumWidth(46)
        self.font_scale_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        font_layout.addWidget(self.font_scale_slider)
        font_layout.addWidget(self.font_scale_label)
        layout.addWidget(
            SettingRow("Font size", "Scales the whole interface, including both editors.", font_row)
        )

        self.sidebar_toggle = ToggleSwitch(False)
        self.sidebar_toggle.toggled.connect(self._on_sidebar_toggle)
        layout.addWidget(
            SettingRow(
                "Collapse sidebar",
                "Use a compact icon-only sidebar to give editors more room (Ctrl+B in the main window).",
                self.sidebar_toggle,
            )
        )

        self.font_scale_slider.valueChanged.connect(self._on_font_slider_changed)
        self.font_scale_slider.sliderReleased.connect(self._persist_font_scale)

    def _on_theme_control(self, value: str) -> None:
        if self._loading:
            return
        if self._save("appearance.theme", value):
            self._apply_appearance_preview()
        else:
            self.refresh_from_settings()

    def set_theme(self, value: str, *, persist: bool = True) -> bool:
        value = str(value).lower()
        if value not in THEMES:
            return False
        self.theme_control.set_value(value)
        if persist:
            ok = self._save("appearance.theme", value)
            self._apply_appearance_preview()
            if not ok:
                self.refresh_from_settings()
            return ok
        return True

    def _refresh_swatches(self, accent: str) -> None:
        current = valid_hex(accent).lower()
        for colour, swatch in self.accent_swatches.items():
            swatch.set_selected(colour == current)
        self.accent_label.setText(current)

    def set_accent(self, colour: str, *, persist: bool = True) -> bool:
        value = valid_hex(colour, fallback="")
        if not value:
            return False
        self._refresh_swatches(value)
        if persist:
            ok = self._save("appearance.accent", value)
            self._apply_appearance_preview()
            if not ok:
                self.refresh_from_settings()
            return ok
        self._apply_appearance_preview()
        return True

    def choose_custom_accent(self, *_: Any) -> None:
        current = QColor(valid_hex(adapters.setting(self.service, "appearance.accent", ACCENT_PRESETS[0])))
        colour = QColorDialog.getColor(current, self, "Choose accent colour")
        if colour.isValid():
            self.set_accent(colour.name())

    def _on_font_slider_changed(self, value: int) -> None:
        self.font_scale_label.setText(f"{int(value)}%")
        if self._loading:
            return
        settings = adapters.settings_snapshot(self.service)
        appearance = dict(settings.get("appearance", {}))
        appearance["font_scale"] = max(0.85, min(1.40, float(value) / 100.0))
        settings["appearance"] = appearance
        self._apply_appearance_preview(settings)

    def _persist_font_scale(self, *_: Any) -> None:
        if self._loading:
            return
        value = round(float(self.font_scale_slider.value()) / 100.0, 2)
        if not self._save("appearance.font_scale", value):
            self.refresh_from_settings()
            return
        self._apply_appearance_preview()

    def set_font_scale(self, percent: int, *, persist: bool = True) -> bool:
        value = max(85, min(140, int(percent)))
        self.font_scale_slider.blockSignals(True)
        self.font_scale_slider.setValue(value)
        self.font_scale_slider.blockSignals(False)
        self.font_scale_label.setText(f"{value}%")
        if persist:
            ok = self._save("appearance.font_scale", round(value / 100.0, 2))
            self._apply_appearance_preview()
            if not ok:
                self.refresh_from_settings()
            return ok
        self._on_font_slider_changed(value)
        return True

    def _on_sidebar_toggle(self, checked: bool) -> None:
        if self._loading:
            return
        if not self._save("appearance.sidebar_collapsed", bool(checked)):
            self.refresh_from_settings()
            return
        handler = getattr(self.host, "set_sidebar_collapsed", None)
        if callable(handler):
            try:
                handler(bool(checked))
            except Exception:
                pass

    def _apply_appearance_preview(self, settings: dict[str, Any] | None = None) -> None:
        settings = settings or adapters.settings_snapshot(self.service)
        handler = getattr(self.host, "apply_appearance", None)
        if callable(handler):
            try:
                handler(settings)
                return
            except Exception:
                pass
        app = QApplication.instance()
        if app is None:
            return
        appearance = settings.get("appearance", {}) if isinstance(settings, dict) else {}
        mode = resolve_mode(str(appearance.get("theme", "system")))
        accent = valid_hex(appearance.get("accent", ACCENT_PRESETS[0]))
        try:
            scale = float(appearance.get("font_scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        apply_theme(app, mode, accent, scale)
        apply_application_font(app, scale)
        set_motion_enabled(
            effective_motion(
                bool(appearance.get("animations", True)),
                bool(appearance.get("reduced_motion", False)),
            )
        )

    # ----------------------------------------------------------- translation
    def _build_translation(self) -> None:
        _card, holder = self._section("Translation", "Default style, engine and engine workload")
        layout: QVBoxLayout = holder.layout()  # type: ignore[assignment]
        self.style_combo = FexComboBox()
        self.style_combo.setFixedWidth(232)
        for style in STYLE_PRESETS:
            self.style_combo.addItem(STYLE_LABELS.get(style, style), style)
        self.style_combo.currentIndexChanged.connect(self._on_style_combo_changed)
        layout.addWidget(SettingRow("Default style", "Applied to new translations; you can still switch per translation.", self.style_combo))

        self.engine_combo = FexComboBox()
        self.engine_combo.setFixedWidth(250)
        self._populate_engines()
        self.engine_combo.currentIndexChanged.connect(self._on_engine_combo_changed)
        layout.addWidget(
            SettingRow(
                "Engine",
                "Auto prefers LocalTranslate and only falls back when it is unavailable.",
                self.engine_combo,
            )
        )

        self.cpu_threads_spin = self._spin("translation.cpu_threads")
        self._bind_spin(self.cpu_threads_spin, "translation.cpu_threads")
        layout.addWidget(
            SettingRow("CPU threads", "Threads offered to the local engine. Lower uses less CPU.", self.cpu_threads_spin)
        )
        self.batch_size_spin = self._spin("translation.batch_size")
        self._bind_spin(self.batch_size_spin, "translation.batch_size")
        layout.addWidget(
            SettingRow("Batch size", "Segments sent to the engine together. Lower uses less memory.", self.batch_size_spin)
        )
        self.max_input_spin = self._spin("translation.max_input_length", width=132)
        self._bind_spin(self.max_input_spin, "translation.max_input_length")
        layout.addWidget(
            SettingRow("Maximum input length", "Characters per translation; longer input is rejected locally.", self.max_input_spin)
        )
        self.segment_chars_spin = self._spin("translation.segment_max_chars", width=112)
        self._bind_spin(self.segment_chars_spin, "translation.segment_max_chars")
        layout.addWidget(
            SettingRow("Segment length", "Long lines are split into segments of about this many characters.", self.segment_chars_spin)
        )

        self.advanced_panel = CollapsiblePanel("Advanced translation options", icon="settings")
        toggle_defs = [
            ("translation.sentence_segmentation", "Sentence segmentation", "Split long lines at sentence boundaries before translation."),
            ("translation.glossary_enabled", "Use terminology", "Protect glossary terms before translation and restore them afterwards."),
            ("translation.protect_names", "Protect names", "Keep proper-name candidates untouched where it is safe to do so."),
            ("translation.protect_numbers", "Protect numbers", "Preserve numbers exactly as they appear in the source."),
            ("translation.normalize_persian", "Normalize Persian", "Fix Arabic ي/ك, tatweel, punctuation and spacing after translation."),
            ("translation.rewrite_enabled", "Persian style rewriting", "Apply style-aware phrase rules for natural Persian."),
            ("translation.quality_check", "Quality check", "Score each translation locally and surface warnings."),
            ("translation.preserve_formatting", "Preserve formatting", "Keep paragraphs, line breaks, Markdown prefixes and code fences."),
            ("translation.context", "Use segment context", "Share surrounding context with the engine where it supports it."),
        ]
        for dotted, title, description in toggle_defs:
            toggle = ToggleSwitch(False)
            self.translation_toggles[dotted] = toggle
            self._bind_toggle(toggle, dotted)
            self.advanced_panel.add_widget(SettingRow(title, description, toggle))
        instruction_row = SettingRow(
            "Custom instruction",
            "Optional guidance for future style presets (up to 500 characters).",
            self._instruction_edit(),
        )
        self.advanced_panel.add_widget(instruction_row)
        self.advanced_panel.set_expanded(False, animate=False)
        layout.addWidget(self.advanced_panel)

    def _instruction_edit(self) -> QLineEdit:
        self.custom_instruction_edit = QLineEdit()
        self.custom_instruction_edit.setMaxLength(500)
        self.custom_instruction_edit.setPlaceholderText("Optional guidance…")
        self.custom_instruction_edit.setFixedWidth(300)
        self.custom_instruction_edit.editingFinished.connect(self._on_instruction_finished)
        return self.custom_instruction_edit

    def _populate_engines(self) -> None:
        self.engine_combo.clear()
        options: list[tuple[str, str]] = [("auto", "Auto (recommended)")]
        try:
            status = adapters.service_status(self.service)
            engines = list(getattr(status, "engines", []) or []) if status is not None else []
        except Exception:
            engines = []
        for info in engines:
            name = str(getattr(info, "name", "") or "").strip()
            if not name:
                continue
            display = str(getattr(info, "display_name", "") or name)
            if getattr(info, "available", True) is False:
                display += " (unavailable)"
            options.append((name, display))
        if len(options) == 1:
            options.append(("localtranslate", "LocalTranslate"))
        seen: set[str] = set()
        for value, text in options:
            if value in seen:
                continue
            seen.add(value)
            self.engine_combo.addItem(text, value)

    def _on_style_combo_changed(self, index: int) -> None:
        if self._loading:
            return
        value = self.style_combo.itemData(index)
        if value and not self._save("translation.default_style", normalize_style(str(value))):
            self.refresh_from_settings()

    def _on_engine_combo_changed(self, index: int) -> None:
        if self._loading:
            return
        value = self.engine_combo.itemData(index)
        if value and not self._save("translation.engine", str(value)):
            self.refresh_from_settings()

    def _on_instruction_finished(self) -> None:
        if self._loading:
            return
        text = self.custom_instruction_edit.text()[:500]
        if not self._save("translation.custom_instruction", text):
            self.refresh_from_settings()

    def set_custom_instruction(self, text: str) -> bool:
        self.custom_instruction_edit.setText(str(text)[:500])
        return self._save("translation.custom_instruction", str(text)[:500])

    # ----------------------------------------------------------- performance
    def _build_performance(self) -> None:
        _card, holder = self._section("Performance & memory", "Keep the desktop responsive and RAM use predictable")
        layout: QVBoxLayout = holder.layout()  # type: ignore[assignment]
        self.ram_warning_spin = self._spin("performance.ram_warning_mb")
        self._bind_spin(self.ram_warning_spin, "performance.ram_warning_mb")
        layout.addWidget(
            SettingRow("RAM warning threshold", "When available memory drops below this, batch sizes are reduced.", self.ram_warning_spin)
        )
        self.unload_after_spin = self._spin("performance.unload_after_minutes", width=100)
        self._bind_spin(self.unload_after_spin, "performance.unload_after_minutes")
        layout.addWidget(
            SettingRow("Unload after idle", "Minutes of inactivity before the engine is asked to release its process.", self.unload_after_spin)
        )
        self.low_memory_spin = self._spin("performance.low_memory_batch_size", width=100)
        self._bind_spin(self.low_memory_spin, "performance.low_memory_batch_size")
        layout.addWidget(
            SettingRow("Low-memory batch size", "Batch size used automatically when memory is tight.", self.low_memory_spin)
        )
        performance_defs = [
            ("performance.unload_on_idle", "Unload on idle", "Ask the engine to unload after the idle period above."),
            ("performance.background_activity", "Background activity", "Allow optional maintenance work while the window is open."),
            ("performance.auto_reduce_concurrency", "Auto-reduce concurrency", "Lower engine concurrency when available memory is low."),
        ]
        for dotted, title, description in performance_defs:
            toggle = ToggleSwitch(False)
            self.performance_toggles[dotted] = toggle
            self._bind_toggle(toggle, dotted)
            layout.addWidget(SettingRow(title, description, toggle))

    # --------------------------------------------------------------- history
    def _build_history(self) -> None:
        _card, holder = self._section("History", "What Fex remembers locally — changes apply immediately")
        layout: QVBoxLayout = holder.layout()  # type: ignore[assignment]
        self.retention_combo = FexComboBox()
        self.retention_combo.setFixedWidth(210)
        for value in RETENTION_OPTIONS:
            self.retention_combo.addItem(RETENTION_LABELS.get(value, str(value)), value)
        self.retention_combo.currentIndexChanged.connect(self._on_retention_combo_changed)
        layout.addWidget(
            SettingRow(
                "Keep history",
                "0 disables history; ‑1 keeps everything. Reducing the limit trims older records right away.",
                self.retention_combo,
            )
        )
        self.auto_cleanup_toggle = ToggleSwitch(True)
        self._bind_toggle(self.auto_cleanup_toggle, "history.auto_cleanup")
        layout.addWidget(
            SettingRow("Automatic cleanup", "Enforce the retention limit whenever history changes.", self.auto_cleanup_toggle)
        )
        self.history_info_label = label("", "caption")
        layout.addWidget(self.history_info_label)
        self.history_retention_banner = InfoBanner(
            "History is disabled. New translations will not be stored; statistics still work without history.",
            tone="warning",
            icon="warning",
        )
        self.history_retention_banner.setVisible(False)
        layout.addWidget(self.history_retention_banner)

    def _on_retention_combo_changed(self, index: int) -> None:
        if self._loading:
            return
        value = self.retention_combo.itemData(index)
        if value is None:
            return
        self.set_retention(int(value))

    def set_retention(self, value: int, *, show_toast: bool = True) -> bool:
        value = int(value)
        try:
            removed = adapters.set_history_retention(self.service, value)
        except Exception as exc:
            self.notify(f"Could not change history retention: {truncate(exc, 160)}", "error")
            self.refresh_from_settings()
            return False
        self._refresh_history_info()
        if show_toast:
            label_text = RETENTION_LABELS.get(value, str(value))
            extra = f" {removed:,} old record{'s' if removed != 1 else ''} removed." if removed else ""
            self.notify(f"History retention set to “{label_text}”.{extra}", "success")
        return True

    def _refresh_history_info(self) -> None:
        try:
            count = adapters.history_count(self.service)
            retention = adapters.history_retention(self.service)
        except Exception:
            count, retention = 0, 10
        self.history_info_label.setText(
            f"{fmt_int(count)} record{'s' if count != 1 else ''} stored · limit: {RETENTION_LABELS.get(retention, str(retention))}"
        )
        self.history_retention_banner.setVisible(retention == 0)

    # --------------------------------------------------------------- privacy
    def _build_privacy(self) -> None:
        _card, holder = self._section("Privacy", "Offline by design — your text stays on this machine")
        layout: QVBoxLayout = holder.layout()  # type: ignore[assignment]
        layout.addWidget(
            InfoBanner(
                "Translations never leave this computer. The only optional network feature is Telegram project "
                "reporting, and it carries only messages written by an agent — never your source or translation text.",
                tone="accent",
                icon="shield",
            )
        )
        self.privacy_rows: list[SettingRow] = []
        for title, description in (
            ("Diagnostics sharing", "Diagnostic reports are not available in this build."),
            ("Content logging", "Translation content is never written to debug logs."),
            ("Telegram content sharing", "Translation content is never sent to Telegram."),
        ):
            row = SettingRow(title, description, Badge("Always off", "success"))
            self.privacy_rows.append(row)
            layout.addWidget(row)

    # -------------------------------------------------------------- telegram
    def _build_telegram(self) -> None:
        card = Card()
        self.telegram_status_badge = Badge("Not configured", "neutral")
        card.body.addWidget(
            SectionHeader(
                "Telegram reporting",
                "Optional, opt-in project updates through the SOCKS5 proxy — never translation content",
                trailing=self.telegram_status_badge,
            )
        )
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        card.body.addWidget(holder)
        self.content.addWidget(card)

        self.telegram_unavailable_banner = InfoBanner(
            "Telegram reporting is not available in this build.", tone="warning", icon="warning"
        )
        self.telegram_unavailable_banner.setVisible(False)
        layout.addWidget(self.telegram_unavailable_banner)

        self.telegram_toggle = ToggleSwitch(False)
        self.telegram_toggle.toggled.connect(self._on_telegram_toggle)
        layout.addWidget(
            SettingRow(
                "Enable Telegram reporting",
                "Allow the local reporter to deliver queued project updates. A saved token is required.",
                self.telegram_toggle,
            )
        )

        token_control = QWidget()
        token_layout = QHBoxLayout(token_control)
        token_layout.setContentsMargins(0, 0, 0, 0)
        token_layout.setSpacing(8)
        self.token_field = QLineEdit()
        self.token_field.setObjectName("TokenField")
        self.token_field.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_field.setPlaceholderText("Paste a bot token — saved tokens are never shown again")
        self.token_field.setMaxLength(200)
        self.token_field.setFixedWidth(290)
        self.token_field.setAccessibleName("Telegram bot token")
        self.token_field.setClearButtonEnabled(False)
        self.save_token_button = FexButton("Save token", "key", kind="secondary", tooltip="Store the token securely (mode 0600)")
        self.save_token_button.clicked.connect(self._on_save_token_clicked)
        token_layout.addWidget(self.token_field)
        token_layout.addWidget(self.save_token_button)
        layout.addWidget(
            SettingRow(
                "Bot token",
                "Stored in your config directory with mode 0600. It is never displayed or written to settings.",
                token_control,
            )
        )

        self.test_connection_button = FexButton(
            "Test connection", "send", kind="secondary", tooltip="Send a short test message through the SOCKS5 proxy"
        )
        self.test_connection_button.clicked.connect(self.test_telegram)
        layout.addWidget(
            SettingRow(
                "Connection test",
                "Uses the SOCKS5-only route configured for the reporter. This sends a short test message.",
                self.test_connection_button,
            )
        )
        self.telegram_detail_label = label("", "caption", wrap=True)
        layout.addWidget(self.telegram_detail_label)
        self.telegram_result_label = label("", "caption", wrap=True)
        self.telegram_result_label.setVisible(False)
        layout.addWidget(self.telegram_result_label)
        layout.addWidget(
            InfoBanner(
                "The token is stored outside settings and is never shown again after saving. Only agent-written progress "
                "messages are sent — source text, translations, books and glossary contents never are.",
                tone="accent",
                icon="shield",
            )
        )

    def _telegram_enabled_setting(self) -> bool:
        return bool(adapters.setting(self.service, "telegram.enabled", False))

    def _refresh_telegram(self) -> None:
        status = adapters.telegram_status(self.service)
        available = bool(status.get("available"))
        self.telegram_unavailable_banner.setVisible(not available)
        configured = bool(status.get("configured"))
        running = bool(status.get("reporter_running"))
        enabled = self._telegram_enabled_setting()
        proxy = str(status.get("proxy") or "")
        tested = bool((status.get("settings") or {}).get("tested")) if isinstance(status.get("settings"), dict) else False

        self.telegram_toggle.blockSignals(True)
        self.telegram_toggle.setChecked(bool(enabled))
        self.telegram_toggle.set_checked_silent(bool(enabled))
        self.telegram_toggle.blockSignals(False)
        self.telegram_toggle.setEnabled(available)
        self.token_field.setEnabled(available)
        self.save_token_button.setEnabled(available)
        self.test_connection_button.setEnabled(available and configured and not self._tg_testing)

        if not available:
            self.telegram_status_badge.setText("Unavailable")
            self.telegram_status_badge.set_kind("neutral")
            self.telegram_detail_label.setText("The Telegram integration module is not present in this build.")
            self.telegram_result_label.setVisible(False)
            return
        if not configured:
            self.telegram_status_badge.setText("Not configured")
            self.telegram_status_badge.set_kind("neutral")
        elif enabled and running:
            self.telegram_status_badge.setText("Enabled · reporter running")
            self.telegram_status_badge.set_kind("success")
        elif enabled:
            self.telegram_status_badge.setText("Enabled · reporter idle")
            self.telegram_status_badge.set_kind("warning")
        else:
            self.telegram_status_badge.setText("Token saved")
            self.telegram_status_badge.set_kind("info")
        parts = []
        if configured:
            permissions = status.get("token_permissions_ok")
            parts.append("Token saved" + (" (permissions 0600)" if permissions else ""))
        else:
            parts.append("No token saved")
        if tested:
            parts.append("Connection tested")
        if proxy:
            parts.append(f"Proxy {proxy}")
        parts.append("Reporter running" if running else "Reporter idle")
        self.telegram_detail_label.setText(" · ".join(parts))

    def _on_telegram_toggle(self, checked: bool) -> None:
        if self._loading:
            return
        self.set_telegram_enabled(bool(checked))

    def set_telegram_enabled(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        status = adapters.telegram_status(self.service)
        if not status.get("available"):
            self._set_telegram_toggle_silent(False)
            self.notify("Telegram reporting is not available in this build.", "warning")
            return False
        if enabled and not status.get("configured"):
            self._set_telegram_toggle_silent(False)
            self.notify("Save a bot token before enabling Telegram reporting.", "warning")
            self._refresh_telegram()
            return False
        try:
            note = adapters.telegram_set_enabled(self.service, enabled)
        except Exception as exc:
            self._set_telegram_toggle_silent(not enabled)
            self._refresh_telegram()
            self.notify(f"Could not update Telegram reporting: {truncate(adapters.redact_token(exc), 160)}", "error")
            return False
        self._refresh_telegram()
        self.telegram_result_label.setText(note or ("Telegram reporting enabled." if enabled else "Telegram reporting disabled."))
        self.telegram_result_label.setVisible(True)
        self.notify(note or ("Telegram reporting enabled." if enabled else "Telegram reporting disabled."), "success")
        return True

    def _set_telegram_toggle_silent(self, checked: bool) -> None:
        self.telegram_toggle.blockSignals(True)
        self.telegram_toggle.setChecked(bool(checked))
        self.telegram_toggle.set_checked_silent(bool(checked))
        self.telegram_toggle.blockSignals(False)

    def _on_save_token_clicked(self) -> None:
        self.save_telegram_token(self.token_field.text())

    def save_telegram_token(self, token: str, *, show_toast: bool = True) -> bool:
        clean = str(token or "").strip()
        if not clean:
            self.token_field.clear()
            self._set_telegram_result("Paste a bot token first.", error=True)
            self.notify("Paste a bot token first.", "warning")
            return False
        try:
            adapters.telegram_save_token(self.service, clean)
        except Exception as exc:
            self.token_field.clear()
            message = "Could not save the token: " + truncate(adapters.redact_token(exc), 160)
            self._set_telegram_result(message, error=True)
            self.notify(message, "error")
            return False
        self.token_field.clear()
        self._refresh_telegram()
        message = "Token saved securely. Use Test connection to verify it."
        self._set_telegram_result(message)
        if show_toast:
            self.notify(message, "success")
        return True

    def _set_telegram_result(self, message: str, *, error: bool = False) -> None:
        self.telegram_result_label.setText(str(message or ""))
        self.telegram_result_label.setVisible(bool(str(message or "")))
        try:
            self.telegram_result_label.setProperty("role", "danger" if error else "caption")
            self.telegram_result_label.style().unpolish(self.telegram_result_label)
            self.telegram_result_label.style().polish(self.telegram_result_label)
        except Exception:
            pass

    def test_telegram(self, *_: Any) -> bool:
        if self._tg_testing:
            return False
        status = adapters.telegram_status(self.service)
        if not status.get("available"):
            self.notify("Telegram reporting is not available in this build.", "warning")
            return False
        if not status.get("configured"):
            self.notify("Save a bot token before testing the connection.", "warning")
            return False
        self._tg_testing = True
        self.test_connection_button.set_busy(True)
        self.test_connection_button.setText("Testing…")
        self.telegram_result_label.setText("Testing the connection through the SOCKS5 proxy…")
        self.telegram_result_label.setVisible(True)
        self._tg_worker = CallWorker(lambda: adapters.telegram_test(self.service), parent=self)
        self._tg_worker.succeeded.connect(self._on_telegram_test_result)
        self._tg_worker.failed.connect(self._on_telegram_test_failed)
        self._tg_worker.finished.connect(self._on_telegram_worker_finished)
        self._tg_worker.start()
        return True

    def _finish_telegram_test(self) -> None:
        self._tg_testing = False
        self.test_connection_button.set_busy(False)
        self.test_connection_button.setText("Test connection")

    def _on_telegram_test_result(self, result: Any) -> None:
        self._finish_telegram_test()
        data = result if isinstance(result, dict) else {}
        if data.get("ok"):
            username = str(data.get("bot_username") or "").strip()
            message = "Connection test passed."
            if username:
                message += f" Bot: @{username}."
            self._set_telegram_result(message)
            self.notify(message, "success")
        else:
            message = "Connection test failed: " + str(data.get("error") or "unknown error")
            self._set_telegram_result(truncate(message, 260), error=True)
            self.notify(truncate(message, 260), "error")
        self._refresh_telegram()

    def _on_telegram_test_failed(self, message: str) -> None:
        self._finish_telegram_test()
        text = "Connection test failed: " + str(message or "unknown error")
        self._set_telegram_result(truncate(text, 260), error=True)
        self.notify(truncate(text, 260), "error")
        self._refresh_telegram()

    def _on_telegram_worker_finished(self) -> None:
        worker = self._tg_worker
        self._tg_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._tg_testing:
            self._finish_telegram_test()
            self._on_telegram_test_failed("The test did not complete.")

    # ------------------------------------------------------------------ reset
    def _build_reset(self) -> None:
        card = Card()
        card.body.addWidget(SectionHeader("Reset", "Return settings to their documented defaults"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        info = label(
            "Settings, terminology and history are separate. This only resets preferences; your glossary and history remain intact.",
            "small",
            wrap=True,
        )
        row.addWidget(info, 1)
        self.reset_button = FexButton("Reset all settings", "refresh", kind="danger", tooltip="Restore default preferences")
        self.reset_button.clicked.connect(self.reset_all)
        row.addWidget(self.reset_button, 0, Qt.AlignmentFlag.AlignVCenter)
        card.body.addLayout(row)
        self.content.addWidget(card)

    def reset_all(self, *_: Any) -> None:
        ok = ConfirmDialog.ask(
            self,
            "Reset all settings?",
            "Every preference — appearance, translation, performance, history retention, privacy and Telegram enable state — "
            "returns to its default. Your glossary, history records and saved Telegram token are kept.",
            confirm_text="Reset settings",
            danger=True,
        )
        if not ok:
            return
        try:
            adapters.reset_settings(self.service)
        except Exception as exc:
            self.notify(f"Could not reset settings: {truncate(exc, 160)}", "error")
            return
        self.refresh_from_settings()
        self._apply_appearance_preview()
        handler = getattr(self.host, "set_sidebar_collapsed", None)
        if callable(handler):
            try:
                handler(False)
            except Exception:
                pass
        self.notify("Settings restored to defaults.", "success")

    # -------------------------------------------------------------- persistence
    def _save(self, dotted: str, value: Any) -> bool:
        try:
            adapters.update_setting(self.service, dotted, value)
        except Exception as exc:
            self.notify(f"Could not save the setting: {truncate(exc, 160)}", "error")
            return False
        return True

    def refresh_from_settings(self) -> None:
        """Copy persisted values into every control without emitting save events."""
        self._loading = True
        try:
            settings = adapters.settings_snapshot(self.service)
            appearance = settings.get("appearance", {})
            translation = settings.get("translation", {})
            performance = settings.get("performance", {})
            history = settings.get("history", {})
            telegram = settings.get("telegram", {})

            theme = str(appearance.get("theme", "system"))
            if theme not in THEMES:
                theme = "system"
            self.theme_control.set_value(theme, emit=False)
            accent = valid_hex(appearance.get("accent", ACCENT_PRESETS[0]))
            self._refresh_swatches(accent)
            for dotted, toggle in self.appearance_toggles.items():
                toggle.set_checked_silent(bool(get_setting(settings, dotted, False)))
            self.sidebar_toggle.blockSignals(True)
            self.sidebar_toggle.setChecked(bool(appearance.get("sidebar_collapsed", False)))
            self.sidebar_toggle.set_checked_silent(bool(appearance.get("sidebar_collapsed", False)))
            self.sidebar_toggle.blockSignals(False)
            try:
                percent = int(round(float(appearance.get("font_scale", 1.0)) * 100))
            except (TypeError, ValueError):
                percent = 100
            percent = max(85, min(140, percent))
            self.font_scale_slider.blockSignals(True)
            self.font_scale_slider.setValue(percent)
            self.font_scale_slider.blockSignals(False)
            self.font_scale_label.setText(f"{percent}%")

            # Translation.
            style = normalize_style(translation.get("default_style", "natural"))
            self.style_combo.blockSignals(True)
            index = self.style_combo.findData(style)
            self.style_combo.setCurrentIndex(index if index >= 0 else 0)
            self.style_combo.blockSignals(False)
            self.style_combo.setToolTip(STYLE_DESCRIPTIONS.get(style, "Default translation style"))
            engine = str(translation.get("engine", "auto") or "auto")
            self.engine_combo.blockSignals(True)
            index = self.engine_combo.findData(engine)
            if index < 0:
                self.engine_combo.addItem(engine, engine)
                index = self.engine_combo.findData(engine)
            self.engine_combo.setCurrentIndex(index if index >= 0 else 0)
            self.engine_combo.blockSignals(False)
            for spin, dotted in (
                (self.cpu_threads_spin, "translation.cpu_threads"),
                (self.batch_size_spin, "translation.batch_size"),
                (self.max_input_spin, "translation.max_input_length"),
                (self.segment_chars_spin, "translation.segment_max_chars"),
                (self.ram_warning_spin, "performance.ram_warning_mb"),
                (self.unload_after_spin, "performance.unload_after_minutes"),
                (self.low_memory_spin, "performance.low_memory_batch_size"),
            ):
                spin.blockSignals(True)
                try:
                    spin.setValue(int(get_setting(settings, dotted, spin.minimum())))
                except (TypeError, ValueError):
                    spin.setValue(spin.minimum())
                spin.blockSignals(False)
            for dotted, toggle in {**self.translation_toggles, **self.performance_toggles}.items():
                toggle.set_checked_silent(bool(get_setting(settings, dotted, False)))
            self.custom_instruction_edit.setText(str(translation.get("custom_instruction", "") or ""))

            # History.
            retention = int(history.get("retention", 10))
            self.retention_combo.blockSignals(True)
            index = self.retention_combo.findData(retention)
            self.retention_combo.setCurrentIndex(index if index >= 0 else 0)
            self.retention_combo.blockSignals(False)
            self.auto_cleanup_toggle.set_checked_silent(bool(history.get("auto_cleanup", True)))
            self._refresh_history_info()

            # Telegram toggle value (status is refreshed separately).
            self._set_telegram_toggle_silent(bool(telegram.get("enabled", False)))
            self._refresh_telegram()
        finally:
            self._loading = False

    def on_show(self) -> None:
        self.refresh_from_settings()

    def shutdown(self) -> None:
        worker = self._tg_worker
        if worker is not None and worker.isRunning():
            worker.wait(3000)

    # -------------------------------------------------------------- test hooks
    def expand_advanced(self, expanded: bool = True) -> None:
        self.advanced_panel.set_expanded(expanded, animate=False)
