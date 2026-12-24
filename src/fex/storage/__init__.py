"""SQLite storage facade used by :class:`fex.app.service.FexService`.

Typical use::

    from fex.storage import open_storage

    storage = open_storage(paths)
    storage.history.add(source_text="Hello", translation="سلام")
    storage.glossary.seed_defaults()       # idempotent; first run only
    storage.close()

All repositories open a fresh SQLite connection per operation, so the facade is
safe to share between GUI threads and the CLI/API processes.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import TracebackType
from typing import Any

from fex.core.paths import AppPaths
from fex.storage.corrections import CorrectionRepository
from fex.storage.database import Database
from fex.storage.glossary import GlossaryRepository
from fex.storage.history import HistoryRepository
from fex.storage.settings import SettingsManager
from fex.storage.stats import StatsRepository
from fex.storage.style_examples import StyleExampleRepository


@dataclass
class Storage:
    """Bundle of the database and every repository (a lightweight facade)."""

    db: Database
    settings: SettingsManager
    history: HistoryRepository
    glossary: GlossaryRepository
    style_examples: StyleExampleRepository
    stats: StatsRepository
    corrections: CorrectionRepository

    @property
    def paths(self) -> AppPaths:
        return self.db.paths

    def close(self) -> None:
        self.db.close()

    # Convenience wrappers around the SQLite database and JSON backup helpers.
    def backup(self, target: Any = None) -> Any:
        """Create a consistent SQLite backup and return its path."""
        return self.db.backup(target)

    def restore(self, source: Any) -> Any:
        """Restore from a Fex SQLite backup file."""
        return self.db.restore(source)

    def clear(self, *, keep_settings: bool = False) -> dict[str, Any]:
        """Clear all local application data (schema preserved)."""
        from fex.storage.backup import clear_data

        return clear_data(self, keep_settings=keep_settings)

    def export_backup(
        self,
        *,
        include_history: bool = False,
        include_style_examples: bool = False,
        include_corrections: bool = False,
    ) -> dict[str, Any]:
        """Return a portable JSON backup of settings + glossary (+ optional data)."""
        from fex.storage.backup import export_backup

        return export_backup(
            self,
            include_history=include_history,
            include_style_examples=include_style_examples,
            include_corrections=include_corrections,
        )

    def import_backup(self, source: Any, **options: Any) -> dict[str, Any]:
        """Import a JSON backup created by :meth:`export_backup`."""
        from fex.storage.backup import import_backup

        return import_backup(self, source, **options)

    def __enter__(self) -> "Storage":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def open_storage(
    paths: AppPaths | None = None,
    *,
    db: Database | None = None,
    settings: SettingsManager | None = None,
    seed_defaults: bool = True,
) -> Storage:
    """Open (and migrate) the database and return all repositories.

    The settings manager is wired to the history repository so changing
    ``history.retention`` trims the history table immediately.  Glossary
    defaults are seeded once per fresh database.
    """
    if db is None:
        if settings is not None and isinstance(getattr(settings, "db", None), Database):
            db = settings.db
        else:
            paths = (paths or AppPaths.default()).ensure()
            db = Database(paths)
    paths = paths or db.paths
    paths.ensure()
    history = HistoryRepository(db)
    if settings is None:
        settings = SettingsManager(paths, db=db, history=history)
    history.bind_settings(settings)
    glossary = GlossaryRepository(db)
    style_examples = StyleExampleRepository(db)
    stats = StatsRepository(db)
    corrections = CorrectionRepository(db)
    if seed_defaults:
        try:
            glossary.seed_defaults()
        except Exception:
            # A legacy/hand-edited database must not prevent the app opening.
            pass
    return Storage(
        db=db,
        settings=settings,
        history=history,
        glossary=glossary,
        style_examples=style_examples,
        stats=stats,
        corrections=corrections,
    )


__all__ = [
    "Storage",
    "open_storage",
    "Database",
    "SettingsManager",
    "HistoryRepository",
    "GlossaryRepository",
    "StyleExampleRepository",
    "StatsRepository",
    "CorrectionRepository",
]
