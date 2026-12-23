#!/usr/bin/bash
# Fex Translator — DISABLED command-reporting wrapper.
#
# Automatic shell command reporting was removed.  Shell commands, terminal
# output, git operations, test runs and file writes are never reported to
# Telegram.  Agents send their own progress reports explicitly through
# scripts/report_to_owner.py.
#
# This file is retained only as a safe pass-through tombstone: if an older
# installed copy still points at it, every command runs transparently and
# nothing is enqueued or sent.
#
# To retire an old installation on this machine:
#   ln -sfn /usr/bin/bash ~/.local/bin/bash
# and run scripts/stop_reporting.sh.

exec /usr/bin/bash "$@"
