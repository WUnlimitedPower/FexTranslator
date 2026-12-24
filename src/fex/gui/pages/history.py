"""History page: local records, detail view, deletion and retention."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import QUALITY_STATUS_LABELS
from fex.core.settings_schema import RETENTION_LABELS, RETENTION_OPTIONS
from fex.gui import adapters
from fex.gui.dialogs import ConfirmDialog
from fex.gui.formatting import (
    fmt_datetime,
    fmt_duration,
    fmt_int,
    fmt_relative_time,
    one_line,
    quality_kind,
    quality_status_label,
    style_kind,
    style_label,
    truncate,
)
from fex.gui.widgets import (
    Badge,
    Card,
    EmptyState,
    FexButton,
    FexComboBox,
    FexTextEdit,
    InfoBanner,
    SearchField,
    SectionHeader,
    label,
)
from fex.gui.pages.base import ScrollPage

_COLUMNS = ["English source", "Persian translation", "Style", "Quality", "When"]


class HistoryPage(ScrollPage):
    page_key = "history"
    title = "History"
    subtitle = "Recent translations, stored only on this machine — nothing is uploaded anywhere"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._entries: list[dict[str, Any]] = []
        self._selected_id: Any = None
        self._build_ui()
        self.reload()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(8)
        self.search_field = SearchField("Search source, translation or engine…")
        self.search_field.setMaximumWidth(360)
        self.search_field.setMinimumWidth(210)
        toolbar.addWidget(self.search_field, 1)
        toolbar.addWidget(label("Retention", "small"))
        self.retention_combo = FexComboBox()
        self.retention_combo.setFixedWidth(182)
        self.retention_combo.setToolTip("How many recent translations to keep. Changes apply immediately.")
        self.retention_combo.setAccessibleName("History retention")
        for value in RETENTION_OPTIONS:
            self.retention_combo.addItem(RETENTION_LABELS.get(value, str(value)), value)
        toolbar.addWidget(self.retention_combo)
        self.count_label = label("", "caption")
        toolbar.addWidget(self.count_label)
        toolbar.addStretch(1)
        self.clear_button = FexButton("Clear all", "trash", kind="danger", tooltip="Delete every history record")
        toolbar.addWidget(self.clear_button)
        self.content.addLayout(toolbar)

        self.disabled_banner = InfoBanner(
            "History is turned off. New translations will not be stored; statistics still work without history.",
            tone="warning",
            icon="warning",
        )
        self.disabled_banner.setVisible(False)
        self.content.addWidget(self.disabled_banner)

        self.error_banner = InfoBanner("", tone="danger")
        self.error_banner.setVisible(False)
        self.content.addWidget(self.error_banner)

        # List.
        self.list_card = Card(margins=(10, 10, 10, 10), spacing=4)
        self.stack = QStackedWidget()
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setObjectName("HistoryTable")
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in (2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.stack.addWidget(self.table)
        self.empty_state = EmptyState(
            "history",
            "No history yet",
            "Completed translations appear here up to the retention limit. You can delete individual records or clear everything at any time.",
        )
        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_layout.addWidget(self.empty_state)
        self.stack.addWidget(empty_page)
        self.list_card.add(self.stack)
        self.content.addWidget(self.list_card)

        # Detail.
        self.detail_card = Card()
        self.detail_card.body.addWidget(SectionHeader("Record details", "Select a row to read the full source and translation"))
        self.detail_placeholder = label(
            "Select a record above to see its full text and metadata.",
            "small",
            wrap=True,
        )
        self.detail_card.body.addWidget(self.detail_placeholder)
        self.detail_body = QWidget()
        detail_layout = QVBoxLayout(self.detail_body)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(10)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(8)
        self.style_badge = Badge("—", "neutral")
        self.quality_badge = Badge("—", "neutral")
        meta_row.addWidget(self.style_badge)
        meta_row.addWidget(self.quality_badge)
        self.meta_label = label("", "caption")
        meta_row.addWidget(self.meta_label, 1)
        detail_layout.addLayout(meta_row)

        texts_row = QHBoxLayout()
        texts_row.setContentsMargins(0, 0, 0, 0)
        texts_row.setSpacing(14)
        source_column = QVBoxLayout()
        source_column.setContentsMargins(0, 0, 0, 0)
        source_column.setSpacing(5)
        source_head = QHBoxLayout()
        source_head.setContentsMargins(0, 0, 0, 0)
        source_head.addWidget(label("English source", "small"), 1)
        self.copy_source_button = FexButton("Copy", "copy", kind="ghost", size="sm", tooltip="Copy the English source")
        source_head.addWidget(self.copy_source_button)
        source_column.addLayout(source_head)
        self.source_view = FexTextEdit(
            persian=False,
            placeholder="",
            object_name="ReadOnlyText",
            min_height=112,
        )
        self.source_view.setReadOnly(True)
        self.source_view.setTabChangesFocus(True)
        source_column.addWidget(self.source_view)
        texts_row.addLayout(source_column, 1)

        target_column = QVBoxLayout()
        target_column.setContentsMargins(0, 0, 0, 0)
        target_column.setSpacing(5)
        target_head = QHBoxLayout()
        target_head.setContentsMargins(0, 0, 0, 0)
        target_head.addWidget(label("Persian translation", "small"), 1)
        self.copy_translation_button = FexButton("Copy", "copy", kind="ghost", size="sm", tooltip="Copy the Persian translation")
        target_head.addWidget(self.copy_translation_button)
        target_column.addLayout(target_head)
        self.translation_view = FexTextEdit(
            persian=True,
            placeholder="",
            object_name="ReadOnlyText",
            min_height=112,
        )
        self.translation_view.setReadOnly(True)
        self.translation_view.setTabChangesFocus(True)
        target_column.addWidget(self.translation_view)
        texts_row.addLayout(target_column, 1)
        detail_layout.addLayout(texts_row)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        footer.addStretch(1)
        self.delete_button = FexButton("Delete record", "trash", kind="danger", tooltip="Delete the selected history record")
        footer.addWidget(self.delete_button)
        detail_layout.addLayout(footer)
        self.detail_card.body.addWidget(self.detail_body)
        self.detail_body.setVisible(False)
        self.content.addWidget(self.detail_card)
        self.content.addStretch(1)

        self.search_field.textChanged.connect(self.reload)
        self.retention_combo.currentIndexChanged.connect(self._on_retention_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.clear_button.clicked.connect(self.clear_history)
        self.delete_button.clicked.connect(self.delete_selected)
        self.copy_source_button.clicked.connect(self.copy_source)
        self.copy_translation_button.clicked.connect(self.copy_translation)

    # ---------------------------------------------------------------- data
    def _query(self) -> str:
        return self.search_field.text().strip()

    def reload(self, *_: Any) -> None:
        selected_id = self._selected_id
        try:
            entries = adapters.history_entries(self.service, query=self._query(), limit=500)
        except Exception as exc:
            entries = []
            self.error_banner.show_message(
                f"Could not load history: {truncate(exc, 200)}", tone="danger", icon="warning"
            )
        self._entries = entries
        try:
            retention = adapters.history_retention(self.service)
        except Exception:
            retention = 10
        self._sync_retention_combo(retention)
        self.disabled_banner.setVisible(retention == 0)
        try:
            total = adapters.history_count(self.service)
        except Exception:
            total = len(entries)
        self._populate_table(entries)
        if self._query():
            self.count_label.setText(f"{len(entries):,} of {total:,}")
        else:
            self.count_label.setText(f"{total:,} record{'s' if total != 1 else ''}")
        if selected_id is not None:
            self.select_entry(selected_id)
        else:
            self._show_detail(None)

    def _sync_retention_combo(self, retention: int) -> None:
        index = self.retention_combo.findData(int(retention))
        if index < 0:
            index = self.retention_combo.findData(10)
        self.retention_combo.blockSignals(True)
        self.retention_combo.setCurrentIndex(index if index >= 0 else 0)
        self.retention_combo.blockSignals(False)

    def _populate_table(self, entries: list[dict[str, Any]]) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            self._fill_row(row, entry)
        self.table.blockSignals(False)
        if not entries:
            if self._query():
                self.empty_state.title_label.setText("No matching records")
                self.empty_state.hint_label.setText(
                    "No source or translation matches this search. Clear the search to see all stored records."
                )
            else:
                try:
                    retention = adapters.history_retention(self.service)
                except Exception:
                    retention = 10
                self.empty_state.title_label.setText(
                    "History is turned off" if retention == 0 else "No history yet"
                )
                self.empty_state.hint_label.setText(
                    "History retention is set to “No history”. Choose a limit above to start storing translations."
                    if retention == 0
                    else "Completed translations appear here up to the retention limit. "
                    "You can delete individual records or clear everything at any time."
                )
            self.empty_state.hint_label.setVisible(True)
            self.stack.setCurrentIndex(1)
            self.table.setFixedHeight(160)
        else:
            self.stack.setCurrentWidget(self.table)
            self.table.setFixedHeight(min(390, max(150, 48 + len(entries) * 46)))
        self._on_selection_changed()

    def _fill_row(self, row: int, entry: dict[str, Any]) -> None:
        source = str(entry.get("source") or "")
        translation = str(entry.get("translation") or "")
        source_item = QTableWidgetItem(one_line(source, 90) or "—")
        source_item.setToolTip(source)
        target_item = QTableWidgetItem(one_line(translation, 90) or "—")
        target_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        target_item.setToolTip(translation)
        style = str(entry.get("style") or "")
        style_item = QTableWidgetItem(style_label(style) if style else "—")
        style_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        score = entry.get("quality_score")
        status = str(entry.get("quality_status") or "")
        if score is not None:
            quality_text = f"{float(score):.0f}"
            if status:
                quality_text += f" · {quality_status_label(status)}"
        else:
            quality_text = quality_status_label(status) if status else "—"
        quality_item = QTableWidgetItem(quality_text)
        quality_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        when = entry.get("created_at") or entry.get("created_ts")
        when_item = QTableWidgetItem(fmt_relative_time(when))
        when_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        when_item.setToolTip(fmt_datetime(when))
        for column, item in enumerate((source_item, target_item, style_item, quality_item, when_item)):
            self.table.setItem(row, column, item)

    # -------------------------------------------------------------- selection
    def selected_entry(self) -> dict[str, Any] | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        row = rows[0].row()
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def select_entry(self, entry_id: Any) -> bool:
        for row, entry in enumerate(self._entries):
            if entry.get("id") == entry_id:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
                return True
        self._selected_id = None
        self._show_detail(None)
        return False

    def _on_selection_changed(self, *_: Any) -> None:
        entry = self.selected_entry()
        self._selected_id = entry.get("id") if entry is not None else None
        self._show_detail(entry)

    def _show_detail(self, entry: dict[str, Any] | None) -> None:
        if entry is None:
            self._selected_id = None
            self.detail_body.setVisible(False)
            self.detail_placeholder.setVisible(True)
            return
        self.source_view.set_ltr_text(str(entry.get("source") or ""))
        self.translation_view.set_persian_text(str(entry.get("translation") or ""))
        style = str(entry.get("style") or "")
        self.style_badge.setText(style_label(style) if style else "Style —")
        self.style_badge.set_kind(style_kind(style))
        score = entry.get("quality_score")
        status = str(entry.get("quality_status") or "")
        if score is not None or status:
            text = quality_status_label(status) if status else "Quality"
            if score is not None:
                text = f"{text} · {float(score):.0f}/100"
            self.quality_badge.setText(text)
            self.quality_badge.set_kind(quality_kind(status))
        else:
            self.quality_badge.setText("Quality —")
            self.quality_badge.set_kind("neutral")
        engine = str(entry.get("engine") or "")
        duration = entry.get("duration_ms")
        words = entry.get("word_count")
        when = entry.get("created_at") or entry.get("created_ts")
        parts = []
        if engine:
            parts.append(engine)
        if duration:
            parts.append(fmt_duration(duration))
        if words:
            parts.append(f"{fmt_int(words)} words")
        if when:
            parts.append(fmt_datetime(when))
        self.meta_label.setText(" · ".join(parts))
        self.detail_placeholder.setVisible(False)
        self.detail_body.setVisible(True)

    # --------------------------------------------------------------- actions
    def copy_source(self, *_: Any) -> bool:
        entry = self.selected_entry()
        if entry is None:
            return False
        text = str(entry.get("source") or "")
        clipboard = QApplication.clipboard()
        if clipboard is not None and text:
            clipboard.setText(text)
            self.notify("English source copied.", "success")
            return True
        return False

    def copy_translation(self, *_: Any) -> bool:
        entry = self.selected_entry()
        if entry is None:
            return False
        text = str(entry.get("translation") or "")
        clipboard = QApplication.clipboard()
        if clipboard is not None and text:
            clipboard.setText(text)
            self.notify("Persian translation copied.", "success")
            return True
        return False

    def delete_selected(self, *_: Any) -> None:
        entry = self.selected_entry()
        if entry is None:
            self.notify("Select a record to delete first.", "info")
            return
        self.delete_entry(entry.get("id"), confirm=True)

    def delete_entry(self, entry_id: Any, *, confirm: bool = True) -> bool:
        if entry_id is None:
            return False
        if confirm:
            ok = ConfirmDialog.ask(
                self,
                "Delete history record?",
                "This removes the stored source and translation for this one record. It cannot be undone.",
                confirm_text="Delete record",
                danger=True,
            )
            if not ok:
                return False
        try:
            adapters.history_delete(self.service, entry_id)
        except Exception as exc:
            self.error_banner.show_message(
                f"Could not delete the record: {truncate(exc, 200)}", tone="danger", icon="warning"
            )
            self.notify("Could not delete the record.", "error")
            return False
        self._selected_id = None
        self.error_banner.clear()
        self.reload()
        self.notify("History record deleted.", "success")
        return True

    def clear_history(self, *_: Any, confirm: bool = True) -> None:
        try:
            count = adapters.history_count(self.service)
        except Exception:
            count = len(self._entries)
        if count == 0:
            self.notify("History is already empty.", "info")
            return
        if confirm:
            ok = ConfirmDialog.ask(
                self,
                "Clear all history?",
                f"Delete all {count:,} stored history record{'s' if count != 1 else ''}? This cannot be undone. "
                "Settings, terminology and statistics are not affected.",
                confirm_text="Clear history",
                danger=True,
            )
            if not ok:
                return
        try:
            adapters.history_clear(self.service)
        except Exception as exc:
            self.error_banner.show_message(
                f"Could not clear history: {truncate(exc, 200)}", tone="danger", icon="warning"
            )
            self.notify("Could not clear history.", "error")
            return
        self._selected_id = None
        self.error_banner.clear()
        self.reload()
        self.notify("History cleared.", "success")

    # ------------------------------------------------------------- retention
    def _on_retention_changed(self, index: int) -> None:
        value = self.retention_combo.itemData(index)
        if value is None:
            return
        self.set_retention(int(value))

    def set_retention(self, value: int, *, show_toast: bool = True) -> bool:
        value = int(value)
        try:
            removed = adapters.set_history_retention(self.service, value)
        except Exception as exc:
            self.error_banner.show_message(
                f"Could not change retention: {truncate(exc, 200)}", tone="danger", icon="warning"
            )
            self.notify("Could not change history retention.", "error")
            try:
                self._sync_retention_combo(adapters.history_retention(self.service))
            except Exception:
                pass
            return False
        self.error_banner.clear()
        self._selected_id = None
        self.reload()
        if show_toast:
            label_text = RETENTION_LABELS.get(value, str(value))
            extra = f" {removed:,} old record{'s' if removed != 1 else ''} removed." if removed else ""
            self.notify(f"History retention set to “{label_text}”.{extra}", "success")
        return True

    # ------------------------------------------------------------- lifecycle
    def on_show(self) -> None:
        self.reload()
