#!/usr/bin/bash
# Stop the Fex Telegram reporter daemon.
set -u
DATA="${FEX_DATA_DIR:-$HOME/.local/share/fex-translator}"
PIDFILE="$DATA/reporter.pid"
if [ ! -f "$PIDFILE" ]; then
    echo "reporter is not running (no pidfile)"
    exit 0
fi
PID="$(cat "$PIDFILE" 2>/dev/null || true)"
if [ -z "${PID:-}" ] || ! kill -0 "$PID" 2>/dev/null; then
    echo "reporter is not running (stale pidfile)"
    rm -f "$PIDFILE"
    exit 0
fi
kill -TERM "$PID" 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
    if ! kill -0 "$PID" 2>/dev/null; then
        rm -f "$PIDFILE"
        echo "reporter stopped (pid $PID)"
        exit 0
    fi
    sleep 0.3
done
kill -KILL "$PID" 2>/dev/null || true
rm -f "$PIDFILE"
echo "reporter killed (pid $PID)"
