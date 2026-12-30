"""Fex integration with the PBridge / TG Bridge transport (Agent 6).

``TelegramService`` is what the GUI, CLI and API are allowed to touch.  It
never imports or constructs ``tgbridge.api.TelegramClient`` in the application
process; all Telegram network I/O happens in the dedicated reporter daemon or
in a short-lived subprocess (``scripts/telegram_test.py``).

What this service does:

* validate and store the bot token with mode ``0600`` and keep PBridge's
  ``data/bridge/token.txt`` symlink pointing at it;
* queue agent-authored notifications in the durable local outbox through
  ``scripts/reporting_common.py`` (session/command logging is retired and is
  never re-enabled here);
* start/stop/query the delivery daemon (``scripts/start_reporting.sh`` /
  ``stop_reporting.sh``);
* report redacted status including queue counts, reporter state and the SOCKS5
  endpoint.

Nothing in this module prints or returns the full token.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from fex.core.paths import AppPaths, project_root
from fex.version import APP_SLUG

from .token_store import (
    file_mode,
    mask_token,
    read_secret_token,
    redact_token_shaped,
    store_token,
    validate_token,
)

__all__ = ["TelegramService"]

#: Public-safe defaults.  Real Telegram owner/group IDs belong in the local
#: bridge config or settings database and are never committed.
DEFAULT_OWNER_ID = 0
DEFAULT_GROUP_ID = 0
DEFAULT_PROXY = "socks5h://127.0.0.1:10808"
ALLOWED_PROXY_SCHEMES = {"socks5", "socks5h"}

ENV_LOCK = threading.RLock()


@contextmanager
def _environment(data_dir: Path, config_dir: Path) -> Iterator[None]:
    """Temporarily point reporting_common at this service's app paths.

    ``reporting_common`` reads ``FEX_DATA_DIR`` / ``FEX_CONFIG_DIR`` at call
    time.  The lock keeps concurrent GUI threads from seeing each other's
    values; the previous environment is always restored.
    """
    with ENV_LOCK:
        keys = ("FEX_DATA_DIR", "FEX_CONFIG_DIR")
        previous = {key: os.environ.get(key) for key in keys}
        os.environ["FEX_DATA_DIR"] = str(data_dir)
        os.environ["FEX_CONFIG_DIR"] = str(config_dir)
        try:
            yield
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _load_reporting_common() -> Any:
    """Load ``scripts/reporting_common.py`` without mutating ``sys.path``."""
    path = project_root() / "scripts" / "reporting_common.py"
    spec = importlib.util.spec_from_file_location("fex_reporting_common", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("reporting_common.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _safe_proxy(proxy: str) -> str:
    """Display form of a proxy URI with any embedded credentials removed."""
    try:
        parsed = urllib.parse.urlsplit(proxy)
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        scheme = parsed.scheme or ""
        if scheme and host:
            return f"{scheme}://{host}{port}"
    except (ValueError, TypeError):
        pass
    return redact_token_shaped(proxy)


def _proxy_scheme(proxy: str) -> str:
    try:
        return (urllib.parse.urlsplit(proxy).scheme or "").lower()
    except (ValueError, TypeError):
        return ""


def _default_profile(config_dir: Path) -> bool:
    """True only for the real ``~/.config/fex-translator`` profile."""
    try:
        default = (Path.home() / ".config" / APP_SLUG).resolve()
        return Path(config_dir).expanduser().resolve() == default
    except OSError:
        return False


class TelegramService:
    """Safe façade around the PBridge transport for GUI/CLI/API callers."""

    def __init__(
        self,
        paths: AppPaths | Path | str | None = None,
        settings_manager: Any = None,
        *,
        bridge_dirs: list[str | Path] | None = None,
    ) -> None:
        if paths is None:
            self.paths = AppPaths.default()
        elif isinstance(paths, AppPaths):
            self.paths = paths
        else:
            self.paths = AppPaths.for_root(Path(paths))
        self.settings_manager = settings_manager
        if bridge_dirs is not None:
            self._bridge_dirs = [Path(item).expanduser() for item in bridge_dirs]
        elif _default_profile(self.paths.config_dir):
            # PBridge's own CLI (and docs/ARCHITECTURE.md §11) use
            # <project>/data/bridge/token.txt; the reporter daemon reads the
            # 0600 secret file directly.
            self._bridge_dirs = [project_root() / "data" / "bridge"]
        else:
            # Isolated/portable profiles never touch repository data.
            self._bridge_dirs = [self.paths.data_dir / "bridge"]

    # ------------------------------------------------------------------ paths
    @property
    def secret_path(self) -> Path:
        return self.paths.telegram_token_path

    @property
    def pid_path(self) -> Path:
        return self.paths.data_dir / "reporter.pid"

    @property
    def status_path(self) -> Path:
        return self.paths.data_dir / "reporter_status.json"

    def _ensure_dirs(self) -> None:
        try:
            self.paths.config_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.paths.config_dir, 0o700)
        except OSError:
            pass
        try:
            self.paths.data_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.paths.data_dir, 0o700)
        except OSError:
            pass

    # --------------------------------------------------------------- settings
    def _setting(self, dotted: str, default: Any = None) -> Any:
        manager = self.settings_manager
        if manager is None:
            return default
        try:
            getter = getattr(manager, "get", None)
            if callable(getter):
                value = getter(dotted)
                if value is not None:
                    return value
        except Exception:
            pass
        node: Any = manager
        try:
            if not isinstance(node, Mapping) and hasattr(manager, "all"):
                node = manager.all()
            for part in dotted.split("."):
                if not isinstance(node, Mapping) or part not in node:
                    return default
                node = node[part]
            return node
        except Exception:
            return default

    def _update_settings(self, changes: Mapping[str, Any]) -> None:
        manager = self.settings_manager
        if manager is None:
            return
        try:
            updater = getattr(manager, "update", None)
            if callable(updater):
                updater(dict(changes))
                return
            setter = getattr(manager, "set", None)
            if callable(setter) and len(changes) == 1:
                key, value = next(iter(changes.items()))
                setter(key, value)
        except Exception:
            pass

    # ----------------------------------------------------------- bridge facts
    def _bridge_config(self) -> Any:
        """Read PBridge settings (proxy/owner/group) without any network I/O.

        Uses this service's profile bridge directory so tests and portable
        profiles never read the developer's real ``data/bridge/config.json``.
        """
        try:
            repo_root = str(project_root())
            if repo_root not in sys.path:
                sys.path.insert(0, repo_root)
            from tgbridge.config import load_config  # noqa: PLC0415 — lazy import

            bridge = self._bridge_dirs[0] if self._bridge_dirs else self.paths.data_dir / "bridge"
            return load_config(root=bridge.parent)
        except Exception:
            return None

    def _bridge_summary(self) -> dict[str, Any]:
        cfg = self._bridge_config()
        proxy = os.environ.get("TG_BRIDGE_PROXY", "").strip()
        owner = DEFAULT_OWNER_ID
        group = DEFAULT_GROUP_ID
        if cfg is not None:
            proxy = proxy or str(getattr(cfg, "proxy", "") or "").strip()
            owner = int(getattr(cfg, "owner_id", owner) or owner)
            group = int(getattr(cfg, "group_id", group) or group)
        proxy = proxy or DEFAULT_PROXY
        scheme = _proxy_scheme(proxy)
        return {
            "proxy": _safe_proxy(proxy),
            "proxy_scheme": scheme,
            "proxy_valid": scheme in ALLOWED_PROXY_SCHEMES,
            "owner_id": owner,
            "group_id": group,
        }

    def _queue_stats(self) -> dict[str, Any]:
        try:
            module = _load_reporting_common()
            with _environment(self.paths.data_dir, self.paths.config_dir):
                stats = module.stats()
            if isinstance(stats, Mapping):
                return dict(stats)
        except Exception as exc:
            return {"error": type(exc).__name__}
        return {}

    def _token_links(self) -> list[dict[str, Any]]:
        secret = self.secret_path
        links: list[dict[str, Any]] = []
        for directory in self._bridge_dirs:
            link = directory / "token.txt"
            try:
                ok = link.is_symlink() and link.exists() and (
                    os.path.realpath(link) == os.path.realpath(secret)
                )
            except OSError:
                ok = False
            links.append({"path": str(link), "ok": bool(ok)})
        return links

    # -------------------------------------------------------------- public API
    def status(self) -> dict[str, Any]:
        """Current Telegram/reporter state.  Never includes the full token."""
        token = read_secret_token(self.secret_path)
        mode = file_mode(self.secret_path)
        bridge = self._bridge_summary()
        reporter: dict[str, Any] = {}
        last_error = ""
        try:
            if self.status_path.is_file():
                data = json.loads(self.status_path.read_text("utf-8"))
                if isinstance(data, dict):
                    last_error = redact_token_shaped(str(data.get("last_error") or ""))
                    reporter = {
                        "state": str(data.get("state") or ""),
                        "last_sent": data.get("last_sent"),
                        "last_message_id": data.get("last_message_id"),
                        "updated_at": data.get("updated_at"),
                        "pid": data.get("pid"),
                    }
        except Exception:
            reporter = {}
        return {
            "configured": bool(token),
            "token_valid": bool(token) and validate_token_safe(token),
            "token_masked": mask_token(token),
            "token_path": str(self.secret_path),
            "token_mode": mode,
            "token_permissions_ok": mode == "600",
            "bridge_links": self._token_links(),
            "proxy": bridge["proxy"],
            "proxy_scheme": bridge["proxy_scheme"],
            "proxy_valid": bridge["proxy_valid"],
            "owner_id": bridge["owner_id"],
            "group_id": bridge["group_id"],
            "reporter_running": self.reporter_running(),
            "reporter": reporter,
            "queue": self._queue_stats(),
            "settings": {
                "enabled": bool(self._setting("telegram.enabled", False)),
                "tested": bool(self._setting("telegram.tested", False)),
            },
            "last_error": last_error,
            "api_process": "no-telegram-client",
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }

    def configure_token(self, token: str) -> dict[str, Any]:
        """Validate and store a bot token as ``0600`` and update PBridge links.

        Raises :class:`ValueError` for an invalid shape.  The full token is
        never printed, logged or returned.
        """
        clean = validate_token(token)
        self._ensure_dirs()
        result = store_token(
            clean,
            secret_path=self.secret_path,
            bridge_dirs=self._bridge_dirs,
        )
        self._update_settings({"telegram.tested": False})
        result["permissions_ok"] = file_mode(self.secret_path) == "600"
        return result

    def test_connection(self, *, send_test_message: bool = True, timeout: float = 60.0) -> dict[str, Any]:
        """Run getMe + a test message in a short-lived subprocess.

        The Telegram client and PySocks monkey-patch never run in this process,
        so the GUI remains network-neutral.  Returns ``ok``, ``message_id`` and
        a redacted ``error`` (never the token).
        """
        if not self.secret_path.is_file():
            return {"ok": False, "message_id": None, "error": "Telegram bot token is not configured."}
        script = project_root() / "scripts" / "telegram_test.py"
        if not script.is_file():
            return {"ok": False, "message_id": None, "error": "telegram_test.py is missing."}
        args = [
            sys.executable,
            str(script),
            "--json",
            "--config-dir",
            str(self.paths.config_dir),
            "--data-dir",
            str(self.paths.data_dir),
            "--timeout",
            str(max(1.0, float(timeout))),
        ]
        if not send_test_message:
            args.append("--no-message")
        env = os.environ.copy()
        env["FEX_CONFIG_DIR"] = str(self.paths.config_dir)
        env["FEX_DATA_DIR"] = str(self.paths.data_dir)
        try:
            completed = subprocess.run(
                args,
                cwd=str(project_root()),
                env=env,
                capture_output=True,
                text=True,
                timeout=float(timeout) + 15.0,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "message_id": None, "error": "Telegram connection test timed out."}
        except Exception as exc:
            return {
                "ok": False,
                "message_id": None,
                "error": f"Telegram connection test failed: {type(exc).__name__}",
            }
        payload: dict[str, Any] = {}
        try:
            lines = [line for line in (completed.stdout or "").splitlines() if line.strip()]
            if lines:
                payload = json.loads(lines[-1])
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        message_id = payload.get("message_id")
        try:
            message_id = int(message_id) if message_id else None
        except (TypeError, ValueError):
            message_id = None
        error = redact_token_shaped(str(payload.get("error") or ""))
        ok = bool(payload.get("ok")) and completed.returncode == 0
        if not ok and not error:
            error = "Telegram connection test failed."
        return {
            "ok": ok,
            "message_id": message_id,
            "error": "" if ok else error,
            "stage": str(payload.get("stage") or ""),
            "proxy": str(payload.get("proxy") or ""),
            "bot_username": str(payload.get("bot_username") or ""),
        }

    def queue_notification(
        self,
        message: str,
        category: str = "activity",
        agent: str = "Fex Translator",
    ) -> dict[str, Any]:
        """Queue one agent-authored notification through reporting_common.

        Only the explicit message is queued; no shell command, file digest or
        translation content is collected.  The durable reporter daemon performs
        the actual delivery (or retries while offline).  Returns queue metadata
        (``id``, ``queued``, ``duplicate``) and never the message body.
        """
        text = str(message or "").strip()
        if not text:
            raise ValueError("notification message is empty")
        module = _load_reporting_common()
        with _environment(self.paths.data_dir, self.paths.config_dir):
            event_id, duplicate = module.enqueue_report(
                text,
                agent=str(agent or "Fex Translator"),
                category=str(category or "activity"),
            )
            resolved_agent = module.resolve_agent("", str(agent or "Fex Translator"))
        return {
            "ok": True,
            "id": int(event_id),
            "queued": not bool(duplicate),
            "duplicate": bool(duplicate),
            "agent": str(resolved_agent or agent or "Fex Translator"),
            "category": str(category or "activity"),
            "reporter_running": self.reporter_running(),
        }

    # ------------------------------------------------------------- reporter
    def reporter_running(self) -> bool:
        """True when the delivery daemon pidfile points at a live process."""
        try:
            pid = int(self.pid_path.read_text("utf-8").strip())
        except Exception:
            return False
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def _script_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["FEX_DATA_DIR"] = str(self.paths.data_dir)
        env["FEX_CONFIG_DIR"] = str(self.paths.config_dir)
        return env

    def _run_script(self, name: str, *, timeout: float = 25.0) -> bool:
        script = project_root() / "scripts" / name
        if not script.is_file():
            return False
        try:
            completed = subprocess.run(
                ["/usr/bin/bash", str(script)],
                cwd=str(project_root()),
                env=self._script_env(),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except Exception:
            return False
        return completed.returncode == 0

    def start_reporter(self) -> bool:
        """Start the delivery daemon (detached subprocess); never sends itself."""
        if self.reporter_running():
            return True
        if not self._run_script("start_reporting.sh"):
            return False
        return self.reporter_running()

    def stop_reporter(self) -> bool:
        """Stop the delivery daemon and wait for its pidfile to disappear."""
        if not self.reporter_running():
            return True
        self._run_script("stop_reporting.sh", timeout=20.0)
        return not self.reporter_running()


def validate_token_safe(token: object) -> bool:
    try:
        validate_token(token)
        return True
    except ValueError:
        return False
