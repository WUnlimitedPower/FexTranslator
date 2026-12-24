"""Usage statistics that stay intact when translation history is disabled."""

from __future__ import annotations

import json
from typing import Any

from fex.core.paths import AppPaths
from fex.storage.common import Record, resolve_db
from fex.storage.database import Database, now_iso, now_ts, parse_json

# Prefixes for per-style / per-engine / per-quality counters stored in the same
# key/value table.  Keeping them prefixed makes the table easy to extend.
_STYLE_PREFIX = "style:"
_ENGINE_PREFIX = "engine:"
_QUALITY_PREFIX = "quality:"


def _as_int(value: Any) -> int:
    try:
        return int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


class StatsRepository:
    """Aggregated counters and a small recent-activity log (no content)."""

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

    # ------------------------------------------------------------- internals
    def _increment(self, conn: Any, key: str, amount: float) -> None:
        conn.execute(
            "INSERT INTO usage_stats(key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = value + excluded.value, "
            "updated_at = excluded.updated_at",
            (str(key), float(amount), now_iso()),
        )

    def _counters(self) -> dict[str, float]:
        rows = self.db.fetch_all("SELECT key, value FROM usage_stats")
        return {str(row["key"]): _as_float(row["value"]) for row in rows}

    @staticmethod
    def _activity_record(row: Any) -> Record:
        return Record(
            {
                "id": int(row["id"]),
                "kind": str(row["kind"]),
                "message": str(row["message"] or ""),
                "detail": str(row["detail"] or ""),
                "meta": parse_json(row["meta"], {}) or {},
                "created_at": str(row["created_at"]),
                "created_ts": float(row["created_ts"]),
            }
        )

    # --------------------------------------------------------------- recording
    def record_translation(
        self,
        words: Any = 0,
        chars: Any = 0,
        segments: Any = 0,
        duration_ms: Any = 0.0,
        target_words: Any = 0,
        target_chars: Any = 0,
        style: str = "",
        engine: str = "",
        quality_status: str = "",
        history_id: int | None = None,
        source_words: Any = None,
        source_chars: Any = None,
        **extra: Any,
    ) -> Record:
        """Count one completed translation and append a content-free activity row."""
        if words in (0, None) and source_words is not None:
            words = source_words
        if chars in (0, None) and source_chars is not None:
            chars = source_chars
        counts = {
            "words": _as_int(words),
            "chars": _as_int(chars),
            "segments": _as_int(segments),
            "duration_ms": _as_float(duration_ms),
            "target_words": _as_int(target_words),
            "target_chars": _as_int(target_chars),
        }
        style_value = str(style or "").strip()
        engine_value = str(engine or "").strip()
        quality_value = str(quality_status or "").strip()
        detail: dict[str, Any] = {**counts}
        if history_id is not None:
            detail["history_id"] = _as_int(history_id)
        if style_value:
            detail["style"] = style_value
        if engine_value:
            detail["engine"] = engine_value
        if quality_value:
            detail["quality_status"] = quality_value
        stamp = now_iso()
        with self.db.transaction() as conn:
            self._increment(conn, "translations", 1)
            for key, value in counts.items():
                self._increment(conn, key, value)
            if style_value:
                self._increment(conn, f"{_STYLE_PREFIX}{style_value}", 1)
            if engine_value:
                self._increment(conn, f"{_ENGINE_PREFIX}{engine_value}", 1)
            if quality_value:
                self._increment(conn, f"{_QUALITY_PREFIX}{quality_value}", 1)
            conn.execute(
                "INSERT INTO activity(kind, message, detail, meta, created_at, created_ts) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "translation",
                    f"Translated {counts['words']} word{'s' if counts['words'] != 1 else ''}",
                    json.dumps(detail, ensure_ascii=False),
                    json.dumps(
                        {
                            "style": style_value,
                            "engine": engine_value,
                            "quality_status": quality_value,
                            "history_id": history_id,
                        },
                        ensure_ascii=False,
                    ),
                    stamp,
                    now_ts(),
                ),
            )
        return Record(
            {
                "kind": "translation",
                **counts,
                "style": style_value,
                "engine": engine_value,
                "quality_status": quality_value,
                "history_id": history_id,
                "created_at": stamp,
            }
        )

    def record(self, *args: Any, **kwargs: Any) -> Record:
        """Alias for :meth:`record_translation`."""
        return self.record_translation(*args, **kwargs)

    def record_activity(
        self,
        kind: str,
        message: str = "",
        *,
        detail: Any = None,
        meta: Any = None,
    ) -> Record:
        """Append a generic, content-free activity row (used by CLI/API tests)."""
        stamp = now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO activity(kind, message, detail, meta, created_at, created_ts) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(kind or "activity"),
                    str(message or ""),
                    detail if isinstance(detail, str) else json.dumps(detail or {}, ensure_ascii=False),
                    json.dumps(meta or {}, ensure_ascii=False),
                    stamp,
                    now_ts(),
                ),
            )
            new_id = int(cur.lastrowid or 0)
        row = self.db.fetch_one("SELECT * FROM activity WHERE id = ?", (new_id,))
        assert row is not None
        return self._activity_record(row)

    # ----------------------------------------------------------------- reading
    def counters(self) -> dict[str, float]:
        return self._counters()

    def summary(self) -> dict[str, Any]:
        raw = self._counters()
        translations = _as_int(raw.get("translations", 0))
        words = _as_int(raw.get("words", 0))
        chars = _as_int(raw.get("chars", 0))
        segments = _as_int(raw.get("segments", 0))
        duration_ms = _as_float(raw.get("duration_ms", 0.0))
        target_words = _as_int(raw.get("target_words", 0))
        target_chars = _as_int(raw.get("target_chars", 0))
        styles = {
            key[len(_STYLE_PREFIX):]: _as_int(value)
            for key, value in raw.items()
            if key.startswith(_STYLE_PREFIX)
        }
        engines = {
            key[len(_ENGINE_PREFIX):]: _as_int(value)
            for key, value in raw.items()
            if key.startswith(_ENGINE_PREFIX)
        }
        quality = {
            "acceptable": 0,
            "needs_review": 0,
            "not_acceptable": 0,
        }
        for key, value in raw.items():
            if key.startswith(_QUALITY_PREFIX):
                quality[key[len(_QUALITY_PREFIX):]] = _as_int(value)
        activity_count = 0
        last_row = self.db.fetch_one(
            "SELECT * FROM activity ORDER BY created_ts DESC, id DESC LIMIT 1"
        )
        count_row = self.db.fetch_one("SELECT COUNT(*) AS n FROM activity")
        if count_row is not None:
            activity_count = int(count_row["n"])
        recent = self.recent(limit=1)
        return {
            "translations": translations,
            "words": words,
            "chars": chars,
            "segments": segments,
            "duration_ms": round(duration_ms, 3),
            "duration_seconds": round(duration_ms / 1000.0, 3),
            "avg_duration_ms": round(duration_ms / translations, 3) if translations else 0.0,
            "target_words": target_words,
            "target_chars": target_chars,
            "styles": styles,
            "engines": engines,
            "quality": quality,
            "activity_count": activity_count,
            "last_activity": self._activity_record(last_row) if last_row is not None else None,
            "recent": recent,
            "history_independent": True,
        }

    def recent(self, limit: int = 10) -> list[Record]:
        lim = max(0, int(limit))
        rows = self.db.fetch_all(
            "SELECT * FROM activity ORDER BY created_ts DESC, id DESC LIMIT ?", (lim,)
        )
        return [self._activity_record(row) for row in rows]

    def count_activity(self) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS n FROM activity")
        return int(row["n"]) if row is not None else 0

    # ------------------------------------------------------------------ reset
    def reset(self) -> dict[str, int]:
        """Clear all counters and activity rows, keeping history/glossary intact."""
        with self.db.transaction() as conn:
            counters_cur = conn.execute("DELETE FROM usage_stats")
            activity_cur = conn.execute("DELETE FROM activity")
            try:
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'activity'")
            except Exception:
                pass
        return {
            "counters": max(int(counters_cur.rowcount or 0), 0),
            "activity": max(int(activity_cur.rowcount or 0), 0),
        }


__all__ = ["StatsRepository"]
