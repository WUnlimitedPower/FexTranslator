#!/usr/bin/env python3
"""Durable local queue + redaction for agent-authored Telegram reports.

The public interface is :func:`enqueue_report` (CLI: ``scripts/report_to_owner.py``).
Agents write their own human-readable progress message; this module only stores
it, redacts credentials, and hands it to the reporter daemon for delivery through
PBridge + SOCKS5.

There is deliberately no command-execution hook and no workspace file watcher
in this module.  The Telegram bridge is a transport, never a reporter.

Security notes
--------------
* Bot tokens, passwords, API keys, bearer headers and private keys are redacted
  before they reach the queue.
* The queue is local (SQLite, mode 0600) and is not a copy of translation
  documents.  Agents must not report document contents.
* The reporter process never logs message bodies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

APP_DIR = "fex-translator"
MAX_MESSAGE_CHARS = 3500
MAX_AGENT_CHARS = 80
DEDUPE_WINDOW_SECONDS = 15 * 60

TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
SECRET_FLAG_RE = re.compile(
    r"(?i)(--?(?:token|password|passwd|secret|api[-_]?key|bot[-_]?token|auth(?:orization)?)"
    r"(?:\s*=\s*|\s+))([^\s\"']+)"
)
SECRET_ENV_RE = re.compile(
    r"(?i)\b((?:TG_BRIDGE_TOKEN|BOT_TOKEN|TELEGRAM_TOKEN|TELEGRAM_BOT_TOKEN|"
    r"API_KEY|OPENAI_API_KEY|DEEPSEEK_API_KEY|PASSWORD|SECRET|TOKEN)\s*=\s*)([^\s\"']+)"
)
BEARER_RE = re.compile(r"(?i)(Authorization:\s*Bearer\s+)[A-Za-z0-9._~+/=-]+")
URL_CREDENTIALS_RE = re.compile(r"(?i)(\b(?:https?|socks5h?)://[^/\s:@]+:)([^@\s/]+)(@)")
PROVIDER_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AIza[0-9A-Za-z_-]{20,}|xox[baprs]-[A-Za-z0-9-]{15,})\b"
)
PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)


def data_dir() -> Path:
    override = os.environ.get("FEX_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / APP_DIR


def config_dir() -> Path:
    override = os.environ.get("FEX_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / APP_DIR


def db_path() -> Path:
    return data_dir() / "telegram_outbox.db"


def mapping_path() -> Path:
    return config_dir() / "reporting.json"


def _ensure_dirs() -> None:
    for path in (data_dir(), config_dir()):
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def redact(text: str) -> str:
    """Redact credentials from an agent-authored report.

    Only secret-shaped values are removed; normal prose and code references are
    preserved so the owner still gets a readable report.
    """
    s = str(text or "")
    s = PRIVATE_KEY_RE.sub("<PRIVATE_KEY>", s)
    s = TOKEN_RE.sub("<TELEGRAM_TOKEN>", s)
    s = SECRET_ENV_RE.sub(r"\1<REDACTED>", s)
    s = SECRET_FLAG_RE.sub(r"\1<REDACTED>", s)
    s = BEARER_RE.sub(r"\1<REDACTED>", s)
    s = URL_CREDENTIALS_RE.sub(r"\1<REDACTED>\3", s)
    s = PROVIDER_KEY_RE.sub("<API_KEY>", s)
    return s


def _session_title(session_id: str) -> str:
    """Read a DSH session title (used only to help an agent remember its name)."""
    if not session_id:
        return ""
    home = Path(os.environ.get("DSH_HOME", str(Path.home() / ".dsh")))
    path = home / "storages" / "session_projcache" / "sessions" / f"{session_id}.json"
    try:
        data = json.loads(path.read_text("utf-8"))
        title = (((data.get("record") or {}).get("rows") or {}).get("title") or {}).get("val") or ""
        title = str(title).strip().replace("\n", " ")
        if title.startswith("# "):
            title = title[2:].strip()
        return title[:70]
    except Exception:
        return ""


def resolve_agent(session_id: str = "", explicit: str = "") -> str:
    """Resolve the speaking agent.

    Order: ``--agent`` → ``FEX_AGENT_NAME`` → registered DSH session mapping.
    There is no generic fallback: a report must always carry a real identity.
    """
    for candidate in (explicit, os.environ.get("FEX_AGENT_NAME", "")):
        name = str(candidate or "").strip()
        if name:
            return name[:MAX_AGENT_CHARS]
    mapping: dict[str, Any] = {}
    try:
        mapping = json.loads(mapping_path().read_text("utf-8"))
    except Exception:
        mapping = {}
    lead = str(mapping.get("lead_session_id") or "")
    if session_id and lead and session_id == lead:
        return "Lead (Fex Architect)"
    agents = mapping.get("agents") or {}
    if session_id and isinstance(agents, dict) and agents.get(session_id):
        return str(agents[session_id])[:MAX_AGENT_CHARS]
    return ""


def _connect() -> sqlite3.Connection:
    _ensure_dirs()
    conn = sqlite3.connect(str(db_path()), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            agent TEXT NOT NULL,
            session_id TEXT NOT NULL DEFAULT '',
            event TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'progress',
            command TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            exit_code INTEGER,
            duration_ms INTEGER,
            status TEXT NOT NULL DEFAULT 'pending',
            cwd TEXT NOT NULL DEFAULT '',
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt REAL NOT NULL DEFAULT 0,
            sent_at TEXT,
            message_id INTEGER,
            error TEXT NOT NULL DEFAULT '',
            dedupe_key TEXT NOT NULL DEFAULT '',
            created_epoch REAL NOT NULL DEFAULT 0
        )
        """
    )
    # Upgrade queues created by the legacy command-reporting implementation.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
    if "dedupe_key" not in columns:
        conn.execute("ALTER TABLE events ADD COLUMN dedupe_key TEXT NOT NULL DEFAULT ''")
    if "created_epoch" not in columns:
        conn.execute("ALTER TABLE events ADD COLUMN created_epoch REAL NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_pending ON events(status, next_attempt, id)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_dedupe ON events(event, dedupe_key, status, created_epoch)"
    )
    conn.commit()
    try:
        os.chmod(db_path(), 0o600)
    except OSError:
        pass
    return conn


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _normalize_for_dedupe(agent: str, message: str) -> str:
    prose = " ".join(str(message or "").split()).casefold()
    return f"{agent}\0{prose}"


