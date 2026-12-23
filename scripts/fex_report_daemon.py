#!/usr/bin/env python3
"""Fex Telegram report delivery daemon (transport only).

Delivers *agent-authored* progress reports from the durable local queue through
the existing PBridge / TG Bridge client, using SOCKS5 exclusively.  The daemon:

* only reads rows with ``event='report'``; it never observes shell commands,
  file changes or terminal output and never writes report text itself;
* formats a compact sender line followed by the agent's own words;
* redacts again before sending (defense in depth);
* queues reports while Telegram or the SOCKS5 proxy is unavailable;
* rate-limits to one message per ~1.05 s to respect Telegram limits;
* retries transient failures with exponential backoff and records permanent
  failures for manual requeue;
* writes a local status file for diagnostics (metadata only, never message text).

Run with the Fex virtualenv (PySocks + PBridge available)::

    .venv/bin/python scripts/fex_report_daemon.py

The process is intentionally lightweight and does not import Qt or the
translation engine.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import reporting_common as rq  # noqa: E402

from tgbridge import agent as pb_agent  # noqa: E402
from tgbridge.api import TelegramClient  # noqa: E402
from tgbridge.config import load_config  # noqa: E402
from tgbridge.proxy import ProxyConfigurationError, proxy_reachable  # noqa: E402

RATE_LIMIT_SECONDS = 1.05
IDLE_SLEEP = 0.4


# ---------------------------------------------------------------------------
# paths / status / logging
# ---------------------------------------------------------------------------
def data_dir() -> Path:
    return rq.data_dir()


def status_path() -> Path:
    return data_dir() / "reporter_status.json"


def pid_path() -> Path:
    return data_dir() / "reporter.pid"


def log_path() -> Path:
    return data_dir() / "logs" / "reporter.log"


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def log(message: str) -> None:
    """Metadata-only log; never pass message bodies or report text here."""
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {message}\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        pass


def write_status(**fields: Any) -> None:
    current: dict[str, Any] = {}
    try:
        current = json.loads(status_path().read_text("utf-8"))
    except Exception:
        current = {}
    current.update(fields)
    current["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    current["pid"] = os.getpid()
    current["queue"] = rq.stats()
    try:
        _write_private(status_path(), json.dumps(current, ensure_ascii=False, indent=2))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# bridge configuration
# ---------------------------------------------------------------------------
def load_bridge() -> tuple[Any, str]:
    """Load PBridge config; token from the 0600 secret file, never env logs."""
    cfg = load_config(root=ROOT / "data")
    token = ""
    secret = rq.config_dir() / "telegram_token"
    try:
        if secret.is_file():
            token = secret.read_text("utf-8").strip()
    except Exception:
        token = ""
    if token:
        cfg = replace(cfg, token=token)
    proxy = (cfg.proxy or "").strip()
    return cfg, proxy


# ---------------------------------------------------------------------------
# message formatting
# ---------------------------------------------------------------------------
def _short(text: str, limit: int = 3500) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + " …<truncated>"


def _safe_agent(agent: Any) -> str:
    name = " ".join(str(agent or "Team Member").split())
    return name[:80] or "Team Member"


def format_event(row: sqlite3.Row | dict[str, Any]) -> str:
    """Render one agent-authored report as a human chat message.

    There is intentionally no command header, exit code, duration, category or
    raw output here.  The first line identifies the speaking agent; everything
    after the blank line is the agent's own text, passed through unchanged
    apart from secret redaction and length limits.
    """
    if row["event"] != "report":
        return ""
    agent = _safe_agent(row["agent"])
    message = _short(rq.redact(row["message"] or "")).strip()
    if not message:
        return ""
    return f"👤 {agent}\n\n{message}"


# ---------------------------------------------------------------------------
# delivery loop
# ---------------------------------------------------------------------------
class Reporter:
    def __init__(self, *, once: bool = False) -> None:
        self.once = once
        self._stop = False
        self._last_send = 0.0
        self._client: Any = None
        self._cfg: Any = None
        self._proxy = ""
        self._last_error = ""
        self._started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    def stop(self, *_args: Any) -> None:
        self._stop = True

    def _init_client(self) -> bool:
        try:
            cfg, proxy = load_bridge()
        except Exception as exc:
            self._last_error = f"config: {type(exc).__name__}"
            return False
        if not cfg.configured:
            self._last_error = "token not configured"
            return False
        if not proxy:
            self._last_error = "proxy not configured"
            return False
        if not proxy_reachable(proxy):
            self._last_error = f"proxy unreachable: {proxy}"
            return False
        try:
            self._client = TelegramClient(cfg)
            self._cfg = cfg
            self._proxy = proxy
            self._last_error = ""
            log(f"reporter started pid={os.getpid()} proxy={proxy} owner={cfg.owner_id}")
            return True
        except (ProxyConfigurationError, Exception) as exc:
            self._last_error = f"proxy config: {type(exc).__name__}"
            log(f"client init failed: {type(exc).__name__}")
            return False

    def _pending_row(self) -> sqlite3.Row | None:
        conn = rq._connect()
        try:
            return conn.execute(
                "SELECT * FROM events WHERE event='report' AND status='pending' "
                "AND next_attempt <= ? ORDER BY id LIMIT 1",
                (time.time(),),
            ).fetchone()
        finally:
            conn.close()

    def _mark(self, event_id: int, *, status: str, message_id: int | None = None, error: str = "") -> None:
        conn = rq._connect()
        try:
            if status == "sent":
                conn.execute(
                    "UPDATE events SET status='sent', sent_at=?, message_id=?, error='' WHERE id=?",
                    (time.strftime("%Y-%m-%dT%H:%M:%S%z"), message_id, event_id),
                )
            elif status == "failed":
                conn.execute(
                    "UPDATE events SET status='failed', error=? WHERE id=?",
                    (error[:500], event_id),
                )
            else:
                row = conn.execute(
                    "SELECT attempts FROM events WHERE id=?", (event_id,)
                ).fetchone()
                attempts = int(row[0] if row else 0) + 1
                delay = min(300.0, 5.0 * (2 ** min(attempts, 6)))
                conn.execute(
                    "UPDATE events SET status='pending', attempts=?, next_attempt=?, error=? WHERE id=?",
                    (attempts, time.time() + delay, error[:500], event_id),
                )
            conn.commit()
        finally:
            conn.close()

    def _permanent_error(self, error: str) -> bool:
        low = (error or "").lower()
        return any(
            needle in low
            for needle in (
                "chat not found",
                "bot was blocked",
                "message is too long",
                "message text is empty",
                "unauthorized",
                "forbidden",
                "bad request",
            )
        )

    def _send_row(self, row: sqlite3.Row) -> bool:
        if self._client is None or self._cfg is None:
            if not self._init_client():
                return False
        # Never use a direct connection: re-check the SOCKS5 endpoint before
        # every send.  If it is down, the report stays queued.
        if not self._proxy or not proxy_reachable(self._proxy):
            self._last_error = f"proxy unreachable: {self._proxy}"
            return False
        text = format_event(row)
        if not text:
            self._mark(row["id"], status="failed", error="empty or non-report event")
            log(f"skipped invalid row #{row['id']}")
            return False
        wait = RATE_LIMIT_SECONDS - (time.time() - self._last_send)
        if wait > 0:
            time.sleep(wait)
        try:
            result = pb_agent.notify_owner(
                text,
                cfg=self._cfg,
                client=self._client,
            )
        except Exception as exc:
            result = {"ok": False, "error": pb_agent.redact(str(exc), self._cfg.token)}
        self._last_send = time.time()
        if isinstance(result, dict) and result.get("ok"):
            mid = result.get("message_id")
            self._mark(row["id"], status="sent", message_id=int(mid) if mid else None)
            self._last_error = ""
            log(
                f"sent report #{row['id']} agent={_safe_agent(row['agent'])!r} "
                f"category={row['category']} message_id={mid}"
            )
            write_status(
                last_sent=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                last_message_id=mid,
                last_error="",
                started_at=self._started_at,
                proxy=self._proxy,
                token_configured=True,
            )
            return True
        error = str((result or {}).get("error") or "unknown send error")
        error = pb_agent.redact(error, self._cfg.token)
        self._last_error = error
        if self._permanent_error(error):
            self._mark(row["id"], status="failed", error=error)
            log(f"permanent failure report #{row['id']}: {error[:160]}")
        else:
            self._mark(row["id"], status="retry", error=error)
            log(f"queued retry report #{row['id']}: {error[:160]}")
        write_status(
            last_error=error,
            started_at=self._started_at,
            proxy=self._proxy,
            token_configured=True,
        )
        return False

    def run(self) -> int:
        write_status(
            started_at=self._started_at,
            proxy="",
            token_configured=False,
            last_error="",
            state="starting",
        )
        while not self._stop:
            try:
                if self._client is None:
                    if not self._init_client():
                        write_status(state="waiting", last_error=self._last_error)
                        time.sleep(3.0)
                        if self.once:
                            break
                        continue
                row = self._pending_row()
                if row is not None:
                    sent = self._send_row(row)
                    write_status(state="sending" if sent else "retrying")
                    if self.once and not sent:
                        # `--once` attempts every immediately-eligible event,
                        # then exits; it never spins on retries.
                        break
                    continue
                write_status(state="idle", last_error=self._last_error)
                if self.once:
                    break
                time.sleep(IDLE_SLEEP)
            except KeyboardInterrupt:
                break
            except Exception as exc:  # never let the daemon die on one bad row
                self._last_error = f"{type(exc).__name__}"
                log(f"loop error: {type(exc).__name__}")
                write_status(state="error", last_error=self._last_error)
                time.sleep(2.0)
        write_status(state="stopped", last_error=self._last_error)
        return 0


def _already_running() -> bool:
    try:
        pid = int(pid_path().read_text().strip())
    except Exception:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fex agent-report delivery daemon")
    parser.add_argument("--once", action="store_true", help="drain eligible reports and exit")
    parser.add_argument(
        "--no-file-watch",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--allow-duplicate", action="store_true", help="skip the pidfile guard")
    args = parser.parse_args(argv)
    if not args.allow_duplicate and _already_running():
        print("reporter already running", file=sys.stderr)
        return 0
    rq._ensure_dirs()
    try:
        pid_path().write_text(str(os.getpid()) + "\n", "utf-8")
        os.chmod(pid_path(), 0o600)
    except Exception:
        pass
    reporter = Reporter(once=args.once)
    signal.signal(signal.SIGTERM, reporter.stop)
    signal.signal(signal.SIGINT, reporter.stop)
    try:
        return reporter.run()
    finally:
        try:
            pid_path().unlink()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
