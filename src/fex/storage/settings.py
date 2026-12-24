"""Settings persistence on top of :mod:`fex.core.settings_schema`.

The settings document is stored as a single JSON row (key ``app``) in the
``settings`` table.  Every read merges the stored document over the defaults
and validates it, so an older or hand-edited database can never break startup.

Changing ``history.retention`` (through :meth:`SettingsManager.set`,
:meth:`update`, :meth:`reset` or :meth:`import_`) immediately trims the history
table, as required by the product contract.
"""

from __future__ import annotations

import copy
import json
import threading
from typing import Any, Callable, Mapping

from fex.core.errors import StorageError, ValidationError
from fex.core.paths import AppPaths
from fex.core.settings_schema import (
    RETENTION_LABELS,
    RETENTION_OPTIONS,
    SETTINGS_KEY,
    SETTINGS_VERSION,
    default_settings,
    get_setting,
    merge_settings,
    set_setting,
    validate_settings,
)
from fex.storage.database import Database, now_iso

ChangeCallback = Callable[[dict[str, Any]], None]


class SettingsManager:
    """Read/write the validated application settings document."""

    def __init__(
        self,
        paths: AppPaths | Database | None = None,
        db: Database | None = None,
        *,
        history: Any | None = None,
    ) -> None:
        if isinstance(paths, Database):  # tolerate SettingsManager(db)
            db = db or paths
            paths = paths.paths
        if db is not None:
            self.paths: AppPaths = paths or db.paths
            self.db = db
        else:
            self.paths = paths or AppPaths.default()
            self.paths.ensure()
            self.db = Database(self.paths)
        self._history = history
        self._listeners: list[ChangeCallback] = []
        self._lock = threading.RLock()
        self._ensure_persisted()

    # ------------------------------------------------------------- internals
    def _ensure_persisted(self) -> None:
        """Write the default document on first run; never overwrite user data."""
        row = self.db.fetch_one("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,))
        if row is None:
            defaults = validate_settings(default_settings())
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES (?, ?, ?)",
                    (SETTINGS_KEY, json.dumps(defaults, ensure_ascii=False), now_iso()),
                )

    def ensure_persisted(self) -> None:
        """Public helper: make sure the settings row exists (used after clear)."""
        self._ensure_persisted()

    def _read(self) -> dict[str, Any]:
        row = self.db.fetch_one("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,))
        if row is None:
            return validate_settings(default_settings())
        try:
            raw = json.loads(row["value"])
        except (TypeError, ValueError) as exc:
            raise StorageError("Stored settings document is not valid JSON") from exc
        if not isinstance(raw, dict):
            raise StorageError("Stored settings document is not a JSON object")
        return merge_settings(raw)

    def _write(self, settings: Mapping[str, Any]) -> None:
        payload = json.dumps(dict(settings), ensure_ascii=False)
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (SETTINGS_KEY, payload, now_iso()),
            )

    def _history_repo(self) -> Any:
        if self._history is None:
            from fex.storage.history import HistoryRepository

            self._history = HistoryRepository(self.paths, self.db)
        return self._history

    def _enforce_retention(self, retention: int) -> int:
        """Immediately enforce a retention value on the history table."""
        try:
            return int(self._history_repo().enforce_retention(int(retention)))
        except Exception as exc:  # pragma: no cover - defensive
            raise StorageError(f"Could not enforce history retention: {exc}") from exc

    def _changed(self, old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
        """Persist *new* if it differs, enforce retention, notify listeners."""
        old_retention = int(get_setting(old, "history.retention", 10))
        new_retention = int(get_setting(new, "history.retention", 10))
        if old == new:
            return dict(old)
        self._write(new)
        if new_retention != old_retention:
            self._enforce_retention(new_retention)
        for callback in list(self._listeners):
            try:
                callback(copy.deepcopy(new))
            except Exception:  # a broken listener must never break settings saves
                continue
        return dict(new)

    # ---------------------------------------------------------------- reading
    def all(self) -> dict[str, Any]:
        """Return the full, validated settings document (a copy)."""
        return copy.deepcopy(self._read())

    def get(self, dotted: str | None = None, default: Any = None) -> Any:
        """Read ``section.key`` (or the whole document when *dotted* is empty)."""
        if dotted in (None, ""):
            return self.all()
        return get_setting(self._read(), str(dotted), default)

    def get_section(self, section: str) -> dict[str, Any]:
        value = self.get(section, {})
        return dict(value) if isinstance(value, Mapping) else {}

    @property
    def retention(self) -> int:
        return int(self.get("history.retention", 10))

    @property
    def history_enabled(self) -> bool:
        return self.retention != 0

    @staticmethod
    def retention_options() -> tuple[int, ...]:
        return RETENTION_OPTIONS

    @staticmethod
    def retention_labels() -> dict[int, str]:
        return dict(RETENTION_LABELS)

    # ---------------------------------------------------------------- writing
    def set(self, dotted: str, value: Any) -> dict[str, Any]:
        """Validate and persist one ``section.key`` value; return new settings."""
        with self._lock:
            old = self._read()
            new = set_setting(old, str(dotted), value)
            return self._changed(old, new)

    def update(self, values: Mapping[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        """Persist several values at once.

        Keys may be dotted (``"appearance.theme"``) or top-level sections with a
        nested mapping (``{"appearance": {"theme": "dark"}}``); section mappings
        are merged over the current section.
        """
        merged: dict[str, Any] = {}
        if values is not None:
            if not isinstance(values, Mapping):
                raise ValidationError("Settings update must be a mapping")
            merged.update(values)
        merged.update(kwargs)
        with self._lock:
            old = self._read()
            new: dict[str, Any] = copy.deepcopy(old)
            for key, value in merged.items():
                key = str(key)
                if "." in key:
                    new = set_setting(new, key, value)
                elif isinstance(value, Mapping) and isinstance(new.get(key), Mapping):
                    section = dict(new[key])
                    section.update(value)
                    new = set_setting(new, key, section)
                else:
                    new = set_setting(new, key, value)
            return self._changed(old, new)

    def reset(self, section: str | None = None) -> dict[str, Any]:
        """Reset everything (or one section) to the documented defaults."""
        with self._lock:
            old = self._read()
            defaults = validate_settings(default_settings())
            if section is None:
                new = defaults
            else:
                section = str(section)
                if section not in defaults:
                    raise ValidationError(f"Unknown settings section: {section}")
                new = copy.deepcopy(old)
                new[section] = copy.deepcopy(defaults[section])
                new = validate_settings(new)
            result = self._changed(old, new)
            self._ensure_persisted()
            return result

    # ------------------------------------------------------------- import/export
    def export(self) -> dict[str, Any]:
        """JSON-friendly copy of the current settings document."""
        return self.all()

    def import_(self, data: Mapping[str, Any] | None) -> dict[str, Any]:
        """Replace the settings document with *data* (merged over defaults)."""
        if not isinstance(data, Mapping):
            raise ValidationError("Settings import data must be a JSON object")
        if (
            "format" in data
            and isinstance(data.get("settings"), Mapping)
            and "appearance" not in data
        ):
            data = data["settings"]  # tolerate a full backup document
        new = merge_settings(data)
        with self._lock:
            old = self._read()
            return self._changed(old, new)

    # ------------------------------------------------------------- callbacks
    def on_change(self, callback: ChangeCallback) -> ChangeCallback:
        """Register a listener called with the new settings after every change."""
        if not callable(callback):
            raise TypeError("on_change expects a callable")
        self._listeners.append(callback)
        return callback

    def off_change(self, callback: ChangeCallback) -> None:
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass

    @property
    def listeners(self) -> list[ChangeCallback]:
        return list(self._listeners)

    # --------------------------------------------------------------- metadata
    def info(self) -> dict[str, Any]:
        return {
            "key": SETTINGS_KEY,
            "schema_version": SETTINGS_VERSION,
            "path": str(self.db.path),
            "retention": self.retention,
            "retention_options": list(RETENTION_OPTIONS),
        }


__all__ = ["SettingsManager", "ChangeCallback"]