def enqueue_report(
    message: str,
    *,
    agent: str = "",
    session_id: str = "",
    category: str = "progress",
    dedupe_window: int = DEDUPE_WINDOW_SECONDS,
) -> tuple[int, bool]:
    """Queue one agent-authored report.

    Returns ``(event_id, duplicate)``.  An identical message from the same agent
    that is already pending or was sent inside the dedupe window is not queued a
    second time.  ``ValueError`` is raised for an empty message or missing agent
    identity so callers never send anonymous or empty notifications.
    """
    raw = str(message or "").strip()
    if not raw:
        raise ValueError("report message is empty")
    agent_name = resolve_agent(session_id, agent)
    if not agent_name:
        raise ValueError(
            "agent identity is required: pass --agent \"Agent Name\" or set FEX_AGENT_NAME"
        )
    agent_name = redact(agent_name).replace("\n", " ").strip()[:MAX_AGENT_CHARS]
    if len(raw) > MAX_MESSAGE_CHARS:
        raw = raw[:MAX_MESSAGE_CHARS].rstrip() + " …<truncated>"
    clean_message = redact(raw).strip()
    if not clean_message:
        raise ValueError("report message is empty after redaction")
    clean_category = redact(str(category or "progress")).strip()[:40] or "progress"
    now = time.time()
    dedupe_key = hashlib.sha256(
        _normalize_for_dedupe(agent_name, clean_message).encode("utf-8")
    ).hexdigest()

    conn = _connect()
    try:
        if dedupe_window > 0:
            row = conn.execute(
                "SELECT id FROM events WHERE event='report' AND dedupe_key=? "
                "AND (status='pending' OR (status='sent' AND created_epoch >= ?)) "
                "ORDER BY id DESC LIMIT 1",
                (dedupe_key, now - float(dedupe_window)),
            ).fetchone()
            if row is not None:
                return int(row["id"]), True
        cur = conn.execute(
            """
            INSERT INTO events
              (ts, agent, session_id, event, category, command, message, exit_code,
               duration_ms, status, cwd, dedupe_key, created_epoch)
            VALUES (?, ?, ?, 'report', ?, '', ?, NULL, NULL, 'pending', '', ?, ?)
            """,
            (
                _now_iso(),
                agent_name,
                session_id,
                clean_category,
                clean_message,
                dedupe_key,
                now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid), False
    finally:
        conn.close()


def enqueue_notify(
    message: str,
    *,
    category: str = "progress",
    agent: str = "",
    session_id: str = "",
) -> int:
    """Backward-compatible name for :func:`enqueue_report`.

    Kept only so older agent notes that mention ``fex_notify`` keep working.
    New reporting must use ``scripts/report_to_owner.py``.
    """
    event_id, _ = enqueue_report(message, agent=agent, session_id=session_id, category=category)
    return event_id


def register_agent(name: str, session_id: str = "", *, lead: bool = False) -> Path:
    _ensure_dirs()
    path = mapping_path()
    try:
        data = json.loads(path.read_text("utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    sid = session_id or os.environ.get("DSH_SESSION_ID", "")
    if lead and sid:
        data["lead_session_id"] = sid
    if sid and name:
        data.setdefault("agents", {})
        data["agents"][sid] = name
    data["updated_at"] = _now_iso()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


def stats() -> dict[str, Any]:
    try:
        conn = _connect()
        row = conn.execute(
            "SELECT COUNT(*), "
            "SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN status='sent' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END), "
            "MAX(sent_at), MAX(message_id) "
            "FROM events WHERE event='report'"
        ).fetchone()
        conn.close()
        return {
            "total": int(row[0] or 0),
            "pending": int(row[1] or 0),
            "sent": int(row[2] or 0),
            "failed": int(row[3] or 0),
            "last_sent": row[4],
            "last_message_id": row[5],
        }
    except Exception as exc:
        return {"error": str(exc)}


def requeue_failed() -> int:
    """Move permanently-failed reports back to the pending queue for retry."""
    conn = _connect()
    try:
        cur = conn.execute(
            "UPDATE events SET status='pending', attempts=0, next_attempt=0, error='' "
            "WHERE event='report' AND status='failed'"
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def purge_legacy_events() -> int:
    """Delete command/file events left by the retired automatic reporter.

    Only called explicitly by the operator (``reporting_common.py purge-legacy``).
    The reporter daemon also filters on ``event='report'`` so legacy rows can
    never be delivered, even if this cleanup is not run.
    """
    conn = _connect()
    try:
        cur = conn.execute("DELETE FROM events WHERE event != 'report'")
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Fex Telegram report queue helper")
    sub = parser.add_subparsers(dest="cmd", required=True)
    reg = sub.add_parser("register-agent", help="Map this DSH session to an agent name")
    reg.add_argument("name")
    reg.add_argument("--lead", action="store_true")
    reg.add_argument("--session-id", default="")
    sub.add_parser("stats", help="Show report queue statistics")
    sub.add_parser("retry-failed", help="Requeue failed reports")
    sub.add_parser("purge-legacy", help="Delete retired command/file events from the queue")
    args = parser.parse_args()
    if args.cmd == "register-agent":
        path = register_agent(args.name, args.session_id, lead=args.lead)
        print(f"registered {args.name} -> {path}")
        return 0
    if args.cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "retry-failed":
        print(f"requeued {requeue_failed()} failed report(s)")
        return 0
    if args.cmd == "purge-legacy":
        print(f"removed {purge_legacy_events()} legacy command/file event(s)")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(_cli())
