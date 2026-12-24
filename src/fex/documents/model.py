"""Data model for Fex documents.

A :class:`Document` is an ordered list of :class:`DocumentUnit` objects plus a
format-specific ``template`` that knows how to put the translated units back
into the original structure.  The template is deliberately *not* serialised by
:meth:`Document.to_dict`; only the portable unit model and metadata are.

Timestamps and other structural text never become units.  Values that look like
identifiers (IDs, URLs, code) may become non-translatable units with
``status="skipped"`` so a job can report them without touching them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from fex.core.contracts import Serializable

# Unit statuses.
PENDING = "pending"
TRANSLATED = "translated"
SKIPPED = "skipped"
FAILED = "failed"

# Job statuses.
JOB_COMPLETED = "completed"
JOB_PARTIAL = "partial"
JOB_PAUSED = "paused"
JOB_INTERRUPTED = "interrupted"
JOB_FAILED = "failed"


def _jsonable(value: Any) -> Any:
    """Best-effort conversion of metadata values to JSON-friendly objects."""
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


@dataclass
class DocumentUnit(Serializable):
    """One translatable (or intentionally skipped) piece of a document."""

    index: int
    source: str = ""
    kind: str = "text"
    unit_id: str = ""
    translatable: bool = True
    translated: str = ""
    status: str = PENDING
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.unit_id:
            self.unit_id = f"u{int(self.index):06d}"
        if not self.translatable and self.status == PENDING:
            self.status = SKIPPED

    # ------------------------------------------------------------ helpers
    @property
    def text(self) -> str:
        """Translated text when available, otherwise the original source."""
        if self.status == TRANSLATED and self.translated != "":
            return self.translated
        return self.source

    @property
    def is_translated(self) -> bool:
        return self.status == TRANSLATED

    @property
    def is_skipped(self) -> bool:
        return not self.translatable or self.status == SKIPPED

    @property
    def is_failed(self) -> bool:
        return self.status == FAILED

    def reset(self) -> None:
        self.translated = ""
        self.error = ""
        self.status = PENDING if self.translatable else SKIPPED

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "unit_id": self.unit_id,
            "kind": self.kind,
            "source": self.source,
            "translated": self.translated,
            "status": self.status,
            "translatable": self.translatable,
            "error": self.error,
            "meta": _jsonable(self.meta),
        }


@dataclass
class Document(Serializable):
    """A parsed document ready for batch translation and re-assembly."""

    path: str = ""
    format: str = "txt"
    units: list[DocumentUnit] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    source_hash: str = ""
    encoding: str = "utf-8"
    newline: str = "\n"
    # Format-specific parsed structure.  Never serialised.
    template: Any = field(default=None, repr=False, compare=False)

    # ------------------------------------------------------------ helpers
    @property
    def translatable_units(self) -> list[DocumentUnit]:
        return [u for u in self.units if u.translatable]

    @property
    def skipped_units(self) -> list[DocumentUnit]:
        return [u for u in self.units if not u.translatable]

    @property
    def translated_units(self) -> list[DocumentUnit]:
        return [u for u in self.units if u.status == TRANSLATED]

    @property
    def pending_units(self) -> list[DocumentUnit]:
        return [u for u in self.units if u.translatable and u.status == PENDING]

    @property
    def failed_units(self) -> list[DocumentUnit]:
        return [u for u in self.units if u.status == FAILED]

    @property
    def unit_count(self) -> int:
        return len(self.units)

    def reset_translations(self) -> None:
        for unit in self.units:
            unit.reset()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "format": self.format,
            "source_hash": self.source_hash,
            "encoding": self.encoding,
            "newline": self.newline,
            "metadata": _jsonable(self.metadata),
            "warnings": list(self.warnings),
            "unit_count": len(self.units),
            "translatable_count": sum(1 for u in self.units if u.translatable),
            "units": [u.to_dict() for u in self.units],
        }


@dataclass
class DocumentJobResult(Serializable):
    """Outcome of :func:`fex.documents.api.translate_document`."""

    job_id: str
    input_path: str = ""
    output_path: str = ""
    format: str = ""
    status: str = JOB_COMPLETED
    total_units: int = 0
    translatable_units: int = 0
    translated_units: int = 0
    skipped_units: int = 0
    failed_units: int = 0
    pending_units: int = 0
    partial_exported: bool = False
    output_written: bool = False
    paused: bool = False
    resumed: bool = False
    resumed_from: int = 0
    checkpoint_path: str | None = None
    failed_details: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    duration_ms: float = 0.0
    resume_state: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    # ---------------------------------------------------- convenience aliases
    @property
    def total(self) -> int:
        return self.total_units

    @property
    def translated(self) -> int:
        return self.translated_units

    @property
    def skipped(self) -> int:
        return self.skipped_units

    @property
    def failed(self) -> int:
        return self.failed_units

    @property
    def pending(self) -> int:
        return self.pending_units

    @property
    def completed(self) -> bool:
        return self.status == JOB_COMPLETED

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data.update(
            {
                "total": self.total_units,
                "translated": self.translated_units,
                "skipped": self.skipped_units,
                "failed": self.failed_units,
                "pending": self.pending_units,
                "completed": self.completed,
            }
        )
        return data
