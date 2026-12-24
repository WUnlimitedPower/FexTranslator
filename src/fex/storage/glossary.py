"""Terminology / glossary repository.

Entries use the shared :class:`fex.core.contracts.GlossaryEntry` shape.  The
repository returns :class:`GlossaryRecord` (a small subclass that also behaves
like a mapping) so the pipeline can consume ``entry.source`` while the CLI and
HTTP API can serialise the same objects with ``to_dict()``.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from fex.core.contracts import GlossaryEntry
from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.storage.common import like_pattern, resolve_db
from fex.storage.database import Database, now_iso, parse_bool
from fex.storage.errors import DuplicateEntryError, NotFoundError

GLOSSARY_FIELDS: tuple[str, ...] = (
    "source",
    "target",
    "preserve",
    "case_sensitive",
    "category",
    "notes",
    "enabled",
)
_BOOL_FIELDS = ("preserve", "case_sensitive", "enabled")

# Seeded on the first run only.  The marker lives in ``app_meta`` and is removed
# by a full "clear data", in which case the defaults are re-created.
DEFAULT_GLOSSARY_SEED_VERSION = 1
DEFAULT_GLOSSARY: tuple[dict[str, Any], ...] = (
    {  # product / brand names are kept exactly as written
        "source": "Fex Translator",
        "target": "Fex Translator",
        "preserve": True,
        "case_sensitive": True,
        "category": "brand",
        "notes": "Product name — keep unchanged.",
    },
    {
        "source": "Unlimited Power",
        "target": "Unlimited Power",
        "preserve": True,
        "case_sensitive": True,
        "category": "brand",
        "notes": "Creator name — keep unchanged.",
    },
    {"source": "Fex", "target": "Fex", "preserve": True, "case_sensitive": True, "category": "brand"},
    {"source": "settings", "target": "تنظیمات", "category": "ui"},
    {"source": "language", "target": "زبان", "category": "ui"},
    {"source": "translation", "target": "ترجمه", "category": "ui"},
    {"source": "translator", "target": "مترجم", "category": "ui"},
    {"source": "history", "target": "تاریخچه", "category": "ui"},
    {"source": "help", "target": "راهنما", "category": "ui"},
    {"source": "quality", "target": "کیفیت", "category": "ui"},
    {"source": "style", "target": "سبک", "category": "ui"},
    {"source": "glossary", "target": "واژه‌نامه", "category": "ui"},
    {"source": "file", "target": "فایل", "category": "ui"},
    {"source": "folder", "target": "پوشه", "category": "ui"},
    {"source": "save", "target": "ذخیره", "category": "ui"},
    {"source": "cancel", "target": "انصراف", "category": "ui"},
    {"source": "delete", "target": "حذف", "category": "ui"},
    {"source": "search", "target": "جستجو", "category": "ui"},
    {"source": "copy", "target": "کپی", "category": "ui"},
    {"source": "paste", "target": "چسباندن", "category": "ui"},
    {"source": "download", "target": "دانلود", "category": "ui"},
    {"source": "upload", "target": "بارگذاری", "category": "ui"},
    {"source": "offline", "target": "آفلاین", "category": "ui"},
    {"source": "online", "target": "آنلاین", "category": "ui"},
    {"source": "privacy", "target": "حریم خصوصی", "category": "ui"},
    {"source": "error", "target": "خطا", "category": "ui"},
    {"source": "warning", "target": "هشدار", "category": "ui"},
    {"source": "New Game", "target": "بازی جدید", "category": "game"},
    {"source": "Load Game", "target": "بارگذاری بازی", "category": "game"},
    {"source": "Save Game", "target": "ذخیره بازی", "category": "game"},
    {
        "source": "guild",
        "target": "گیلد",
        "category": "game",
        "notes": "Gaming community term.",
    },
    {
        "source": "hit points",
        "target": "نقطهٔ سلامتی",
        "category": "game",
        "notes": "HP; keep the abbreviation in source.",
    },
    {
        "source": "patch notes",
        "target": "یادداشت‌های وصله",
        "category": "game",
    },
    {
        "source": "player_name",
        "target": "",
        "preserve": True,
        "case_sensitive": True,
        "category": "placeholder",
    },
    {
        "source": "NPC",
        "target": "",
        "preserve": True,
        "case_sensitive": True,
        "category": "game",
    },
    {"source": "Firefox", "target": "فایرفاکس", "category": "technical"},
)

_MAX_TEXT = 500


class GlossaryRecord(GlossaryEntry):
    """``GlossaryEntry`` with mapping access for convenient serialisation."""

    def __getitem__(self, key: str) -> Any:
        if key not in GLOSSARY_FIELDS and key != "id":
            raise KeyError(key)
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def keys(self) -> list[str]:
        return ["id", *GLOSSARY_FIELDS]

    def values(self) -> list[Any]:
        return [self[k] for k in self.keys()]

    def items(self) -> list[tuple[str, Any]]:
        return [(k, self[k]) for k in self.keys()]

    def __iter__(self):
        return iter(self.keys())

    def as_dict(self) -> dict[str, Any]:
        return self.to_dict()


def _clean_text(value: Any, *, limit: int = _MAX_TEXT) -> str:
    return str(value if value is not None else "").strip()[:limit]


def _normalise_entry(value: Any, overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Coerce a string/mapping/GlossaryEntry into clean field values."""
    if isinstance(value, GlossaryEntry):
        data: dict[str, Any] = value.to_dict()
    elif isinstance(value, Mapping):
        data = dict(value)
    else:
        data = {"source": value}
    if overrides:
        for key, item in overrides.items():
            if item is not None and key in {*GLOSSARY_FIELDS}:
                data[key] = item
    source = _clean_text(data.get("source"))
    if not source:
        raise ValidationError("Glossary source term cannot be empty.")
    return {
        "source": source,
        "target": _clean_text(data.get("target")),
        "preserve": parse_bool(data.get("preserve", False)),
        "case_sensitive": parse_bool(data.get("case_sensitive", False)),
        "category": _clean_text(data.get("category"), limit=100),
        "notes": _clean_text(data.get("notes")),
        "enabled": parse_bool(data.get("enabled", True)),
    }


