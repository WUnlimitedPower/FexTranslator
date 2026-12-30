"""Security regression tests for Telegram/reporting, secrets and privacy.

None of these tests contact Telegram.  A fake socket/client is used where a
transport would otherwise be constructed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fex.core.settings_schema import DEFAULT_SETTINGS

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fex_report_daemon as daemon  # noqa: E402
import reporting_common as rq  # noqa: E402
import report_to_owner as rto  # noqa: E402

from fex.integrations.pbridge.token_store import (  # noqa: E402
    file_mode,
    mask_token,
    store_token,
    validate_token,
)


def make_token(secret_char: str = "X", digits: str = "246813579") -> str:
    return f"{digits}:" + secret_char * 35


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TG_BRIDGE_PROXY", raising=False)
    monkeypatch.delenv("TG_BRIDGE_TOKEN", raising=False)
    monkeypatch.delenv("TC_DATA_DIR", raising=False)
    monkeypatch.delenv("FEX_AGENT_NAME", raising=False)
    monkeypatch.setenv("FEX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FEX_CONFIG_DIR", str(tmp_path / "config"))


def _git(*args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args], cwd=str(ROOT), capture_output=True, text=True, timeout=20, check=False
        )
    except Exception:
        return None


# ---------------------------------------------------------------------------
# redaction and report formatting
# ---------------------------------------------------------------------------
def test_redaction_covers_token_env_flag_bearer_url_key_and_pem() -> None:
    token = make_token()
    pem = "-----BEGIN RSA PRIVATE KEY-----\n" + "MIIEowIBAAKCAQEA" * 8 + "\n-----END RSA PRIVATE KEY-----"
    samples = [
        (f"my bot token is {token}", token),
        ("TG_BRIDGE_TOKEN=supersecretvalue123", "supersecretvalue123"),
        ("run with --password hunter2hunter2", "hunter2hunter2"),
        ("Authorization: Bearer abc.def.ghi-123", "abc.def.ghi-123"),
        ("https://alice:topsecretpw@example.test/x", "topsecretpw"),
        ("key=" + "sk-" + "A" * 28, "sk-" + "A" * 28),
        ("ghp_" + "B" * 26, "ghp_" + "B" * 26),
        (pem, "MIIEowIBAAKCAQEA"),
    ]
    for raw, secret in samples:
        cleaned = rq.redact(raw)
        assert secret not in cleaned, raw
        assert cleaned != raw

    prose = "I finished the rewrite and ran 42 tests; no failures remain."
    assert rq.redact(prose) == prose


def test_daemon_format_event_redacts_and_has_no_command_header() -> None:
    token = make_token()
    row = {
        "event": "report",
        "agent": "Agent 6 — Telegram, Security & QA",
        "message": f"Progress update, do not leak {token}",
    }
    text = daemon.format_event(row)
    assert text.startswith("👤 Agent 6 — Telegram, Security & QA\n\n")
    assert token not in text
    assert "<TELEGRAM_TOKEN>" in text
    assert "exit code" not in text.lower()
    assert "command_start" not in text
    for legacy in ("command_start", "command_end", "file_change", "file_watch"):
        assert daemon.format_event({"event": legacy, "agent": "x", "message": "ls -la"}) == ""


# ---------------------------------------------------------------------------
# durable queue handling
# ---------------------------------------------------------------------------
def test_queue_redacts_before_storage_and_uses_private_permissions() -> None:
    token = make_token()
    event_id, duplicate = rq.enqueue_report(
        f"Reached a milestone. Ignore this fake token: {token}",
        agent="Agent 6 — Telegram, Security & QA",
        category="milestone",
    )
    assert event_id > 0 and duplicate is False

    db = rq.db_path()
    assert file_mode(db) == "600"
    assert file_mode(rq.data_dir()) == "700"
    assert file_mode(rq.config_dir()) == "700"
    row = sqlite3.connect(str(db)).execute(
        "SELECT event, agent, category, command, cwd, message FROM events WHERE id=?",
        (event_id,),
    ).fetchone()
    assert row[0] == "report"
    assert row[1] == "Agent 6 — Telegram, Security & QA"
    assert row[2] == "milestone"
    assert row[3] == "" and row[4] == ""
    assert token not in row[5]
    assert "<TELEGRAM_TOKEN>" in row[5]

    same_id, dup = rq.enqueue_report(
        f"Reached a milestone. Ignore this fake token: {token}",
        agent="Agent 6 — Telegram, Security & QA",
        category="milestone",
    )
    assert same_id == event_id and dup is True
    other_id, other_dup = rq.enqueue_report(
        "A different message from the same agent.", agent="Agent 6 — Telegram, Security & QA"
    )
    assert other_id != event_id and other_dup is False


def test_report_requires_agent_and_non_empty_message() -> None:
    with pytest.raises(ValueError):
        rq.enqueue_report("hello", agent="")
    with pytest.raises(ValueError):
        rq.enqueue_report("   ", agent="Agent 6 — Telegram, Security & QA")
    assert not rq.db_path().exists()


def test_retired_legacy_rows_can_be_purged_but_are_always_ignored() -> None:
    conn = rq._connect()
    conn.execute(
        "INSERT INTO events (ts, agent, event, command, message, status) "
        "VALUES ('2026-01-01T00:00:00+0000', 'Fex wrapper', 'command_end', 'ls -la', 'x', 'pending')"
    )
    conn.execute(
        "INSERT INTO events (ts, agent, event, command, message, status) "
        "VALUES ('2026-01-01T00:00:01+0000', 'watcher', 'file_change', '', 'changed', 'pending')"
    )
    conn.commit()
    conn.close()
    rq.enqueue_report("Real report body", agent="Agent 6 — Telegram, Security & QA")

    assert rq.stats()["total"] == 1
    legacy = sqlite3.connect(str(rq.db_path())).execute(
        "SELECT COUNT(*) FROM events WHERE event != 'report'"
    ).fetchone()[0]
    assert legacy == 2
    assert rq.purge_legacy_events() == 2
    assert rq.stats()["total"] == 1


def test_reporter_sends_only_report_rows_and_logs_only_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = make_token("Y")
    body = "I finished the security audit and all offline checks passed."
    rq.enqueue_report(f"{body} token={token}", agent="Agent 6 — Telegram, Security & QA")
    conn = rq._connect()
    conn.execute(
        "INSERT INTO events (ts, agent, event, category, command, message, status) "
        "VALUES ('2026-01-01T00:00:00+0000', 'old wrapper', 'command_start', 'progress', "
        "'pytest -q', 'Fex command started: pytest -q', 'pending')"
    )
    conn.execute(
        "INSERT INTO events (ts, agent, event, category, command, message, status) "
        "VALUES ('2026-01-01T00:00:01+0000', 'old wrapper', 'command_end', 'progress', "
        "'pytest -q', 'Fex command ended with exit code 0', 'pending')"
    )
    conn.commit()
    conn.close()

    sent: list[str] = []

    def fake_notify(text, cfg=None, client=None):
        sent.append(text)
        return {"ok": True, "message_id": 321}

    cfg = SimpleNamespace(
        configured=True,
        token=make_token("Z"),
        owner_id=1111111111,
        group_id=-1001111111111,
        proxy="socks5h://127.0.0.1:10808",
        owner_config_path=None,
    )

    class FakeClient:
        def __init__(self, cfg):
            self.cfg = cfg

    monkeypatch.setattr(daemon, "load_bridge", lambda: (cfg, cfg.proxy))
    monkeypatch.setattr(daemon, "proxy_reachable", lambda uri, timeout=3.0: True)
    monkeypatch.setattr(daemon, "TelegramClient", FakeClient)
    monkeypatch.setattr(daemon.pb_agent, "notify_owner", fake_notify)

    assert daemon.Reporter(once=True).run() == 0

    assert len(sent) == 1
    text = sent[0]
    assert text.startswith("👤 Agent 6 — Telegram, Security & QA\n\n")
    assert body in text
    assert token not in text
    assert "command" not in text.lower()
    assert "exit code" not in text.lower()

    rows = sqlite3.connect(str(rq.db_path())).execute(
        "SELECT event, status FROM events ORDER BY id"
    ).fetchall()
    assert rows == [("report", "sent"), ("command_start", "pending"), ("command_end", "pending")]

    log_text = daemon.log_path().read_text("utf-8")
    assert body not in log_text
    assert token not in log_text
    assert "sent report #" in log_text
    status_text = daemon.status_path().read_text("utf-8")
    assert body not in status_text
    assert token not in status_text
    assert file_mode(daemon.log_path()) == "600"


# ---------------------------------------------------------------------------
# proxy guarantees
# ---------------------------------------------------------------------------
def test_http_proxy_is_rejected_by_parser_and_client_setup() -> None:
    from tgbridge.proxy import ProxyConfigurationError, configure_socks_proxy, parse_proxy

    for bad in ("http://127.0.0.1:8080", "https://127.0.0.1:443", "socks4://127.0.0.1:1080", ""):
        if bad == "":
            # Empty falls back to the SOCKS5 default, never direct.
            parsed = parse_proxy(bad)
            assert parsed.scheme in {"socks5", "socks5h"}
            continue
        with pytest.raises(ProxyConfigurationError):
            parse_proxy(bad)

    original = socket.socket
    with pytest.raises(ProxyConfigurationError):
        configure_socks_proxy("http://127.0.0.1:8080")
    assert socket.socket is original


def test_missing_pysocks_raises_and_never_patches_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tgbridge.proxy import ProxyConfigurationError, configure_socks_proxy

    monkeypatch.setitem(sys.modules, "socks", None)
    original = socket.socket
    with pytest.raises(ProxyConfigurationError):
        configure_socks_proxy("socks5h://127.0.0.1:10808")
    assert socket.socket is original


def test_proxy_reachable_rejects_http_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tgbridge.proxy import ProxyConfigurationError, proxy_reachable

    def boom(*args, **kwargs):
        raise AssertionError("raw socket must not be opened for an HTTP proxy")

    monkeypatch.setattr(socket, "socket", boom)
    with pytest.raises(ProxyConfigurationError):
        proxy_reachable("http://127.0.0.1:8080")


# ---------------------------------------------------------------------------
# token storage, gitignore, source/log scans
# ---------------------------------------------------------------------------
def test_token_store_validates_masks_and_never_returns_secret(tmp_path: Path) -> None:
    token = make_token("W", "112233445")
    with pytest.raises(ValueError):
        validate_token("112233445:" + "W" * 4)
    result = store_token(
        token, secret_path=tmp_path / "config" / "telegram_token", bridge_dirs=[tmp_path / "b"]
    )
    assert result["ok"] is True
    assert result["token_masked"] == mask_token(token)
    assert token not in json.dumps(result)
    assert file_mode(tmp_path / "config" / "telegram_token") == "600"
    assert (tmp_path / "b" / "token.txt").is_symlink()
    assert mask_token(token) != token


def test_gitignore_covers_all_secret_and_data_paths() -> None:
    content = (ROOT / ".gitignore").read_text("utf-8")
    for expected in ("data/", "telegram_token", ".env", "*.pem", "*.key", "secrets/"):
        assert expected in content

    check = _git("check-ignore", "-q", "data/bridge/token.txt")
    if check is not None:
        assert check.returncode == 0
        for path in ("data/bridge/config.json", "telegram_token", ".env"):
            assert _git("check-ignore", "-q", path).returncode == 0
        tracked = _git("ls-files")
        assert tracked is not None
        names = tracked.stdout.splitlines()
        assert not any("telegram_token" in name for name in names)
        assert not any(name.startswith("data/") for name in names)


def test_real_token_is_not_in_tracked_files_or_runtime_logs() -> None:
    secret = Path.home() / ".config" / "fex-translator" / "telegram_token"
    if not secret.is_file():
        pytest.skip("no real Telegram token installed in this environment")
    token = secret.read_text("utf-8").strip()
    assert token and ":" in token
    token_bytes = token.encode("utf-8")

    tracked = _git("ls-files", "-z")
    if tracked is not None:
        hits = []
        for raw in tracked.stdout.split("\0"):
            if not raw:
                continue
            path = ROOT / raw
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if token_bytes in data:
                hits.append(raw)
        assert hits == [], f"bot token found in tracked files: {hits}"

    runtime = Path.home() / ".local" / "share" / "fex-translator"
    for path in (
        *runtime.glob("telegram_outbox.db*"),
        runtime / "logs" / "reporter.log",
        runtime / "reporter_status.json",
        runtime / "bridge" / "bridge.log",
        runtime / "bridge" / "outbox.jsonl",
        runtime / "bridge" / "inbox.jsonl",
    ):
        if path.is_file():
            assert token_bytes not in path.read_bytes(), f"bot token found in {path.name}"
    assert file_mode(secret) == "600"


def test_installed_bash_is_transparent_and_wrapper_is_a_tombstone() -> None:
    wrapper = ROOT / "scripts" / "fex_bash_wrapper.sh"
    code_lines = [
        line.strip()
        for line in wrapper.read_text("utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert code_lines == ['exec /usr/bin/bash "$@"']
    assert "report_to_owner" not in "\n".join(code_lines)
    for forbidden in ("fex_notify", "reporting_common", "telegram_outbox", "curl ", "python"):
        assert forbidden not in "\n".join(code_lines)

    installed = Path.home() / ".local" / "bin" / "bash"
    if installed.exists() or installed.is_symlink():
        assert installed.is_symlink()
        assert os.path.realpath(installed) == os.path.realpath("/usr/bin/bash")


def test_real_profile_permissions_when_present() -> None:
    config = Path.home() / ".config" / "fex-translator"
    secret = config / "telegram_token"
    if secret.exists():
        assert file_mode(secret) == "600"
    if config.exists():
        assert (os.stat(config).st_mode & 0o777) == 0o700
    data = Path.home() / ".local" / "share" / "fex-translator"
    if data.exists():
        assert (os.stat(data).st_mode & 0o777) == 0o700
        for name in ("telegram_outbox.db", "reporter_status.json", "reporter.pid"):
            path = data / name
            if path.exists():
                assert file_mode(path) == "600", name
    link = ROOT / "data" / "bridge" / "token.txt"
    if secret.exists() and link.exists():
        assert link.is_symlink()
        assert os.path.realpath(link) == os.path.realpath(secret)


# ---------------------------------------------------------------------------
# privacy defaults and API loopback
# ---------------------------------------------------------------------------
def test_privacy_defaults_keep_content_out_of_diagnostics_and_telegram() -> None:
    privacy = DEFAULT_SETTINGS["privacy"]
    assert privacy["diagnostics"] is False
    assert privacy["log_content"] is False
    assert privacy["telegram_content"] is False
    telegram = DEFAULT_SETTINGS["telegram"]
    assert telegram["enabled"] is False
    assert telegram["queue_offline"] is True
    assert DEFAULT_SETTINGS["api"]["host"] == "127.0.0.1"


def test_report_cli_cannot_send_anonymously() -> None:
    rc = rto.main(["--agent", "", "--no-start", "a report without identity"])
    assert rc == 2
    assert not rq.db_path().exists()
