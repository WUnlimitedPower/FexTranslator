"""Small helpers shared by the storage repositories."""

from __future__ import annotations

from typing import Any, Iterator, Mapping

from fex.core.paths import AppPaths
from fex.storage.database import Database


class Record(dict):
    """A JSON-friendly row dictionary that also supports attribute access.

    Repositories return these so callers can use either ``row["source"]`` or
    ``row.source`` without caring about the storage representation.
    """

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:  # pragma: no cover - defensive
            raise AttributeError(name) from exc

    def __setattr__(self, name: str, value: Any) -> None:  # pragma: no cover
        self[name] = value

    def to_dict(self) -> dict[str, Any]:
        return dict(self)


def resolve_db(
    first: Any = None,
    second: Any = None,
    *,
    db: Database | None = None,
    paths: AppPaths | None = None,
) -> tuple[Database, Any]:
    """Tolerate the constructor conventions used across the code base.

    ``Repo(db)``, ``Repo(paths, db)``, ``Repo(db, settings)`` and
    ``Repo(paths)`` are all accepted.  Returns ``(database, settings_or_None)``.
    """
    settings: Any = None
    explicit_db = db
    if isinstance(first, Database):
        explicit_db = explicit_db or first
        if second is not None and not isinstance(second, Database):
            settings = second
        elif isinstance(second, Database):
            explicit_db = explicit_db or second
    elif isinstance(first, AppPaths):
        paths = paths or first
        if isinstance(second, Database):
            explicit_db = explicit_db or second
        elif second is not None:
            settings = second
    elif first is not None and not isinstance(first, Database):
        # A settings manager or similar duck-typed object.
        if second is not None and not isinstance(second, Database):
            settings = second
    if explicit_db is None:
        if isinstance(second, Database):
            explicit_db = second
        else:
            paths = paths or AppPaths.default()
            explicit_db = Database(paths)
    return explicit_db, settings


def like_pattern(query: str) -> str:
    """Escape a user search string for ``LIKE ... ESCAPE '\\'``."""
    escaped = (
        str(query)
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def clamp_limit(limit: Any, default: int | None = None) -> int | None:
    if limit is None:
        return default
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return default
    return max(0, value)


def row_to_record(row: Any, *, bool_fields: tuple[str, ...] = ()) -> Record:
    data = dict(row)
    for key in bool_fields:
        if key in data:
            data[key] = bool(data[key])
    return Record(data)


def iter_mapping_keys(value: Mapping[str, Any]) -> Iterator[str]:
    yield from value.keys()


__all__ = [
    "Record",
    "resolve_db",
    "like_pattern",
    "clamp_limit",
    "row_to_record",
]
