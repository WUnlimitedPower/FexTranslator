"""API برنامه‌نویسی‌محور پل تلگرام برای ایجنت هوش مصنوعی و اسکریپت‌ها.

این ماژول «رابط ایجنت» است: هیچ‌جا ربات را اجرا نمی‌کند و فقط دو کار انجام می‌دهد:

* **گزارش دادن** — :func:`notify_owner` / :func:`send_to_group` (و مترادف
  :func:`reply_to_owner`) پیام را به مالک یا گروه می‌رسانند.
* **خواندن وضعیت** — :func:`pending_messages` / :func:`format_inbox` /
  :func:`status` صندوق ورودی و وضعیت پل را برمی‌گردانند.

دو حالت ارسال وجود دارد تا هم‌زمان با دیمن هم‌زیستی امن باشد:

``client=...``
    ارسال مستقیم و لحظه‌ای با همان کلاینت (برای تست یا زمانی که دیمن خاموش است).
``client=None`` (پیش‌فرض)
    پیام در «صندوق خروجی» ثبت می‌شود و دیمنِ همیشه‌روشن آن را می‌فرستد؛ این
    حالت با Long Polling تضاد ندارد، چند بار ارسال نمی‌شود و خطاهای شبکه را
    دیمن با تلاش مجدد مدیریت می‌کند.

امنیت: توکن ربات هیچ‌وقت در خروجی چاپ نمی‌شود. هر متن خروجی از
:func:`redact` عبور می‌کند و توکن فقط به شکل ``1234…WX`` دیده می‌شود.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .config import BridgeConfig, load_config

__all__ = [
    "BridgeUnavailable",
    "awaiting_answer",
    "daemon_state",
    "format_inbox",
    "looks_like_bridge",
    "mark_stopped",
    "mask_token",
    "notify_owner",
    "pending_messages",
    "redact",
    "reply_to_owner",
    "send_to_group",
    "status",
]

# --------------------------------------------------------------------- token
# الگوی توکن Bot API:  <digits>:<secret>  — برای ماسک کردن در هر خروجی.
TOKEN_PATTERN = re.compile(r"\d{5,}:[A-Za-z0-9_\-]{15,}")
MASK = "…"


def mask_token(token: str | None) -> str:
    """توکن را کوتاه و بی‌خطر می‌کند: ۴ رقم اول شناسه + ۲ کاراکتر آخر راز.

    ``7639000000:AAF-verysecretYI`` → ``7639…YI``
    """
    text = (token or "").strip()
    if not text:
        return ""
    head, sep, tail = text.partition(":")
    if not sep:
        return "…" if len(text) <= 6 else f"{text[:4]}{MASK}{text[-2:]}"
    if not tail:
        return f"{head[:4]}{MASK}"
    return f"{head[:4]}{MASK}{tail[-2:]}"


def redact(text: object, token: str = "") -> str:
    """هر توکنی را در متن (خطا، URL، لاگ) با شکل ماسک‌شده جایگزین می‌کند."""
    out = str(text if text is not None else "")
    if token:
        out = out.replace(token, f"bot{mask_token(token)}")
    return TOKEN_PATTERN.sub(lambda m: mask_token(m.group(0)), out)


# ------------------------------------------------------------------ helpers
class BridgeUnavailable(RuntimeError):
    """هسته‌ی پل (``tgbridge.store``/``tgbridge.daemon``) در دسترس نیست."""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _open_store(cfg: BridgeConfig):
    """استور را با import تنبل می‌سازد تا دستورهای ساده به هسته وابسته نباشند."""
    try:
        from .store import Store  # noqa: PLC0415 — import تنبل عمدی
    except Exception as exc:  # pragma: no cover - فقط وقتی هسته ناقص است
        raise BridgeUnavailable(f"هسته‌ی پل نصب نیست (tgbridge.store): {exc}") from exc
    return Store(cfg)


def _first(item: Mapping[str, Any], *keys: str) -> Any:
    """اولین کلید موجود و غیرخالی را برمی‌گرداند (تحمل‌پذیر نسبت به نام فیلد)."""
    for key in keys:
        if key in item:
            value = item[key]
            if value not in (None, ""):
                return value
    return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _is_delivered(item: Mapping[str, Any]) -> bool:
    for key in ("delivered", "is_delivered", "seen", "done"):
        if key in item:
            return _as_bool(item[key])
    status = str(item.get("status") or "").lower()
    return status in ("delivered", "sent", "done", "answered")


def _is_pending(item: Mapping[str, Any]) -> bool:
    if "pending" in item:
        return _as_bool(item["pending"])
    return not _is_delivered(item)


def _pick_id(value: Any, fallback: Mapping[str, Any] | None = None) -> Any:
    """شناسه‌ی رکورد را از خروجی append_outbox استخراج می‌کند (dict/int/None)."""
    if isinstance(value, Mapping):
        got = _first(value, "id", "_id", "seq", "n")
        if got is not None:
            return got
    elif isinstance(value, int) and not isinstance(value, bool):
        return value
    if fallback:
        return _first(fallback, "id", "_id")
    return None


def _fmt_time(value: Any) -> str:
    """زمان را برای نمایش انسانی به ``YYYY-MM-DD HH:MM`` تبدیل می‌کند."""
    if value in (None, ""):
        return "—"
    stamp: float | None = None
    if isinstance(value, bool):
        return "—"
    if isinstance(value, (int, float)):
        stamp = float(value)
    else:
        raw = str(value).strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone()
            return parsed.strftime("%Y-%m-%d %H:%M")
        except Exception:
            try:
                stamp = float(raw)
            except Exception:
                return raw[:19]
    if stamp is None:
        return str(value)[:19]
    if stamp > 1e11:  # میلی‌ثانیه
        stamp /= 1000.0
    try:
        return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(value)[:19]


# ------------------------------------------------------------ daemon / pid
def _pid_alive(pid: Any) -> bool:
    """آیا pid یک پروسه‌ی زنده (و نه zombie) است؟"""
    try:
        number = int(pid)
    except (TypeError, ValueError):
        return False
    if number <= 0:
        return False
    try:
        os.kill(number, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return not _pid_is_zombie(number)


def _pid_is_zombie(pid: int) -> bool:
    """zombie یعنی پروسه مرده ولی هنوز reaped نشده؛ «در حال اجرا» نیست."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text("utf-8")
    except Exception:
        return False
    try:
        rest = stat.rsplit(")", 1)[1].strip()
    except IndexError:
        return False
    return rest.startswith("Z")


