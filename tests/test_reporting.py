"""Tests for the agent-authored reporting queue (not the legacy command reporter)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import reporting_common as rq  # noqa: E402
import report_to_owner as rto  # noqa: E402


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("FEX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FEX_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("FEX_REPORT_NO_AUTOSTART", "1")
    return tmp_path


def _rows():
    if not rq.db_path().exists():
        return []
    conn = sqlite3.connect(str(rq.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY id")]
    finally:
        conn.close()


def test_empty_message_and_missing_agent_rejected(isolated):
    with pytest.raises(ValueError):
        rq.enqueue_report("   ", agent="QA Agent")
    with pytest.raises(ValueError):
        rq.enqueue_report("a real report", agent="")


def test_only_report_events_are_queued(isolated):
    event_id, duplicate = rq.enqueue_report("I finished the parser and tests pass.", agent="Agent X")
    assert event_id > 0 and not duplicate
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["event"] == "report"
    assert rows[0]["command"] == ""
    assert rows[0]["exit_code"] is None
    assert rows[0]["status"] == "pending"


def test_dedupe_pending_and_changed_message(isolated):
    first, dup1 = rq.enqueue_report("Same progress", agent="Agent X")
    second, dup2 = rq.enqueue_report("Same progress", agent="Agent X")
    assert first == second and dup2 is True
    third, dup3 = rq.enqueue_report("Different progress", agent="Agent X")
    assert third != first and dup3 is False
    other, dup4 = rq.enqueue_report("Same progress", agent="Agent Y")
    assert other != first and dup4 is False


def test_redaction_of_secrets_and_private_content(isolated):
    raw = (
        "token=123456789:AAHabcdefghijklmnopqrstuvwxyz012345 "
        "password=hunter2 Authorization: Bearer abc.def.ghi "
        "sk-abcdefghijklmnopqrstuvwxyz123456"
    )
    clean = rq.redact(raw)
    for secret in ("123456789:AAH", "hunter2", "abc.def.ghi", "sk-abcdefghijklmnop"):
        assert secret not in clean
    assert "<TELEGRAM_TOKEN>" in clean or "<REDACTED>" in clean
    assert "<API_KEY>" in clean


def test_report_cli_json_no_daemon(isolated, capsys):
    code = rto.main(
        [
            "--agent",
            "Agent 3 — Persian Language",
            "--no-start",
            "--json",
            "Normalization tests pass; moving to the style analyzer.",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["queued"] is True
    assert payload["agent"] == "Agent 3 — Persian Language"
    rows = _rows()
    assert rows[-1]["event"] == "report"
    assert rows[-1]["agent"] == "Agent 3 — Persian Language"


def test_report_cli_requires_identity(isolated, capsys, monkeypatch):
    monkeypatch.delenv("FEX_AGENT_NAME", raising=False)
    monkeypatch.setenv("DSH_SESSION_ID", "unknown-session")
    code = rto.main(["--no-start", "this should not be anonymous"])
    assert code == 2
    err = capsys.readouterr().err
    assert "agent identity is required" in err
    assert _rows() == []


def test_legacy_command_rows_are_not_counted_and_can_be_purged(isolated):
    rq.enqueue_report("A real human-authored report", agent="Agent X")
    conn = rq._connect()
    try:
        conn.execute(
            "INSERT INTO events(ts, agent, event, command, status, created_epoch) "
            "VALUES ('x', 'Lead', 'command_start', 'echo legacy', 'pending', 0)"
        )
        conn.execute(
            "INSERT INTO events(ts, agent, event, command, status, created_epoch) "
            "VALUES ('x', 'Lead', 'command_end', 'echo legacy', 'pending', 0)"
        )
        conn.commit()
    finally:
        conn.close()
    assert rq.stats()["total"] == 1
    assert rq.purge_legacy_events() == 2
    assert [r["event"] for r in _rows()] == ["report"]


def test_failed_reports_can_be_requeued(isolated):
    event_id, _ = rq.enqueue_report("Report that failed once", agent="Agent X")
    conn = rq._connect()
    try:
        conn.execute("UPDATE events SET status='failed', error='bad' WHERE id=?", (event_id,))
        conn.commit()
    finally:
        conn.close()
    assert rq.stats()["failed"] == 1
    assert rq.requeue_failed() == 1
    assert rq.stats()["pending"] == 1
