"""Terminology Manager: glossary CRUD, search and JSON/CSV import/export."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import GlossaryEntry
from fex.gui import adapters
from fex.gui.dialogs import ConfirmDialog, GlossaryEntryDialog
from fex.gui.formatting import truncate
from fex.gui.widgets import (
    Card,
    EmptyState,
    FexButton,
    InfoBanner,
    SearchField,
    label,
)
from fex.gui.pages.base import ScrollPage

_COLUMNS = ["English term", "Persian", "Preserve", "Case", "Category", "Enabled", "Notes"]
_YES = "Yes"
_NO = "—"


class TerminologyPage(ScrollPage):
    page_key = "terminology"
    title = "Terminology Manager"
    subtitle = "Protected terms travel through translation untouched — names, placeholders, game and technical vocabulary"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self._entries: list[GlossaryEntry] = []
        self._total: int = 0
        self.error_banner: InfoBanner
        self._build_ui()
        self.reload()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(8)
        self.search_field = SearchField("Search terms, translations, categories…")
        self.search_field.setMaximumWidth(390)
        self.search_field.setMinimumWidth(220)
        toolbar.addWidget(self.search_field, 1)
        self.count_label = label("", "caption")
        toolbar.addWidget(self.count_label)
        toolbar.addStretch(1)
        self.import_button = FexButton("Import", "upload", kind="secondary", tooltip="Import terms from a JSON or CSV file")
        self.export_button = FexButton("Export", "download", kind="secondary", tooltip="Export terms to JSON or CSV")
        self.add_button = FexButton("Add term", "plus", kind="primary", tooltip="Add a new terminology entry")
        toolbar.addWidget(self.import_button)
        toolbar.addWidget(self.export_button)
        toolbar.addWidget(self.add_button)
        self.content.addLayout(toolbar)

        self.error_banner = InfoBanner("", tone="danger")
        self.error_banner.setVisible(False)
        self.content.addWidget(self.error_banner)

        self.table_card = Card(margins=(10, 10, 10, 12), spacing=8)
        self.stack = QStackedWidget()
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setObjectName("GlossaryTable")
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
        for column in (2, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.stack.addWidget(self.table)

        self.empty_state = EmptyState(
            "book",
            "No terms yet",
            "Add a term to keep names, placeholders and game vocabulary exactly as written in the Persian output.",
        )
        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_layout.addWidget(self.empty_state)
        self.stack.addWidget(empty_page)
        self.table_card.add(self.stack)
        self.table_card.body.addWidget(self._footer())
        self.content.addWidget(self.table_card)

        self.note_banner = InfoBanner(
            "Terminology protection is applied before translation and restored afterwards. Preserved terms keep "
            "the source wording, while translated terms use the Persian column.",
            tone="accent",
            icon="shield",
        )
        self.content.addWidget(self.note_banner)
        self.content.addStretch(1)

        self.search_field.textChanged.connect(self.reload)
        self.add_button.clicked.connect(self.add_term)
        self.import_button.clicked.connect(self.import_dialog)
        self.export_button.clicked.connect(self.export_dialog)
        self.table.itemSelectionChanged.connect(self._update_actions)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit_selected())
        self.edit_button.clicked.connect(self.edit_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        self._update_actions()

    def _footer(self) -> QWidget:
        footer = QWidget()
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(8, 2, 8, 0)
        layout.setSpacing(6)
        self.edit_button = FexButton("Edit selected", "edit", kind="ghost", size="sm", tooltip="Edit the selected term")
        self.delete_button = FexButton("Delete selected", "trash", kind="ghost", size="sm", tooltip="Delete the selected term")
        layout.addWidget(self.edit_button)
        layout.addWidget(self.delete_button)
        layout.addStretch(1)
        self.footer_hint = label("Double-click a row to edit it.", "caption")
        layout.addWidget(self.footer_hint)
        return footer

    # ---------------------------------------------------------------- data
    def _query(self) -> str:
        return self.search_field.text().strip()

    def reload(self, *_: Any) -> None:
        selected = self.selected_entry()
        previous_id = selected.id if selected is not None else None
        try:
            entries = adapters.glossary_entries(self.service, query=self._query())
            self._total = adapters.glossary_count(self.service)
        except Exception as exc:
            entries = []
            self._total = 0
            self._show_error(f"Could not load terminology: {truncate(exc, 200)}", toast=False)
        self._entries = entries
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            self._fill_row(row, entry)
        self.table.blockSignals(False)
        if not entries:
            self._show_empty()
        else:
            self.stack.setCurrentWidget(self.table)
            if previous_id is not None:
                for row, entry in enumerate(entries):
                    if entry.id == previous_id:
                        self.table.selectRow(row)
                        break
        if self._query():
            self.count_label.setText(f"{len(entries):,} of {self._total:,} terms")
        else:
            self.count_label.setText(f"{self._total:,} term{'s' if self._total != 1 else ''}")
        self._update_actions()

    def _fill_row(self, row: int, entry: GlossaryEntry) -> None:
        source_item = QTableWidgetItem(entry.source)
        target_item = QTableWidgetItem(entry.target or _NO)
        target_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if entry.target:
            target_item.setToolTip(entry.target)
        preserve_item = QTableWidgetItem(_YES if entry.preserve else _NO)
        case_item = QTableWidgetItem(_YES if entry.case_sensitive else _NO)
        category_item = QTableWidgetItem(entry.category or _NO)
        enabled_item = QTableWidgetItem(_YES if entry.enabled else "No")
        notes_item = QTableWidgetItem(truncate(entry.notes, 70) if entry.notes else _NO)
        for item in (preserve_item, case_item, enabled_item):
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        tooltip_parts = []
        if entry.preserve:
            tooltip_parts.append("Preserved verbatim")
        if entry.case_sensitive:
            tooltip_parts.append("Case sensitive")
        if not entry.enabled:
            tooltip_parts.append("Disabled")
        if entry.notes:
            tooltip_parts.append(entry.notes)
        tooltip = "\n".join(tooltip_parts)
        if tooltip:
            for item in (source_item, target_item, category_item, notes_item):
                item.setToolTip(tooltip)
        for column, item in enumerate(
            (source_item, target_item, preserve_item, case_item, category_item, enabled_item, notes_item)
        ):
            self.table.setItem(row, column, item)

    def _show_empty(self) -> None:
        if self._query():
            self.empty_state.title_label.setText("No matching terms")
            self.empty_state.hint_label.setText(
                "No source term, translation, category or note matches this search. Clear the search to see all terms."
            )
        else:
            self.empty_state.title_label.setText("No terms yet")
            self.empty_state.hint_label.setText(
                "Add a term to keep names, placeholders and game vocabulary exactly as written in the Persian output."
            )
        self.empty_state.hint_label.setVisible(True)
        self.stack.setCurrentIndex(1)

    def _show_error(self, message: str, *, toast: bool = True) -> None:
        self.error_banner.show_message(str(message), tone="danger", icon="warning")
        if toast:
            self.notify(str(message), "error")

    def selected_entry(self) -> GlossaryEntry | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        row = rows[0].row()
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1

    def _update_actions(self) -> None:
        has_selection = self.selected_entry() is not None
        if hasattr(self, "edit_button"):
            self.edit_button.setEnabled(has_selection)
            self.delete_button.setEnabled(has_selection)

    def select_entry(self, entry_id: Any) -> bool:
        for row, entry in enumerate(self._entries):
            if entry.id == entry_id:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
                return True
        return False

    def set_search(self, text: str) -> None:
        self.search_field.setText(str(text or ""))

    # ---------------------------------------------------------------- CRUD
    def save_entry(self, entry: GlossaryEntry, *, new: bool = False) -> GlossaryEntry | None:
        try:
            if new or entry.id is None:
                saved = adapters.glossary_add(self.service, entry)
            else:
                saved = adapters.glossary_update(self.service, entry)
        except Exception as exc:
            message = str(exc).strip() or "Could not save the term."
            self._show_error(message)
            return None
        normalized = adapters.normalize_entry(saved) or entry
        self.error_banner.clear()
        self.reload()
        if normalized.id is not None:
            self.select_entry(normalized.id)
        self.notify("Term saved.", "success")
        return normalized

    def add_term(self, *_: Any) -> None:
        dialog = GlossaryEntryDialog(None, parent=self, categories=self._categories())
        if dialog.exec():
            self.save_entry(dialog.entry(), new=True)

    def edit_selected(self, *_: Any) -> None:
        entry = self.selected_entry()
        if entry is None:
            self.notify("Select a term to edit first.", "info")
            return
        dialog = GlossaryEntryDialog(entry, parent=self, categories=self._categories())
        if dialog.exec():
            self.save_entry(dialog.entry(), new=False)

    def delete_selected(self, *_: Any) -> None:
        entry = self.selected_entry()
        if entry is None:
            self.notify("Select a term to delete first.", "info")
            return
        self.delete_entry(entry)

    def delete_entry(self, entry: GlossaryEntry, *, confirm: bool = True) -> bool:
        if entry.id is None:
            return False
        if confirm:
            ok = ConfirmDialog.ask(
                self,
                "Delete term?",
                f"Remove “{entry.source}” from your terminology? This cannot be undone.",
                confirm_text="Delete term",
                danger=True,
            )
            if not ok:
                return False
        try:
            adapters.glossary_delete(self.service, entry.id)
        except Exception as exc:
            self._show_error(f"Could not delete the term: {truncate(exc, 200)}")
            return False
        self.error_banner.clear()
        self.reload()
        self.notify("Term deleted.", "success")
        return True

    def _categories(self) -> list[str]:
        return sorted({entry.category for entry in self._entries if entry.category})

    # -------------------------------------------------------- import/export
    def import_dialog(self, *_: Any) -> None:
        start = self._start_dir()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import terminology",
            str(start),
            "Glossary files (*.json *.csv);;JSON (*.json);;CSV (*.csv);;All files (*)",
        )
        if path:
            self.import_from(path)

    def export_dialog(self, *_: Any) -> None:
        start = self._start_dir(export=True) / "glossary.json"
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export terminology",
            str(start),
            "JSON (*.json);;CSV (*.csv)",
        )
        if not path:
            return
        fmt = "json"
        if "csv" in str(selected_filter).lower():
            fmt = "csv"
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix("." + fmt)
        elif target.suffix.lower() in {".json", ".csv"}:
            fmt = target.suffix.lower().lstrip(".")
        self.export_to(target, fmt)

    def _start_dir(self, *, export: bool = False) -> Path:
        if export:
            try:
                exports = Path(self.service.paths.exports_dir)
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

    def import_from(self, path: str | Path, fmt: str | None = None) -> dict[str, int] | None:
        target = Path(path).expanduser()
        fmt = (fmt or target.suffix.lstrip(".")).lower()
        if fmt not in {"json", "csv"}:
            self._show_error("Choose a .json or .csv glossary file.")
            return None
        try:
            counts = adapters.glossary_import(self.service, target, fmt)
        except Exception as exc:
            self._show_error(f"Import failed: {truncate(exc, 220)}")
            return None
        self.error_banner.clear()
        self.reload()
        imported = counts.get("imported", 0)
        created = counts.get("created", 0)
        updated = counts.get("updated", 0)
        skipped = counts.get("skipped", 0)
        parts = [f"{imported} term{'s' if imported != 1 else ''} imported"]
        if created or updated:
            parts.append(f"{created} new, {updated} updated")
        if skipped:
            parts.append(f"{skipped} skipped")
        self.notify(" · ".join(parts), "success")
        return counts

    def export_to(self, path: str | Path, fmt: str | None = None) -> bool:
        target = Path(path).expanduser()
        fmt = (fmt or target.suffix.lstrip(".") or "json").lower()
        if fmt not in {"json", "csv"}:
            self._show_error("Choose a .json or .csv glossary file.")
            return False
        if not target.suffix:
            target = target.with_suffix("." + fmt)
        try:
            count = adapters.glossary_export(self.service, target, fmt)
        except Exception as exc:
            self._show_error(f"Export failed: {truncate(exc, 220)}")
            return False
        self.notify(f"Exported {count:,} term{'s' if count != 1 else ''} to {target.name}.", "success")
        return True

    # ------------------------------------------------------------- lifecycle
    def on_show(self) -> None:
        self.reload()