def _load_text(source: Any) -> str:
    """Read JSON/CSV from a path, a readable object or an inline string."""
    if hasattr(source, "read"):
        data = source.read()
        return data.decode("utf-8-sig") if isinstance(data, bytes) else str(data)
    if isinstance(source, bytes):
        return source.decode("utf-8-sig")
    if isinstance(source, Path):
        return source.expanduser().read_text(encoding="utf-8-sig")
    text = str(source if source is not None else "")
    if not text.strip():
        return ""
    stripped = text.strip()
    if stripped[:1] in ("{", "[") or "\n" in text or "\r" in text:
        return text
    candidate = Path(text).expanduser()
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8-sig")
    return text


def _atomic_write(path: str | Path, text: str) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


class GlossaryRepository:
    """CRUD, search, seeding and JSON/CSV import/export for terminology."""

    def __init__(
        self,
        first: Database | AppPaths | None = None,
        second: Any = None,
        *,
        db: Database | None = None,
        paths: AppPaths | None = None,
    ) -> None:
        self.db, _ = resolve_db(first, second, db=db, paths=paths)
        self.paths: AppPaths = self.db.paths

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _record(row: Any) -> GlossaryRecord:
        return GlossaryRecord(
            id=int(row["id"]) if row["id"] is not None else None,
            source=str(row["source"]),
            target=str(row["target"] or ""),
            preserve=bool(row["preserve"]),
            case_sensitive=bool(row["case_sensitive"]),
            category=str(row["category"] or ""),
            notes=str(row["notes"] or ""),
            enabled=bool(row["enabled"]),
        )

    @staticmethod
    def _validate_id(entry_id: Any) -> int:
        try:
            return int(entry_id)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Glossary id must be an integer.") from exc

    # ------------------------------------------------------------------ read
    def count(self, *, enabled_only: bool = False, category: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM glossary"
        clauses: list[str] = []
        params: list[Any] = []
        if enabled_only:
            clauses.append("enabled = 1")
        if category:
            clauses.append("category = ?")
            params.append(str(category))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        row = self.db.fetch_one(sql, params)
        return int(row["n"]) if row is not None else 0

    def list(
        self,
        *,
        category: str | None = None,
        enabled_only: bool = False,
        query: str | None = None,
        limit: int | None = None,
    ) -> list[GlossaryRecord]:
        sql = "SELECT * FROM glossary"
        clauses: list[str] = []
        params: list[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(str(category))
        if enabled_only:
            clauses.append("enabled = 1")
        if query:
            pattern = like_pattern(query)
            clauses.append(
                "(source LIKE ? ESCAPE '\\' OR target LIKE ? ESCAPE '\\'"
                " OR category LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern, pattern])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY source COLLATE NOCASE ASC, id ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(0, int(limit)))
        return [self._record(row) for row in self.db.fetch_all(sql, params)]

    def search(self, query: str, *, limit: int | None = None) -> list[GlossaryRecord]:
        return self.list(query=query, limit=limit)

    def get(self, entry_id: int | None = None, *, source: str | None = None) -> GlossaryRecord | None:
        if entry_id is not None:
            row = self.db.fetch_one("SELECT * FROM glossary WHERE id = ?", (self._validate_id(entry_id),))
        elif source is not None:
            row = self.db.fetch_one("SELECT * FROM glossary WHERE source = ?", (str(source),))
        else:
            return None
        return self._record(row) if row is not None else None

    def enabled_entries(self) -> list[GlossaryRecord]:
        return self.list(enabled_only=True)

    # ----------------------------------------------------------------- write
    def add(self, source: Any = None, target: str | None = None, **kwargs: Any) -> GlossaryRecord:
        """Create a new entry; duplicate source terms raise ``DuplicateEntryError``."""
        overrides = {"target": target, **kwargs}
        data = _normalise_entry(source, overrides)
        existing = self.get(source=data["source"])
        if existing is not None:
            raise DuplicateEntryError(f"Glossary term already exists: {data['source']}")
        stamp = now_iso()
        try:
            with self.db.transaction() as conn:
                cur = conn.execute(
                    "INSERT INTO glossary(source, target, preserve, case_sensitive, category, "
                    "notes, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        data["source"],
                        data["target"],
                        1 if data["preserve"] else 0,
                        1 if data["case_sensitive"] else 0,
                        data["category"],
                        data["notes"],
                        1 if data["enabled"] else 0,
                        stamp,
                        stamp,
                    ),
                )
                new_id = int(cur.lastrowid or 0)
        except sqlite3.IntegrityError as exc:
            raise DuplicateEntryError(f"Glossary term already exists: {data['source']}") from exc
        entry = self.get(new_id)
        assert entry is not None
        return entry

    def upsert(self, entry: Any, **kwargs: Any) -> tuple[GlossaryRecord, bool]:
        """Insert or update by exact source term. Returns ``(entry, created)``."""
        data = _normalise_entry(entry, kwargs or None)
        existing = self.get(source=data["source"])
        if existing is None:
            return self.add(data), True
        updated = self.update(existing.id or 0, data)
        return updated, False

    def update(self, entry_id: int, values: Mapping[str, Any] | None = None, **kwargs: Any) -> GlossaryRecord:
        """Update one entry by id; unknown/empty fields raise validation errors."""
        ident = self._validate_id(entry_id)
        current = self.get(ident)
        if current is None:
            raise NotFoundError(f"Glossary entry {ident} was not found.")
        merged: dict[str, Any] = current.to_dict()
        if values is not None:
            if not isinstance(values, Mapping):
                raise ValidationError("Glossary update must be a mapping.")
            merged.update({k: v for k, v in values.items() if k in {*GLOSSARY_FIELDS}})
        merged.update({k: v for k, v in kwargs.items() if k in {*GLOSSARY_FIELDS}})
        data = _normalise_entry(merged)
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE glossary SET source = ?, target = ?, preserve = ?, case_sensitive = ?, "
                    "category = ?, notes = ?, enabled = ?, updated_at = ? WHERE id = ?",
                    (
                        data["source"],
                        data["target"],
                        1 if data["preserve"] else 0,
                        1 if data["case_sensitive"] else 0,
                        data["category"],
                        data["notes"],
                        1 if data["enabled"] else 0,
                        now_iso(),
                        ident,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateEntryError(f"Glossary term already exists: {data['source']}") from exc
        updated = self.get(ident)
        assert updated is not None
        return updated

    def delete(self, entry_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM glossary WHERE id = ?", (self._validate_id(entry_id),))
            return int(cur.rowcount or 0) > 0

    def clear(self) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM glossary")
            deleted = max(int(cur.rowcount or 0), 0)
            try:
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'glossary'")
            except Exception:
                pass
        return deleted

    # ------------------------------------------------------------------ seed
    def seeded(self) -> bool:
        return bool(self.db.meta_get("glossary_seeded"))

    def seed_defaults(self, *, force: bool = False) -> int:
        """Insert the built-in glossary on first run only; returns rows added."""
        if self.seeded() and not force:
            return 0
        stamp = now_iso()
        inserted = 0
        with self.db.transaction() as conn:
            for item in DEFAULT_GLOSSARY:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO glossary(source, target, preserve, case_sensitive, "
                    "category, notes, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        item["source"],
                        item.get("target", ""),
                        1 if item.get("preserve") else 0,
                        1 if item.get("case_sensitive") else 0,
                        item.get("category", ""),
                        item.get("notes", ""),
                        1 if item.get("enabled", True) else 0,
                        stamp,
                        stamp,
                    ),
                )
                inserted += max(int(cur.rowcount or 0), 0)
        self.db.meta_set(
            "glossary_seeded",
            {"version": DEFAULT_GLOSSARY_SEED_VERSION, "seeded_at": stamp},
        )
        return inserted

    # --------------------------------------------------------------- export
    def export_records(
        self, *, category: str | None = None, enabled_only: bool = False
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for entry in self.list(category=category, enabled_only=enabled_only):
            records.append({key: entry.to_dict().get(key) for key in GLOSSARY_FIELDS})
        return records

    def export_json(
        self,
        path: str | Path | None = None,
        *,
        category: str | None = None,
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        payload = self.export_records(category=category, enabled_only=enabled_only)
        if path is not None:
            _atomic_write(
                path,
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
        return payload

    def export_csv(
        self,
        path: str | Path | None = None,
        *,
        category: str | None = None,
        enabled_only: bool = False,
    ) -> str:
        records = self.export_records(category=category, enabled_only=enabled_only)
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(
            buffer,
            fieldnames=list(GLOSSARY_FIELDS),
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    **record,
                    "preserve": "true" if record["preserve"] else "false",
                    "case_sensitive": "true" if record["case_sensitive"] else "false",
                    "enabled": "true" if record["enabled"] else "false",
                }
            )
        text = buffer.getvalue()
        if path is not None:
            _atomic_write(path, text)
        return text

    def export(
        self,
        path: str | Path | None = None,
        *,
        format: str = "json",
        category: str | None = None,
        enabled_only: bool = False,
    ) -> Any:
        """Convenience wrapper: write/return JSON or CSV (format ``json``/``csv``)."""
        fmt = str(format or "json").strip().lower()
        if fmt not in {"json", "csv"}:
            raise ValidationError("Glossary export format must be 'json' or 'csv'.")
        if path is None:
            if fmt == "csv":
                return self.export_csv(None, category=category, enabled_only=enabled_only)
            return self.export_json(None, category=category, enabled_only=enabled_only)
        target = Path(path).expanduser()
        if fmt == "csv":
            self.export_csv(target, category=category, enabled_only=enabled_only)
        else:
            self.export_json(target, category=category, enabled_only=enabled_only)
        return target

    # --------------------------------------------------------------- import
    def import_json(self, source: Any, *, replace: bool = False) -> dict[str, int]:
        """Import a JSON glossary (list or backup document); returns counts."""
        text = _load_text(source)
        if not text.strip():
            raise ValidationError("Glossary JSON import is empty.")
        try:
            payload = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Glossary JSON import is not valid JSON.") from exc
        if isinstance(payload, Mapping):
            for key in ("glossary", "entries", "terms"):
                if key in payload:
                    payload = payload[key]
                    break
            else:
                payload = [payload] if "source" in payload else []
        if not isinstance(payload, list):
            raise ValidationError("Glossary JSON must contain a list of entries.")
        return self._import_entries(payload, replace=replace)

    def import_csv(self, source: Any, *, replace: bool = False) -> dict[str, int]:
        """Import a CSV glossary with source/target (+ optional) columns."""
        text = _load_text(source)
        if not text.strip():
            raise ValidationError("Glossary CSV import is empty.")
        try:
            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames:
                raise ValidationError("Glossary CSV has no header row.")
            raw_rows = [self._normalise_csv_row(row) for row in reader]
        except csv.Error as exc:
            raise ValidationError(f"Glossary CSV could not be parsed: {exc}") from exc
        return self._import_entries(raw_rows, replace=replace)

    def import_file(
        self,
        path: str | Path,
        *,
        format: str | None = None,
        replace: bool = False,
    ) -> dict[str, int]:
        """Import JSON or CSV from a file, detecting the format when omitted."""
        source = Path(path).expanduser()
        if not source.is_file():
            raise ValidationError(f"Glossary import file not found: {source}")
        fmt = (format or "").strip().lower()
        if fmt not in {"json", "csv"}:
            if source.suffix.lower() == ".csv":
                fmt = "csv"
            elif source.suffix.lower() == ".json":
                fmt = "json"
            else:
                head = source.read_text(encoding="utf-8-sig").lstrip()[:1]
                fmt = "json" if head in ("[", "{") else "csv"
        if fmt == "csv":
            return self.import_csv(source, replace=replace)
        return self.import_json(source, replace=replace)

    @staticmethod
    def _normalise_csv_row(row: Mapping[str, Any]) -> dict[str, Any]:
        aliases = {
            "source": ("source", "english", "term", "key", "en"),
            "target": ("target", "persian", "translation", "value", "fa"),
            "preserve": ("preserve",),
            "case_sensitive": ("case_sensitive", "case-sensitive", "case"),
            "category": ("category",),
            "notes": ("notes", "note"),
            "enabled": ("enabled",),
        }
        clean: dict[str, Any] = {}
        lowered = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
        for field, names in aliases.items():
            for name in names:
                if name in lowered:
                    clean[field] = lowered[name]
                    break
        return clean

    def import_entries(
        self, entries: Iterable[Any], *, replace: bool = False
    ) -> dict[str, int]:
        """Public wrapper used by backup restore."""
        return self._import_entries(entries, replace=replace)

    def _import_entries(self, payload: Iterable[Any], *, replace: bool = False) -> dict[str, int]:
        prepared: list[dict[str, Any]] = []
        skipped = 0
        for item in payload:
            try:
                prepared.append(_normalise_entry(item))
            except ValidationError:
                skipped += 1
        removed = 0
        if replace:
            removed = self.clear()
        created = updated = 0
        for data in prepared:
            _entry, was_created = self.upsert(data)
            if was_created:
                created += 1
            else:
                updated += 1
        return {
            "imported": created + updated,
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "removed": removed,
        }


__all__ = [
    "GlossaryRepository",
    "GlossaryRecord",
    "DEFAULT_GLOSSARY",
    "GLOSSARY_FIELDS",
]
