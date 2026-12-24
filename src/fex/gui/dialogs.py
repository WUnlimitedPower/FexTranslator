"""Modal dialogs: glossary entry editor and a styled confirmation prompt."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fex.core.contracts import GlossaryEntry
from fex.gui.widgets import (
    FexButton,
    FexComboBox,
    FexTextEdit,
    IconBadge,
    SettingRow,
    ToggleSwitch,
    label,
)

CATEGORY_SUGGESTIONS = ("", "Games", "UI", "Technical", "Placeholders", "Names", "Other")


class ConfirmDialog(QDialog):
    """Small styled confirmation dialog used instead of platform message boxes."""

    def __init__(
        self,
        title: str,
        message: str,
        *,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        danger: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FexDialog")
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(12)
        top.addWidget(IconBadge("warning", "danger" if danger else "accent", 42), 0, Qt.AlignmentFlag.AlignTop)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(4)
        text_column.addWidget(label(title, "h3"))
        body = label(message, "body", wrap=True)
        text_column.addWidget(body)
        top.addLayout(text_column, 1)
        layout.addLayout(top)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.cancel_button = FexButton(cancel_text, kind="ghost")
        self.confirm_button = FexButton(
            confirm_text, "trash" if danger else "check", kind="danger" if danger else "primary"
        )
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self.accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.confirm_button)
        layout.addLayout(buttons)
        self.confirm_button.setDefault(True)
        self.cancel_button.setFocus()

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        danger: bool = False,
    ) -> bool:
        dialog = cls(title, message, confirm_text=confirm_text, cancel_text=cancel_text, danger=danger, parent=parent)
        return dialog.exec() == QDialog.DialogCode.Accepted


class GlossaryEntryDialog(QDialog):
    """Create or edit a terminology entry."""

    def __init__(
        self,
        entry: GlossaryEntry | None = None,
        *,
        parent: QWidget | None = None,
        categories: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._entry = entry
        self.setObjectName("FexDialog")
        self.setWindowTitle("Edit term" if entry is not None and entry.id is not None else "Add term")
        self.setModal(True)
        self.setMinimumWidth(540)
        self._build(categories or [])
        if entry is not None:
            self.set_entry(entry)

    # ------------------------------------------------------------------- UI
    def _build(self, categories: list[str]) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(label("Terminology entry", "h2"))
        layout.addWidget(
            label(
                "Terms are protected before machine translation and restored afterwards, so names and game terms stay intact.",
                "caption",
                wrap=True,
            )
        )

        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("English term, e.g. guild")
        self.source_edit.setAccessibleName("Source term")
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("Persian equivalent, e.g. گیلد")
        self.target_edit.setAccessibleName("Persian term")
        self.target_edit.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.category_combo = FexComboBox()
        self.category_combo.setEditable(True)
        self.category_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.category_combo.setAccessibleName("Category")
        seen: set[str] = set()
        for category in [*CATEGORY_SUGGESTIONS, *categories]:
            text = str(category or "").strip()
            if text in seen:
                continue
            seen.add(text)
            self.category_combo.addItem(text)
        self.category_combo.setCurrentText("")
        if self.category_combo.lineEdit() is not None:
            self.category_combo.lineEdit().setPlaceholderText("Optional, e.g. Games")
        layout.addWidget(self._field("English source term", self.source_edit, required=True))
        layout.addWidget(self._field("Persian translation", self.target_edit))
        layout.addWidget(self._field("Category", self.category_combo))

        self.notes_edit = FexTextEdit(
            persian=False,
            placeholder="Optional notes for your team — context, casing rules, where the term appears…",
            object_name="NotesEditor",
            min_height=78,
        )
        layout.addWidget(self._field("Notes", self.notes_edit))

        self.preserve_toggle = ToggleSwitch(False, tooltip="Keep the source term verbatim")
        layout.addWidget(
            SettingRow(
                "Preserve source term",
                "Keep the original wording in the Persian output — use for names, placeholders and codes.",
                self.preserve_toggle,
            )
        )
        self.case_toggle = ToggleSwitch(False, tooltip="Match exact letter case")
        layout.addWidget(
            SettingRow(
                "Case sensitive",
                "Only protect this term when its letter case matches exactly.",
                self.case_toggle,
            )
        )
        self.enabled_toggle = ToggleSwitch(True, tooltip="Include this term in translations")
        layout.addWidget(
            SettingRow(
                "Enabled",
                "Include this entry when terminology protection runs.",
                self.enabled_toggle,
            )
        )

        self.error_label = label("", "error", wrap=True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 4, 0, 0)
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.cancel_button = FexButton("Cancel", kind="ghost")
        self.save_button = FexButton("Save term", "check", kind="primary")
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self._on_save)
        self.save_button.setDefault(True)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

    def _field(self, text: str, widget: QWidget, *, required: bool = False) -> QWidget:
        container = QWidget()
        column = QVBoxLayout(container)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(5)
        title = label(text + (" *" if required else ""), "small")
        column.addWidget(title)
        column.addWidget(widget)
        return container

    # ------------------------------------------------------------------ data
    def set_entry(self, entry: GlossaryEntry) -> None:
        self.source_edit.setText(entry.source or "")
        self.target_edit.setText(entry.target or "")
        self.category_combo.setCurrentText(entry.category or "")
        self.notes_edit.setPlainText(entry.notes or "")
        self.preserve_toggle.setChecked(bool(entry.preserve))
        self.case_toggle.setChecked(bool(entry.case_sensitive))
        self.enabled_toggle.setChecked(bool(entry.enabled))

    def entry(self) -> GlossaryEntry:
        category = self.category_combo.currentText().strip()
        notes = self.notes_edit.toPlainText().strip()
        return GlossaryEntry(
            source=self.source_edit.text().strip(),
            target=self.target_edit.text().strip(),
            preserve=bool(self.preserve_toggle.isChecked()),
            case_sensitive=bool(self.case_toggle.isChecked()),
            category=category,
            notes=notes,
            enabled=bool(self.enabled_toggle.isChecked()),
            id=self._entry.id if self._entry is not None else None,
        )

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _on_save(self) -> None:
        self.error_label.setVisible(False)
        source = self.source_edit.text().strip()
        if not source:
            self._show_error("Enter the English source term first.")
            self.source_edit.setFocus()
            return
        self.accept()

    def accept(self) -> None:  # noqa: D401 - Qt override
        if not self.source_edit.text().strip():
            self._show_error("Enter the English source term first.")
            self.source_edit.setFocus()
            return
        super().accept()
