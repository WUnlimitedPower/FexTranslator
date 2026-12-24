"""Portable settings/glossary/history backup and restore helpers.

Two backup flavours exist:

* ``export_backup`` / ``import_backup`` – a JSON document containing settings
  and glossary (plus optional history, style examples and corrections).  This
  is what the CLI ``export``/``import`` commands use.
* ``backup_database`` / ``restore_database`` – a consistent copy of the SQLite
  file itself, delegating to :class:`fex.storage.database.Database`.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from fex.core.errors import StorageError, ValidationError
from fex.core.paths import AppPaths
from fex.storage.database import Database

BACKUP_FORMAT = "fex-backup"
BACKUP_VERSION = 1


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _db_of(storage_or_db: Any) -> Database:
    if isinstance(storage_or_db, Database):
        return storage_or_db
    db = getattr(storage_or_db, "db", None)
    if isinstance(db, Database):
        return db
    db = getattr(storage_or_db, "database", None)
    if isinstance(db, Database):
        return db
    raise ValidationError("A storage facade or Database instance is required.")


def _write_json(path: str | Path, payload: Mapping[str, Any]) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def export_backup(
    storage: Any,
    *,
    include_history: bool = False,
    include_style_examples: bool = False,
    include_corrections: bool = False,
) -> dict[str, Any]:
    """Return a JSON-serialisable backup of the requested data sections."""
    db = _db_of(storage)
    settings_manager = getattr(storage, "settings", None)
    settings: dict[str, Any] = {}
    if settings_manager is not None:
        if hasattr(settings_manager, "export"):
            settings = dict(settings_manager.export())
        elif hasattr(settings_manager, "all"):
            settings = dict(settings_manager.all())
        elif isinstance(settings_manager, Mapping):
            settings = dict(settings_manager)
    glossary: list[dict[str, Any]] = []
    repo = getattr(storage, "glossary", None)
    if repo is not None:
        if hasattr(repo, "export_records"):
            glossary = list(repo.export_records())
        elif hasattr(repo, "list"):
            glossary = [dict(item) for item in repo.list()]
    payload: dict[str, Any] = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "created_at": _iso_now(),
        "app": "Fex Translator",
        "database_schema": getattr(db, "schema_version", 0),
        "settings": settings,
        "glossary": glossary,
    }
    if include_history:
        history_repo = getattr(storage, "history", None)
        if history_repo is not None:
            if hasattr(history_repo, "export_records"):
                payload["history"] = list(history_repo.export_records())
            elif hasattr(history_repo, "list"):
                payload["history"] = [dict(item) for item in history_repo.list()]
            else:  # pragma: no cover - defensive
                payload["history"] = []
        else:
            payload["history"] = []
    if include_style_examples:
        repo_examples = getattr(storage, "style_examples", None)
        payload["style_examples"] = (
            [dict(item) for item in repo_examples.list()] if repo_examples is not None else []
        )
    if include_corrections:
        corrections_repo = getattr(storage, "corrections", None)
        payload["corrections"] = (
            [dict(item) for item in corrections_repo.list()]
            if corrections_repo is not None
            else []
        )
    payload["counts"] = {
        "glossary": len(glossary),
        "history": len(payload.get("history", [])),
    }
    return payload


def write_backup_file(path: str | Path, payload: Mapping[str, Any]) -> Path:
    """Write a backup JSON file with UTF-8 encoding and mode 0600."""
    if not isinstance(payload, Mapping):
        raise ValidationError("Backup payload must be a mapping.")
    return _write_json(path, payload)


def read_backup_file(source: str | Path | Mapping[str, Any]) -> dict[str, Any]:
    """Read a backup from a path (or accept an already-parsed mapping)."""
    if isinstance(source, Mapping):
        return dict(source)
    path = Path(source).expanduser()
    if not path.is_file():
        raise StorageError(f"Backup file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise StorageError(f"Backup is not valid JSON: {path}") from exc
    if not isinstance(data, dict):
        raise StorageError(f"Backup JSON must be an object: {path}")
    return data


def import_backup(
    storage: Any,
    source: str | Path | Mapping[str, Any],
    *,
    import_settings: bool = True,
    import_glossary: bool = True,
    import_history: bool = False,
    replace_glossary: bool = False,
    replace_history: bool = False,
) -> dict[str, Any]:
    """Restore a JSON backup produced by :func:`export_backup`.

    Returns per-section reports; never touches secret files or Telegram state.
    """
    payload = read_backup_file(source)
    fmt = payload.get("format")
    if fmt not in (None, BACKUP_FORMAT):
        raise ValidationError(f"Unsupported backup format: {fmt!r}")
    has_any = any(key in payload for key in ("settings", "glossary", "history"))
    if not has_any:
        raise ValidationError("Backup contains no settings, glossary or history.")
    report: dict[str, Any] = {"settings": {}, "glossary": {}, "history": {}}
    if import_settings and isinstance(payload.get("settings"), Mapping):
        settings_manager = getattr(storage, "settings", None)
        if settings_manager is None:
            raise StorageError("Storage has no settings manager.")
        if hasattr(settings_manager, "import_"):
            settings_manager.import_(payload["settings"])
        elif hasattr(settings_manager, "update"):
            settings_manager.update(payload["settings"])
        else:
            from fex.core.settings_schema import validate_settings

            for key, value in validate_settings(payload["settings"]).items():
                if hasattr(settings_manager, "set"):
                    settings_manager.set(key, value)
        report["settings"] = {"imported": True}
    if import_glossary and "glossary" in payload:
        glossary_repo = getattr(storage, "glossary", None)
        if glossary_repo is None:
            raise StorageError("Storage has no glossary repository.")
        entries = payload.get("glossary") or []
        if not isinstance(entries, list):
            raise ValidationError("Backup glossary must be a list.")
        report["glossary"] = glossary_repo.import_entries(
            entries, replace=replace_glossary
        )
    if import_history and "history" in payload:
        history_repo = getattr(storage, "history", None)
        if history_repo is None:
            raise StorageError("Storage has no history repository.")
        entries = payload.get("history") or []
        if not isinstance(entries, list):
            raise ValidationError("Backup history must be a list.")
        report["history"] = history_repo.import_records(
            entries, replace=replace_history
        )
    # Optional sections are imported when present, one row at a time.
    style_repo = getattr(storage, "style_examples", None)
    if style_repo is not None and isinstance(payload.get("style_examples"), list):
        added = 0
        for item in payload["style_examples"]:
            if not isinstance(item, Mapping):
                continue
            try:
                style_repo.add(item.get("text", ""), item.get("label", "neutral"))
                added += 1
            except Exception:
                continue
        report["style_examples"] = {"imported": added}
    corrections_repo = getattr(storage, "corrections", None)
    if corrections_repo is not None and isinstance(payload.get("corrections"), list):
        added = 0
        for item in payload["corrections"]:
            if not isinstance(item, Mapping):
                continue
            try:
                corrections_repo.add(
                    item.get("source", ""),
                    item.get("machine", ""),
                    item.get("corrected", ""),
                    item.get("style", "natural"),
                    item.get("notes", ""),
                )
                added += 1
            except Exception:
                continue
        report["corrections"] = {"imported": added}
    return report


def backup_database(storage_or_db: Any, target: str | Path | None = None) -> Path:
    """Create a consistent SQLite backup (safe while other processes read)."""
    return _db_of(storage_or_db).backup(target)


def restore_database(storage_or_db: Any, source: str | Path) -> Path:
    """Restore the SQLite database from a Fex backup file."""
    return _db_of(storage_or_db).restore(source)


def clear_data(storage: Any, *, keep_settings: bool = False) -> dict[str, Any]:
    """Delete all application data while preserving the schema.

    With ``keep_settings=True`` the settings document survives; otherwise the
    documented defaults are re-written immediately.
    """
    db = _db_of(storage)
    counts = db.clear_all(keep_settings=keep_settings)
    if not keep_settings:
        settings_manager = getattr(storage, "settings", None)
        ensure = getattr(settings_manager, "ensure_persisted", None)
        if callable(ensure):
            try:
                ensure()
            except Exception:
                pass
    return {"database": counts, "settings_kept": bool(keep_settings)}


def export_to_file(
    storage: Any,
    path: str | Path,
    *,
    include_history: bool = False,
    include_style_examples: bool = False,
    include_corrections: bool = False,
) -> Path:
    payload = export_backup(
        storage,
        include_history=include_history,
        include_style_examples=include_style_examples,
        include_corrections=include_corrections,
    )
    return write_backup_file(path, payload)


def resolve_storage_paths(paths: Any = None) -> AppPaths:
    if isinstance(paths, AppPaths):
        return paths
    if paths is None:
        return AppPaths.default()
    return AppPaths.for_root(Path(paths))


__all__ = [
    "BACKUP_FORMAT",
    "BACKUP_VERSION",
    "export_backup",
    "write_backup_file",
    "read_backup_file",
    "import_backup",
    "backup_database",
    "restore_database",
    "clear_data",
    "export_to_file",
]
