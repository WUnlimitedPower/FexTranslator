"""Base class and shared helpers for document format handlers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from fex.documents.model import Document, DocumentUnit


class FormatHandler(ABC):
    """Load a file into a :class:`Document` and render it back."""

    format_name: str = ""
    extensions: tuple[str, ...] = ()
    #: human readable label used by docs/GUI
    label: str = ""

    @abstractmethod
    def load(self, path: Path) -> Document:
        """Parse ``path``.  Raise DocumentError/DocumentFormatError on bad input."""

    @abstractmethod
    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        """Write ``document`` to ``output_path``.

        Renderers always fall back to the original source for units that are
        not translated, so a partial export remains a valid document.
        """


def add_unit(
    document: Document,
    source: str,
    kind: str = "text",
    *,
    translatable: bool = True,
    meta: dict[str, Any] | None = None,
) -> DocumentUnit:
    """Append a unit and return it (indexes are assigned in document order)."""
    unit = DocumentUnit(
        index=len(document.units),
        source=source,
        kind=kind,
        translatable=translatable,
        meta=dict(meta or {}),
    )
    document.units.append(unit)
    return unit


class PartsBuilder:
    """Accumulates literal strings and unit references for template formats."""

    def __init__(self, document: Document) -> None:
        self.document = document
        self.parts: list[Any] = []

    def raw(self, text: str) -> None:
        if not text:
            return
        if self.parts and isinstance(self.parts[-1], str):
            self.parts[-1] += text
        else:
            self.parts.append(text)

    def text(
        self,
        source: str,
        kind: str = "text",
        *,
        translatable: bool = True,
        meta: dict[str, Any] | None = None,
    ) -> DocumentUnit:
        unit = add_unit(
            self.document, source, kind, translatable=translatable, meta=meta
        )
        self.parts.append(unit.index)
        return unit
