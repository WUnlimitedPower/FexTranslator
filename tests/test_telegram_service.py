"""TelegramService behaviour with the transport fully isolated/mocked.

These tests never instantiate a real Telegram client, never start the real
reporter daemon and never touch network sockets.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from fex.core.paths import AppPaths
from fex.integrations.pbridge import TelegramService
from fex.integrations.pbridge import service as service_module
from fex.integrations.pbridge.token_store import mask_token


def make_token(secret_char: str = "A", digits: str = "123456789") -> str:
    return f"{digits}:" + secret_char * 35


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TG_BRIDGE_PROXY", raising=False)
    monkeypatch.delenv("TG_BRIDGE_TOKEN", raising=False)
    monkeypatch.delenv("TC_DATA_DIR", raising=False)
    monkeypatch.setenv("FEX_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("FEX_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
def service(tmp_path: Path) -> TelegramService:
    paths = AppPaths.for_root(tmp_path)
    return TelegramService(
        paths=paths,
        settings_manager={"telegram": {"enabled": False, "tested": False}},
    )


def test_service_does_not_construct_or_configure_telegram_client(
    service: TelegramService, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tgbridge.api

    class Boom:
        def __init__(self, *args, **kwargs):
            raise AssertionError("TelegramClient must not be constructed in the app process")

    monkeypatch.setattr(tgbridge.api, "TelegramClient", Boom)
    original_socket = socket.socket

    service.configure_token(make_token())
    status = service.status()
    service.queue_notification("agent-authored progress update", category="progress")
    service.reporter_running()
    service.stop_reporter()  # nothing running -> no subprocess

    assert status["configured"] is True
    assert socket.socket is original_socket


def test_configure_token_validates_without_echoing_secret(service: TelegramService) -> None:
    good = make_token("B", "987654321")
    invalid = [
        "",
        "   ",
        "plain-text",
        "123456:short",
        "123456789:" + "A" * 5,
        "123456789:" + "A" * 20 + " with space",
        "http://127.0.0.1:10808",
        good.replace(":", "\n", 1),
    ]
    for bad in invalid:
        with pytest.raises(ValueError) as excinfo:
            service.configure_token(bad)
        if bad.strip():
            assert bad.strip() not in str(excinfo.value)
    assert not service.secret_path.exists()


def test_configure_token_writes_0600_and_updates_symlink(
    service: TelegramService, tmp_path: Path
) -> None:
    token = make_token("C")
    # Pre-existing regular file must be replaced by the symlink.
    bridge = tmp_path / "data" / "bridge"
    bridge.mkdir(parents=True)
    (bridge / "token.txt").write_text("stale\n", encoding="utf-8")

    result = service.configure_token(token)

    assert result["ok"] is True
    assert result["configured"] is True
    assert result["token_masked"] == mask_token(token)
    assert result["token_mode"] == "600"
    assert result["permissions_ok"] is True
    assert token not in json.dumps(result)
    assert token not in json.dumps(service.status())

    assert (os.stat(service.secret_path).st_mode & 0o777) == 0o600
    assert service.secret_path.read_text("utf-8").strip() == token
    assert (os.stat(service.paths.config_dir).st_mode & 0o777) == 0o700

    link = bridge / "token.txt"
    assert link.is_symlink()
    assert os.path.realpath(link) == os.path.realpath(service.secret_path)
    assert result["bridge_links"][0]["ok"] is True


def test_status_is_metadata_only_and_safe(service: TelegramService) -> None:
    status = service.status()
    assert status["configured"] is False
    assert status["token_masked"] == ""
    assert status["token_mode"] == "missing"
    assert status["reporter_running"] is False
    assert status["owner_id"] == 0
    assert status["group_id"] == 0
    assert status["proxy_scheme"] in {"socks5", "socks5h"}
    assert status["api_process"] == "no-telegram-client"
    assert status["queue"].get("total", 0) == 0

    token = make_token("D")
    service.configure_token(token)
    status = service.status()
    assert status["configured"] is True
    assert status["token_valid"] is True
    assert status["token_masked"] == mask_token(token)
    assert token not in json.dumps(status)


def test_status_redacts_status_file_errors(service: TelegramService) -> None:
    token = make_token("E")
    service.configure_token(token)
    service.status_path.parent.mkdir(parents=True, exist_ok=True)
    service.status_path.write_text(
        json.dumps({"state": "error", "last_error": f"boom {token} leaked"}),
        encoding="utf-8",
    )
    status = service.status()
    assert token not in json.dumps(status)
    assert "<TELEGRAM_TOKEN>" in status["last_error"]


def test_queue_notification_uses_report_rows_and_redacts(service: TelegramService) -> None:
    secret = make_token("F", "555555555")
    result = service.queue_notification(
        f"Hello owner, token was {secret} by mistake", category="activity"
    )
    duplicate_result = service.queue_notification(
        f"Hello owner, token was {secret} by mistake", category="activity"
    )
    assert result["ok"] is True
    assert result["queued"] is True
    assert result["duplicate"] is False
    assert result["agent"] == "Fex Translator"
    assert result["category"] == "activity"
    assert duplicate_result["id"] == result["id"]
    assert duplicate_result["queued"] is False
    assert duplicate_result["duplicate"] is True
    assert secret not in json.dumps(result)

    rows = sqlite3.connect(str(service.paths.data_dir / "telegram_outbox.db")).execute(
        "SELECT event, agent, category, command, message, status, cwd FROM events"
    ).fetchall()
    assert len(rows) == 1
    event, agent, category, command, message, status, cwd = rows[0]
    assert event == "report"
    assert agent == "Fex Translator"
    assert category == "activity"
    assert command == ""
    assert cwd == ""
    assert status == "pending"
    assert secret not in message
    assert "<TELEGRAM_TOKEN>" in message
    assert (os.stat(service.paths.data_dir / "telegram_outbox.db").st_mode & 0o777) == 0o600
    assert not service.pid_path.exists()

    with pytest.raises(ValueError):
        service.queue_notification("   ")


def test_queue_notification_rejects_empty_before_touching_queue_directory(
    service: TelegramService,
) -> None:
    with pytest.raises(ValueError):
        service.queue_notification("")
    assert not (service.paths.data_dir / "telegram_outbox.db").exists()


def test_test_connection_spawns_short_lived_script_without_token(
    service: TelegramService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    token = make_token("G")
    service.configure_token(token)
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args,
            0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "stage": "done",
                    "message_id": 55,
                    "error": "",
                    "proxy": "socks5h://127.0.0.1:10808",
                    "bot_username": "fex_bot",
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(service_module.subprocess, "run", fake_run)
    result = service.test_connection()

    assert result["ok"] is True
    assert result["message_id"] == 55
    assert result["error"] == ""
    assert result["bot_username"] == "fex_bot"
    assert token not in json.dumps(result)

    args, kwargs = calls[0]
    assert any(str(part).endswith("telegram_test.py") for part in args)
    assert "--json" in args
    assert "--config-dir" in args and "--data-dir" in args
    assert token not in " ".join(str(part) for part in args)
    assert token not in json.dumps(kwargs.get("env", {}))
    assert kwargs["env"]["FEX_CONFIG_DIR"] == str(service.paths.config_dir)
    assert kwargs["env"]["FEX_DATA_DIR"] == str(service.paths.data_dir)
    assert kwargs["timeout"] > 0


def test_test_connection_returns_safe_errors(
    service: TelegramService, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = make_token("H")
    service.configure_token(token)

    def _run(stdout: str, code: int = 0):
        monkeypatch.setattr(
            service_module.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, code, stdout=stdout, stderr=""),
        )

    _run(json.dumps({"ok": False, "error": f"Unauthorized {token}", "stage": "telegram"}))
    result = service.test_connection()
    assert result["ok"] is False
    assert result["message_id"] is None
    assert token not in result["error"]

    _run("not-json")
    result = service.test_connection()
    assert result["ok"] is False
    assert result["error"]

    def timeout_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout", 1))

    monkeypatch.setattr(service_module.subprocess, "run", timeout_run)
    result = service.test_connection()
    assert result["ok"] is False
    assert "timed out" in result["error"].lower()


def test_test_connection_requires_configured_token(
    service: TelegramService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("subprocess must not run without a token")

    monkeypatch.setattr(service_module.subprocess, "run", boom)
    result = service.test_connection()
    assert result["ok"] is False
    assert result["message_id"] is None
    assert "not configured" in result["error"]


def test_reporter_control_uses_scripts_and_pidfile(
    service: TelegramService, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        service.pid_path.parent.mkdir(parents=True, exist_ok=True)
        if any("start_reporting.sh" in str(part) for part in args):
            service.pid_path.write_text(str(os.getpid()), encoding="utf-8")
        elif any("stop_reporting.sh" in str(part) for part in args):
            service.pid_path.unlink(missing_ok=True)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(service_module.subprocess, "run", fake_run)
    assert service.reporter_running() is False
    assert service.start_reporter() is True
    assert service.reporter_running() is True
    assert "start_reporting.sh" in str(calls[0][0])
    assert calls[0][1]["env"]["FEX_DATA_DIR"] == str(service.paths.data_dir)
    assert service.stop_reporter() is True
    assert service.reporter_running() is False
    assert "stop_reporting.sh" in str(calls[1][0])


def test_reporter_running_handles_stale_and_missing_pidfile(service: TelegramService) -> None:
    assert service.reporter_running() is False
    service.pid_path.parent.mkdir(parents=True, exist_ok=True)
    service.pid_path.write_text("999999999", encoding="utf-8")
    assert service.reporter_running() is False
    service.pid_path.write_text("not-a-pid", encoding="utf-8")
    assert service.reporter_running() is False
    service.pid_path.write_text(str(os.getpid()), encoding="utf-8")
    assert service.reporter_running() is True


def test_app_paths_from_plain_path_are_isolated(tmp_path: Path) -> None:
    paths = AppPaths.for_root(tmp_path / "profile")
    svc = TelegramService(paths=tmp_path / "profile", settings_manager=None)
    assert svc.paths.config_dir == paths.config_dir
    assert svc.paths.data_dir == paths.data_dir
    assert all(str(tmp_path) in str(item) for item in svc._bridge_dirs)
