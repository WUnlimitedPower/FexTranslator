"""Offline verification: all core features work with the network disabled.

The parent process has its socket connect/DNS calls monkey-patched to fail.
Tests that must exercise the real LocalTranslate Flatpak therefore run a child
process inside ``bwrap --unshare-net`` (a real network namespace), so no
translation, style, rewrite, quality, history, CLI or API operation depends on
the network.  Telegram is the only feature that may queue something locally.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from fex.app.service import FexService
from fex.core.contracts import EngineMemory, EngineStatus
from fex.core.paths import AppPaths
from fex.engines.base import TranslationEngine
from fex.engines.manager import EngineManager
from fex.integrations.pbridge import TelegramService
from fex.storage import open_storage

ROOT = Path(__file__).resolve().parent.parent
BWRAP_ARGS = [
    "--unshare-net",
    "--bind",
    "/",
    "/",
    "--dev",
    "/dev",
    "--proc",
    "/proc",
]


@pytest.fixture(autouse=True)
def _isolate_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEX_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("FEX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FEX_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("TG_BRIDGE_PROXY", raising=False)
    monkeypatch.delenv("TG_BRIDGE_TOKEN", raising=False)
    monkeypatch.delenv("TC_DATA_DIR", raising=False)


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every TCP connect/DNS lookup in this process fail."""

    def blocked(*args, **kwargs):
        raise OSError("network disabled for offline verification")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


class EchoEngine(TranslationEngine):
    """In-process stand-in engine; never touches the network or flatpak."""

    name = "offline-echo"
    display_name = "Offline Echo"
    kind = "neural_mt"
    description = "Deterministic test engine"

    def initialize(self) -> None:
        return None

    def is_available(self) -> bool:
        return True

    def translate(self, text: str, options=None) -> str:
        return (
            str(text)
            .replace("Hello", "سلام")
            .replace("world", "دنیا")
            .replace("Second", "دوم")
            .replace("line", "خط")
        )

    def translate_batch(self, segments, options=None):
        return [self.translate(item, options) for item in segments]

    def get_status(self) -> EngineStatus:
        return EngineStatus(
            name=self.name,
            display_name=self.display_name,
            available=True,
            ready=True,
            kind=self.kind,
            state="idle",
        )

    def get_memory_usage(self) -> EngineMemory:
        return EngineMemory()

    def unload(self) -> None:
        return None


def _require_language() -> None:
    """Skip cleanly while the Persian-language subsystem is not yet present.

    Importing ``fex.language.style`` alone can succeed as an empty namespace
    package, so the public classes are imported explicitly.
    """
    try:
        from fex.language.normalization import normalize_persian  # noqa: F401
        from fex.language.quality import QualityChecker  # noqa: F401
        from fex.language.style import PersianRewriter, StyleAnalyzer  # noqa: F401
        from fex.language.terminology import TermProtector  # noqa: F401
    except Exception as exc:  # pragma: no cover - depends on parallel agent work
        pytest.skip(f"Persian language subsystem is not available yet: {type(exc).__name__}")


class FakeService:
    """Small service façade used to verify the CLI/API wiring offline."""

    def __init__(self, paths: AppPaths, telegram: TelegramService) -> None:
        self.paths = paths
        self.telegram = telegram
        self.settings = {
            "translation": {"default_style": "natural"},
            "api": {"port": 8765},
        }

    def translate(self, text, **kwargs):
        return {
            "source": text,
            "translation": "سلام دنیا.",
            "engine": "offline-fake",
            "style": kwargs.get("style") or "natural",
            "offline": True,
        }

    def analyze_style(self, text):
        return {"text": text, "style": "neutral", "confidence": 1.0}

    def rewrite(self, text, style="natural"):
        return {"text": text, "style": style, "changes": []}

    def check_quality(self, source, translation, **kwargs):
        return {"score": 100.0, "status": "accepted", "issues": []}

    def status(self):
        return {
            "app": "Fex Translator",
            "offline": True,
            "engine": {"available": True, "state": "idle", "name": "offline-fake"},
        }

    def metrics(self):
        return {"offline": True, "service": {"name": "Fex Translator"}}

    def shutdown(self):
        return None


# ---------------------------------------------------------------------------
# Telegram is local-queue-only when offline
# ---------------------------------------------------------------------------
def test_telegram_queue_works_and_stays_local_without_network(
    no_network: None, tmp_path: Path
) -> None:
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 80), timeout=1)

    paths = AppPaths.for_root(tmp_path)
    service = TelegramService(paths, settings_manager={"telegram": {"enabled": False}})
    result = service.queue_notification("Offline progress note; only the queue should change.", category="activity")
    assert result["ok"] is True
    assert result["queued"] is True
    assert result["reporter_running"] is False

    status = service.status()
    assert status["reporter_running"] is False
    assert status["queue"]["total"] == 1
    assert status["queue"]["pending"] == 1
    assert status["queue"]["sent"] == 0
    assert not (paths.data_dir / "reporter.pid").exists()

    import sqlite3

    row = sqlite3.connect(str(paths.data_dir / "telegram_outbox.db")).execute(
        "SELECT event, status FROM events"
    ).fetchone()
    assert row == ("report", "pending")


