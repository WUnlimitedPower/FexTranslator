"""Human corrections memory: source, machine translation, corrected text."""

from __future__ import annotations

from typing import Any, Mapping

from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.storage.common import Record, like_pattern, resolve_db
from fex.storage.database import Database, now_iso, now_ts
from fex.storage.errors import NotFoundError

_CORRECTION_FIELDS = ("source", "machine", "corrected", "style", "notes")


class CorrectionRepository:
    """CRUD for the ``corrections`` table used as future feedback data."""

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
                "source": str(row["source"]),
                "machine": str(row["machine"] or ""),
                "corrected": str(row["corrected"] or ""),
                "style": str(row["style"] or "natural"),
                "notes": str(row["notes"] or ""),
                "created_at": str(row["created_at"]),
                "created_ts": float(row["created_ts"]),
                "updated_at": str(row["updated_at"]),
            }
        )

    def add(
        self,
        source: str,
        machine: str = "",
        corrected: str = "",
        style: str = "natural",
        notes: str = "",
    ) -> Record:
        source = str(source if source is not None else "").strip()
        corrected = str(corrected if corrected is not None else "").strip()
        if not source:
            raise ValidationError("Correction source cannot be empty.")
        if not corrected:
            raise ValidationError("Correction text cannot be empty.")
        stamp = now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO corrections(source, machine, corrected, style, notes, created_at, "
                "created_ts, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source,
                    str(machine or ""),
                    corrected,
                    str(style or "natural"),
                    str(notes or ""),
                    stamp,
                    now_ts(),
                    stamp,
                ),
            )
            new_id = int(cur.lastrowid or 0)
        record = self.get(new_id)
        assert record is not None
        return record

    def get(self, correction_id: int) -> Record | None:
        row = self.db.fetch_one(
            "SELECT * FROM corrections WHERE id = ?", (int(correction_id),)
        )
        return self._record(row) if row is not None else None

    def require(self, correction_id: int) -> Record:
        record = self.get(correction_id)
        if record is None:
            raise NotFoundError(f"Correction {correction_id} was not found.")
        return record

    def list(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        style: str | None = None,
        search: str | None = None,
    ) -> list[Record]:
        sql = "SELECT * FROM corrections"
        clauses: list[str] = []
        params: list[Any] = []
        if style:
            clauses.append("style = ?")
            params.append(str(style))
        if search:
            pattern = like_pattern(search)
            clauses.append(
                "(source LIKE ? ESCAPE '\\' OR machine LIKE ? ESCAPE '\\'"
                " OR corrected LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern, pattern])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_ts DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(0, int(limit)))
            if offset:
                sql += " OFFSET ?"
                params.append(max(0, int(offset)))
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(max(0, int(offset)))
        return [self._record(row) for row in self.db.fetch_all(sql, params)]

    def count(self) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS n FROM corrections")
        return int(row["n"]) if row is not None else 0

    def search(self, query: str, *, limit: int | None = None) -> list[Record]:
        """Search source/machine/corrected/notes text."""
        return self.list(search=query, limit=limit)

    def update(
        self, correction_id: int, values: Mapping[str, Any] | None = None, **kwargs: Any
    ) -> Record:
        ident = int(correction_id)
        current = self.require(ident)
        merged = current.to_dict()
        if values is not None:
            if not isinstance(values, Mapping):
                raise ValidationError("Correction update must be a mapping.")
            merged.update({k: v for k, v in values.items() if k in _CORRECTION_FIELDS})
        merged.update({k: v for k, v in kwargs.items() if k in _CORRECTION_FIELDS})
        source = str(merged.get("source") or "").strip()
        corrected = str(merged.get("corrected") or "").strip()
        if not source:
            raise ValidationError("Correction source cannot be empty.")
        if not corrected:
            raise ValidationError("Correction text cannot be empty.")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE corrections SET source = ?, machine = ?, corrected = ?, style = ?, "
                "notes = ?, updated_at = ? WHERE id = ?",
                (
                    source,
                    str(merged.get("machine") or ""),
                    corrected,
                    str(merged.get("style") or "natural"),
                    str(merged.get("notes") or ""),
                    now_iso(),
                    ident,
                ),
            )
        return self.require(ident)

    def delete(self, correction_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM corrections WHERE id = ?", (int(correction_id),)
            )
            return int(cur.rowcount or 0) > 0

    def clear(self) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM corrections")
            deleted = max(int(cur.rowcount or 0), 0)
            try:
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'corrections'")
            except Exception:
                pass
        return deleted


__all__ = ["CorrectionRepository"]
