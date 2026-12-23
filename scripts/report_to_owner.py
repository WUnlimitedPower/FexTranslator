#!/usr/bin/env python3
"""Agent-authored Telegram progress report — the only reporting entry point.

Agents decide when the project owner should hear from them, write the message in
their own words (first person, natural Persian/English), and call this script.
It forwards the text through the existing PBridge / TG Bridge transport.  It
never inspects shell commands, git history, terminal output or workspace files.

Examples
--------
    .venv/bin/python scripts/report_to_owner.py \\
        --agent "Translation Engine Agent" \\
        "سلام! بخش تشخیص لحن اولیه پیاده‌سازی شد و الان دارم نمونه‌های واقعی رو تست می‌کنم."

    FEX_AGENT_NAME="Persian Language Agent" \\
        .venv/bin/python scripts/report_to_owner.py <<'MSG'
    اصلاحات نیم‌فاصله انجام شد. چند مورد رسمی/محاوره‌ای هنوز اشتباه تشخیص داده می‌شود
    که دارم الگوریتم را دقیق‌تر می‌کنم.
    MSG

    .venv/bin/python scripts/report_to_owner.py --agent "QA Agent" --retry-failed

Agent names are mandatory: pass ``--agent``, set ``FEX_AGENT_NAME``, or register
the current DSH session once with ``reporting_common.py register-agent``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import reporting_common as rq  # noqa: E402

START_SCRIPT = ROOT / "scripts" / "start_reporting.sh"


def reporter_running() -> bool:
    """True when the delivery daemon's pidfile points at a live process."""
    try:
        pid = int((rq.data_dir() / "reporter.pid").read_text("utf-8").strip())
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def ensure_reporter_running(*, quiet: bool = True) -> bool:
    """Start the delivery daemon if needed.

    Starting is lazy and only happens because an agent explicitly called this
    reporting interface.  It is never triggered by a shell command or by the
    workspace file system.  Failure to start does not lose the report: the row
    stays durable in the queue.
    """
    if reporter_running():
        return True
    if os.environ.get("FEX_REPORT_NO_AUTOSTART", "").strip() in {"1", "true", "yes"}:
        return False
    if not START_SCRIPT.is_file():
        return False
    try:
        result = subprocess.run(
            ["/usr/bin/bash", str(START_SCRIPT)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
    except Exception as exc:
        if not quiet:
            print(f"⚠ could not start reporter: {type(exc).__name__}", file=sys.stderr)
        return False
    if result.returncode != 0:
        if not quiet:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            hint = detail[-1] if detail else f"exit {result.returncode}"
            print(f"⚠ reporter did not start: {hint[:200]}", file=sys.stderr)
        return False
    return reporter_running()


def report_to_owner(
    message: str,
    *,
    agent: str = "",
    session_id: str = "",
    category: str = "progress",
    start_reporter: bool = True,
) -> dict[str, Any]:
    """Queue one agent-written progress report for the owner.

    Returns a dict with ``id`` (queue row), ``duplicate``, ``agent``, ``queued``
    and ``reporter_running``.  This is the programmatic equivalent of the CLI
    and is the function agents are expected to call/mention.
    """
    event_id, duplicate = rq.enqueue_report(
        message,
        agent=agent,
        session_id=session_id,
        category=category,
    )
    running = reporter_running()
    if start_reporter and not running:
        running = ensure_reporter_running(quiet=True)
    return {
        "id": event_id,
        "duplicate": duplicate,
        "agent": rq.resolve_agent(session_id, agent),
        "queued": not duplicate,
        "reporter_running": running,
    }


def _read_message(args: argparse.Namespace) -> str:
    message = (args.message_opt or args.message or "").strip()
    if message:
        return message
    if args.stdin or not sys.stdin.isatty():
        try:
            return sys.stdin.read().strip()
        except Exception:
            return ""
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send an agent-authored progress report to the project owner via TG Bridge"
    )
    parser.add_argument("message", nargs="?", default="", help="report text (or pipe via stdin)")
    parser.add_argument("--message", dest="message_opt", default="", help="report text")
    parser.add_argument("--agent", default=os.environ.get("FEX_AGENT_NAME", ""),
                        help="speaking agent name (or FEX_AGENT_NAME)")
    parser.add_argument("--session-id", default=os.environ.get("DSH_SESSION_ID", ""),
                        help="DSH session id for identity lookup")
    parser.add_argument("--category", default="progress",
                        help="internal label: start, progress, milestone, result, blocker, question, next")
    parser.add_argument("--stdin", action="store_true", help="read report text from stdin")
    parser.add_argument("--no-start", action="store_true",
                        help="do not lazily start the delivery daemon")
    parser.add_argument("--retry-failed", action="store_true",
                        help="requeue permanently-failed reports for another delivery attempt")
    parser.add_argument("--json", action="store_true", dest="as_json", help="machine-readable result")
    args = parser.parse_args(argv)

    if args.retry_failed:
        count = rq.requeue_failed()
        running = ensure_reporter_running(quiet=False) if not args.no_start else reporter_running()
        payload = {"requeued": count, "reporter_running": running}
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"↻ requeued {count} failed report(s)")
            if not running:
                print("⚠ reporter is not running; start it with scripts/start_reporting.sh",
                      file=sys.stderr)
        return 0

    message = _read_message(args)
    if not message:
        print("✗ report message is required (pass it as an argument or via stdin)",
              file=sys.stderr)
        return 2
    agent = rq.resolve_agent(args.session_id, args.agent)
    if not agent:
        print(
            "✗ agent identity is required.\n"
            "  Pass --agent \"Translation Engine Agent\" or set FEX_AGENT_NAME.\n"
            "  Agents must send their own reports, never another agent's.",
            file=sys.stderr,
        )
        return 2

    try:
        result = report_to_owner(
            message,
            agent=args.agent,
            session_id=args.session_id,
            category=args.category,
            start_reporter=not args.no_start,
        )
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # Do not print the report body or any credential.
        print(f"✗ could not queue report: {type(exc).__name__}: {str(exc)[:200]}",
              file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False))
    elif result["duplicate"]:
        print(f"↺ identical report already queued or sent as #{result['id']} by {result['agent']}; not duplicated")
    else:
        print(f"✓ report queued #{result['id']} as {result['agent']} (category: {args.category})")
        if result["reporter_running"]:
            print("  delivery is handled asynchronously by TG Bridge (SOCKS5).")
        else:
            print("  ⚠ delivery daemon is not running; the report remains queued.\n"
                  "    Start it with scripts/start_reporting.sh", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
