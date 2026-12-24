"""User-labelled Persian style examples (colloquial / neutral / formal)."""

from __future__ import annotations

from typing import Any, Mapping

from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.storage.common import Record, resolve_db
from fex.storage.database import Database, now_iso, now_ts
from fex.storage.errors import NotFoundError

# The schema/CHECK constraint and FexService.add_style_example use the
# "colloquial" label; the analyzer's internal class name is "conversational".
STYLE_LABELS: tuple[str, ...] = ("colloquial", "neutral", "formal")
_LABEL_ALIASES: dict[str, str] = {
    "conversational": "colloquial",
    "spoken": "colloquial",
    "formal/literary": "formal",
    "literary": "formal",
    "standard": "neutral",
}
MAX_EXAMPLE_CHARS = 2000


class StyleExampleRepository:
    """Storage for examples used to (re)train the offline style analyzer."""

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

    @staticmethod
    def _record(row: Any) -> Record:
        return Record(
            {
                "id": int(row["id"]),
                "text": str(row["text"]),
                "label": str(row["label"]),
                "source": str(row["source"] or "user"),
                "created_at": str(row["created_at"]),
                "created_ts": float(row["created_ts"]),
            }
        )

    @staticmethod
    def _normalise_label(label: Any) -> str:
        value = str(label if label is not None else "").strip().lower()
        value = _LABEL_ALIASES.get(value, value)
        if value not in STYLE_LABELS:
            raise ValidationError(
                f"Style label must be one of {', '.join(STYLE_LABELS)}; got {value!r}."
            )
        return value

    def add(self, text: str, label: str, *, source: str = "user") -> Record:
        """Add an example.  Exact duplicates are returned instead of failing."""
        cleaned = str(text if text is not None else "").strip()[:MAX_EXAMPLE_CHARS]
        if not cleaned:
            raise ValidationError("Style example text cannot be empty.")
        clean_label = self._normalise_label(label)
        existing = self.db.fetch_one(
            "SELECT * FROM style_examples WHERE text = ? AND label = ?", (cleaned, clean_label)
        )
        if existing is not None:
            return self._record(existing)
        stamp = now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO style_examples(text, label, source, created_at, created_ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (cleaned, clean_label, str(source or "user"), stamp, now_ts()),
            )
        row = self.db.fetch_one(
            "SELECT * FROM style_examples WHERE text = ? AND label = ?", (cleaned, clean_label)
        )
        assert row is not None
        return self._record(row)

    def get(self, example_id: int) -> Record | None:
        row = self.db.fetch_one("SELECT * FROM style_examples WHERE id = ?", (int(example_id),))
        return self._record(row) if row is not None else None

    def list(
        self, *, label: str | None = None, limit: int | None = None
    ) -> list[Record]:
        sql = "SELECT * FROM style_examples"
        params: list[Any] = []
        if label is not None:
            sql += " WHERE label = ?"
            params.append(self._normalise_label(label))
        sql += " ORDER BY created_ts DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(0, int(limit)))
        return [self._record(row) for row in self.db.fetch_all(sql, params)]

    def count(self, *, label: str | None = None) -> int:
        if label is None:
            row = self.db.fetch_one("SELECT COUNT(*) AS n FROM style_examples")
        else:
            row = self.db.fetch_one(
                "SELECT COUNT(*) AS n FROM style_examples WHERE label = ?",
                (self._normalise_label(label),),
            )
        return int(row["n"]) if row is not None else 0

    def delete(self, example_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM style_examples WHERE id = ?", (int(example_id),)
            )
            return int(cur.rowcount or 0) > 0

    def clear(self, *, label: str | None = None) -> int:
        with self.db.transaction() as conn:
            if label is None:
                cur = conn.execute("DELETE FROM style_examples")
            else:
                cur = conn.execute(
                    "DELETE FROM style_examples WHERE label = ?",
                    (self._normalise_label(label),),
                )
            deleted = max(int(cur.rowcount or 0), 0)
            if label is None:
                try:
                    conn.execute("DELETE FROM sqlite_sequence WHERE name = 'style_examples'")
                except Exception:
                    pass
        return deleted

    def require(self, example_id: int) -> Record:
        record = self.get(example_id)
        if record is None:
            raise NotFoundError(f"Style example {example_id} was not found.")
        return record

    def examples_for_training(self) -> list[tuple[str, str]]:
        return [(row["text"], row["label"]) for row in self.list()]


__all__ = ["StyleExampleRepository", "STYLE_LABELS"]