# ---------------------------------------------------------------------------
# History, settings and storage are purely local
# ---------------------------------------------------------------------------
def test_history_retention_search_and_settings_offline(
    no_network: None, tmp_path: Path
) -> None:
    paths = AppPaths.for_root(tmp_path)
    with open_storage(paths) as storage:
        for index in range(12):
            storage.history.add(
                source_text=f"Source sentence number {index}",
                translation=f"جمله شماره {index}",
                engine="offline-echo",
            )
        assert storage.history.count() == 10  # default retention = 10
        records = storage.history.list()
        assert len(records) == 10
        assert records[0]["source"] == "Source sentence number 11"

        found = storage.history.list(search="number 11")
        assert len(found) == 1
        assert found[0]["translation"] == "جمله شماره 11"

        # 0 is a supported retention option ("No history") and clears the table.
        storage.settings.update({"history": {"retention": 0}})
        assert int(storage.settings.get("history.retention")) == 0
        storage.history.enforce_retention()
        assert storage.history.count() == 0


# ---------------------------------------------------------------------------
# CLI works offline (with a fake service façade for the wiring)
# ---------------------------------------------------------------------------
def test_cli_translate_queue_status_and_loopback_guard_offline(
    no_network: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from fex.cli.main import main as cli_main

    paths = AppPaths.for_root(tmp_path)
    telegram = TelegramService(paths, settings_manager={"telegram": {"enabled": False}})
    telegram.configure_token("777777777:" + "K" * 35)
    service = FakeService(paths, telegram)

    rc = cli_main(["translate", "--json", "Hello world."], service=service)
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["translation"] == "سلام دنیا."
    assert payload["offline"] is True

    rc = cli_main(
        ["telegram", "queue", "--message", "Offline CLI queue test", "--category", "activity"],
        service=service,
    )
    assert rc == 0
    assert "Notification queued" in capsys.readouterr().out
    import sqlite3

    rows = sqlite3.connect(str(paths.data_dir / "telegram_outbox.db")).execute(
        "SELECT event, agent, message, status FROM events"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "report"
    assert rows[0][1] == "Fex Translator"
    assert rows[0][2] == "Offline CLI queue test"
    assert rows[0][3] == "pending"
    assert not (paths.data_dir / "reporter.pid").exists()

    rc = cli_main(["telegram", "status", "--json"], service=service)
    status = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert status["configured"] is True
    assert "token" not in status or "K" * 20 not in json.dumps(status)

    rc = cli_main(["serve", "--host", "0.0.0.0"], service=service)
    err = capsys.readouterr().err
    assert rc == 2
    assert "loopback" in err.lower()


# ---------------------------------------------------------------------------
# Loopback API works offline and never logs/leaks the token
# ---------------------------------------------------------------------------
def test_api_translate_language_endpoints_and_telegram_status_offline(
    no_network: None, tmp_path: Path
) -> None:
    fastapi_testclient = pytest.importorskip("fastapi.testclient")
    from fex.api import server as api_server

    assert api_server.API_HOST == "127.0.0.1"
    source = Path(api_server.__file__).read_text("utf-8")
    assert "0.0.0.0" not in source

    paths = AppPaths.for_root(tmp_path)
    telegram = TelegramService(paths, settings_manager={"telegram": {"enabled": False}})
    token = "888888888:" + "L" * 35
    telegram.configure_token(token)
    service = FakeService(paths, telegram)
    app = api_server.create_app(service=service, paths=paths)
    client = fastapi_testclient.TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["offline"] is True

    translated = client.post("/translate", json={"text": "Hello world.", "style": "natural"})
    assert translated.status_code == 200
    body = translated.json()
    assert body["translation"] == "سلام دنیا."
    assert token not in json.dumps(body)

    assert client.post("/analyze-style", json={"text": "سلام دنیا."}).status_code == 200
    assert (
        client.post("/rewrite", json={"text": "سلام دوستان.", "style": "formal"}).status_code
        == 200
    )
    assert (
        client.post(
            "/check-quality",
            json={"source": "Hello world.", "translation": "سلام دنیا."},
        ).status_code
        == 200
    )

    tg = client.get("/telegram/status")
    assert tg.status_code == 200
    tg_body = tg.json()
    assert tg_body["available"] is True
    assert tg_body["configured"] is True
    assert token not in json.dumps(tg_body)
    client.close()


# ---------------------------------------------------------------------------
# Real service/pipeline/storage offline (in-process fake engine)
# ---------------------------------------------------------------------------
def test_real_service_translation_style_rewrite_quality_history_offline(
    no_network: None, tmp_path: Path
) -> None:
    _require_language()
    paths = AppPaths.for_root(tmp_path)
    manager = EngineManager(engines=[EchoEngine()])
    service = FexService(paths=paths, engine_manager=manager)
    try:
        result = service.translate(
            "Hello world.\n\nSecond line.", style="natural", save_history=True
        )
        assert result.translation
        assert "سلام" in result.translation
        assert result.history_id is not None
        assert service.history.count() == 1
        assert result.style_analysis is not None
        assert result.quality is not None
        assert service.status().offline is True

        style = service.analyze_style("سلام دوستان. این یک آزمایش است.")
        assert getattr(style, "dominant", "") or getattr(style, "style", "")

        rewritten = service.rewrite("سلام دوستان. این یک آزمایش است.", style="formal")
        assert getattr(rewritten, "text", "")

        quality = service.check_quality("Hello world.", result.translation)
        assert getattr(quality, "score", None) is not None
        assert getattr(quality, "status", "")

        assert service.telegram is not None
        # Translation/style/history must not generate any Telegram queue rows.
        assert service.telegram.status()["queue"].get("total", 0) == 0
        queue = service.telegram.queue_notification(
            "Offline service check: translation succeeded with the network disabled."
        )
        assert queue["ok"] is True
        assert service.telegram.status()["queue"]["pending"] == 1
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# Real LocalTranslate inside a real network namespace
# ---------------------------------------------------------------------------
def _find_bwrap() -> str | None:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return None
    try:
        probe = subprocess.run(
            [bwrap, *BWRAP_ARGS, "/bin/true"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception:
        return None
    return bwrap if probe.returncode == 0 else None


def test_real_localtranslate_translates_with_network_namespace_disabled(
    tmp_path: Path,
) -> None:
    bwrap = _find_bwrap()
    if not bwrap:
        pytest.skip("bwrap --unshare-net is not available on this machine")

    code = r"""
import json, socket, sys
try:
    socket.create_connection(("1.1.1.1", 80), timeout=2)
    network_blocked = False
except Exception:
    network_blocked = True
sys.path.insert(0, "src")
from fex.engines.localtranslate import LocalTranslateEngine
engine = LocalTranslateEngine(use_taskset=False, track_memory=False)
available = bool(engine.is_available())
translation = engine.translate("Hello world.", None) if available else ""
print(json.dumps({"network_blocked": network_blocked, "available": available, "translation": translation}))
"""
    env = os.environ.copy()
    env["FEX_CONFIG_DIR"] = str(tmp_path / "config")
    env["FEX_DATA_DIR"] = str(tmp_path / "data")
    env["FEX_CACHE_DIR"] = str(tmp_path / "cache")
    try:
        completed = subprocess.run(
            [bwrap, *BWRAP_ARGS, "--chdir", str(ROOT), sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("real LocalTranslate offline translation timed out")
    if completed.returncode != 0:
        pytest.fail(f"bwrap engine run failed: {completed.stderr[-800:]}")
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert lines, completed.stderr[-800:]
    payload = json.loads(lines[-1])
    assert payload["network_blocked"] is True
    if not payload["available"]:
        pytest.skip("LocalTranslate Flatpak is not available in this environment")
    assert payload["translation"].strip()
    assert any("\u0600" <= char <= "\u06ff" for char in payload["translation"])


@pytest.mark.integration
def test_real_cli_and_localtranslate_offline_in_network_namespace(tmp_path: Path) -> None:
    _require_language()
    bwrap = _find_bwrap()
    if not bwrap:
        pytest.skip("bwrap --unshare-net is not available on this machine")

    # Skip cleanly if the optional Flatpak engine is missing on this machine.
    sys.path.insert(0, str(ROOT / "src"))
    from fex.engines.localtranslate import LocalTranslateEngine

    if not LocalTranslateEngine(use_taskset=False, track_memory=False).is_available():
        pytest.skip("LocalTranslate Flatpak is not available in this environment")

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    env["FEX_CONFIG_DIR"] = str(tmp_path / "config")
    env["FEX_DATA_DIR"] = str(tmp_path / "data")
    env["FEX_CACHE_DIR"] = str(tmp_path / "cache")
    code = "from fex.cli.main import main; raise SystemExit(main())"
    try:
        completed = subprocess.run(
            [
                bwrap,
                *BWRAP_ARGS,
                "--chdir",
                str(ROOT),
                sys.executable,
                "-c",
                code,
                "translate",
                "--json",
                "Hello world.",
            ],
            capture_output=True,
            text=True,
            timeout=240,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("real offline CLI translation timed out")
    assert completed.returncode == 0, completed.stderr[-1000:]
    text = completed.stdout.strip()
    assert text, completed.stderr[-1000:]
    payload = json.loads(text)
    assert payload["translation"].strip()
    assert any("\u0600" <= char <= "\u06ff" for char in payload["translation"])
    # Real history was written to the isolated profile.
    assert (tmp_path / "data" / "fex.db").is_file()
