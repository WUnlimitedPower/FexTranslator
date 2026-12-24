"""Style Analyzer page: distribution, confidence and detected expressions."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import STYLE_CLASS_LABELS, STYLE_PRESETS
from fex.gui import adapters
from fex.gui.formatting import fmt_percent, style_kind, style_label
from fex.gui.widgets import (
    Badge,
    Card,
    EmptyState,
    FexButton,
    FexProgressBar,
    FexTextEdit,
    HLine,
    InfoBanner,
    KeyValueRow,
    MeterRow,
    RingChart,
    SectionHeader,
    label,
)
from fex.gui.workers import CallWorker
from fex.gui.pages.base import ScrollPage

SAMPLE_PERSIAN = (
    "بچه‌ها، من دیگه نمی‌تونم این کار رو انجام بدم. راستش خیلی خسته‌ام و دلم می‌خواد "
    "زودتر برم خونه."
)
_STYLE_COLOUR_TOKENS = {
    "conversational": "accent",
    "neutral": "info",
    "formal": "violet",
}


class _SentenceRow(QWidget):
    def __init__(self, text: str, style: str, confidence: float, influence: float, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 10)
        layout.setSpacing(6)
        sentence = label(text, "fa", wrap=True)
        sentence.setTextFormat(Qt.TextFormat.PlainText)
        sentence.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        sentence.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        layout.addWidget(sentence)
        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(8)
        meta.addWidget(Badge(STYLE_CLASS_LABELS.get(style, style_label(style)), style_kind(style)))
        meta.addWidget(label(f"Confidence {fmt_percent(confidence)}", "caption"))
        meta.addWidget(label(f"Influence {fmt_percent(influence)}", "caption"))
        meta.addStretch(1)
        bar = FexProgressBar(height=5)
        bar.setFixedWidth(92)
        bar.set_value(max(0.0, min(1.0, float(influence or 0.0))))
        meta.addWidget(bar, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(meta)


class StyleAnalyzerPage(ScrollPage):
    page_key = "style"
    title = "Style Analyzer"
    subtitle = "See how conversational, neutral or formal your Persian reads — offline, no model calls"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._worker: CallWorker | None = None
        self._busy = False
        self._result: Any = None
        self._build_ui()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        # Input card.
        input_card = Card()
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)
        header_text = QVBoxLayout()
        header_text.setContentsMargins(0, 0, 0, 0)
        header_text.setSpacing(2)
        header_text.addWidget(label("Persian text", "h3"))
        header_text.addWidget(label("Paste a sentence or paragraph. Mixed styles are handled.", "caption", wrap=True))
        header_row.addLayout(header_text, 1)
        self.count_label = label("0 characters", "caption")
        header_row.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.clear_button = FexButton("Clear", "trash", kind="ghost", size="sm")
        header_row.addWidget(self.clear_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.analyze_button = FexButton("Analyze style", "style", kind="primary", tooltip="Analyze the Persian text (Ctrl+Enter)")
        header_row.addWidget(self.analyze_button, 0, Qt.AlignmentFlag.AlignVCenter)
        input_card.body.addLayout(header_row)
        self.input_edit = FexTextEdit(
            persian=True,
            placeholder="متن فارسی خود را اینجا بنویسید یا بچسبانید…",
            object_name="PersianInput",
            min_height=118,
        )
        input_card.body.addWidget(self.input_edit)
        self.content.addWidget(input_card)

        self.error_banner = InfoBanner("", tone="warning")
        self.error_banner.setVisible(False)
        self.content.addWidget(self.error_banner)

        # Empty state (shown before the first analysis).
        self.empty_card = Card()
        empty = EmptyState(
            "style",
            "See how your Persian reads",
            "Paste Persian text and Fex estimates the share of conversational, neutral and formal cues. "
            "Everything stays on this machine; no network or model call is used.",
        )
        self.sample_button = FexButton("Try an example", "sparkles", kind="soft", size="sm")
        empty.set_action(self.sample_button)
        self.empty_card.add(empty)
        self.content.addWidget(self.empty_card)

        # Results.
        self.results_widget = QWidget()
        results = QVBoxLayout(self.results_widget)
        results.setContentsMargins(0, 0, 0, 0)
        results.setSpacing(16)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(16)

        # Distribution.
        self.distribution_card = Card()
        self.distribution_card.body.addWidget(
            SectionHeader("Style distribution", "How the linguistic cues in this text break down")
        )
        distribution_layout = QHBoxLayout()
        distribution_layout.setContentsMargins(0, 0, 0, 0)
        distribution_layout.setSpacing(18)
        self.ring = RingChart()
        self.ring.setMinimumWidth(220)
        self.ring.setMaximumWidth(300)
        distribution_layout.addWidget(self.ring, 1)
        bars_column = QVBoxLayout()
        bars_column.setContentsMargins(0, 4, 0, 4)
        bars_column.setSpacing(14)
        self.bars: dict[str, MeterRow] = {}
        for key in ("conversational", "neutral", "formal"):
            row = MeterRow(STYLE_CLASS_LABELS.get(key, key), tone=_STYLE_COLOUR_TOKENS[key])
            self.bars[key] = row
            bars_column.addWidget(row)
        bars_column.addStretch(1)
        distribution_layout.addLayout(bars_column, 1)
        self.distribution_card.body.addLayout(distribution_layout)
        top_row.addWidget(self.distribution_card, 3)

        # Summary.
        self.summary_card = Card()
        self.summary_card.body.addWidget(SectionHeader("Result", "Dominant style and confidence"))
        self.dominant_badge = Badge("—", "neutral")
        self.dominant_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.summary_card.body.addWidget(self.dominant_badge, 0, Qt.AlignmentFlag.AlignLeft)
        self.dominant_label = label("—", "h2")
        self.summary_card.body.addWidget(self.dominant_label)
        self.confidence_row = MeterRow("Confidence", tone="accent")
        self.summary_card.body.addWidget(self.confidence_row)
        self.flags_row = QHBoxLayout()
        self.flags_row.setContentsMargins(0, 0, 0, 0)
        self.flags_row.setSpacing(6)
        self.summary_card.body.addLayout(self.flags_row)
        self.flags_badges: list[Badge] = []
        self.sample_row = KeyValueRow("Sentences analysed", "—")
        self.summary_card.body.addWidget(self.sample_row)
        self.method_row = KeyValueRow("Method", "—")
        self.summary_card.body.addWidget(self.method_row)
        self.summary_card.body.addStretch(1)
        top_row.addWidget(self.summary_card, 2)
        results.addLayout(top_row)

        # Expressions + sentences.
        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(16)

        self.expressions_card = Card()
        self.expressions_card.body.addWidget(
            SectionHeader("Detected expressions", "Words and phrases that pushed the classification")
        )
        self.expressions_empty = label("No strong markers were detected in this text.", "small", wrap=True)
        self.expressions_empty.setVisible(False)
        self.expressions_card.body.addWidget(self.expressions_empty)
        self.expressions_table = QTableWidget(0, 4)
        self.expressions_table.setObjectName("ExpressionsTable")
        self.expressions_table.setHorizontalHeaderLabels(["Expression", "Style", "Category", "Hits"])
        self.expressions_table.verticalHeader().setVisible(False)
        self.expressions_table.setShowGrid(False)
        self.expressions_table.setAlternatingRowColors(False)
        self.expressions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.expressions_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.expressions_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.expressions_table.setWordWrap(False)
        header = self.expressions_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setHighlightSections(False)
        self.expressions_table.setMinimumHeight(160)
        self.expressions_table.setMaximumHeight(272)
        self.expressions_card.body.addWidget(self.expressions_table)
        bottom_row.addWidget(self.expressions_card, 1)

        self.sentences_card = Card()
        self.sentences_card.body.addWidget(
            SectionHeader("Influential sentences", "The sentences that contributed most to the result")
        )
        self.sentences_empty = label("Not enough text to rank sentences.", "small", wrap=True)
        self.sentences_empty.setVisible(False)
        self.sentences_card.body.addWidget(self.sentences_empty)
        self.sentences_layout = QVBoxLayout()
        self.sentences_layout.setContentsMargins(0, 0, 0, 0)
        self.sentences_layout.setSpacing(0)
        self.sentences_card.body.addLayout(self.sentences_layout)
        self.more_sentences_label = label("", "caption")
        self.more_sentences_label.setVisible(False)
        self.sentences_card.body.addWidget(self.more_sentences_label)
        self.sentences_card.body.addStretch(1)
        bottom_row.addWidget(self.sentences_card, 1)
        results.addLayout(bottom_row)

        self.note_banner = InfoBanner(
            "Analysis runs entirely offline with local rules. Percentages always add up to 100%.",
            tone="accent",
            icon="shield",
        )
        results.addWidget(self.note_banner)
        self.results_widget.setVisible(False)
        self.content.addWidget(self.results_widget)
        self.content.addStretch(1)

        self.analyze_button.clicked.connect(self.analyze)
        self.clear_button.clicked.connect(self.clear)
        self.sample_button.clicked.connect(self.use_sample)
        self.input_edit.textChanged.connect(self._update_count)

    # ------------------------------------------------------------ interaction
    def _update_count(self) -> None:
        text = self.input_edit.toPlainText()
        self.count_label.setText(f"{len(text):,} characters")

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.analyze_button.set_busy(busy)
        self.analyze_button.setText("Analyzing…" if busy else "Analyze style")
        self.clear_button.setEnabled(not busy)
        if busy:
            self.analyze_button.set_icon("style")

    def set_input(self, text: str) -> None:
        self.input_edit.set_persian_text(text)
        self._update_count()

    def use_sample(self, *_: Any) -> None:
        self.set_input(SAMPLE_PERSIAN)
        self.analyze()

    def clear(self, *_: Any) -> None:
        if self._busy:
            return
        self.input_edit.clear()
        self._result = None
        self.results_widget.setVisible(False)
        self.empty_card.setVisible(True)
        self.error_banner.clear()
        self.input_edit.setFocus()

    def analyze(self, *_: Any) -> None:
        if self._busy:
            return
        text = self.input_edit.toPlainText()
        if not text.strip():
            self.error_banner.show_message("Paste some Persian text to analyze.", tone="warning", icon="warning")
            self.input_edit.setFocus()
            return
        self.error_banner.clear()
        self._set_busy(True)
        self._worker = CallWorker(lambda: adapters.analyze_style_text(self.service, text), parent=self)
        self._worker.succeeded.connect(self._on_result)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        if self._busy:
            self._set_busy(False)
            self._on_failed("Analysis did not complete.")

    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        self.error_banner.show_message(str(message or "Analysis failed."), tone="danger", icon="warning")
        self.notify(str(message or "Analysis failed."), "error")

    def _on_result(self, result: Any) -> None:
        if result is None:
            self._on_failed("The analyzer returned no result.")
            return
        self._result = result
        self._set_busy(False)
        self._render(result)

    # ---------------------------------------------------------------- render
    def _render(self, result: Any) -> None:
        percentages_raw = getattr(result, "percentages", {}) or {}
        percentages: dict[str, float] = {}
        for key in ("conversational", "neutral", "formal"):
            try:
                percentages[key] = max(0.0, float(percentages_raw.get(key, 0.0)))
            except (TypeError, ValueError):
                percentages[key] = 0.0
        total = sum(percentages.values())
        if total > 0:
            percentages = {key: round(value * 100.0 / total, 1) for key, value in percentages.items()}
            residual = round(100.0 - sum(percentages.values()), 1)
            if residual:
                biggest = max(percentages, key=lambda key: percentages[key])
                percentages[biggest] = round(percentages[biggest] + residual, 1)
        self.percentages = percentages
        dominant = str(getattr(result, "dominant", "") or "").strip()
        if dominant not in percentages:
            dominant = max(percentages, key=lambda key: percentages[key]) if total > 0 else "neutral"
        confidence = 0.0
        try:
            confidence = max(0.0, min(1.0, float(getattr(result, "confidence", 0.0) or 0.0)))
        except (TypeError, ValueError):
            confidence = 0.0

        palette = {"conversational": "#22d3ee", "neutral": "#38bdf8", "formal": "#a78bfa"}
        try:
            from fex.gui.themes.state import current_tokens

            tokens = current_tokens()
            palette = {
                "conversational": tokens.accent,
                "neutral": tokens.info,
                "formal": tokens.violet,
            }
        except Exception:
            pass
        segments = [
            (STYLE_CLASS_LABELS.get(key, key.title()), percentages[key], palette[key])
            for key in ("conversational", "neutral", "formal")
        ]
        self.ring.set_segments(
            segments,
            center_title=STYLE_CLASS_LABELS.get(dominant, dominant.title()),
            center_subtitle=f"confidence {confidence * 100:.0f}%",
            animate=True,
        )
        for key, bar in self.bars.items():
            bar.set_value(percentages[key] / 100.0, f"{percentages[key]:.1f}%")

        self.dominant_badge.setText(STYLE_CLASS_LABELS.get(dominant, dominant.title()))
        self.dominant_badge.set_kind(style_kind(dominant))
        self.dominant_label.setText(STYLE_CLASS_LABELS.get(dominant, dominant.title()))
        self.confidence_row.set_value(confidence, f"{confidence * 100:.0f}%")

        # Flags.
        while self.flags_row.count():
            item = self.flags_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.flags_badges.clear()
        flags: list[tuple[str, str]] = []
        if bool(getattr(result, "uncertain", False)):
            flags.append(("Low confidence", "warning"))
        if bool(getattr(result, "mixed", False)):
            flags.append(("Mixed signals", "info"))
        for text, kind in flags:
            badge = Badge(text, kind)
            self.flags_badges.append(badge)
            self.flags_row.addWidget(badge)
        self.flags_row.addStretch(1)
        try:
            sample_size = int(getattr(result, "sample_size", 0) or 0)
        except (TypeError, ValueError):
            sample_size = 0
        self.sample_row.set_value(f"{sample_size:,}" if sample_size else "—")
        self.method_row.set_value(str(getattr(result, "method", "") or "—"))

        # Expressions.
        expressions = list(getattr(result, "detected_expressions", []) or [])
        self.expressions_table.setRowCount(0)
        if expressions:
            self.expressions_table.setVisible(True)
            self.expressions_empty.setVisible(False)
            self.expressions_table.setRowCount(len(expressions))
            for row, expression in enumerate(expressions):
                text = str(getattr(expression, "text", "") or "")
                expression_style = str(getattr(expression, "style", "") or "")
                category = str(getattr(expression, "category", "") or "")
                count = getattr(expression, "count", 1)
                weight = getattr(expression, "weight", 0.0)
                items = [
                    QTableWidgetItem(text),
                    QTableWidgetItem(style_label(expression_style)),
                    QTableWidgetItem(category),
                    QTableWidgetItem(str(count)),
                ]
                items[3].setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                items[0].setToolTip(f"Weight: {float(weight):.2f}" if isinstance(weight, (int, float)) else "")
                for column, item in enumerate(items):
                    self.expressions_table.setItem(row, column, item)
            table_height = min(272, 38 + len(expressions) * 36 + 6)
            self.expressions_table.setFixedHeight(max(120, table_height))
        else:
            self.expressions_table.setVisible(False)
            self.expressions_empty.setVisible(True)

        # Influential sentences.
        while self.sentences_layout.count():
            item = self.sentences_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        sentences = list(getattr(result, "sentences", []) or [])
        try:
            sentences.sort(key=lambda sentence: float(getattr(sentence, "influence", 0.0) or 0.0), reverse=True)
        except Exception:
            pass
        top = sentences[:6]
        if sentences:
            self.sentences_empty.setVisible(False)
        else:
            self.sentences_empty.setVisible(True)
        for index, sentence in enumerate(top):
            style = str(getattr(sentence, "label", "") or "neutral")
            row = _SentenceRow(
                str(getattr(sentence, "text", "") or ""),
                style,
                float(getattr(sentence, "confidence", 0.0) or 0.0),
                float(getattr(sentence, "influence", 0.0) or 0.0),
            )
            self.sentences_layout.addWidget(row)
            if index < len(top) - 1:
                self.sentences_layout.addWidget(HLine())
        remaining = len(sentences) - len(top)
        if remaining > 0:
            self.more_sentences_label.setText(f"+ {remaining} more sentences in this text")
            self.more_sentences_label.setVisible(True)
        else:
            self.more_sentences_label.setVisible(False)

        self.empty_card.setVisible(False)
        self.results_widget.setVisible(True)

    # -------------------------------------------------------------- lifecycle
    def on_show(self) -> None:
        self.refresh_engine_info({})

    def shutdown(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.wait(3000)

    def result(self) -> Any:
        return self._result
