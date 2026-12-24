"""XDG-compliant paths for Fex Translator.

Application files (source, resources, models) live apart from user data.
All user data is local.  Environment overrides exist for tests and for the
portable/AppImage launcher:

* ``FEX_CONFIG_DIR``  – settings/secret files
* ``FEX_DATA_DIR``    – SQLite database, jobs, logs, bridge queue
* ``FEX_CACHE_DIR``   – disposable caches
* ``FEX_RESOURCE_DIR`` – bundled fonts/icons when running frozen
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from fex.version import APP_SLUG


def _xdg(env: str, default: str) -> Path:
    value = os.environ.get(env, "").strip()
    base = Path(value).expanduser() if value else Path.home() / default
    return base


def project_root() -> Path:
    """Best-effort source-checkout root (``.../FexTranslator``)."""
    env = os.environ.get("FEX_PROJECT_ROOT", "").strip()
    if env:
        return Path(env).expanduser()
    here = Path(__file__).resolve()
    # src/fex/core/paths.py -> project root is three parents up.
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "fex").is_dir():
            return parent
    return here.parents[3] if len(here.parents) > 3 else Path.cwd()


def resource_dir() -> Path:
    """Directory containing bundled fonts and icons."""
    env = os.environ.get("FEX_RESOURCE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    # PyInstaller one-dir/one-file: resources are added under ``_MEIPASS``.
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "resources"
        if candidate.is_dir():
            return candidate
    # Frozen executable beside a resources/ folder (onedir fallback).
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in (exe_dir / "resources", exe_dir / "_internal" / "resources"):
            if candidate.is_dir():
                return candidate
    root = project_root() / "resources"
    if root.is_dir():
        return root
    # Fallback for a wheel install where resources live beside the package.
    return Path(__file__).resolve().parents[1] / "resources"


@dataclass(frozen=True)
class AppPaths:
    config_dir: Path
    data_dir: Path
    cache_dir: Path
    resource_dir: Path

    @classmethod
    def default(cls) -> "AppPaths":
        return cls(
            config_dir=_xdg("FEX_CONFIG_DIR", f".config/{APP_SLUG}"),
            data_dir=_xdg("FEX_DATA_DIR", f".local/share/{APP_SLUG}"),
            cache_dir=_xdg("FEX_CACHE_DIR", f".cache/{APP_SLUG}"),
            resource_dir=resource_dir(),
        )

    @classmethod
    def for_root(cls, root: Path) -> "AppPaths":
        """Isolated layout for tests and portable profiles."""
        root = Path(root).expanduser().resolve()
        return cls(
            config_dir=root / "config",
            data_dir=root / "data",
            cache_dir=root / "cache",
            resource_dir=resource_dir(),
        )

    def ensure(self) -> "AppPaths":
        for directory in (self.config_dir, self.data_dir, self.cache_dir):
            directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.config_dir, 0o700)
        except OSError:
            pass
        return self

    # ------------------------------------------------------------ files
    @property
    def db_path(self) -> Path:
        return self.data_dir / "fex.db"

    @property
    def settings_backup_path(self) -> Path:
        return self.data_dir / "fex-backup.json"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def bridge_dir(self) -> Path:
        return self.data_dir / "bridge"

    @property
    def telegram_token_path(self) -> Path:
        return self.config_dir / "telegram_token"

    @property
    def secrets_dir(self) -> Path:
        return self.config_dir / "secrets"

    @property
    def fonts_dir(self) -> Path:
        return self.resource_dir / "fonts"

    @property
    def icons_dir(self) -> Path:
        return self.resource_dir / "icons"
