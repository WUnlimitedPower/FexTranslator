"""SQLite bootstrap, schema migrations and low-level database helpers.

The database lives at :attr:`fex.core.paths.AppPaths.db_path`
(``~/.local/share/fex-translator/fex.db`` by default).  It is opened in WAL
mode with foreign keys enabled so the GUI, the CLI and the loopback HTTP API
can use it concurrently without corrupting state.

A fresh connection is opened for every operation (``connection()`` /
``transaction()``); nothing is cached across threads.  The only shared state is
a re-entrant lock used for schema migration and backup/restore.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from fex.core.errors import StorageError
from fex.core.paths import AppPaths

SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# Time helpers (stored timestamps are UTC ISO-8601 strings plus epoch floats)
# ---------------------------------------------------------------------------


def now_ts() -> float:
    return time.time()


def iso_from_ts(ts: float | None = None) -> str:
    """Return an ISO-8601 UTC timestamp with a ``Z`` suffix."""
    dt = datetime.fromtimestamp(float(ts if ts is not None else time.time()), tz=timezone.utc)
    return dt.isoformat(timespec="microseconds").replace("+00:00", "Z")


def now_iso() -> str:
    return iso_from_ts(time.time())


def ts_from_iso(value: Any, default: float | None = None) -> float:
    """Parse an ISO-8601 timestamp to epoch seconds (tolerant, never raises)."""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return float(default if default is not None else time.time())
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (TypeError, ValueError):
        return float(default if default is not None else time.time())


# ---------------------------------------------------------------------------
# Schema migrations
# ---------------------------------------------------------------------------
# Every migration is a tuple ``(version, statements)``.  Applied versions are
# recorded in the ``schema_version`` table.  Never edit an applied migration;
# add a new one with a higher version number instead.

_V1: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS app_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        created_ts REAL NOT NULL,
        source TEXT NOT NULL,
        translation TEXT NOT NULL,
        style TEXT NOT NULL DEFAULT 'natural',
        engine TEXT NOT NULL DEFAULT '',
        source_lang TEXT NOT NULL DEFAULT 'en',
        target_lang TEXT NOT NULL DEFAULT 'fa',
        quality_score REAL,
        quality_status TEXT NOT NULL DEFAULT '',
        duration_ms REAL NOT NULL DEFAULT 0,
        word_count INTEGER NOT NULL DEFAULT 0,
        char_count INTEGER NOT NULL DEFAULT 0,
        segment_count INTEGER NOT NULL DEFAULT 0,
        rewritten INTEGER NOT NULL DEFAULT 0,
        meta TEXT NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_history_created ON history(created_ts DESC, id DESC)",
    """
    CREATE TABLE IF NOT EXISTS glossary (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '',
        preserve INTEGER NOT NULL DEFAULT 0,
        case_sensitive INTEGER NOT NULL DEFAULT 0,
        category TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_glossary_source ON glossary(source)",
    "CREATE INDEX IF NOT EXISTS idx_glossary_category ON glossary(category)",
    """
    CREATE TABLE IF NOT EXISTS style_examples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        label TEXT NOT NULL CHECK (label IN ('colloquial', 'neutral', 'formal')),
        source TEXT NOT NULL DEFAULT 'user',
        created_at TEXT NOT NULL,
        created_ts REAL NOT NULL,
        UNIQUE (text, label)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_style_examples_label ON style_examples(label)",
    """
    CREATE TABLE IF NOT EXISTS corrections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        machine TEXT NOT NULL DEFAULT '',
        corrected TEXT NOT NULL DEFAULT '',
        style TEXT NOT NULL DEFAULT 'natural',
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        created_ts REAL NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_corrections_created ON corrections(created_ts DESC, id DESC)",
    """
    CREATE TABLE IF NOT EXISTS usage_stats (
        key TEXT PRIMARY KEY,
        value REAL NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS activity (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        meta TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        created_ts REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_activity_created ON activity(created_ts DESC, id DESC)",
)

MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = ((1, _V1),)

# Tables that hold user data (used by clear_all / backup helpers).
DATA_TABLES: tuple[str, ...] = (
    "history",
    "glossary",
    "style_examples",
    "corrections",
    "usage_stats",
    "activity",
)
META_TABLES: tuple[str, ...] = ("app_meta", "settings")

_REQUIRED_TABLES = frozenset({"settings", "history", "glossary", "style_examples", "schema_version"})


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def parse_bool(value: Any) -> bool:
    """Parse SQLite integer / JSON-ish booleans."""
    return _truthy(value)


def parse_json(raw: Any, default: Any = None) -> Any:
    """Parse a JSON text column without ever raising."""
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return __import__("json").loads(raw)
    except (TypeError, ValueError):
        return default


class _CallableInt(int):
    """An ``int`` that can also be called.

    ``Database.schema_version`` is a property, but older callers (including the
    service facade) sometimes invoke it as a method.  This keeps both
    ``db.schema_version`` and ``db.schema_version()`` working.
    """

    def __call__(self) -> int:
        return int(self)


class Database:
    """Owns the SQLite file and its schema.

    Parameters
    ----------
    paths:
        :class:`fex.core.paths.AppPaths` pointing at the user data directory.
    db_path:
        Optional explicit database path (mainly for tests/portable profiles).
    """

    def __init__(self, paths: AppPaths | Database | None = None, *, db_path: str | Path | None = None) -> None:
        if isinstance(paths, Database):  # tolerate Database(db) mix-ups
            paths = paths.paths
        self.paths: AppPaths = paths or AppPaths.default()
        self.path: Path = Path(db_path).expanduser() if db_path else self.paths.db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.migrate()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------------ conns
    def connect(self) -> sqlite3.Connection:
        """Open a configured connection.  The caller is responsible for closing it."""
        try:
            conn = sqlite3.connect(
                str(self.path),
                timeout=15.0,
                isolation_level=None,  # explicit transactions below
                check_same_thread=False,
            )
        except sqlite3.Error as exc:  # pragma: no cover - filesystem specific
            raise StorageError(f"Could not open database at {self.path}: {exc}") from exc
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Read/write connection in autocommit mode; always closed afterwards."""
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """``BEGIN IMMEDIATE`` transaction: commit on success, rollback on error."""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def close(self) -> None:
        """Checkpoint the WAL and release OS resources.

        Connections are opened per operation, so this only flushes the WAL.
        The database object stays usable afterwards (a later operation simply
        opens a fresh connection).
        """
        try:
            with self._lock:
                conn = self.connect()
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------- migrations
    def migrate(self) -> int:
        """Apply pending migrations and return the current schema version."""
        with self._lock:
            try:
                conn = self.connect()
            except StorageError:
                raise
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_version ("
                    "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
                )
                applied = {
                    int(row["version"]) for row in conn.execute("SELECT version FROM schema_version")
                }
                for version, statements in MIGRATIONS:
                    if version in applied:
                        continue
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for statement in statements:
                            conn.execute(statement)
                        conn.execute(
                            "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                            (version, now_iso()),
                        )
                        conn.execute("COMMIT")
                    except BaseException as exc:
                        try:
                            conn.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                        if isinstance(exc, sqlite3.Error):
                            raise StorageError(
                                f"Database migration {version} failed: {exc}"
                            ) from exc
                        raise
                    applied.add(version)
                return max(applied) if applied else 0
            except sqlite3.Error as exc:
                raise StorageError(f"Could not initialise database at {self.path}: {exc}") from exc
            finally:
                conn.close()

    # ------------------------------------------------------------- inspection
    @property
    def schema_version(self) -> int:
        try:
            with self.connection() as conn:
                row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
                return _CallableInt(int(row["v"] or 0) if row else 0)
        except sqlite3.Error:
            return _CallableInt(0)

    def integrity_check(self) -> str:
        """Return ``"ok"`` or the SQLite integrity report."""
        try:
            with self.connection() as conn:
                rows = conn.execute("PRAGMA integrity_check").fetchall()
            values = [str(row[0]) for row in rows]
            return "ok" if values == ["ok"] else "; ".join(values)
        except sqlite3.Error as exc:
            return f"error: {exc}"

    def table_names(self) -> list[str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        return [str(row["name"]) for row in rows]

    def journal_mode(self) -> str:
        with self.connection() as conn:
            row = conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]) if row else ""

    def size_bytes(self) -> int:
        total = 0
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.path) + suffix)
            try:
                total += candidate.stat().st_size
            except OSError:
                continue
        return total

    def meta_get(self, key: str, default: Any = None) -> Any:
        """Read a value from the internal ``app_meta`` table (JSON decoded)."""
        with self.connection() as conn:
            row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
        return parse_json(row["value"], default) if row is not None else default

    def meta_set(self, key: str, value: Any) -> None:
        payload = __import__("json").dumps(value, ensure_ascii=False)
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO app_meta(key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key, payload, now_iso()),
            )

    def meta_delete(self, key: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM app_meta WHERE key = ?", (key,))
            return cur.rowcount > 0

    # --------------------------------------------------------- backup/restore
    @property
    def backups_dir(self) -> Path:
        return self.paths.data_dir / "backups"

    def backup(self, target: str | Path | None = None) -> Path:
        """Make a consistent SQLite copy (safe while other connections read)."""
        if target is None:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            target_path = self.backups_dir / f"fex-{stamp}.db"
        else:
            candidate = Path(target).expanduser()
            if candidate.exists() and candidate.is_dir():
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                target_path = candidate / f"fex-{stamp}.db"
            else:
                target_path = candidate
        target_path = target_path.absolute()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            src = self.connect()
            try:
                try:
                    src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                dst = sqlite3.connect(str(target_path))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            except sqlite3.Error as exc:
                raise StorageError(f"Could not write database backup: {exc}") from exc
            finally:
                src.close()
        try:
            os.chmod(target_path, 0o600)
        except OSError:
            pass
        return target_path

    def restore(self, source: str | Path) -> Path:
        """Restore the database from a Fex SQLite backup.

        A safety copy of the current database is written to ``data/backups/``
        before the swap.  The source file is validated first and never modified.
        """
        source_path = Path(source).expanduser()
        if not source_path.is_file():
            raise StorageError(f"Backup file not found: {source_path}")
        src: sqlite3.Connection | None = None
        try:
            try:
                src = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
                src.row_factory = sqlite3.Row
                report = src.execute("PRAGMA integrity_check").fetchall()
                if [str(r[0]).lower() for r in report] != ["ok"]:
                    raise StorageError(f"Backup is not a healthy SQLite database: {source_path}")
                tables = {
                    str(r["name"])
                    for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if not _REQUIRED_TABLES.issubset(tables):
                    raise StorageError(
                        f"Backup does not look like a Fex Translator database: {source_path}"
                    )
            except sqlite3.Error as exc:
                raise StorageError(f"Backup is not a readable SQLite database: {source_path}") from exc
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            self.backup(self.backups_dir / f"pre-restore-{stamp}.db")
            with self._lock:
                dst = self.connect()
                try:
                    try:
                        src.backup(dst)
                    except sqlite3.Error as exc:
                        raise StorageError(f"Could not restore database backup: {exc}") from exc
                finally:
                    dst.close()
        finally:
            if src is not None:
                src.close()
        self.migrate()
        return source_path

    # -------------------------------------------------------------- clear all
    def clear_all(
        self,
        *,
        include_settings: bool | None = None,
        keep_settings: bool | None = None,
    ) -> dict[str, int]:
        """Delete all application data rows (privacy / "clear data").

        The schema is preserved.  ``app_meta`` is cleared too, which resets the
        first-run glossary seed marker so defaults are re-created on next open.

        ``keep_settings`` is the inverse of ``include_settings`` and exists so
        ``clear_all(keep_settings=True)`` (used by the service facade) does not
        wipe the settings document.  When neither is supplied settings are
        cleared for backwards compatibility.
        """
        if keep_settings is not None:
            include_settings = not bool(keep_settings)
        if include_settings is None:
            include_settings = True
        tables: Sequence[str] = ("app_meta", *DATA_TABLES)
        if include_settings:
            tables = (*tables, "settings")
        counts: dict[str, int] = {}
        with self.transaction() as conn:
            for table in tables:
                cur = conn.execute(f"DELETE FROM {table}")  # table names are constants
                counts[table] = max(int(cur.rowcount or 0), 0)
            try:
                conn.execute(
                    "DELETE FROM sqlite_sequence WHERE name IN (%s)"
                    % ",".join("?" for _ in DATA_TABLES),
                    DATA_TABLES,
                )
            except sqlite3.Error:
                pass
        return counts

    # ------------------------------------------------------------ row helpers
    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return list(conn.execute(sql, tuple(params)).fetchall())

    def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        with self.connection() as conn:
            return conn.execute(sql, tuple(params)).fetchone()

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.transaction() as conn:
            cur = conn.execute(sql, tuple(params))
            return int(cur.lastrowid or 0) if cur.lastrowid is not None else cur.rowcount


__all__ = [
    "Database",
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "DATA_TABLES",
    "now_iso",
    "now_ts",
    "iso_from_ts",
    "ts_from_iso",
    "parse_bool",
    "parse_json",
]