def mark_stopped(cfg: BridgeConfig | None = None) -> bool:
    """ضربان ذخیره‌شده را «کهنه» می‌کند (پس از توقف عمدی).

    بدون این کار، تا ``۳ × poll_timeout`` ثانیه بعد از توقف، ``status`` ممکن است
    بگوید «احتمالاً در حال اجرا» چون ضربان آخری که دیمن نوشته هنوز تازه است.
    """
    cfg = cfg or load_config()
    path = Path(cfg.state_path)
    try:
        raw = json.loads(path.read_text("utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except Exception:
        raw = {}
    beat = raw.get("heartbeat")
    beat = dict(beat) if isinstance(beat, Mapping) else {}
    beat["at"] = 0.0
    beat["pid"] = 0
    beat["stopped_at"] = _now_iso()
    raw["heartbeat"] = beat
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / (path.name + ".tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def looks_like_bridge(pid: Any) -> bool:
    """آیا cmdline این pid واقعاً خودِ پل است؟

    جلوی فاجعه‌ی «pidfile قدیمی + pid بازاستفاده‌شده» را می‌گیرد. مقایسه روی
    **توکن‌های کامل argv** انجام می‌شود (نه جست‌وجوی زیررشته) تا پروسه‌ای که فقط
    نام پل را در دستورش دارد (مثلاً یک `bash -c "… tgbridge …"`) پل حساب نشود.

    الگوهای پذیرفته‌شده: ``… -m tgbridge.cli run``، یک فایل اجرایی به نام
    ``tgbridge*``، یا ``run_bridge.sh`` (نگهبان). هیچ‌وقت خودِ پروسه یا والد آن
    «پل» شمرده نمی‌شود، چون در آن حالت ``stop`` می‌تواند فراخوان را بکشد.
    """
    try:
        number = int(pid)
    except (TypeError, ValueError):
        return False
    if number <= 0:
        return False
    try:
        if number in (os.getpid(), os.getppid()):
            return False
    except Exception:
        pass
    try:
        raw = Path(f"/proc/{number}/cmdline").read_bytes().decode("utf-8", "replace")
    except PermissionError:
        # پروسه‌ی سیستمی/کاربر دیگر — دیمن ما همیشه با همین کاربر اجرا می‌شود
        return False
    except FileNotFoundError:
        return True
    except Exception:
        return True
    args = [a for a in raw.split("\x00") if a]
    if not args:
        return False  # thread هسته یا پروسه‌ی بدون cmdline
    for arg in args:
        name = os.path.basename(arg)
        if name == "run_bridge.sh" or name.startswith("tgbridge"):
            return True
    return False


def _state_heartbeat(cfg: BridgeConfig) -> dict[str, Any]:
    """ضربان ذخیره‌شده در ``state.json`` را **بدون هیچ نوشتنی** می‌خواند.

    از ``Store.heartbeat()`` استفاده نمی‌کنیم چون آن یک ضربان تازه می‌نویسد و
    pid/زمان فراخوانِ CLI را جای دیمن می‌گذارد.
    """
    try:
        raw = json.loads(Path(cfg.state_path).read_text("utf-8"))
    except Exception:
        return {}
    beat = raw.get("heartbeat") if isinstance(raw, dict) else None
    return dict(beat) if isinstance(beat, Mapping) else {}


def daemon_state(cfg: BridgeConfig | None = None) -> dict[str, Any]:
    """وضعیت دیمن: pidfile + (در صورت نامطمئن بودن pid) تازگی ضربان.

    در محیط‌هایی که بررسی pid قابل اعتماد نیست (PID namespace، pidfile قدیمی،
    دسترسی محدود)، یک ضربان تازه‌ی ``state.json`` نشانه‌ی مطمئن‌تری است که دیمن
    زنده است. ملاک تازگی: ``۳ × poll_timeout`` (حداقل ۳۰ ثانیه).
    """
    cfg = cfg or load_config()
    path = cfg.pid_path
    raw = ""
    try:
        if path.exists():
            raw = path.read_text("utf-8").strip()
    except Exception:
        raw = ""
    pid = int(raw) if raw.isdigit() else None
    alive = pid is not None and _pid_alive(pid)
    pid_verified = bool(alive and looks_like_bridge(pid))

    heartbeat = _state_heartbeat(cfg)
    age = _heartbeat_age(heartbeat)
    try:
        threshold = max(30.0, 3.0 * float(cfg.poll_timeout or 25))
    except (TypeError, ValueError):
        threshold = 75.0
    fresh = age is not None and age <= threshold

    running = bool(pid_verified or fresh)
    if pid_verified:
        source = "pid"
    elif fresh:
        source = "heartbeat"
    else:
        source = "none"
    beat_pid = heartbeat.get("pid")
    try:
        beat_pid = int(beat_pid)
    except (TypeError, ValueError):
        beat_pid = None
    return {
        "running": running,
        "pid": pid if pid_verified else (beat_pid if fresh else None),
        "alive": alive,
        "alive_pid": pid if alive else None,
        "verified": running,
        "pid_verified": pid_verified,
        "source": source,
        "heartbeat": heartbeat,
        "heartbeat_age": None if age is None else round(age, 1),
        "heartbeat_fresh": fresh,
        "heartbeat_threshold": threshold,
        "pid_file": str(path),
        "stale": bool(pid is not None and not running),
    }


# ----------------------------------------------------------------- delivery
def _outbox_record(rec: Mapping[str, Any]) -> dict[str, Any]:
    """رکورد صندوق خروجی (قرارداد مشترک با دیمن؛ کلیدهای اضافی بی‌خطرند)."""
    return {
        "ts": _now_iso(),
        "target": rec["target"],
        "chat_id": int(rec["chat_id"]),
        "text": rec["text"],
        "media": rec.get("media") or None,
        "reply_to": int(rec.get("reply_to") or 0) or None,
        "status": "pending",
        "sent": False,
    }


def _send_now(rec: dict[str, Any], cfg: BridgeConfig, client: Any) -> dict[str, Any]:
    rec["mode"] = "direct"
    try:
        if rec["media"]:
            result = client.send_media(
                rec["chat_id"], rec["media"], rec["text"], reply_to=rec["reply_to"] or None
            )
            rec["method"] = "sendMedia"
        else:
            result = client.send_message(
                rec["chat_id"], rec["text"], reply_to=rec["reply_to"] or None
            )
            rec["method"] = "sendMessage"
    except Exception as exc:
        rec["error"] = redact(str(exc), cfg.token)
        return rec
    rec["ok"] = True
    if isinstance(result, Mapping):
        try:
            rec["message_id"] = int(result.get("message_id") or 0) or None
        except (TypeError, ValueError):
            rec["message_id"] = None
    return rec


def _deliver(
    text: str,
    *,
    chat: str = "owner",
    media: str | Path | None = None,
    reply_to: int | None = None,
    cfg: BridgeConfig | None = None,
    client: Any = None,
) -> dict[str, Any]:
    cfg = cfg or load_config()
    target = "group" if str(chat).lower() == "group" else "owner"
    chat_id = int(cfg.group_id if target == "group" else cfg.owner_id)
    rec: dict[str, Any] = {
        "ok": False,
        "queued": False,
        "mode": "queue" if client is None else "direct",
        "target": target,
        "chat_id": chat_id,
        "message_id": None,
        "outbox_id": None,
        "media": "",
        "reply_to": int(reply_to) if str(reply_to or "").strip().lstrip("-").isdigit() else 0,
        "text": str(text or ""),
        "error": "",
        "hint": "",
    }

    if not rec["text"].strip() and not media:
        rec["error"] = "متن پیام خالی است."
        return rec
    if media:
        path = Path(str(media)).expanduser()
        if not path.is_file():
            rec["error"] = f"فایل پیدا نشد: {path}"
            return rec
        rec["media"] = str(path)
    if not cfg.configured:
        rec["error"] = "توکن ربات تنظیم نشده است."
        rec["hint"] = (
            "با «python -m tgbridge.cli token set <TOKEN>» یا گذاشتن توکن در "
            f"{cfg.home / 'token.txt'} آن را تنظیم کنید."
        )
        return rec

    if client is not None:
        return _send_now(rec, cfg, client)

    try:
        store = _open_store(cfg)
    except BridgeUnavailable as exc:
        rec["error"] = redact(str(exc), cfg.token)
        return rec
    record = _outbox_record(rec)
    try:
        appended = store.append_outbox(record)
    except Exception as exc:
        rec["error"] = redact(f"ثبت در صف ارسال ناموفق بود: {exc}", cfg.token)
        return rec
    rec["ok"] = True
    rec["queued"] = True
    rec["outbox_id"] = _pick_id(appended, record)
    rec["daemon"] = daemon_state(cfg)
    if not rec["daemon"]["running"]:
        rec["hint"] = (
            "دیمن پل در حال اجرا نیست؛ پیام در صف می‌ماند. "
            "با «bash run_bridge.sh start» آن را روشن کنید."
        )
    return rec


def notify_owner(
    text: str,
    *,
    media: str | Path | None = None,
    reply_to: int | None = None,
    cfg: BridgeConfig | None = None,
    client: Any = None,
) -> dict[str, Any]:
    """گزارش به پیوی مالک (``owner_id``).

    بدون ``client`` پیام در صندوق خروجی ثبت می‌شود و دیمن آن را می‌فرستد.
    """
    return _deliver(text, chat="owner", media=media, reply_to=reply_to, cfg=cfg, client=client)


def send_to_group(
    text: str,
    *,
    media: str | Path | None = None,
    reply_to: int | None = None,
    cfg: BridgeConfig | None = None,
    client: Any = None,
) -> dict[str, Any]:
    """ارسال به گروه پروژه (``group_id``)."""
    return _deliver(text, chat="group", media=media, reply_to=reply_to, cfg=cfg, client=client)


def reply_to_owner(
    text: str,
    *,
    media: str | Path | None = None,
    reply_to: int | None = None,
    **kw: Any,
) -> dict[str, Any]:
    """مترادف :func:`notify_owner` (برای خواناییِ «پاسخ به مالک»)."""
    return notify_owner(text, media=media, reply_to=reply_to, **kw)


# -------------------------------------------------------------------- inbox
def _is_owner_lane(lane: Any) -> bool:
    """آیا رکورد از مالک است؟ (هم‌معنی ``store.is_owner_lane``)"""
    return str(lane or "").startswith("owner")


def awaiting_answer(item: Mapping[str, Any]) -> bool:
    """«در انتظار» = پیام مالک که تحویل شده ولی هنوز پاسخ نگرفته است.

    رکوردهای تیم/نادیده هرگز در انتظار حساب نمی‌شوند. این دقیقاً همان معنایی
    است که ``Store.read_inbox(only_pending=True)`` و ``pending_count()`` دارند.
    """
    return (
        _is_owner_lane(_first(item, "lane", "route"))
        and _as_bool(item.get("delivered") if "delivered" in item else item.get("is_delivered"))
        and not _as_bool(item.get("answered") if "answered" in item else item.get("is_answered"))
    )


def _read_inbox(store: Any, limit: int, only_pending: bool) -> list[dict[str, Any]]:
    try:
        items = store.read_inbox(limit=limit, only_pending=only_pending)
    except TypeError:  # امضای متفاوت → فیلتر دستی سازگار با هر دو معنا
        items = store.read_inbox(limit=limit)
        if only_pending:
            items = [
                i
                for i in (items or [])
                if isinstance(i, Mapping) and (awaiting_answer(i) or _is_pending(i))
            ]
    out: list[dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, Mapping):
            out.append(dict(item))
    return out


def pending_messages(cfg: BridgeConfig | None = None, limit: int = 20) -> list[dict[str, Any]]:
    """پیام‌های مالک که **در انتظار پاسخ**اند (تحویل‌شده و بی‌جواب).

    برای خواندن خام همه‌ی پیام‌های رسیده از ``Store.read_inbox()`` یا
    ``cli inbox`` استفاده کنید.
    """
    cfg = cfg or load_config()
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 20
    try:
        store = _open_store(cfg)
    except BridgeUnavailable:
        return []
    try:
        return _read_inbox(store, limit, True)
    except Exception:
        return []


def format_inbox(items: Iterable[Mapping[str, Any]] | None) -> str:
    """بلوک خوانای فارسی از پیام‌های ورودی (زمان/مسیر/متن)."""
    rows = [dict(i) for i in (items or []) if isinstance(i, Mapping)]
    if not rows:
        return "📭 صندوق ورودی خالی است."
    waiting = sum(1 for r in rows if awaiting_answer(r))
    lines = [
        f"📥 صندوق ورودی پل — {len(rows)} پیام ({waiting} در انتظار پاسخ)",
        "─" * 46,
    ]
    for row in rows:
        rid = _first(row, "id", "_id", "seq", "n") or "?"
        when = _fmt_time(_first(row, "ts", "time", "timestamp", "date", "created_at"))
        lane = str(_first(row, "lane", "route", "kind") or "نامشخص")
        chat = _first(row, "chat_id", "from", "user_id", "sender_id")
        chat_txt = "—" if chat is None else str(chat)
        text = str(_first(row, "text", "message", "body", "caption") or "").strip()
        media = _first(row, "media", "media_path", "file", "attachment")
        flags: list[str] = []
        if awaiting_answer(row):
            flags.append("در انتظار پاسخ")
        if _as_bool(row.get("answered") if "answered" in row else row.get("is_answered")):
            flags.append("پاسخ داده‌شده")
        head = f"• #{rid} — {when} — lane={lane} — chat={chat_txt}"
        if flags:
            head += " [" + "، ".join(flags) + "]"
        lines.append(head)
        if media:
            lines.append(f"   📎 پیوست: {media}")
        if text:
            lines.extend(f"   {ln}" for ln in text.splitlines())
        else:
            lines.append("   (بدون متن)")
    return redact("\n".join(lines))


# ------------------------------------------------------------------- status
def status(cfg: BridgeConfig | None = None) -> dict[str, Any]:
    """وضعیت کامل پل با توکن ماسک‌شده (هرگز توکن کامل برنمی‌گرداند).

    توجه: ``Store.heartbeat()`` یک ضربان **تازه** می‌نویسد؛ اینجا از
    ``Store.stats()["heartbeat"]`` خوانده می‌شود تا وضعیت دیمن با pid و زمان
    فراخوانِ CLI خراب نشود.
    """
    cfg = cfg or load_config()
    info: dict[str, Any] = {
        "configured": bool(cfg.configured),
        "token_masked": mask_token(cfg.token),
        "bot_username": str(cfg.bot_username or ""),
        "owner_id": int(cfg.owner_id),
        "group_id": int(cfg.group_id),
        "offset": 0,
        "pending": 0,
        "awaiting_answer": 0,
        "outbox_pending": 0,
        "inbox_total": 0,
        "delivered": 0,
        "sent": 0,
        "failed": 0,
        "heartbeat": {},
        "heartbeat_age": None,
        "daemon": daemon_state(cfg),
        "errors": [],
        "time": _now_iso(),
        "home": str(cfg.home),
        "paths": {
            "home": str(cfg.home),
            "token": str(cfg.home / "token.txt"),
            "inbox": str(cfg.inbox_path),
            "outbox": str(cfg.outbox_path),
            "log": str(cfg.log_path),
            "pid": str(cfg.pid_path),
            "state": str(cfg.state_path),
        },
    }
    try:
        store = _open_store(cfg)
    except BridgeUnavailable as exc:
        info["errors"].append(redact(str(exc), cfg.token))
        return info

    def safe(label: str, fn) -> Any:
        try:
            return fn()
        except Exception as exc:  # pragma: no cover - وابسته به هسته
            info["errors"].append(redact(f"{label}: {exc}", cfg.token))
            return None

    offset = safe("offset", lambda: int(store.offset or 0))
    if offset is not None:
        info["offset"] = offset
    pending = safe("pending", lambda: int(store.pending_count()))
    if pending is not None:
        info["pending"] = pending

    stats = safe("stats", lambda: store.stats() or {})
    if isinstance(stats, Mapping):
        info["stats"] = dict(stats)
        for src, dst in (
            ("offset", "offset"),
            ("pending", "pending"),
            ("pending_inbox", "pending"),
            ("inbox_pending", "pending"),
            ("inbox_total", "inbox_total"),
            ("outbox_pending", "outbox_pending"),
            ("pending_outbox", "outbox_pending"),
            ("delivered", "delivered"),
            ("sent", "sent"),
            ("failed", "failed"),
        ):
            if src in stats and stats[src] not in (None, ""):
                try:
                    info[dst] = int(stats[src])
                except (TypeError, ValueError):
                    pass
        nested = stats.get("inbox")
        if isinstance(nested, Mapping):
            for src, dst in (("total", "inbox_total"), ("pending", "pending"),
                             ("delivered", "delivered")):
                if nested.get(src) not in (None, ""):
                    try:
                        info[dst] = int(nested[src])
                    except (TypeError, ValueError):
                        pass
        beat = stats.get("heartbeat")
        if isinstance(beat, Mapping):
            info["heartbeat"] = dict(beat)
        bot = stats.get("bot")
        if isinstance(bot, Mapping) and bot.get("username"):
            info["bot_username"] = str(bot.get("username"))

    bot_info: Mapping[str, Any] = {}
    if isinstance(stats, Mapping):
        raw_bot = stats.get("bot")
        if isinstance(raw_bot, Mapping):
            bot_info = raw_bot
    for source in (info["heartbeat"], bot_info):
        name = _first(source, "bot_username", "username", "me_username")
        if name and not info["bot_username"]:
            info["bot_username"] = str(name)

    age = _heartbeat_age(info["heartbeat"])
    if age is None and isinstance(info.get("daemon"), Mapping):
        age = info["daemon"].get("heartbeat_age")
    if age is not None:
        info["heartbeat_age"] = round(float(age), 1)
    # «در انتظار» = پیام مالک، تحویل‌شده، بی‌جواب (هم‌معنی Store.pending_count)
    info["awaiting_answer"] = int(info.get("pending") or 0)
    return info


def _heartbeat_age(heartbeat: Mapping[str, Any]) -> float | None:
    """سن ضربان به ثانیه (یا ``None`` اگر زمان قابل خواندن نباشد)."""
    if not isinstance(heartbeat, Mapping) or not heartbeat:
        return None
    at = heartbeat.get("at")
    if isinstance(at, (int, float)) and not isinstance(at, bool):
        if float(at) <= 0:  # نشانه‌ی «توقف عمدی» (mark_stopped)
            return None
        try:
            return max(0.0, time.time() - float(at))
        except Exception:
            return None
    value = _first(heartbeat, "ts", "time", "timestamp")
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    try:
        return max(0.0, (now - when).total_seconds())
    except Exception:
        return None
