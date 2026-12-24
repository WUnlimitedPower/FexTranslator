"""Dashboard: real local metrics, live load chart, model/cache state, activity."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetricsF, QPainter
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from fex.gui import adapters
from fex.gui.fonts import make_font
from fex.gui.formatting import (
    fmt_bytes,
    fmt_duration,
    fmt_int,
    fmt_mb_from_bytes,
    fmt_percent,
    fmt_relative_time,
    quality_status_label,
    style_label,
    truncate,
)
from fex.gui.themes.state import current_font_sizes, current_tokens
from fex.gui.widgets import (
    Badge,
    Card,
    FexButton,
    HLine,
    InfoBanner,
    KeyValueRow,
    LineChart,
    MeterRow,
    MiniBarChart,
    Panel,
    SectionHeader,
    StatCard,
    label,
)
from fex.gui.widgets.base import watch_theme
from fex.gui.pages.base import ScrollPage

_STATE_TONE = {
    "ready": "success",
    "idle": "info",
    "busy": "warning",
    "error": "danger",
    "unavailable": "danger",
    "unknown": "neutral",
}
_STATE_LABEL = {
    "ready": "Ready",
    "idle": "Idle",
    "busy": "Busy",
    "error": "Error",
    "unavailable": "Unavailable",
    "unknown": "Unknown",
}


class _LegendItem(QWidget):
    def __init__(self, text: str, colour_token: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._token = colour_token
        self.setFixedHeight(18)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        watch_theme(self)

    def _font(self):
        return make_font(max(10, current_font_sizes().get("caption", 11)))

    def sizeHint(self):  # noqa: N802
        metrics = QFontMetricsF(self._font())
        return self.sizeHintFromMetrics(metrics)

    def sizeHintFromMetrics(self, metrics: QFontMetricsF):  # noqa: N802
        from PySide6.QtCore import QSize

        return QSize(int(14 + 6 + metrics.horizontalAdvance(self._text) + 6), 18)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        colour = QColor(getattr(tokens, self._token, tokens.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(QRectF(2.0, 5.6, 7.0, 7.0))
        font = self._font()
        painter.setFont(font)
        painter.setPen(QColor(tokens.muted))
        painter.drawText(
            QRectF(15.0, 0, self.width() - 15.0, self.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self._text,
        )
        painter.end()


class DashboardPage(ScrollPage):
    page_key = "dashboard"
    title = "Dashboard"
    subtitle = "Real local metrics — totals, live CPU/RAM, model state, cache and recent activity"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._cpu_history: list[float | None] = []
        self._ram_history: list[float | None] = []
        self._max_points = 60
        self._last_activity_signature: tuple[Any, ...] | None = None
        self._last_metrics: dict[str, Any] = {}
        self.metrics_data: dict[str, Any] = {}
        self._build_ui()
        self.refresh()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.updated_label = label("Reading local metrics…", "caption")
        header.addWidget(self.updated_label, 1)
        self.refresh_button = FexButton("Refresh now", "refresh", kind="ghost", size="sm", tooltip="Refresh metrics immediately")
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.content.addLayout(header)

        self.error_banner = InfoBanner("", tone="danger")
        self.error_banner.setVisible(False)
        self.content.addWidget(self.error_banner)

        # Stat tiles, row 1.
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(14)
        self.card_translations = StatCard("Translations", "—", icon="translate", tone="accent")
        self.card_words = StatCard("Words", "—", icon="book", tone="info")
        self.card_chars = StatCard("Characters", "—", icon="file", tone="violet")
        self.card_segments = StatCard("Segments", "—", icon="activity", tone="success")
        for card in (self.card_translations, self.card_words, self.card_chars, self.card_segments):
            row1.addWidget(card, 1)
        self.content.addLayout(row1)

        # Stat tiles, row 2.
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(14)
        self.card_total_time = StatCard("Total time", "—", icon="timer", tone="warning")
        self.card_speed = StatCard("Average speed", "—", icon="gauge", tone="accent")
        self.card_history = StatCard("History", "—", icon="history", tone="info")
        self.card_glossary = StatCard("Glossary", "—", icon="book", tone="violet")
        for card in (self.card_total_time, self.card_speed, self.card_history, self.card_glossary):
            row2.addWidget(card, 1)
        self.content.addLayout(row2)

        # Live load + process.
        row3 = QHBoxLayout()
        row3.setContentsMargins(0, 0, 0, 0)
        row3.setSpacing(16)
        live_card = Card()
        live_card.body.addWidget(
            SectionHeader("Live system load", "Sampled once per second · rolling 60-second window")
        )
        self.load_chart = LineChart()
        live_card.body.addWidget(self.load_chart)
        legend = QHBoxLayout()
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(14)
        legend.addWidget(_LegendItem("System CPU", "accent"))
        legend.addWidget(_LegendItem("System RAM", "violet"))
        legend.addStretch(1)
        live_card.body.addLayout(legend)
        self.system_cpu_row = MeterRow("System CPU", tone="accent")
        live_card.body.addWidget(self.system_cpu_row)
        self.system_ram_row = MeterRow("System RAM", tone="violet")
        live_card.body.addWidget(self.system_ram_row)
        self.memory_used_row = KeyValueRow("Memory used", "N/A")
        live_card.body.addWidget(self.memory_used_row)
        self.memory_available_row = KeyValueRow("Available memory", "N/A")
        live_card.body.addWidget(self.memory_available_row)
        row3.addWidget(live_card, 2)

        process_card = Card()
        process_card.body.addWidget(SectionHeader("Fex process", "This window and its local helper threads"))
        self.process_cpu_row = MeterRow("Process CPU", tone="accent")
        process_card.body.addWidget(self.process_cpu_row)
        self.process_ram_row = MeterRow("Process RAM", tone="warning")
        process_card.body.addWidget(self.process_ram_row)
        self.process_threads_row = KeyValueRow("Threads", "N/A")
        process_card.body.addWidget(self.process_threads_row)
        self.process_pid_row = KeyValueRow("Process id", "N/A")
        process_card.body.addWidget(self.process_pid_row)
        self.cpu_count_row = KeyValueRow("Logical CPU cores", "N/A")
        process_card.body.addWidget(self.cpu_count_row)
        self.ram_available_process_row = KeyValueRow("Available memory", "N/A")
        process_card.body.addWidget(self.ram_available_process_row)
        process_card.body.addStretch(1)
        row3.addWidget(process_card, 1)
        self.content.addLayout(row3)

        # Model + cache.
        row4 = QHBoxLayout()
        row4.setContentsMargins(0, 0, 0, 0)
        row4.setSpacing(16)
        self.model_card = Card()
        model_header = QHBoxLayout()
        model_header.setContentsMargins(0, 0, 0, 0)
        model_header.setSpacing(8)
        model_header.addWidget(SectionHeader("Local model", "Engine and model state reported by the service"), 1)
        self.model_status_badge = Badge("Unknown", "neutral")
        model_header.addWidget(self.model_status_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.model_card.body.addLayout(model_header)
        self.model_engine_row = KeyValueRow("Engine", "N/A")
        self.model_card.body.addWidget(self.model_engine_row)
        self.model_model_row = KeyValueRow("Model", "N/A")
        self.model_card.body.addWidget(self.model_model_row)
        self.model_size_row = KeyValueRow("Model size", "N/A")
        self.model_card.body.addWidget(self.model_size_row)
        self.model_backend_row = KeyValueRow("Backend", "N/A")
        self.model_card.body.addWidget(self.model_backend_row)
        self.model_error_label = label("", "danger", wrap=True, selectable=True)
        self.model_error_label.setVisible(False)
        self.model_card.body.addWidget(self.model_error_label)
        self.model_card.body.addStretch(1)
        row4.addWidget(self.model_card, 1)

        self.cache_card = Card()
        self.cache_card.body.addWidget(SectionHeader("Translation cache", "In-memory LRU for this session only"))
        self.cache_hit_row = MeterRow("Cache hit rate", tone="success")
        self.cache_card.body.addWidget(self.cache_hit_row)
        self.cache_entries_row = KeyValueRow("Entries", "N/A")
        self.cache_card.body.addWidget(self.cache_entries_row)
        self.cache_hits_row = KeyValueRow("Hits", "N/A")
        self.cache_card.body.addWidget(self.cache_hits_row)
        self.cache_misses_row = KeyValueRow("Misses", "N/A")
        self.cache_card.body.addWidget(self.cache_misses_row)
        self.cache_evictions_row = KeyValueRow("Evictions", "N/A")
        self.cache_card.body.addWidget(self.cache_evictions_row)
        self.cache_card.body.addStretch(1)
        row4.addWidget(self.cache_card, 1)
        self.content.addLayout(row4)

        # Recent activity + token usage.
        row5 = QHBoxLayout()
        row5.setContentsMargins(0, 0, 0, 0)
        row5.setSpacing(16)
        self.recent_card = Card()
        self.recent_card.body.addWidget(
            SectionHeader("Recent activity", "Words per recent translation · no source or translated text is stored in the log")
        )
        self.activity_chart = MiniBarChart(empty_text="No recent translations yet.", height=170)
        self.recent_card.body.addWidget(self.activity_chart)
        self.activity_list = QVBoxLayout()
        self.activity_list.setContentsMargins(0, 2, 0, 0)
        self.activity_list.setSpacing(4)
        self.recent_card.body.addLayout(self.activity_list)
        self.activity_empty_label = label("No activity recorded yet.", "small")
        self.activity_empty_label.setVisible(False)
        self.recent_card.body.addWidget(self.activity_empty_label)
        row5.addWidget(self.recent_card, 3)

        token_card = Card()
        token_card.body.addWidget(SectionHeader("Token usage", "Kept separate from DeepSeek Harness"))
        engine_panel = Panel(tone="accent")
        engine_panel.body.addWidget(label("Fex local engine", "small"))
        self.engine_token_value = label("N/A", "h2")
        engine_panel.body.addWidget(self.engine_token_value)
        self.engine_token_note = label("", "caption", wrap=True)
        engine_panel.body.addWidget(self.engine_token_note)
        token_card.body.addWidget(engine_panel)
        harness_panel = Panel()
        harness_panel.body.addWidget(label("DeepSeek Harness (separate tool)", "small"))
        self.harness_token_value = label("N/A", "h2")
        harness_panel.body.addWidget(self.harness_token_value)
        self.harness_token_note = label("", "caption", wrap=True)
        harness_panel.body.addWidget(self.harness_token_note)
        token_card.body.addWidget(harness_panel)
        token_card.body.addStretch(1)
        row5.addWidget(token_card, 2)
        self.content.addLayout(row5)
        self.content.addStretch(1)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.refresh_button.clicked.connect(self.refresh)

    # -------------------------------------------------------------- lifecycle
    def on_show(self) -> None:
        if not self.timer.isActive():
            self.timer.start()
        self.refresh()

    def on_hide(self) -> None:
        self.timer.stop()

    def shutdown(self) -> None:
        self.timer.stop()

    # ---------------------------------------------------------------- refresh
    def refresh(self, *_: Any) -> None:
        metrics = adapters.metrics_snapshot(self.service, recent_limit=8)
        self.metrics_data = metrics
        if "_error" in metrics:
            message = str(metrics.get("_error") or "Metrics are not available.")
            self.error_banner.show_message(
                "Metrics are unavailable right now: " + truncate(message, 240),
                tone="danger",
                icon="warning",
            )
            self.updated_label.setText("Metrics unavailable")
            return
        self.error_banner.setVisible(False)
        self._last_metrics = metrics
        try:
            engine_snapshot = adapters.engine_dict(self.service)
        except Exception:
            engine_snapshot = {}
        self._update_stats(metrics.get("stats"))
        self._update_system(metrics)
        self._update_model(metrics, engine_snapshot)
        self._update_cache(metrics)
        self._update_recent(metrics)
        self._update_tokens(metrics)
        self.updated_label.setText("Updated at " + time.strftime("%H:%M:%S"))

    def _update_stats(self, summary: Any) -> None:
        stats = adapters.extract_stats(summary)
        translations = stats["translations"]
        self.card_translations.set_number(
            translations,
            subtitle=(
                f"avg {fmt_duration(stats['avg_duration_ms'])} per run" if translations else "No translations yet"
            ),
        )
        self.card_words.set_number(stats["words"], subtitle="Source words processed" if stats["words"] else "No words yet")
        self.card_chars.set_number(stats["chars"], subtitle="Source characters processed" if stats["chars"] else "No characters yet")
        self.card_segments.set_number(stats["segments"], subtitle="Segments sent to the engine" if stats["segments"] else "No segments yet")
        self.card_total_time.set_value(
            fmt_duration(stats["duration_ms"]) if stats["duration_ms"] else "—",
            subtitle="Across all translations" if translations else "No translations yet",
        )
        speed_text = stats["speed_text"]
        self.card_speed.set_value(
            speed_text if speed_text != "—" else "—",
            subtitle="Words per second" if speed_text != "—" else "Not enough data yet",
        )
        try:
            history_count = safe_int(metrics_get(self._last_metrics, "history_count"))
        except Exception:
            history_count = 0
        retention_value = safe_int(adapters.setting(self.service, "history.retention", 10), 10)
        retention_text = adapters.retention_label(retention_value)
        self.card_history.set_number(
            history_count,
            subtitle=f"Retention: {retention_text}",
        )
        glossary_count = safe_int(metrics_get(self._last_metrics, "glossary_count"))
        self.card_glossary.set_number(glossary_count, subtitle="Protected terms")

    def _update_system(self, metrics: dict[str, Any]) -> None:
        system = adapters.extract_system(metrics)
        available_cpu = bool(system.get("system_available"))
        cpu = system.get("cpu_percent") if available_cpu else None
        ram_percent = system.get("ram_percent") if available_cpu else None
        total = system.get("ram_total_bytes") if available_cpu else None
        used = system.get("ram_used_bytes") if available_cpu else None
        available = system.get("ram_available_bytes") if available_cpu else None
        try:
            cpu_value = None if cpu is None else float(cpu)
        except (TypeError, ValueError):
            cpu_value = None
        self.system_cpu_row.set_value(
            None if cpu_value is None else max(0.0, min(1.0, cpu_value / 100.0)),
            None if cpu_value is None else f"{cpu_value:.1f}%",
        )
        try:
            ram_value = None if ram_percent is None else float(ram_percent)
        except (TypeError, ValueError):
            ram_value = None
        self.system_ram_row.set_value(
            None if ram_value is None else max(0.0, min(1.0, ram_value / 100.0)),
            None if ram_value is None else f"{ram_value:.1f}%",
        )
        self.memory_used_row.set_value(
            f"{fmt_bytes(used)} of {fmt_bytes(total)}" if used is not None and total is not None else "N/A"
        )
        self.memory_available_row.set_value(fmt_bytes(available) if available is not None else "N/A")
        self._cpu_history.append(cpu_value)
        self._ram_history.append(ram_value)
        self._cpu_history = self._cpu_history[-self._max_points :]
        self._ram_history = self._ram_history[-self._max_points :]
        self.load_chart.set_data(self._cpu_history, self._ram_history)

        process = {
            "available": bool(system.get("process_available")),
            "cpu_percent": system.get("process_cpu_percent"),
            "rss_bytes": system.get("process_rss_bytes"),
            "rss_mb": system.get("process_rss_mb"),
            "threads": system.get("process_threads"),
            "pid": system.get("process_pid"),
        }
        process_available = bool(process.get("available"))
        try:
            proc_cpu = float(process["cpu_percent"]) if process_available and process.get("cpu_percent") is not None else None
        except (TypeError, ValueError):
            proc_cpu = None
        self.process_cpu_row.set_value(
            None if proc_cpu is None else max(0.0, min(1.0, proc_cpu / 100.0)),
            None if proc_cpu is None else f"{proc_cpu:.1f}%",
        )
        rss_bytes = process.get("rss_bytes") if process_available else None
        total_bytes = total if available_cpu else None
        try:
            rss_value = float(rss_bytes) if rss_bytes is not None else None
            total_value = float(total_bytes) if total_bytes is not None else None
        except (TypeError, ValueError):
            rss_value = total_value = None
        ram_fraction = max(0.0, min(1.0, rss_value / total_value)) if rss_value and total_value else None
        self.process_ram_row.set_value(
            ram_fraction,
            fmt_mb_from_bytes(rss_value) if rss_value is not None else "N/A",
        )
        self.process_threads_row.set_value(
            str(process.get("threads")) if process_available and process.get("threads") is not None else "N/A"
        )
        self.process_pid_row.set_value(
            str(process.get("pid")) if process_available and process.get("pid") is not None else "N/A"
        )
        self.cpu_count_row.set_value(
            str(system.get("cpu_count")) if system.get("cpu_count") is not None else "N/A"
        )
        self.ram_available_process_row.set_value(fmt_bytes(available) if available is not None else "N/A")

    def _update_model(self, metrics: dict[str, Any], engine_snapshot: dict[str, Any]) -> None:
        model = adapters.extract_model(metrics, engine_snapshot)
        state = str(model.get("state") or "").strip().lower()
        available = model.get("available")
        if not state or state not in _STATE_LABEL:
            if available is False:
                state = "unavailable"
            elif model.get("ready"):
                state = "ready"
            elif available:
                state = "idle"
            else:
                state = "unknown"
        self.model_status_badge.setText(_STATE_LABEL.get(state, state.title()))
        self.model_status_badge.set_kind(_STATE_TONE.get(state, "neutral"))
        self.model_engine_row.set_value(
            str(model.get("display_name") or model.get("name") or "N/A")
        )
        self.model_model_row.set_value(str(model.get("model_name") or "N/A"))
        self.model_size_row.set_value(fmt_mb_from_bytes(model.get("model_size_bytes")))
        self.model_backend_row.set_value(str(model.get("backend") or "N/A"))
        error = str(model.get("error") or "").strip()
        self.model_error_label.setText(truncate(error, 300))
        self.model_error_label.setVisible(bool(error))

    def _update_cache(self, metrics: dict[str, Any]) -> None:
        cache = adapters.extract_cache(metrics)
        hit_rate = cache.get("hit_rate")
        self.cache_hit_row.set_value(
            None if hit_rate is None else max(0.0, min(1.0, float(hit_rate))),
            fmt_percent(hit_rate, 1) if hit_rate is not None else "N/A",
        )
        entries = cache.get("entries")
        maximum = cache.get("max_entries")
        self.cache_entries_row.set_value(
            f"{fmt_int(entries)} / {fmt_int(maximum)}"
            if entries is not None and maximum is not None
            else (fmt_int(entries) if entries is not None else "N/A")
        )
        self.cache_hits_row.set_value(fmt_int(cache.get("hits")) if cache.get("hits") is not None else "N/A")
        self.cache_misses_row.set_value(fmt_int(cache.get("misses")) if cache.get("misses") is not None else "N/A")
        self.cache_evictions_row.set_value(
            fmt_int(cache.get("evictions")) if cache.get("evictions") is not None else "N/A"
        )

    def _update_recent(self, metrics: dict[str, Any]) -> None:
        recent = adapters.extract_recent(metrics)
        signature = tuple(
            (item.get("id"), item.get("created_at"), item.get("message"), item.get("words"))
            for item in recent
        )
        if signature == self._last_activity_signature:
            return
        self._last_activity_signature = signature
        labels: list[str] = []
        values: list[float | None] = []
        for item in reversed(recent):
            created = str(item.get("created_at") or "")
            clock = created[11:16] if len(created) >= 16 else ""
            labels.append(clock or "—")
            words = item.get("words")
            values.append(float(words) if words is not None else None)
        self.activity_chart.set_data(labels, values, animate=True, suffix=" words")
        while self.activity_list.count():
            child = self.activity_list.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()
        if not recent:
            self.activity_empty_label.setVisible(True)
            return
        self.activity_empty_label.setVisible(False)
        for item in recent[:5]:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 2, 0, 2)
            row_layout.setSpacing(8)
            message = str(item.get("message") or "Activity")
            actor = label(message, "small", wrap=False)
            row_layout.addWidget(actor, 1)
            bits: list[str] = []
            style = str(item.get("style") or "")
            if style:
                bits.append(style_label(style))
            quality_status = str(item.get("quality_status") or "")
            if quality_status:
                bits.append(quality_status_label(quality_status))
            if item.get("created_at"):
                bits.append(fmt_relative_time(item.get("created_at")))
            row_layout.addWidget(label(" · ".join(bits), "caption"))
            self.activity_list.addWidget(row)

    def _update_tokens(self, metrics: dict[str, Any]) -> None:
        token = metrics.get("token_usage") if isinstance(metrics, dict) else None
        token = token if isinstance(token, dict) else {}
        self.engine_token_value.setText(str(token.get("label") or "N/A"))
        self.engine_token_note.setText(
            str(
                token.get("note")
                or "The local MT engine does not expose a token metric. Fex shows words, characters and segments instead."
            )
        )
        harness = metrics.get("deepseek_harness_usage") if isinstance(metrics, dict) else None
        harness = harness if isinstance(harness, dict) else {}
        self.harness_token_value.setText(str(harness.get("label") or "N/A — separate"))
        self.harness_token_note.setText(
            str(
                harness.get("note")
                or "This desktop app has no access to DeepSeek Harness provider token usage and never invents it."
            )
        )

    def last_metrics(self) -> dict[str, Any]:
        return self._last_metrics

    def cpu_history(self) -> list[float | None]:
        return list(self._cpu_history)

    def ram_history(self) -> list[float | None]:
        return list(self._ram_history)


def metrics_get(metrics: Any, key: str, default: Any = None) -> Any:
    if isinstance(metrics, dict):
        value = metrics.get(key, default)
    else:
        value = getattr(metrics, key, default)
    return default if value is None else value


def safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
