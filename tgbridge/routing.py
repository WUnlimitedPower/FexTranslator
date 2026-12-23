"""مسیریابی آپدیت‌های تلگرام: چه چیزی به ایجنت می‌رسد و به کجا پاسخ داده شود.

قواعد امنیتی (مهم‌ترین بخش پل):

* فقط پیام‌های **مالک** تحویل داده می‌شود.
* پیام اعضای تیم فقط *ثبت* می‌شود تا در گزارش‌ها دیده شود، اما هرگز به ایجنت
  نمی‌رود و ربات هم به آن پاسخ نمی‌دهد.
* در گروه فقط پیام مالک بررسی می‌شود؛ و از آن‌ها هم تنها ریپلای روی پیام ربات،
  منشن ربات یا دستور (`/...`) تحویل می‌شود. بقیه‌ی پیام‌های مالک به‌عنوان
  «زمینه» (context) ثبت می‌شوند.

هیچ‌وقت روی آپدیت خراب استثنا پرت نمی‌شود؛ نتیجه در بدترین حالت
``Decision(deliver=False, lane="ignore", ...)`` است.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .api import Update
from .config import BridgeConfig

# دلیل‌های فارسی مشترک
REASON_TEAM = "پیام تیم — تحویل داده نشد"
REASON_IGNORE = "چت ناشناس — تحویل داده نشد"
REASON_UNKNOWN = "نوع آپدیت ناشناخته — نادیده گرفته شد"
REASON_BAD = "آپدیت نامعتبر — نادیده گرفته شد"
REASON_NO_CHAT = "آپدیت ناقص: شناسه‌ی چت نبود — نادیده گرفته شد"
REASON_NO_SENDER = "آپدیت ناقص: فرستنده نبود — نادیده گرفته شد"


@dataclass
class Decision:
    """نتیجه‌ی مسیریابی یک آپدیت."""

    deliver: bool
    reason: str
    lane: str
    reply_chat_id: int | None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "deliver": bool(self.deliver),
            "reason": self.reason,
            "lane": self.lane,
            "reply_chat_id": self.reply_chat_id,
            "note": self.note,
        }


# ------------------------------------------------------------------ helpers
def _as_update(update: Any) -> Update | None:
    """هر ورودی را بی‌خطر به ``Update`` تبدیل می‌کند (یا ``None``)."""
    if update is None:
        return None
    if isinstance(update, Update):
        return update
    if isinstance(update, dict):
        try:
            return Update(update_id=int(update.get("update_id") or 0), raw=update)
        except Exception:
            return None
    return None


def _prop(obj: Any, name: str, default: Any = None) -> Any:
    """خواندن امن یک پراپرتی (حتی اگر پراپرتی استثنا بدهد)."""
    try:
        value = getattr(obj, name, default)
    except Exception:
        return default
    return default if value is None else value


def _reply_is_bot(update: Update, bot_id: int) -> bool:
    if not bot_id:
        return False
    reply = _prop(update, "reply_to", {}) or {}
    if not isinstance(reply, dict):
        return False
    sender = reply.get("from")
    if not isinstance(sender, dict):
        return False
    try:
        return int(sender.get("id") or 0) == int(bot_id)
    except (TypeError, ValueError):
        return False


def _mentions_bot(text: str, bot_username: str) -> bool:
    username = str(bot_username or "").strip().lstrip("@").lower()
    if not username or not text:
        return False
    return f"@{username}" in str(text).lower()


def _is_command(text: str) -> bool:
    return str(text or "").strip().startswith("/")


# ------------------------------------------------------------------ classify
def classify(
    update: Any,
    cfg: BridgeConfig,
    *,
    bot_id: int = 0,
    bot_username: str = "",
) -> Decision:
    """آپدیت را بر اساس قواعد امنیتی دسته‌بندی می‌کند."""
    try:
        upd = _as_update(update)
    except Exception:
        upd = None
    if upd is None:
        return Decision(False, REASON_BAD, "ignore", None)

    try:
        kind = str(_prop(upd, "kind", "unknown") or "unknown")
        if kind == "unknown":
            return Decision(False, REASON_UNKNOWN, "ignore", None)

        chat_id = _prop(upd, "chat_id")
        chat_type = str(_prop(upd, "chat_type", "") or "")
        sender_id = _prop(upd, "sender_id")

        # -------------------------------------------------- callback_query
        if kind == "callback_query":
            if sender_id is None:
                return Decision(False, "کالبک بدون فرستنده — نادیده گرفته شد", "ignore", None)
            if not cfg.is_owner(sender_id):
                if chat_id is not None and cfg.is_group(chat_id):
                    return Decision(False, REASON_TEAM, "team", None)
                return Decision(False, "کالبک غیرمالک — تحویل داده نشد", "team", None)
            if chat_id is None:
                return Decision(
                    True,
                    "کالبک مالک — چت نامشخص ولی به ایجنت تحویل داده شد",
                    "owner_pm",
                    None,
                )
            if cfg.is_group(chat_id):
                return Decision(True, "کالبک مالک در گروه — تحویل به ایجنت", "owner_group", int(chat_id))
            if chat_type == "private":
                return Decision(True, "کالبک مالک در پیوی — تحویل به ایجنت", "owner_pm", int(chat_id))
            return Decision(True, "کالبک مالک در چت دیگر — تحویل به ایجنت", "owner_other", int(chat_id))

        # -------------------------------------------------- message kinds
        if chat_id is None:
            return Decision(False, REASON_NO_CHAT, "ignore", None)
        if sender_id is None:
            return Decision(False, REASON_NO_SENDER, "ignore", None)
        text = str(_prop(upd, "text", "") or "")
        is_owner = cfg.is_owner(sender_id)
        cid = int(chat_id)

        # گروه رسمی پروژه: فقط مالک مهم است
        if cfg.is_group(cid):
            if not is_owner:
                return Decision(False, REASON_TEAM, "team", None)
            if _reply_is_bot(upd, bot_id) or _mentions_bot(text, bot_username) or _is_command(text):
                return Decision(
                    True,
                    "پیام مالک در گروه (ریپلای روی ربات/منشن/دستور) — تحویل به ایجنت",
                    "owner_group",
                    cid,
                )
            return Decision(
                True,
                "پیام مالک در گروه — به‌عنوان زمینه (context) نگه داشته شد",
                "owner_group_context",
                cid,
                note="context",
            )

        # پیوی
        if chat_type == "private":
            if is_owner:
                return Decision(True, "پیوی مالک — تحویل به ایجنت", "owner_pm", cid)
            return Decision(
                False,
                "پیوی غیرمالک — فقط ثبت شد و تحویل داده نشد",
                "team",
                None,
            )

        # هر چت دیگر
        if is_owner:
            return Decision(True, "پیام مالک در چت دیگر — تحویل به ایجنت", "owner_other", cid)
        return Decision(False, REASON_IGNORE, "ignore", None)
    except Exception as exc:  # pragma: no cover - تورِ ایمنی
        return Decision(False, f"خطای غیرمنتظره در مسیریابی ({type(exc).__name__}) — نادیده گرفته شد", "ignore", None)


def owner_reply_target(cfg: BridgeConfig, chat_id: Any = None, chat_type: str = "") -> int:
    """مقصد پیش‌فرض پاسخ‌های مالک/گزارش‌ها برای یک چت."""
    try:
        if chat_id is not None:
            cid = int(chat_id)
            if cfg.is_group(cid):
                return int(cfg.group_id)
            if cfg.is_owner(cid):
                return int(cfg.owner_id)
            if str(chat_type or "") == "private":
                return int(cfg.owner_id)
            return cid
    except (TypeError, ValueError):
        pass
    return int(cfg.owner_id)
