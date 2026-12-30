"""Tests for scripts/secure_telegram_setup.py and scripts/telegram_test.py.

All Telegram/network calls are mocked or rejected before any client is built.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fex.integrations.pbridge.token_store import mask_token, write_secret_token

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


def _load_script(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"fex_test_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup = _load_script("secure_telegram_setup")
tgtest = _load_script("telegram_test")


def make_token(secret_char: str = "Q", digits: str = "123456789") -> str:
    return f"{digits}:" + secret_char * 35


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("TG_BRIDGE_PROXY", raising=False)
    monkeypatch.delenv("TG_BRIDGE_TOKEN", raising=False)
    monkeypatch.delenv("TC_DATA_DIR", raising=False)
    monkeypatch.setenv("FEX_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("FEX_DATA_DIR", str(tmp_path / "data"))


def _bridge_root(tmp_path: Path, proxy: str = "socks5h://127.0.0.1:10808") -> Path:
    root = tmp_path / "bridge-root"
    bridge = root / "bridge"
    bridge.mkdir(parents=True, exist_ok=True)
    (bridge / "config.json").write_text(
        json.dumps(
            {
                "owner_id": 1111111111,
                "group_id": -1001111111111,
                "proxy": proxy,
                "poll_timeout": 10,
                "request_timeout": 35,
                "max_media_mb": 45,
            }
        ),
        encoding="utf-8",
    )
    os.chmod(bridge / "config.json", 0o600)
    return root


# ---------------------------------------------------------------------------
# secure_telegram_setup.py
# ---------------------------------------------------------------------------
def test_setup_rejects_invalid_shape_without_creating_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config"
    data = tmp_path / "data"
    bridge = tmp_path / "bridge"
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt="": "not a token")
    rc = setup.main(
        [
            "--config-dir",
            str(config),
            "--data-dir",
            str(data),
            "--bridge-dir",
            str(bridge),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 2
    assert not (config / "telegram_token").exists()
    assert "not a token" not in out
    assert "invalid shape" in out


def test_setup_hidden_prompt_saves_0600_and_links_with_masked_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    token = make_token("R")
    config = tmp_path / "config"
    data = tmp_path / "data"
    bridge = tmp_path / "bridge"
    prompts: list[str] = []

    def fake_getpass(prompt: str = "") -> str:
        prompts.append(prompt)
        return token

    monkeypatch.setattr(setup.getpass, "getpass", fake_getpass)
    rc = setup.main(
        [
            "--config-dir",
            str(config),
            "--data-dir",
            str(data),
            "--bridge-dir",
            str(bridge),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert len(prompts) == 1
    secret = config / "telegram_token"
    assert secret.read_text("utf-8").strip() == token
    assert (os.stat(secret).st_mode & 0o777) == 0o600
    assert (os.stat(config).st_mode & 0o777) == 0o700
    link = bridge / "token.txt"
    assert link.is_symlink()
    assert os.path.realpath(link) == os.path.realpath(secret)
    assert mask_token(token) in out
    assert token not in out
    assert "Input is hidden" in out


def test_setup_cancel_leaves_no_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def cancel(prompt: str = "") -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(setup.getpass, "getpass", cancel)
    rc = setup.main(
        [
            "--config-dir",
            str(tmp_path / "config"),
            "--data-dir",
            str(tmp_path / "data"),
            "--bridge-dir",
            str(tmp_path / "bridge"),
        ]
    )
    assert rc == 130
    assert not (tmp_path / "config" / "telegram_token").exists()


def test_setup_test_option_runs_script_without_exposing_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    token = make_token("S")
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        payload = {
            "ok": True,
            "stage": "done",
            "message_id": 91,
            "error": "",
            "bot_username": "fex_bot",
            "proxy": "socks5h://127.0.0.1:10808",
        }
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt="": token)
    monkeypatch.setattr(setup.subprocess, "run", fake_run)
    rc = setup.main(
        [
            "--config-dir",
            str(tmp_path / "config"),
            "--data-dir",
            str(tmp_path / "data"),
            "--bridge-dir",
            str(tmp_path / "bridge"),
            "--test",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    args, kwargs = calls[0]
    assert any(str(part).endswith("telegram_test.py") for part in args)
    assert "--json" in args
    assert token not in " ".join(str(part) for part in args)
    assert token not in json.dumps(kwargs)
    assert "test message #91" in out
    assert token not in out


# ---------------------------------------------------------------------------
# telegram_test.py
# ---------------------------------------------------------------------------
class _FakeClient:
    instances: list["_FakeClient"] = []

    def __init__(self, cfg):
        self.cfg = cfg
        self.get_me_called = False
        self.sent: list[tuple[int, str]] = []
        _FakeClient.instances.append(self)

    def get_me(self):
        self.get_me_called = True
        return {"id": 1, "is_bot": True, "username": "fex_bot"}

    def send_message(self, chat_id, text, *, reply_to=None, **kwargs):
        self.sent.append((int(chat_id), text))
        return {"message_id": 77, "chat": {"id": int(chat_id)}}


@pytest.fixture
def successful_config(tmp_path: Path) -> tuple[Path, Path]:
    config = tmp_path / "config"
    write_secret_token(make_token("T"), config / "telegram_token")
    root = _bridge_root(tmp_path)
    _FakeClient.instances.clear()
    return config, root


def test_run_test_success_getme_and_message(
    successful_config: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, root = successful_config
    token = (config / "telegram_token").read_text("utf-8").strip()
    reachable_calls = []
    monkeypatch.setattr(
        tgtest,
        "proxy_reachable",
        lambda uri, timeout=0: reachable_calls.append((uri, timeout)) or True,
    )
    monkeypatch.setattr(tgtest, "TelegramClient", _FakeClient)

    result = tgtest.run_test(config_dir=config, bridge_root=root, send_message=True)

    assert result["ok"] is True
    assert result["stage"] == "done"
    assert result["proxy_reachable"] is True
    assert result["token_configured"] is True
    assert result["get_me"] is True
    assert result["bot_username"] == "fex_bot"
    assert result["message_sent"] is True
    assert result["message_id"] == 77
    assert reachable_calls and reachable_calls[0][0] == "socks5h://127.0.0.1:10808"
    assert token not in json.dumps(result)

    client = _FakeClient.instances[0]
    assert client.get_me_called is True
    assert client.sent
    chat_id, text = client.sent[0]
    assert chat_id == 1111111111
    assert "Fex Translator" in text
    assert token not in text


def test_run_test_no_message_skips_send(
    successful_config: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, root = successful_config
    monkeypatch.setattr(tgtest, "proxy_reachable", lambda uri, timeout=0: True)
    monkeypatch.setattr(tgtest, "TelegramClient", _FakeClient)
    result = tgtest.run_test(config_dir=config, bridge_root=root, send_message=False)
    assert result["ok"] is True
    assert result["message_sent"] is None
    assert result["message_id"] is None
    assert _FakeClient.instances[0].sent == []


def test_http_proxy_is_rejected_before_any_network_or_client(
    successful_config: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, root = successful_config
    reachable_calls = []

    class Boom:
        def __init__(self, cfg):
            raise AssertionError("TelegramClient must not be built for an HTTP proxy")

    monkeypatch.setattr(
        tgtest, "proxy_reachable", lambda *a, **k: reachable_calls.append(a) or True
    )
    monkeypatch.setattr(tgtest, "TelegramClient", Boom)

    result = tgtest.run_test(
        config_dir=config, bridge_root=root, proxy="http://127.0.0.1:8080", send_message=True
    )
    assert result["ok"] is False
    assert result["stage"] == "proxy-config"
    assert result["proxy_reachable"] is False
    assert reachable_calls == []
    assert "SOCKS5" in result["error"]


def test_unreachable_proxy_does_not_fall_back_directly(
    successful_config: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, root = successful_config
    calls = []

    class Boom:
        def __init__(self, cfg):
            raise AssertionError("TelegramClient must not be built when the proxy is down")

    monkeypatch.setattr(
        tgtest, "proxy_reachable", lambda uri, timeout=0: calls.append(uri) or False
    )
    monkeypatch.setattr(tgtest, "TelegramClient", Boom)
    result = tgtest.run_test(config_dir=config, bridge_root=root, send_message=True)
    assert result["ok"] is False
    assert result["stage"] == "proxy"
    assert result["proxy_reachable"] is False
    assert calls == ["socks5h://127.0.0.1:10808"]
    assert "direct fallback" in result["error"].lower() or "fallback" in result["error"].lower()


def test_missing_token_stops_before_proxy_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config"
    root = _bridge_root(tmp_path)
    reachable_calls = []
    monkeypatch.setattr(
        tgtest, "proxy_reachable", lambda *a, **k: reachable_calls.append(a) or True
    )
    result = tgtest.run_test(config_dir=config, bridge_root=root, send_message=True)
    assert result["ok"] is False
    assert result["stage"] == "token"
    assert result["token_configured"] is False
    assert reachable_calls == []
    assert "token" in result["error"].lower()


def test_telegram_failure_is_redacted(
    successful_config: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, root = successful_config
    token = (config / "telegram_token").read_text("utf-8").strip()

    class FailingClient:
        def __init__(self, cfg):
            pass

        def get_me(self):
            raise RuntimeError(f"Unauthorized for bot {token}")

    monkeypatch.setattr(tgtest, "proxy_reachable", lambda uri, timeout=0: True)
    monkeypatch.setattr(tgtest, "TelegramClient", FailingClient)
    result = tgtest.run_test(config_dir=config, bridge_root=root, send_message=True)
    assert result["ok"] is False
    assert result["stage"] == "telegram"
    assert token not in json.dumps(result)
    assert "Unauthorized" in result["error"]


def test_main_json_output_contains_no_token(
    successful_config: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config, root = successful_config
    token = (config / "telegram_token").read_text("utf-8").strip()
    monkeypatch.setattr(tgtest, "proxy_reachable", lambda uri, timeout=0: True)
    monkeypatch.setattr(tgtest, "TelegramClient", _FakeClient)
    rc = tgtest.main(
        [
            "--json",
            "--config-dir",
            str(config),
            "--bridge-root",
            str(root),
            "--no-message",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    payload = json.loads(out.strip().splitlines()[-1])
    assert payload["ok"] is True
    assert token not in out


def test_main_invalid_proxy_exit_code(
    successful_config: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config, root = successful_config

    monkeypatch.setattr(
        tgtest, "proxy_reachable", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    monkeypatch.setattr(
        tgtest, "TelegramClient", lambda cfg: (_ for _ in ()).throw(AssertionError)
    )
    rc = tgtest.main(
        [
            "--json",
            "--config-dir",
            str(config),
            "--bridge-root",
            str(root),
            "--proxy",
            "http://127.0.0.1:8080",
        ]
    )
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 2
    assert payload["ok"] is False
    assert payload["stage"] == "proxy-config"


def test_cli_proxy_override_is_never_direct_and_socks5_only(
    successful_config: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config, root = successful_config
    monkeypatch.setattr(tgtest, "proxy_reachable", lambda uri, timeout=0: True)
    monkeypatch.setattr(tgtest, "TelegramClient", _FakeClient)
    result = tgtest.run_test(
        config_dir=config,
        bridge_root=root,
        proxy="socks5h://user:secretpw@127.0.0.1:10808",
        send_message=False,
    )
    assert result["ok"] is True
    # Embedded proxy credentials are never returned in the result.
    assert "secretpw" not in json.dumps(result)
    assert result["proxy"] == "socks5h://127.0.0.1:10808"
