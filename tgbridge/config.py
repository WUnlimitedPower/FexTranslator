"""پیکربندی پل تلگرام: توکن، شناسه‌ها و مسیرهای داده.

توکن ربات «موقت» است و هر روز عوض می‌شود، پس هیچ‌وقت در کد hardcode نمی‌شود.
ترتیب خواندن توکن:

1. متغیر محیطی ``TG_BRIDGE_TOKEN``
2. فایل ``<data>/bridge/token.txt`` (تک‌خطی)
3. فایل ``<data>/bridge/config.json`` کلید ``token``

``data/`` در ``.gitignore`` است، بنابراین توکن در گیت ذخیره نمی‌شود.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from .proxy import DEFAULT_PROXY

# ---------------------------------------------------------------- constants
# No personal Telegram identifiers are hardcoded in the public repository.
# Set the real owner/group IDs in <data>/bridge/config.json or the settings DB.
DEFAULT_OWNER_ID = 0
DEFAULT_GROUP_ID = 0
API_BASE = "https://api.telegram.org"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """ریشه‌ی داده‌ها؛ با ``TC_DATA_DIR`` قابل تغییر است (برای تست‌ها)."""
    override = os.environ.get("TC_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return project_root() / "data"


def project_root() -> Path:
    return PROJECT_ROOT


def bridge_dir(root: Path | None = None) -> Path:
    d = (root or data_dir()) / "bridge"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- config
@dataclass
class BridgeConfig:
    """تنظیمات کامل پل."""

    # ``repr=False``: توکن هرگز نباید در لاگ/تریس‌بک چاپ شود
    token: str = field(default="", repr=False)
    # SOCKS5 URI for every Bot API request.  Never an HTTP proxy; never direct.
    proxy: str = field(
        default_factory=lambda: (os.environ.get("TG_BRIDGE_PROXY") or DEFAULT_PROXY).strip()
    )
    owner_id: int = DEFAULT_OWNER_ID
    group_id: int = DEFAULT_GROUP_ID
    bot_username: str = ""
    poll_timeout: int = 10           # ثانیه؛ Long Polling (پاسخ سریع‌تر)
    request_timeout: int = 35
    max_media_mb: int = 45           # سقف ارسال فایل توسط ربات
    # تأییدیه‌ی کوتاه دریافت («✅ پیامت رسید») روشن است تا مالک هیچ‌وقت
    # احساس نکند پیامش گم شده (درخواست مالک).
    ack: bool = True
    settle_seconds: float = 0.6      # فاصله‌ی بین دورهای پولینگ
    backoff_base: float = 1.5
    backoff_max: float = 30.0
    root: Path = field(default_factory=data_dir)

    # ------------------------------------------------------------- paths
    @property
    def home(self) -> Path:
        return bridge_dir(self.root)

    @property
    def state_path(self) -> Path:
        return self.home / "state.json"

    @property
    def inbox_path(self) -> Path:
        return self.home / "inbox.jsonl"

    @property
    def outbox_path(self) -> Path:
        return self.home / "outbox.jsonl"

    @property
    def log_path(self) -> Path:
        return self.home / "bridge.log"

    @property
    def pid_path(self) -> Path:
        return self.home / "bridge.pid"

    @property
    def media_dir(self) -> Path:
        d = self.home / "media"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ------------------------------------------------------------ helpers
    @property
    def configured(self) -> bool:
        """آیا توکن معتبر به‌نظر می‌رسد؟ (شکل ``<digits>:<rest>``)"""
        if not self.token or ":" not in self.token:
            return False
        head, _, tail = self.token.partition(":")
        return head.isdigit() and len(tail) >= 20

    def api_url(self, method: str) -> str:
        return f"{API_BASE}/bot{self.token}/{method}"

    def is_owner(self, user_id: object) -> bool:
        try:
            return int(user_id) == int(self.owner_id)
        except (TypeError, ValueError):
            return False

    def is_group(self, chat_id: object) -> bool:
        try:
            return int(chat_id) == int(self.group_id)
        except (TypeError, ValueError):
            return False

    def with_token(self, token: str) -> "BridgeConfig":
        return replace(self, token=(token or "").strip())


# ---------------------------------------------------------------- loading
def read_token(root: Path | None = None) -> str:
    """توکن را به ترتیب اولویت از env/فایل می‌خواند. هیچ‌وقت چاپش نکن."""
    env = (os.environ.get("TG_BRIDGE_TOKEN") or "").strip()
    if env:
        return env
    home = (root or data_dir()) / "bridge"
    f = home / "token.txt"
    try:
        if f.exists():
            tok = f.read_text("utf-8").strip()
            if tok:
                return tok
    except Exception:
        pass
    cfg = home / "config.json"
    try:
        if cfg.exists():
            data = json.loads(cfg.read_text("utf-8"))
            return str(data.get("token") or "").strip()
    except Exception:
        pass
    return ""


def save_token(token: str, root: Path | None = None) -> Path:
    """توکن را با دسترسی محدود ذخیره می‌کند (برای توکن‌های روزانه)."""
    home = bridge_dir(root)
    f = home / "token.txt"
    f.write_text((token or "").strip() + "\n", "utf-8")
    try:
        os.chmod(f, 0o600)
    except Exception:
        pass
    return f


def load_config(root: Path | None = None, **overrides: object) -> BridgeConfig:
    """تنظیمات را می‌سازد؛ ``overrides`` روی مقادیر پیش‌فرض اولویت دارد."""
    base = root or data_dir()
    cfg = BridgeConfig(root=base)
    home = base / "bridge"
    extra: dict[str, object] = {}
    file_proxy = ""
    f = home / "config.json"
    try:
        if f.exists():
            raw = json.loads(f.read_text("utf-8"))
            for key in ("owner_id", "group_id", "poll_timeout", "request_timeout", "max_media_mb"):
                if key in raw and raw[key] not in (None, ""):
                    extra[key] = int(raw[key])
            file_proxy = str(raw.get("proxy") or "").strip()
    except Exception:
        pass
    # Environment wins, then bridge/config.json, then the SOCKS5 default.
    env_proxy = os.environ.get("TG_BRIDGE_PROXY", "").strip()
    proxy = env_proxy or file_proxy or cfg.proxy
    cfg = replace(cfg, **extra, proxy=proxy) if extra else replace(cfg, proxy=proxy)
    if overrides:
        clean = {k: v for k, v in overrides.items() if v is not None}
        cfg = replace(cfg, **clean)
    return cfg.with_token(read_token(base))
