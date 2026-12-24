"""Glossary coercion helpers shared by terminology and quality modules.

Users can supply glossary entries as :class:`fex.core.contracts.GlossaryEntry`
objects, mappings, ``(source, target)`` pairs, plain strings, or repository
rows; these helpers normalise all of them to ``GlossaryEntry`` instances
without ever mutating the caller's data.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from fex.core.contracts import GlossaryEntry


def coerce_glossary(glossary: Iterable[Any] | None) -> list[GlossaryEntry]:
    """Return a list of usable, enabled ``GlossaryEntry`` objects.

    Invalid/empty entries are skipped.  The original order is preserved.
    """
    if not glossary:
        return []
    if isinstance(glossary, (GlossaryEntry, Mapping)):
        glossary = [glossary]
    entries: list[GlossaryEntry] = []
    for raw in glossary:
        entry: GlossaryEntry | None = None
        if isinstance(raw, GlossaryEntry):
            entry = raw
        elif isinstance(raw, Mapping):
            try:
                entry = GlossaryEntry.from_mapping(raw)
            except (TypeError, ValueError):
                entry = None
        elif isinstance(raw, (tuple, list)):
            if len(raw) >= 2:
                entry = GlossaryEntry(source=str(raw[0]), target=str(raw[1]))
            elif len(raw) == 1:
                entry = GlossaryEntry(source=str(raw[0]))
        elif isinstance(raw, str):
            entry = GlossaryEntry(source=raw)
        if entry is None:
            continue
        source = str(entry.source or "").strip()
        if not source or not entry.enabled:
            continue
        target = str(entry.target or "")
        entry = GlossaryEntry(
            source=source,
            target=target,
            preserve=bool(entry.preserve),
            case_sensitive=bool(entry.case_sensitive),
            category=str(entry.category or ""),
            notes=str(entry.notes or ""),
            enabled=True,
            id=entry.id,
        )
        entries.append(entry)
    return entries


def desired_target(entry: GlossaryEntry) -> str:
    """What a glossary entry should render as in the Persian output."""
    target = str(entry.target or "").strip()
    if target:
        return target
    return str(entry.source or "")


__all__ = ["coerce_glossary", "desired_target"]
