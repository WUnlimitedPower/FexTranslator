"""Translator page: English (LTR) → Persian (RTL) with a threaded worker."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import STYLE_DESCRIPTIONS, STYLE_LABELS, STYLE_PRESETS, normalize_style
from fex.gui import adapters
from fex.gui.formatting import (
    count_chars,
    count_words,
    fmt_duration,
    fmt_int,
    quality_kind,
    quality_status_label,
    style_label,
    truncate,
)
from fex.gui.themes.state import current_font_sizes
from fex.gui.widgets import (
    Badge,
    Card,
    EngineChip,
    FexButton,
    FexComboBox,
    FexProgressBar,
    FexTextEdit,
    InfoBanner,
    label,
)
from fex.gui.workers import TranslationWorker
from fex.gui.pages.base import BasePage

_LTR_BADGE = "LTR"
_RTL_BADGE = "RTL"


class TranslatorPage(BasePage):
    page_key = "translator"
    title = "Translator"
    subtitle = "English → Persian · private, offline, on your own machine"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._worker: TranslationWorker | None = None
        self._translating = False
        self._last_result: Any = None
        self._last_source = ""
        self._last_style = "natural"
        self._setting_target = False
        self._started_at = 0.0
        self._touched_target = False
        self._last_dir: Path | None = None
        self._shortcuts: list[QShortcut] = []

        self._build_ui()
        self._wire()
        self._load_default_style()
        self._update_counts()
        self.refresh_engine_status()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)

        # Toolbar: style selector + description + engine chip.
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(10)
        toolbar.addWidget(label("Style", "small"))
        self.style_combo = FexComboBox()
        self.style_combo.setFixedWidth(246)
        self.style_combo.setToolTip("Choose how conversational or formal the Persian should sound.")
        self.style_combo.setAccessibleName("Translation style")
        toolbar.addWidget(self.style_combo)
        self.style_hint = label("", "caption")
        self.style_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.style_hint.setMinimumWidth(0)
        toolbar.addWidget(self.style_hint, 1)
        self.engine_chip = EngineChip()
        toolbar.addWidget(self.engine_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(toolbar)

        # Editors.
        editors = QHBoxLayout()
        editors.setContentsMargins(0, 0, 0, 0)
        editors.setSpacing(16)

        self.source_card = Card(tone="flat")
        self.source_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.source_card.setMinimumWidth(280)
        source_header = QHBoxLayout()
        source_header.setContentsMargins(0, 0, 0, 0)
        source_header.setSpacing(8)
        source_header.addWidget(label("English source", "h3"))
        source_header.addWidget(Badge(_LTR_BADGE, "neutral"))
        source_header.addStretch(1)
        self.open_button = FexButton("Open", "folder", kind="ghost", size="sm", tooltip="Open a text or document file")
        self.paste_button = FexButton("Paste", "paste", kind="ghost", size="sm", tooltip="Paste from the clipboard")
        source_header.addWidget(self.open_button)
        source_header.addWidget(self.paste_button)
        self.source_card.body.addLayout(source_header)
        self.source_edit = FexTextEdit(
            persian=False,
            placeholder="Type or paste English text here…",
            object_name="EnglishEditor",
            min_height=190,
        )
        self.source_card.add(self.source_edit, 1)
        self.source_counts_label = label("", "caption")
        self.source_card.add(self.source_counts_label)
        editors.addWidget(self.source_card, 1)

        self.target_card = Card(tone="flat")
        self.target_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.target_card.setMinimumWidth(280)
        target_header = QHBoxLayout()
        target_header.setContentsMargins(0, 0, 0, 0)
        target_header.setSpacing(8)
        target_header.addWidget(label("Persian translation", "h3"))
        target_header.addWidget(Badge(_RTL_BADGE, "accent"))
        target_header.addStretch(1)
        self.copy_button = FexButton("Copy", "copy", kind="ghost", size="sm", tooltip="Copy the Persian translation")
        self.clear_button = FexButton("Clear", "trash", kind="ghost", size="sm", tooltip="Clear both editors")
        target_header.addWidget(self.copy_button)
        target_header.addWidget(self.clear_button)
        self.target_card.body.addLayout(target_header)
        self.target_edit = FexTextEdit(
            persian=True,
            placeholder="ترجمهٔ فارسی اینجا نمایش داده می‌شود…",
            object_name="PersianEditor",
            min_height=190,
        )
        self.target_edit.setToolTip("Persian (RTL). You can edit the translation before copying or exporting.")
        self.target_card.add(self.target_edit, 1)
        self.target_counts_label = label("", "caption")
        self.target_card.add(self.target_counts_label)
        editors.addWidget(self.target_card, 1)
        outer.addLayout(editors, 1)

        # Primary actions + quality + elapsed.
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(9)
        self.translate_button = FexButton("Translate", "translate", kind="primary", size="lg", tooltip="Translate English to Persian (Ctrl+Enter)")
        self.translate_button.setMinimumWidth(150)
        actions.addWidget(self.translate_button)
        self.quality_details_button = FexButton("Quality details", "shield", kind="soft", size="md", tooltip="Open this result in the Quality Checker")
        self.quality_details_button.setVisible(False)
        actions.addWidget(self.quality_details_button)
        self.export_button = FexButton("Export", "download", kind="secondary", tooltip="Export the translation as a text file")
        actions.addWidget(self.export_button)
        actions.addStretch(1)
        self.quality_badge = Badge("Not checked yet", "neutral")
        self.quality_badge.setToolTip("Quality score appears after a translation.")
        actions.addWidget(self.quality_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.elapsed_label = label("Elapsed —", "caption")
        self.elapsed_label.setMinimumWidth(122)
        self.elapsed_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        actions.addWidget(self.elapsed_label)
        outer.addLayout(actions)

        self.error_banner = InfoBanner("", tone="danger")
        self.error_banner.setVisible(False)
        outer.addWidget(self.error_banner)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(10)
        self.progress_bar = FexProgressBar()
        self.progress_bar.reset()
        progress_row.addWidget(self.progress_bar, 1)
        self.stage_label = label("", "caption")
        self.stage_label.setMinimumWidth(160)
        self.stage_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.stage_label.setVisible(False)
        progress_row.addWidget(self.stage_label)
        outer.addLayout(progress_row)

        self._timer = QTimer(self)
        self._timer.setInterval(80)

    def _wire(self) -> None:
        self.source_edit.textChanged.connect(self._update_counts)
        self.target_edit.textChanged.connect(self._on_target_changed)
        self.style_combo.currentIndexChanged.connect(self._on_style_changed)
        self.translate_button.clicked.connect(self._start_translation)
        self.copy_button.clicked.connect(self.copy_translation)
        self.paste_button.clicked.connect(self.paste_source)
        self.clear_button.clicked.connect(self.clear_all)
        self.export_button.clicked.connect(self.export_dialog)
        self.open_button.clicked.connect(self.open_file_dialog)
        self.quality_details_button.clicked.connect(self._open_quality_details)
        self._timer.timeout.connect(self._tick_elapsed)
        for sequence in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._start_translation)
            self._shortcuts.append(shortcut)

    # ------------------------------------------------------------ public API
    @property
    def is_translating(self) -> bool:
        return self._translating

    def source_text(self) -> str:
        return self.source_edit.toPlainText()

    def translation_text(self) -> str:
        return self.target_edit.toPlainText()

    def set_source_text(self, text: str) -> None:
        self.source_edit.setPlainText(str(text or ""))
        self._update_counts()

    def set_style(self, style: str) -> None:
        canonical = normalize_style(style)
        index = self.style_combo.findData(canonical)
        if index >= 0:
            self.style_combo.setCurrentIndex(index)

    def current_style(self) -> str:
        data = self.style_combo.currentData()
        return normalize_style(str(data)) if data else "natural"

    def last_result(self) -> Any:
        return self._last_result

    # -------------------------------------------------------------- settings
    def _load_default_style(self) -> None:
        default = adapters.setting(self.service, "translation.default_style", "natural")
        default = normalize_style(default)
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        for style in STYLE_PRESETS:
            self.style_combo.addItem(STYLE_LABELS.get(style, style), style)
        index = self.style_combo.findData(default)
        self.style_combo.setCurrentIndex(index if index >= 0 else 0)
        self.style_combo.blockSignals(False)
        self._on_style_changed()

    def _on_style_changed(self, *_: Any) -> None:
        style = self.current_style()
        description = STYLE_DESCRIPTIONS.get(style, "")
        self.style_hint.setText(description)
        self.style_hint.setToolTip(description)
        self.style_combo.setToolTip(f"{STYLE_LABELS.get(style, style)} — {description}")

    # -------------------------------------------------------------- engine
    def refresh_engine_status(self) -> None:
        try:
            info = adapters.engine_dict(self.service)
        except Exception:
            info = {}
        self.engine_chip.set_info(info)

    def refresh_engine_info(self, info: dict[str, Any]) -> None:
        self.engine_chip.set_info(info)

    def set_engine_info(self, info: dict[str, Any]) -> None:
        self.engine_chip.set_info(info)

    # ---------------------------------------------------------------- counts
    def _update_counts(self, *_: Any) -> None:
        source = self.source_edit.toPlainText()
        target = self.target_edit.toPlainText()
        self.source_counts_label.setText(
            f"{fmt_int(count_words(source))} words · {fmt_int(count_chars(source))} characters"
        )
        self.target_counts_label.setText(
            f"{fmt_int(count_words(target))} words · {fmt_int(count_chars(target))} characters"
        )

    def _on_target_changed(self) -> None:
        self._update_counts()
        if self._setting_target or self._translating:
            return
        if self._last_result is not None:
            self._touched_target = True
            self.quality_badge.setText("Edited · re-check")
            self.quality_badge.set_kind("warning")
            self.quality_badge.setToolTip(
                "The Persian text was edited after translation. Open Quality details to re-evaluate it."
            )
            if self.translation_text().strip():
                self.quality_details_button.setVisible(True)

    # ------------------------------------------------------------------ busy
    def _set_busy(self, busy: bool) -> None:
        self._translating = bool(busy)
        self.translate_button.set_busy(busy)
        self.translate_button.setText("Translating…" if busy else "Translate")
        self.clear_button.setEnabled(not busy)
        self.export_button.setEnabled(not busy and bool(self.translation_text().strip()))
        if busy:
            self._started_at = time.perf_counter()
            self.elapsed_label.setText("Elapsed 0.0 s")
            self._timer.start()

    def _finish_busy(self) -> None:
        self._timer.stop()
        self._set_busy(False)

    # --------------------------------------------------------------- actions
    def _start_translation(self, *_: Any) -> None:
        if self._translating:
            return
        text = self.source_edit.toPlainText()
        if not text.strip():
            self._show_error("Enter English text to translate.", tone="warning", toast_kind=None)
            self.source_edit.setFocus()
            return
        self.error_banner.clear()
        self._last_result = None
        self._touched_target = False
        self.quality_details_button.setVisible(False)
        self.quality_badge.setText("Translating…")
        self.quality_badge.set_kind("neutral")
        self.quality_badge.setToolTip("Waiting for the quality check to finish.")
        style = self.current_style()
        self._last_source = text
        self._last_style = style

        self.progress_bar.reset()
        self.progress_bar.set_indeterminate(True)
        self.stage_label.setText("Starting…")
        self.stage_label.setVisible(True)
        self._set_busy(True)
        self._set_target_text("", user=False)

        self._worker = TranslationWorker(self.service, text, style, parent=self)
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(self._on_success)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _on_progress(self, event: Any) -> None:
        if self._worker is None:
            return
        if isinstance(event, dict):
            stage = str(event.get("stage") or "")
            message = str(event.get("message") or "")
            current = event.get("current", 0) or 0
            total = event.get("total", 0) or 0
            fraction = event.get("fraction")
            done = bool(event.get("done"))
        else:
            stage = str(getattr(event, "stage", "") or "")
            message = str(getattr(event, "message", "") or "")
            current = getattr(event, "current", 0) or 0
            total = getattr(event, "total", 0) or 0
            fraction = getattr(event, "fraction", None)
            done = bool(getattr(event, "done", False))
        try:
            if fraction is None:
                fraction = (float(current) / float(total)) if total else 0.0
            fraction = max(0.0, min(1.0, float(fraction)))
        except (TypeError, ValueError, ZeroDivisionError):
            fraction = 0.0
        self.progress_bar.set_indeterminate(False)
        self.progress_bar.set_value(1.0 if done else fraction)
        self.stage_label.setText(message or stage or "Working…")
        self.stage_label.setVisible(True)

    def _on_success(self, result: Any) -> None:
        self._last_result = result
        self._touched_target = False
        translated = str(getattr(result, "translation", "") or getattr(result, "text", "") or "")
        self._set_target_text(translated, user=False)
        self._update_counts()
        # Quality indicator.
        quality = getattr(result, "quality", None)
        if quality is not None:
            score = getattr(quality, "score", None)
            status = str(getattr(quality, "status", "") or "")
            label_text = quality_status_label(status)
            if score is not None:
                label_text = f"{label_text} · {float(score):.0f}/100"
            self.quality_badge.setText(label_text)
            self.quality_badge.set_kind(quality_kind(status))
            summary = str(getattr(quality, "summary", "") or "")
            issues = getattr(quality, "issues", []) or []
            tooltip = summary or "Quality score from the local checker."
            if issues:
                tooltip += "\n" + "\n".join(
                    f"• {getattr(issue, 'message', str(issue))}" for issue in issues[:4]
                )
            self.quality_badge.setToolTip(tooltip)
            self.quality_details_button.setVisible(True)
        else:
            self.quality_badge.setText("Not evaluated")
            self.quality_badge.set_kind("neutral")
            self.quality_badge.setToolTip("Quality checking is disabled in Settings.")
            self.quality_details_button.setVisible(False)

        # Fragment: duration and progress.
        duration = getattr(result, "duration_ms", None)
        if duration:
            self.elapsed_label.setText(f"Elapsed {fmt_duration(duration)}")
        else:
            self.elapsed_label.setText(f"Elapsed {time.perf_counter() - self._started_at:.2f} s")
        self.stage_label.setText("Loaded from cache" if getattr(result, "cache_hit", False) else "Translation complete")
        self.stage_label.setVisible(True)
        self.progress_bar.set_value(1.0)
        self.progress_bar.set_indeterminate(False)
        warnings = list(getattr(result, "warnings", []) or [])
        if warnings:
            self.error_banner.show_message(
                " ".join(truncate(w, 180) for w in warnings[:3]), tone="warning", icon="warning"
            )
        else:
            self.error_banner.clear()
        self._finish_busy()
        self.export_button.setEnabled(bool(translated.strip()))
        self.target_edit.setFocus()

    def _on_failed(self, message: str) -> None:
        self._last_result = None
        self._finish_busy()
        self.progress_bar.set_indeterminate(False)
        self.progress_bar.set_value(0.0)
        self.stage_label.setText("Translation failed")
        self.stage_label.setVisible(True)
        self.quality_badge.setText("Not checked yet")
        self.quality_badge.set_kind("neutral")
        self.quality_details_button.setVisible(False)
        self.export_button.setEnabled(bool(self.translation_text().strip()))
        self._show_error(str(message or "Translation failed."), tone="danger", toast_kind="error")

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        if self._translating:
            self._finish_busy()
            self._show_error("Translation did not complete.", tone="danger", toast_kind="error")

    def _tick_elapsed(self) -> None:
        if self._translating:
            self.elapsed_label.setText(f"Elapsed {time.perf_counter() - self._started_at:.1f} s")

    def _set_target_text(self, text: str, *, user: bool = False) -> None:
        self._setting_target = True
        try:
            if self.target_edit.toPlainText() != text:
                self.target_edit.set_persian_text(text)
            self.export_button.setEnabled(bool(self.translation_text().strip()) and not self._translating)
        finally:
            self._setting_target = False
        self._update_counts()
        if not user:
            self._touched_target = False

    def _clear_result_state(self) -> None:
        self._last_result = None
        self._touched_target = False
        self._set_target_text("", user=True)
        self.quality_badge.setText("Not checked yet")
        self.quality_badge.set_kind("neutral")
        self.quality_badge.setToolTip("Quality score appears after a translation.")
        self.quality_details_button.setVisible(False)
        self.progress_bar.reset()
        self.progress_bar.set_indeterminate(False)
        self.stage_label.setVisible(False)
        self.elapsed_label.setText("Elapsed —")
        self.error_banner.clear()
        self.export_button.setEnabled(False)

    def copy_translation(self, *_: Any) -> bool:
        text = self.translation_text()
        if not text.strip():
            self._show_error("Nothing to copy yet — translate something first.", tone="warning", toast_kind="warning")
            return False
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.notify("Translation copied to the clipboard.", "success")
        return True

    def paste_source(self, *_: Any) -> bool:
        clipboard = QApplication.clipboard()
        text = clipboard.text() if clipboard is not None else ""
        if not text:
            self._show_error("The clipboard is empty.", tone="warning", toast_kind="warning")
            return False
        if self.source_edit.textCursor().hasSelection():
            self.source_edit.textCursor().insertText(text)
        elif not self.source_edit.toPlainText().strip():
            self.source_edit.setPlainText(text)
        else:
            cursor = self.source_edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            if cursor.position() > 0 and not self.source_edit.toPlainText().endswith(("\n", " ")):
                cursor.insertText("\n")
            cursor.insertText(text)
        self.source_edit.setFocus()
        self._update_counts()
        self.error_banner.clear()
        return True

    def clear_all(self, *_: Any) -> None:
        if self._translating:
            return
        self.source_edit.clear()
        self._clear_result_state()
        self.source_edit.setFocus()
        self._update_counts()

    def _show_error(self, message: str, *, tone: str = "danger", toast_kind: str | None = "error") -> None:
        self.error_banner.show_message(str(message), tone=tone, icon="warning")
        if toast_kind:
            self.notify(str(message), toast_kind)

    # ----------------------------------------------------------------- files
    def _start_dir(self, *, export: bool = False) -> Path:
        if self._last_dir is not None and self._last_dir.is_dir():
            return self._last_dir
        if export:
            try:
                exports = Path(self.service.paths.exports_dir)
                if exports.is_dir():
                    return exports
                exports.mkdir(parents=True, exist_ok=True)
                return exports
            except Exception:
                pass
        try:
            home = Path.home()
            if home.is_dir():
                return home
        except Exception:
            pass
        return Path.cwd()

    def open_file_dialog(self, *_: Any) -> None:
        extensions = adapters.supported_document_extensions()
        patterns = " ".join(f"*.{ext}" for ext in extensions if ext)
        filters = []
        if patterns:
            filters.append(f"Supported files ({patterns})")
        filters.append("Text files (*.txt *.md *.markdown)")
        filters.append("All files (*)")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open text or document",
            str(self._start_dir()),
            ";;".join(filters),
        )
        if path:
            self._last_dir = Path(path).expanduser().parent
            self.load_file(path)

    def load_file(self, path: str | Path) -> bool:
        target = Path(path).expanduser()
        try:
            text = adapters.load_input_text(target)
        except Exception as exc:
            self._show_error(f"Could not open {target.name}: {truncate(exc, 220)}", tone="danger")
            return False
        if not text.strip():
            self._show_error(f"{target.name} contains no text to translate.", tone="warning")
            return False
        self.source_edit.setPlainText(text)
        self._clear_result_state()
        self._update_counts()
        self.error_banner.clear()
        self.notify(f"Loaded {target.name}.", "success")
        self.source_edit.setFocus()
        return True

    def export_to(self, path: str | Path) -> bool:
        text = self.translation_text()
        if not text.strip():
            self._show_error("There is no translation to export yet.", tone="warning", toast_kind="warning")
            return False
        target = Path(path).expanduser()
        if not target.suffix:
            target = target.with_suffix(".txt")
        try:
            adapters.write_text_file(target, text)
        except Exception as exc:
            self._show_error(f"Could not export: {truncate(exc, 220)}", tone="danger")
            return False
        self.notify(f"Translation exported to {target.name}.", "success")
        return True

    def export_dialog(self, *_: Any) -> None:
        if not self.translation_text().strip():
            self._show_error("There is no translation to export yet.", tone="warning", toast_kind="warning")
            return
        default = self._start_dir(export=True) / "translation.txt"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export translation",
            str(default),
            "Text file (*.txt);;All files (*)",
        )
        if path:
            self._last_dir = Path(path).expanduser().parent
            self.export_to(path)

    # --------------------------------------------------------------- quality
    def _open_quality_details(self, *_: Any) -> None:
        source = self._last_source or self.source_edit.toPlainText()
        translation = self.translation_text()
        if not translation.strip():
            self._show_error("Translate something before opening the quality details.", tone="warning", toast_kind="warning")
            return
        handler = getattr(self.host, "open_quality_checker", None)
        if callable(handler):
            handler(source, translation, self.current_style())
            return
        self.navigate("quality")
        page = getattr(self.host, "quality_page", None)
        if page is not None and hasattr(page, "set_inputs"):
            try:
                page.set_inputs(source, translation, self.current_style())
            except Exception:
                pass

    # ------------------------------------------------------------- lifecycle
    def shutdown(self) -> None:
        self._timer.stop()
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.wait(3000)
