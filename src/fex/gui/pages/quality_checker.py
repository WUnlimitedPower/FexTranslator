"""Quality Checker page: score, status, checks, warnings and suggestions."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import (
    STYLE_DESCRIPTIONS,
    STYLE_LABELS,
    STYLE_PRESETS,
    normalize_style,
)
from fex.gui import adapters
from fex.gui.formatting import quality_kind, quality_status_label, style_label, truncate
from fex.gui.widgets import (
    Badge,
    Card,
    EmptyState,
    FexButton,
    FexComboBox,
    FexTextEdit,
    HLine,
    IconGlyph,
    InfoBanner,
    QualityGauge,
    SectionHeader,
    label,
)
from fex.gui.workers import CallWorker
from fex.gui.pages.base import ScrollPage

CHECK_LABELS = {
    "no_untranslated_english": "No untranslated English",
    "untranslated_english": "No untranslated English",
    "numbers_preserved": "Numbers preserved",
    "missing_numbers": "Numbers preserved",
    "coverage": "Source coverage",
    "sentence_coverage": "Sentence coverage",
    "no_repeated_words": "No repeated words",
    "repeated_word": "No repeated words",
    "punctuation": "Punctuation",
    "placeholders": "Placeholders preserved",
    "tokens": "Placeholders preserved",
    "glossary": "Glossary consistency",
    "terminology": "Glossary consistency",
    "empty_segments": "No empty segments",
}


def _humanise_check(key: str) -> str:
    if key in CHECK_LABELS:
        return CHECK_LABELS[key]
    return str(key).replace("_", " ").strip().capitalize()


class QualityCheckerPage(ScrollPage):
    page_key = "quality"
    title = "Quality Checker"
    subtitle = "Measurable, local checks for coverage, untranslated English, numbers, punctuation and terminology"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._worker: CallWorker | None = None
        self._busy = False
        self._result: Any = None
        self.warning_messages: list[str] = []
        self.suggestion_messages: list[str] = []
        self._build_ui()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        input_card = Card()
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)
        header_text = QVBoxLayout()
        header_text.setContentsMargins(0, 0, 0, 0)
        header_text.setSpacing(2)
        header_text.addWidget(label("Texts to check", "h3"))
        header_text.addWidget(label("English source is optional; the Persian translation is required.", "caption", wrap=True))
        header_row.addLayout(header_text, 1)
        self.style_combo = FexComboBox()
        self.style_combo.setFixedWidth(196)
        self.style_combo.setAccessibleName("Style used for the check")
        header_row.addWidget(self.style_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.clear_button = FexButton("Clear", "trash", kind="ghost", size="sm")
        header_row.addWidget(self.clear_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.check_button = FexButton(
            "Check quality", "shield", kind="primary", tooltip="Run the local quality checks (Ctrl+Enter)"
        )
        header_row.addWidget(self.check_button, 0, Qt.AlignmentFlag.AlignVCenter)
        input_card.body.addLayout(header_row)

        editors_row = QHBoxLayout()
        editors_row.setContentsMargins(0, 0, 0, 0)
        editors_row.setSpacing(14)
        source_column = QVBoxLayout()
        source_column.setContentsMargins(0, 0, 0, 0)
        source_column.setSpacing(6)
        source_head = QHBoxLayout()
        source_head.setContentsMargins(0, 0, 0, 0)
        source_head.setSpacing(8)
        source_head.addWidget(label("English source", "small"))
        source_head.addWidget(Badge("LTR", "neutral"))
        source_head.addStretch(1)
        self.source_counts = label("0 words", "caption")
        source_head.addWidget(self.source_counts)
        source_column.addLayout(source_head)
        self.source_edit = FexTextEdit(
            persian=False,
            placeholder="Optional: paste the English source for a more accurate check…",
            object_name="EnglishInput",
            min_height=138,
        )
        source_column.addWidget(self.source_edit)
        editors_row.addLayout(source_column, 1)

        target_column = QVBoxLayout()
        target_column.setContentsMargins(0, 0, 0, 0)
        target_column.setSpacing(6)
        target_head = QHBoxLayout()
        target_head.setContentsMargins(0, 0, 0, 0)
        target_head.setSpacing(8)
        target_head.addWidget(label("Persian translation", "small"))
        target_head.addWidget(Badge("RTL", "accent"))
        target_head.addStretch(1)
        self.translation_counts = label("0 words", "caption")
        target_head.addWidget(self.translation_counts)
        target_column.addLayout(target_head)
        self.translation_edit = FexTextEdit(
            persian=True,
            placeholder="متن ترجمهٔ فارسی را اینجا بچسبانید…",
            object_name="PersianInput",
            min_height=138,
        )
        target_column.addWidget(self.translation_edit)
        editors_row.addLayout(target_column, 1)
        input_card.body.addLayout(editors_row)
        self.content.addWidget(input_card)

        self.error_banner = InfoBanner("", tone="warning")
        self.error_banner.setVisible(False)
        self.content.addWidget(self.error_banner)

        # Empty state.
        self.empty_card = Card()
        self.empty_state = EmptyState(
            "shield",
            "Check a translation before you ship it",
            "Quality scoring runs locally on measurable signals: source coverage, leftover English, numbers, "
            "punctuation, repeated words and glossary terms. It is a helpful review aid, not a grammar oracle.",
        )
        self.empty_card.add(self.empty_state)
        self.content.addWidget(self.empty_card)

        # Results.
        self.results_widget = QWidget()
        results = QVBoxLayout(self.results_widget)
        results.setContentsMargins(0, 0, 0, 0)
        results.setSpacing(16)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(16)
        self.score_card = Card()
        self.score_card.body.addWidget(SectionHeader("Quality score", "0–100 from local measurable checks"))
        self.gauge = QualityGauge()
        self.gauge.set_result(None)
        self.score_card.body.addWidget(self.gauge)
        self.thresholds_label = label("", "caption", align=Qt.AlignmentFlag.AlignHCenter)
        self.score_card.body.addWidget(self.thresholds_label)
        self.score_card.body.addStretch(1)
        top_row.addWidget(self.score_card, 2)

        self.summary_card = Card()
        self.summary_card.body.addWidget(SectionHeader("Summary", "What the checks found"))
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        status_row.addWidget(label("Status", "small"))
        self.status_badge = Badge("Not checked yet", "neutral")
        status_row.addWidget(self.status_badge)
        status_row.addStretch(1)
        self.summary_card.body.addLayout(status_row)
        self.summary_label = label("Run a check to see the summary.", "body", wrap=True)
        self.summary_card.body.addWidget(self.summary_label)
        self.summary_card.body.addWidget(HLine())
        self.summary_card.body.addWidget(label("Measurable checks", "small"))
        self.checks_widget = QWidget()
        self.checks_layout = QVBoxLayout(self.checks_widget)
        self.checks_layout.setContentsMargins(0, 0, 0, 0)
        self.checks_layout.setSpacing(6)
        self.summary_card.body.addWidget(self.checks_widget)
        self.summary_card.body.addStretch(1)
        top_row.addWidget(self.summary_card, 3)
        results.addLayout(top_row)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(16)
        self.warnings_card = Card()
        self.warnings_card.body.addWidget(SectionHeader("Warnings", "Issues that lower the score"))
        self.warnings_empty = label("No warnings — nothing concerning was found.", "small", wrap=True)
        self.warnings_card.body.addWidget(self.warnings_empty)
        self.warnings_layout = QVBoxLayout()
        self.warnings_layout.setContentsMargins(0, 0, 0, 0)
        self.warnings_layout.setSpacing(8)
        self.warnings_card.body.addLayout(self.warnings_layout)
        self.warnings_card.body.addStretch(1)
        bottom_row.addWidget(self.warnings_card, 1)

        self.suggestions_card = Card()
        self.suggestions_card.body.addWidget(SectionHeader("Suggestions", "What to review or fix"))
        self.suggestions_empty = label("No suggestions — the measurable checks passed.", "small", wrap=True)
        self.suggestions_card.body.addWidget(self.suggestions_empty)
        self.suggestions_layout = QVBoxLayout()
        self.suggestions_layout.setContentsMargins(0, 0, 0, 0)
        self.suggestions_layout.setSpacing(8)
        self.suggestions_card.body.addLayout(self.suggestions_layout)
        self.suggestions_card.body.addStretch(1)
        bottom_row.addWidget(self.suggestions_card, 1)
        results.addLayout(bottom_row)

        self.method_banner = InfoBanner("", tone="accent", icon="info")
        results.addWidget(self.method_banner)
        self.results_widget.setVisible(False)
        self.content.addWidget(self.results_widget)
        self.content.addStretch(1)

        # Signals.
        self.check_button.clicked.connect(self.run_check)
        self.clear_button.clicked.connect(self.clear)
        self.source_edit.textChanged.connect(self._update_counts)
        self.translation_edit.textChanged.connect(self._update_counts)
        self.style_combo.currentIndexChanged.connect(self._refresh_style_hint)
        self._load_styles()

    def _load_styles(self) -> None:
        default = normalize_style(adapters.setting(self.service, "translation.default_style", "natural"))
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        for style in STYLE_PRESETS:
            self.style_combo.addItem(STYLE_LABELS.get(style, style), style)
        index = self.style_combo.findData(default)
        self.style_combo.setCurrentIndex(index if index >= 0 else 0)
        self.style_combo.blockSignals(False)
        self._refresh_style_hint()

    def _refresh_style_hint(self, *_: Any) -> None:
        style = self.style()
        self.style_combo.setToolTip(STYLE_DESCRIPTIONS.get(style, "Style used for the checks"))

    def style(self) -> str:
        data = self.style_combo.currentData()
        return normalize_style(str(data)) if data else "natural"

    def _update_counts(self, *_: Any) -> None:
        from fex.gui.formatting import count_words, fmt_int

        self.source_counts.setText(f"{fmt_int(count_words(self.source_edit.toPlainText()))} words")
        self.translation_counts.setText(f"{fmt_int(count_words(self.translation_edit.toPlainText()))} words")

    # ------------------------------------------------------------ public API
    def set_inputs(self, source: str, translation: str, style: str | None = None, *, run: bool = False) -> None:
        self.source_edit.setPlainText(str(source or ""))
        self.translation_edit.set_persian_text(str(translation or ""))
        if style:
            index = self.style_combo.findData(normalize_style(style))
            if index >= 0:
                self.style_combo.setCurrentIndex(index)
        self._update_counts()
        self.error_banner.clear()
        if run:
            self.run_check()
        else:
            self.clear_button.setEnabled(True)

    def clear(self, *_: Any) -> None:
        if self._busy:
            return
        self.source_edit.clear()
        self.translation_edit.clear()
        self._result = None
        self.results_widget.setVisible(False)
        self.empty_card.setVisible(True)
        self.error_banner.clear()
        self._update_counts()

    def result(self) -> Any:
        return self._result

    # --------------------------------------------------------------- checking
    def run_check(self, *_: Any) -> bool:
        if self._busy:
            return False
        translation = self.translation_edit.toPlainText()
        if not translation.strip():
            self.error_banner.show_message("Paste a Persian translation to check.", tone="warning", icon="warning")
            self.translation_edit.setFocus()
            return False
        source = self.source_edit.toPlainText()
        style = self.style()
        self.error_banner.clear()
        self._set_busy(True)
        self._worker = CallWorker(
            lambda: adapters.check_quality_text(self.service, source, translation, style=style),
            parent=self,
        )
        self._worker.succeeded.connect(self._on_result)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()
        return True

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.check_button.set_busy(busy)
        self.check_button.setText("Checking…" if busy else "Check quality")
        self.clear_button.setEnabled(not busy)

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        if self._busy:
            self._set_busy(False)
            self._on_failed("The quality check did not complete.")

    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        self.error_banner.show_message(str(message or "Quality check failed."), tone="danger", icon="warning")
        self.notify(str(message or "Quality check failed."), "error")

    def _on_result(self, result: Any) -> None:
        if result is None:
            self._on_failed("The quality checker returned no result.")
            return
        self._result = result
        self._set_busy(False)
        self._render(result)

    # ---------------------------------------------------------------- render
    def _render(self, result: Any) -> None:
        try:
            score = float(getattr(result, "score", 0.0) or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        status = str(getattr(result, "status", "") or "")
        try:
            accept = float(getattr(result, "threshold_accept", adapters.setting(self.service, "quality.accept_threshold", 80.0)))
            review = float(getattr(result, "threshold_review", adapters.setting(self.service, "quality.review_threshold", 60.0)))
        except (TypeError, ValueError):
            accept, review = 80.0, 60.0
        self.gauge.set_result(score, status, accept=accept, review=review, animate=True)
        self.thresholds_label.setText(f"Accept ≥ {accept:.0f}  ·  Review ≥ {review:.0f}")
        self.status_badge.setText(quality_status_label(status))
        self.status_badge.set_kind(quality_kind(status))
        summary = str(getattr(result, "summary", "") or "").strip()
        self.summary_label.setText(summary or "The checks completed.")

        # Checks list.
        while self.checks_layout.count():
            item = self.checks_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        checks = getattr(result, "checks", {}) or {}
        if isinstance(checks, dict) and checks:
            for key, passed in checks.items():
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.setSpacing(8)
                ok = bool(passed)
                row_layout.addWidget(IconGlyph("check" if ok else "warning", "success" if ok else "warning", 15))
                row_layout.addWidget(label(_humanise_check(str(key)), "small"), 1)
                row_layout.addWidget(
                    Badge("Passed" if ok else "Review", "success" if ok else "warning")
                )
                self.checks_layout.addWidget(row)
        else:
            self.checks_layout.addWidget(label("No individual checks were reported.", "small"))

        # Findings.
        while self.warnings_layout.count():
            item = self.warnings_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        while self.suggestions_layout.count():
            item = self.suggestions_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.warning_messages = []
        self.suggestion_messages = []
        issues = list(getattr(result, "issues", []) or [])
        warning_items = [issue for issue in issues if str(getattr(issue, "severity", "warning")) in {"critical", "warning"}]
        suggestion_items = [issue for issue in issues if str(getattr(issue, "suggestion", "") or "").strip()]
        for issue in warning_items:
            message = str(getattr(issue, "message", "") or "").strip()
            if not message:
                continue
            self.warning_messages.append(message)
            self.warnings_layout.addWidget(self._finding_row(message, str(getattr(issue, "severity", "warning"))))
        for issue in suggestion_items:
            suggestion = str(getattr(issue, "suggestion", "") or "").strip()
            if not suggestion:
                continue
            severity = str(getattr(issue, "severity", "info"))
            if suggestion in self.suggestion_messages:
                continue
            self.suggestion_messages.append(suggestion)
            self.suggestions_layout.addWidget(self._finding_row(suggestion, severity))
        self.warnings_empty.setVisible(not self.warning_messages)
        self.suggestions_empty.setVisible(not self.suggestion_messages)

        method = str(getattr(result, "method", "") or "").strip()
        note = (
            "Quality is assessed with local measurable heuristics"
            + (f" ({method})" if method else "")
            + ". It can miss nuance and is not a grammar oracle — use it as a review aid."
        )
        self.method_banner.show_message(note, tone="accent", icon="info")

        self.empty_card.setVisible(False)
        self.results_widget.setVisible(True)

    def _finding_row(self, text: str, severity: str) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        tone = "danger" if severity == "critical" else "warning" if severity == "warning" else "info"
        icon = "warning" if severity in {"critical", "warning"} else "info"
        layout.addWidget(IconGlyph(icon, tone, 15), 0, Qt.AlignmentFlag.AlignTop)
        text_label = label(text, "body", wrap=True)
        layout.addWidget(text_label, 1)
        return row

    # -------------------------------------------------------------- lifecycle
    def shutdown(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.wait(3000)
