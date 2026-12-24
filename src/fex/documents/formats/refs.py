"""Shared helpers for structured formats (JSON/YAML/XML/CSV)."""

from __future__ import annotations

from typing import Any

from fex.documents.formats.base import add_unit
from fex.documents.model import Document
from fex.documents.textutil import has_latin_letters, is_human_text


class UnitRef:
    """Placeholder placed inside a parsed structure in place of a string."""

    __slots__ = ("index",)

    def __init__(self, index: int) -> None:
        self.index = index

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"UnitRef({self.index})"


def make_string_unit(
    document: Document,
    value: str,
    key: object = None,
    *,
    kind: str = "value",
    override: bool | None = None,
    meta: dict[str, Any] | None = None,
) -> Any:
    """Turn one string value into a unit reference when it is worth tracking.

    Empty / non-Latin strings are returned unchanged.  Strings that look like
    identifiers, URLs or code become non-translatable units so the job can
    report them as skipped while still rendering the original value.
    """
    if not isinstance(value, str) or not value.strip():
        return value
    if not has_latin_letters(value):
        return value
    translatable = (override is not False) and is_human_text(value, key)
    unit = add_unit(
        document,
        value,
        kind,
        translatable=translatable,
        meta=dict(meta or {}),
    )
    return UnitRef(unit.index)


def resolve_value(value: Any, document: Document) -> Any:
    """Recursively replace :class:`UnitRef` markers with unit text."""
    if isinstance(value, UnitRef):
        return document.units[value.index].text
    if isinstance(value, dict):
        return {k: resolve_value(v, document) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_value(v, document) for v in value]
    if isinstance(value, tuple):
        return [resolve_value(v, document) for v in value]
    return value


def contains_refs(value: Any) -> bool:
    if isinstance(value, UnitRef):
        return True
    if isinstance(value, dict):
        return any(contains_refs(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(contains_refs(v) for v in value)
    return False
