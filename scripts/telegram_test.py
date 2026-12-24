#!/usr/bin/env python3
"""Verify the Telegram transport: SOCKS5 reachability, getMe and a test message.

This script is meant to be run as a *short-lived process* (for example by
``TelegramService.test_connection``).  PySocks installs a process-wide SOCKS5
socket here, which is exactly why the GUI never imports the Telegram client.

Guarantees:

* Only ``socks5://`` / ``socks5h://`` proxies are accepted.  An HTTP proxy,
  malformed URI or unreachable proxy fails **before** any Telegram request; there
  is no direct-connection fallback.
* The output (JSON with ``--json``) never contains the bot token.  Errors are
  redacted twice (PBridge + token-shape redaction).
* A failed proxy check is reported as ``proxy_reachable: false``; the Telegram
  API is not contacted in that case.

Exit codes: 0 ok, 2 configuration/token error, 3 proxy unreachable,
4 Telegram/getMe/send failure.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT / "src", ROOT):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from fex.core.paths import AppPaths  # noqa: E402
from fex.integrations.pbridge.token_store import (  # noqa: E402
    read_secret_token,
    redact_token_shaped,
)

from tgbridge import agent as pb_agent  # noqa: E402
from tgbridge.api import TelegramClient  # noqa: E402
from tgbridge.config import load_config  # noqa: E402
from tgbridge.proxy import (  # noqa: E402
    ProxyConfigurationError,
    parse_proxy,
    proxy_reachable,
)

TEST_MESSAGE = (
    "✅ Fex Translator — تست اتصال تلگرام\n"
    "این یک پیام آزمایشی از بخش تنظیمات است؛ هیچ متن ترجمه‌ای ارسال نشده."
)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def build_config(
    *,
    config_dir: Path | None = None,
    data_dir: Path | None = None,
    bridge_root: Path | None = None,
    proxy: str | None = None,
) -> Any:
    """Load PBridge config with the Fex secret file taking precedence."""
    defaults = AppPaths.default()
    config = Path(config_dir).expanduser() if config_dir else defaults.config_dir
    target_data = Path(data_dir).expanduser() if data_dir else defaults.data_dir
    del target_data  # kept for CLI symmetry; PBridge config lives under root
    root = (
        Path(bridge_root).expanduser()
        if bridge_root
        else Path(os.environ.get("TC_DATA_DIR") or (ROOT / "data"))
    )
    cfg = load_config(root=root)
    secret = read_secret_token(config / "telegram_token")
    if secret:
        cfg = replace(cfg, token=secret)
    if proxy is not None and str(proxy).strip():
        cfg = replace(cfg, proxy=str(proxy).strip())
    if not (cfg.proxy or "").strip():
        cfg = replace(cfg, proxy="socks5h://127.0.0.1:10808")
    return cfg


def run_test(
    *,
    config_dir: Path | None = None,
    data_dir: Path | None = None,
    bridge_root: Path | None = None,
    proxy: str | None = None,
    send_message: bool = True,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Run the whole diagnostic and return metadata-only JSON-safe results."""
    result: dict[str, Any] = {
        "ok": False,
        "stage": "start",
        "proxy": "",
        "proxy_reachable": False,
        "token_configured": False,
        "get_me": False,
        "bot_username": "",
        "message_sent": None,
        "message_id": None,
        "owner_id": None,
        "error": "",
        "checked_at": _now(),
    }
    try:
        cfg = build_config(
            config_dir=config_dir,
            data_dir=data_dir,
            bridge_root=bridge_root,
            proxy=proxy,
        )
    except Exception as exc:
        result["stage"] = "config"
        result["error"] = redact_token_shaped(f"could not load bridge config: {type(exc).__name__}")
        return result

    raw_proxy = str(getattr(cfg, "proxy", "") or "").strip()
    result["proxy"] = _display_proxy(raw_proxy)
    result["token_configured"] = bool(getattr(cfg, "configured", False))
    result["owner_id"] = int(getattr(cfg, "owner_id", 0) or 0) or None

    # 1) Validate proxy shape first.  HTTP proxies are refused outright.
    try:
        endpoint = parse_proxy(raw_proxy)
    except ProxyConfigurationError as exc:
        result["stage"] = "proxy-config"
        result["error"] = redact_token_shaped(str(exc))
        return result
    result["proxy"] = endpoint.uri

    if not result["token_configured"]:
        result["stage"] = "token"
        result["error"] = (
            "Telegram bot token is not configured or has an invalid shape. "
            "Run scripts/secure_telegram_setup.py."
        )
        return result

    # 2) Raw SOCKS5 greeting.  If this fails we do not attempt a direct call.
    try:
        reachable = bool(proxy_reachable(endpoint.uri, timeout=min(max(timeout, 1.0), 30.0)))
    except Exception:
        reachable = False
    result["proxy_reachable"] = reachable
    if not reachable:
        result["stage"] = "proxy"
        result["error"] = (
            "SOCKS5 proxy is not reachable. No direct fallback is attempted; "
            "start the proxy and retry."
        )
        return result

    # 3) getMe and (optionally) one test message through the SOCKS5 client.
    try:
        client = TelegramClient(cfg)
        me = client.get_me()
        result["get_me"] = True
        result["bot_username"] = str((me or {}).get("username") or "")
        if send_message:
            text = f"{TEST_MESSAGE}\n🕒 {_now()}"
            sent = pb_agent.notify_owner(text, cfg=cfg, client=client)
            if isinstance(sent, dict) and sent.get("ok"):
                result["message_sent"] = True
                mid = sent.get("message_id")
                try:
                    result["message_id"] = int(mid) if mid else None
                except (TypeError, ValueError):
                    result["message_id"] = None
                result["ok"] = True
                result["stage"] = "done"
                return result
            error = str((sent or {}).get("error") or "test message was not delivered")
            result["message_sent"] = False
            result["stage"] = "send"
            result["error"] = pb_agent.redact(redact_token_shaped(error), cfg.token)
            return result
        result["ok"] = True
        result["stage"] = "getMe"
        return result
    except ProxyConfigurationError as exc:
        result["stage"] = "proxy-config"
        result["error"] = redact_token_shaped(str(exc))
        return result
    except Exception as exc:
        result["stage"] = "telegram"
        result["error"] = pb_agent.redact(
            redact_token_shaped(f"{type(exc).__name__}: {exc}"), cfg.token
        )
        return result


