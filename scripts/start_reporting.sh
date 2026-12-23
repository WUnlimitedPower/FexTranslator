#!/usr/bin/bash
# Start the Fex Telegram reporter daemon (idempotent, detached).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${FEX_DATA_DIR:-$HOME/.local/share/fex-translator}"
PY="$ROOT/.venv/bin/python"
PIDFILE="$DATA/reporter.pid"
LOG="$DATA/logs/reporter.stdout.log"

mkdir -p "$DATA/logs"
chmod 700 "$DATA" 2>/dev/null || true

if [ -f "$PIDFILE" ]; then
    PID="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [ -n "${PID:-}" ] && kill -0 "$PID" 2>/dev/null; then
        echo "reporter already running (pid $PID)"
        exit 0
    fi
fi

if [ ! -x "$PY" ]; then
    echo "venv python not found: $PY" >&2
    exit 1
fi

cd "$ROOT" || exit 1
if command -v setsid >/dev/null 2>&1; then
    nohup setsid "$PY" "$ROOT/scripts/fex_report_daemon.py" >>"$LOG" 2>&1 &
else
    nohup "$PY" "$ROOT/scripts/fex_report_daemon.py" >>"$LOG" 2>&1 &
fi
disown 2>/dev/null || true
sleep 1.2

if [ -f "$PIDFILE" ]; then
    echo "reporter started (pid $(cat "$PIDFILE"))"
else
    echo "reporter did not write a pidfile; see $LOG" >&2
    exit 1
fi
