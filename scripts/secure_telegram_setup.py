#!/usr/bin/env python3
"""Securely store the Telegram bot token for Fex Translator.

The token is read with a hidden ``getpass`` prompt, validated, written to
``~/.config/fex-translator/telegram_token`` with mode ``0600`` (atomic write)
and exposed to PBridge's own CLI through the ``data/bridge/token.txt`` symlink.
Only the masked form is printed.  The full token is never echoed, logged, put
on a command line or sent through the environment.

Examples::

    .venv/bin/python scripts/secure_telegram_setup.py
    .venv/bin/python scripts/secure_telegram_setup.py --test

The optional ``--test`` runs ``scripts/telegram_test.py`` in a short-lived
subprocess (SOCKS5 proxy check, getMe and one test message).  A failed test
does not discard the saved token; it reports the failure and exits nonzero.
"""

from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fex.core.paths import AppPaths  # noqa: E402
from fex.integrations.pbridge.token_store import (  # noqa: E402
    TokenValidationError,
    mask_token,
    store_token,
    validate_token,
)
from fex.version import APP_SLUG  # noqa: E402


def _bridge_dirs(args: argparse.Namespace, config_dir: Path, data_dir: Path) -> list[Path]:
    if args.bridge_dir:
        return [Path(item).expanduser() for item in args.bridge_dir]
    # The real profile updates PBridge's checkout link (data/bridge/token.txt);
    # isolated/portable profiles keep their link under their own data dir.
    default_config = Path.home() / ".config" / APP_SLUG
    try:
        is_default = config_dir.expanduser().resolve() == default_config.resolve()
    except OSError:
        is_default = False
    if is_default:
        return [ROOT / "data" / "bridge"]
    return [data_dir / "bridge"]


def _test_connection(
    *,
    config_dir: Path,
    data_dir: Path,
    bridge_root: Path | None,
    timeout: float,
) -> dict[str, Any]:
    script = ROOT / "scripts" / "telegram_test.py"
    command = [
        sys.executable,
        str(script),
        "--json",
        "--config-dir",
        str(config_dir),
        "--data-dir",
        str(data_dir),
        "--timeout",
        str(timeout),
    ]
    if bridge_root is not None:
        command.extend(["--bridge-root", str(bridge_root)])
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout + 20.0,
        check=False,
    )
    payload: dict[str, Any] = {}
    try:
        lines = [line for line in (completed.stdout or "").splitlines() if line.strip()]
        if lines:
            payload = json.loads(lines[-1])
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return {
        "ok": bool(payload.get("ok")) and completed.returncode == 0,
        "error": str(payload.get("error") or ""),
        "message_id": payload.get("message_id"),
        "bot_username": str(payload.get("bot_username") or ""),
        "stage": str(payload.get("stage") or ""),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Save a Telegram bot token with hidden input and 0600 permissions"
    )
    parser.add_argument("--config-dir", default="", help="Fex config directory (default: app config dir)")
    parser.add_argument("--data-dir", default="", help="Fex data directory (default: app data dir)")
    parser.add_argument(
        "--bridge-dir",
        action="append",
        default=[],
        help="PBridge bridge directory whose token.txt symlink should be updated (repeatable)",
    )
    parser.add_argument("--bridge-root", default="", help="PBridge data root used by --test")
    parser.add_argument("--test", action="store_true", help="after saving, run a getMe + test message")
    parser.add_argument("--test-timeout", type=float, default=20.0, help="timeout for --test")
    args = parser.parse_args(argv)

    defaults = AppPaths.default()
    config_dir = Path(args.config_dir).expanduser() if args.config_dir else defaults.config_dir
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else defaults.data_dir
    bridge_dirs = _bridge_dirs(args, config_dir, data_dir)

    print("Fex Translator — Telegram bot token setup")
    print("Input is hidden; the token is stored only in a 0600 secret file.")
    try:
        raw = getpass.getpass("Telegram bot token: ")
    except (EOFError, KeyboardInterrupt):
        print("✗ cancelled; no token was saved.")
        return 130
    try:
        token = validate_token(raw)
    except TokenValidationError as exc:
        # The error text never contains the rejected value.
        print(f"✗ {exc}")
        return 2

    try:
        result = store_token(token, secret_path=config_dir / "telegram_token", bridge_dirs=bridge_dirs)
    except OSError as exc:
        print(f"✗ could not save the token: {type(exc).__name__}")
        return 1

    print(f"✓ token saved (masked: {mask_token(token)})")
    print(f"  secret: {result['token_path']} (mode {result['token_mode']})")
    for link in result.get("bridge_links", []):
        status = "✓" if link.get("ok") else "✗"
        print(f"  {status} PBridge link: {link.get('path')}")
    if result.get("errors"):
        for error in result.get("errors", []):
            print(f"  ⚠ {error}")
        print("  token saved, but a PBridge link could not be updated.")
        return 1

    if not args.test:
        print("  run with --test to verify SOCKS5, getMe and a test message.")
        return 0

    bridge_root = Path(args.bridge_root).expanduser() if args.bridge_root else None
    try:
        test = _test_connection(
            config_dir=config_dir,
            data_dir=data_dir,
            bridge_root=bridge_root,
            timeout=max(1.0, float(args.test_timeout)),
        )
    except Exception as exc:
        print(f"✗ connection test could not run: {type(exc).__name__}")
        return 1
    if test["ok"]:
        handle = f" @{test['bot_username']}" if test.get("bot_username") else ""
        message = f" test message #{test['message_id']}" if test.get("message_id") else ""
        print(f"✓ SOCKS5 + getMe succeeded{handle};{message}.")
        return 0
    print(f"✗ connection test failed at stage {test.get('stage') or 'unknown'}: {test.get('error')}")
    print("  the token is saved; fix the proxy/network and run scripts/telegram_test.py.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
