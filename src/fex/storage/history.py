"""Translation history repository.

History retention is part of the product contract: the default is exactly ten
records, ``0`` disables history completely, ``-1`` means unlimited, and the
other supported values are 0/10/25/50/100.  Retention is enforced inside the
same transaction as the insert so a cap can never be observed as exceeded.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.core.settings_schema import RETENTION_OPTIONS
from fex.storage.common import Record, clamp_limit, like_pattern, resolve_db
from fex.storage.database import Database, now_iso, now_ts, parse_json

_DEFAULT_RETENTION = 10


class HistoryRepository:
    """CRUD and retention for the ``history`` table."""

    def __init__(
        self,
        first: Database | AppPaths | None = None,
        second: Any = None,
        *,
        db: Database | None = None,
        paths: AppPaths | None = None,
        settings: Any = None,
    ) -> None:
        self.db, settings = resolve_db(first, second, db=db, paths=paths)
        self.paths: AppPaths = self.db.paths
        self._settings = settings

    # ------------------------------------------------------------- settings
    def bind_settings(self, settings: Any) -> "HistoryRepository":
        """Attach the settings manager used to read the retention policy."""
        self._settings = settings
        return self

    def _settings_manager(self) -> Any:
        if self._settings is None:
            from fex.storage.settings import SettingsManager

            self._settings = SettingsManager(self.paths, db=self.db)
        return self._settings

    def retention(self) -> int:
        manager = self._settings_manager()
        try:
            value = int(manager.get("history.retention", _DEFAULT_RETENTION))
        except Exception:
            value = _DEFAULT_RETENTION
        return value if value in RETENTION_OPTIONS else _DEFAULT_RETENTION

    @property
    def enabled(self) -> bool:
        return self.retention() != 0

    def _retention(self) -> int:
        """Backwards-compatible alias used by some demo/tests."""
        return self.retention()

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _record(row: Any) -> Record:
        data = dict(row)
        data["meta"] = parse_json(data.get("meta"), {}) or {}
        data["rewritten"] = bool(data.get("rewritten", 0))
        if data.get("quality_score") is not None:
            data["quality_score"] = float(data["quality_score"])
        return Record(data)

    def _insert_row(
        self,
        conn: Any,
        *,
        source_text: str,
        translation: str,
        style: str,
        engine: str,
        source_lang: str,
        target_lang: str,
        quality_score: float | None,
        quality_status: str,
        duration_ms: float,
        word_count: int,
        char_count: int,
        segment_count: int,
        rewritten: bool,
        meta: Mapping[str, Any] | None,
        created_at: str | None = None,
        created_ts: float | None = None,
    ) -> int:
        ts = float(created_ts if created_ts is not None else now_ts())
        created = created_at or now_iso()
        cur = conn.execute(
            "INSERT INTO history(created_at, created_ts, source, translation, style, engine, "
            "source_lang, target_lang, quality_score, quality_status, duration_ms, word_count, "
            "char_count, segment_count, rewritten, meta) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                created,
                ts,
                source_text,
                translation,
                style or "natural",
                engine or "",
                source_lang or "en",
                target_lang or "fa",
                quality_score,
                quality_status or "",
                float(duration_ms or 0.0),
                int(word_count or 0),
                int(char_count or 0),
                int(segment_count or 0),
                1 if rewritten else 0,
                json.dumps(dict(meta or {}), ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid or 0)

    @staticmethod
    def _trim_rows(conn: Any, retention: int) -> int:
        """Delete rows beyond the newest *retention* records (already in a tx)."""
        if retention == -1:
            return 0
        if retention == 0:
            cur = conn.execute("DELETE FROM history")
            return max(int(cur.rowcount or 0), 0)
        cur = conn.execute(
            "DELETE FROM history WHERE id NOT IN ("
            "SELECT id FROM history ORDER BY created_ts DESC, id DESC LIMIT ?)",
            (int(retention),),
        )
        return max(int(cur.rowcount or 0), 0)

    # ----------------------------------------------------------------- write
    def add(
        self,
        source_text: str | None = None,
        translation: str = "",
        *,
        source: str | None = None,
        target: str | None = None,
        style: str = "natural",
        engine: str = "",
        source_lang: str = "en",
        target_lang: str = "fa",
        quality_score: float | None = None,
        quality_status: str = "",
        duration_ms: float = 0.0,
        word_count: int = 0,
        char_count: int = 0,
        segment_count: int = 0,
        rewritten: bool = False,
        meta: Mapping[str, Any] | None = None,
        created_at: str | None = None,
        created_ts: float | None = None,
    ) -> int | None:
        """Insert one history row; returns ``None`` when history is disabled."""
        if source_text is None:
            source_text = source or ""
        if target is not None and not translation:
            translation = target
        source_text = str(source_text)
        translation = str(translation or "")
        if not source_text.strip():
            raise ValidationError("History source text cannot be empty.")
        retention = self.retention()
        if retention == 0:
            return None
        try:
            qscore = None if quality_score is None else float(quality_score)
        except (TypeError, ValueError):
            qscore = None
        with self.db.transaction() as conn:
            new_id = self._insert_row(
                conn,
                source_text=source_text,
                translation=translation,
                style=style,
                engine=engine,
                source_lang=source_lang,
                target_lang=target_lang,
                quality_score=qscore,
                quality_status=quality_status,
                duration_ms=duration_ms,
                word_count=word_count,
                char_count=char_count,
                segment_count=segment_count,
                rewritten=rewritten,
                meta=meta,
                created_at=created_at,
                created_ts=created_ts,
            )
            self._trim_rows(conn, retention)
        return new_id

    def add_many(self, entries: Iterable[Mapping[str, Any]]) -> list[int]:
        """Insert several records, returning the new ids."""
        ids: list[int] = []
        for entry in entries:
            data = dict(entry)
            new_id = self.add(
                source_text=data.get("source_text", data.get("source", "")),
                translation=data.get("translation", data.get("target", "")),
                style=data.get("style", "natural"),
                engine=data.get("engine", ""),
                source_lang=data.get("source_lang", "en"),
                target_lang=data.get("target_lang", "fa"),
                quality_score=data.get("quality_score"),
                quality_status=data.get("quality_status", ""),
                duration_ms=data.get("duration_ms", 0.0),
                word_count=data.get("word_count", 0),
                char_count=data.get("char_count", 0),
                segment_count=data.get("segment_count", 0),
                rewritten=bool(data.get("rewritten", False)),
                meta=data.get("meta") if isinstance(data.get("meta"), Mapping) else None,
            )
            if new_id is not None:
                ids.append(new_id)
        return ids

    def enforce_retention(self, retention: int | None = None) -> int:
        """Immediately apply a retention limit; returns the number deleted."""
        if retention is None:
            value = self.retention()
        else:
            try:
                value = int(retention)
            except (TypeError, ValueError) as exc:
                raise ValidationError("History retention must be an integer.") from exc
        if value not in RETENTION_OPTIONS:
            # Unsupported values fall back to the documented default rather
            # than breaking an already-completed translation.
            value = _DEFAULT_RETENTION
        with self.db.transaction() as conn:
            return self._trim_rows(conn, value)

    def trim(self, retention: int | None = None) -> int:
        """Alias for :meth:`enforce_retention`."""
        return self.enforce_retention(retention)

    # ------------------------------------------------------------------ read
    def count(self) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS n FROM history")
        return int(row["n"]) if row is not None else 0

    def list(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        search: str | None = None,
    ) -> list[Record]:
        """Return history records, newest first."""
        sql = "SELECT * FROM history"
        params: list[Any] = []
        if search:
            pattern = like_pattern(search)
            sql += (
                " WHERE source LIKE ? ESCAPE '\\' OR translation LIKE ? ESCAPE '\\'"
                " OR engine LIKE ? ESCAPE '\\'"
            )
            params.extend([pattern, pattern, pattern])
        sql += " ORDER BY created_ts DESC, id DESC"
        lim = clamp_limit(limit)
        if lim is not None:
            sql += " LIMIT ?"
            params.append(lim)
            if offset:
                sql += " OFFSET ?"
                params.append(max(0, int(offset)))
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(max(0, int(offset)))
        return [self._record(row) for row in self.db.fetch_all(sql, params)]

    def recent(self, limit: int = 10) -> list[Record]:
        return self.list(limit=max(0, int(limit)))

    def get(self, history_id: int) -> Record | None:
        row = self.db.fetch_one("SELECT * FROM history WHERE id = ?", (int(history_id),))
        return self._record(row) if row is not None else None

    def export(self) -> list[Record]:
        return self.list()

    def delete(self, history_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM history WHERE id = ?", (int(history_id),))
            return int(cur.rowcount or 0) > 0

    def clear(self) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM history")
            deleted = max(int(cur.rowcount or 0), 0)
            try:  # restart ids at 1 after a full clear
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'history'")
            except Exception:
                pass
        return deleted

    # ------------------------------------------------------------- transport
    def export_records(self) -> list[dict[str, Any]]:
        return [record.to_dict() for record in self.list()]

    def import_records(
        self, records: Iterable[Mapping[str, Any]], *, replace: bool = False
    ) -> dict[str, int]:
        """Bulk-import exported records, preserving timestamps when present."""
        items = [dict(item) for item in records or [] if isinstance(item, Mapping)]
        inserted = 0
        with self.db.transaction() as conn:
            removed = 0
            if replace:
                cur = conn.execute("DELETE FROM history")
                removed = max(int(cur.rowcount or 0), 0)
            for data in items:
                source_text = data.get("source_text", data.get("source", ""))
                if not str(source_text).strip():
                    continue
                self._insert_row(
                    conn,
                    source_text=str(source_text),
                    translation=str(data.get("translation", data.get("target", "")) or ""),
                    style=str(data.get("style", "natural") or "natural"),
                    engine=str(data.get("engine", "") or ""),
                    source_lang=str(data.get("source_lang", "en") or "en"),
                    target_lang=str(data.get("target_lang", "fa") or "fa"),
                    quality_score=data.get("quality_score"),
                    quality_status=str(data.get("quality_status", "") or ""),
                    duration_ms=data.get("duration_ms", 0.0),
                    word_count=data.get("word_count", 0),
                    char_count=data.get("char_count", 0),
                    segment_count=data.get("segment_count", 0),
                    rewritten=bool(data.get("rewritten", False)),
                    meta=data.get("meta") if isinstance(data.get("meta"), Mapping) else None,
                    created_at=data.get("created_at"),
                    created_ts=data.get("created_ts"),
                )
                inserted += 1
            trimmed = self._trim_rows(conn, self.retention())
        return {"imported": inserted, "removed": removed, "trimmed": trimmed}


__all__ = ["HistoryRepository"]