def _display_proxy(proxy: str) -> str:
    """Mask any embedded proxy credentials before reporting the URI."""
    try:
        from urllib.parse import urlsplit

        parsed = urlsplit(proxy)
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        if parsed.scheme and host:
            return f"{parsed.scheme}://{host}{port}"
    except Exception:
        pass
    return redact_token_shaped(proxy)


def _exit_code(result: dict[str, Any]) -> int:
    if result.get("ok"):
        return 0
    stage = result.get("stage")
    if stage == "proxy":
        return 3
    if stage in {"config", "proxy-config", "token"}:
        return 2
    return 4


def _print_human(result: dict[str, Any]) -> None:
    proxy_icon = "✓" if result.get("proxy_reachable") else "✗"
    print(f"proxy: {proxy_icon} {result.get('proxy') or '(not configured)'}")
    if result.get("token_configured"):
        print("token: ✓ configured (hidden)")
    else:
        print("token: ✗ not configured")
    if result.get("get_me"):
        handle = f"@{result['bot_username']}" if result.get("bot_username") else "(username hidden)"
        print(f"getMe: ✓ {handle}")
    if result.get("message_sent") is True:
        print(f"test message: ✓ message_id={result.get('message_id')}")
    elif result.get("message_sent") is False:
        print("test message: ✗ not delivered")
    if not result.get("ok") and result.get("error"):
        print(f"error: {result['error']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the SOCKS5-only Telegram transport without revealing the token"
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit JSON only")
    parser.add_argument("--config-dir", default="", help="Fex config directory (token secret)")
    parser.add_argument("--data-dir", default="", help="Fex data directory")
    parser.add_argument("--bridge-root", default="", help="PBridge data root (contains bridge/)")
    parser.add_argument("--proxy", default="", help="SOCKS5 URI override (HTTP is refused)")
    parser.add_argument("--no-message", action="store_true", help="getMe only; do not send a test message")
    parser.add_argument("--timeout", type=float, default=12.0, help="proxy/request timeout in seconds")
    args = parser.parse_args(argv)

    result = run_test(
        config_dir=Path(args.config_dir).expanduser() if args.config_dir else None,
        data_dir=Path(args.data_dir).expanduser() if args.data_dir else None,
        bridge_root=Path(args.bridge_root).expanduser() if args.bridge_root else None,
        proxy=args.proxy or None,
        send_message=not args.no_message,
        timeout=args.timeout,
    )
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        _print_human(result)
    return _exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
