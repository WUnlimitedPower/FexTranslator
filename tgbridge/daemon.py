"""دیمن پل: Long Polling همیشه‌روشن + صف خروجی.

فلسفه‌ی طراحی: «هیچ‌وقت نمردن» مهم‌تر از «سریع بودن» است. هر دور پولینگ داخل
``try/except`` است، خطا لاگ می‌شود و با backoff نمایی ادامه می‌دهیم. offset فقط
بعد از پردازش ذخیره می‌شود تا هیچ پیامی گم نشود؛ و شناسه‌ی آپدیت‌های دیده‌شده در
``Store`` نگه داشته می‌شود تا تکراری تحویل داده نشود.

دو قاعده‌ی رفتاری (درخواست مالک):

* فقط آپدیت‌های مربوط به مالک ثبت/پردازش می‌شوند؛ پیام اعضای تیم (lane های
  ``team``/``ignore``) هیچ رکوردی در صندوق ورودی نمی‌سازد.
* پیام تأیید خودکار فقط وقتی فرستاده می‌شود که ``cfg.ack`` (یا ``ack=True``)
  صریحاً روشن باشد؛ پیش‌فرض خاموش است تا ربات تا آمدن جواب ایجنت ساکت بماند.
"""
from __future__ import annotations

import os
import signal
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .api import TelegramClient, TelegramError
from .config import BridgeConfig
from .routing import classify
from .store import Store, now_iso

ALLOWED_UPDATES = ["message", "edited_message", "channel_post", "callback_query"]

ACK_TEXT = "✅ پیامت رسید — در حال بررسی"

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


class BridgeDaemon:
    """پل دوطرفه‌ی ربات تلگرام."""

    ALLOWED_UPDATES = ALLOWED_UPDATES
    ACK_TEXT = ACK_TEXT

    def __init__(
        self,
        cfg: BridgeConfig,
        client: Any = None,
        store: Store | None = None,
        log: Callable[[str], None] | None = None,
        ack: bool | None = None,
    ) -> None:
        self.cfg = cfg
        self._external_log = log
        self.client = client if client is not None else TelegramClient(cfg, log=log)
        self.store = store if store is not None else Store(cfg)
        # پیش‌فرض از تنظیمات می‌آید (``cfg.ack`` پیش‌فرض False است)؛ پارامتر
        # صریح همیشه اولویت دارد.
        self.ack = bool(getattr(cfg, "ack", False) if ack is None else ack)
        self.ack_text = ACK_TEXT
        self._stop = threading.Event()
        self._backoff = float(cfg.backoff_base)
        self._iterations = 0
        self._total_updates = 0
        self._bot_id = 0
        self._bot_username = str(cfg.bot_username or "")
        self._identity_checked = False
        self._identity_attempts = 0
        self._last_response: dict[str, Any] | None = None

    # ------------------------------------------------------------- identity
    @property
    def bot_id(self) -> int:
        return int(self._bot_id)

    @property
    def bot_username(self) -> str:
        return str(self._bot_username or "")

    def refresh_identity(self, *, force: bool = False) -> dict[str, Any]:
        """شناسه/نام کاربری ربات را از ``getMe`` می‌گیرد (بی‌خطر).

        بدون این، تشخیص «ریپلای روی پیام ربات» در گروه کار نمی‌کند. خطا هیچ‌وقت
        پولینگ را متوقف نمی‌کند؛ حداکثر ۳ بار تلاش می‌شود.
        """
        if self._identity_checked and not force:
            return {}
        get_me = getattr(self.client, "get_me", None)
        if not callable(get_me):
            self._identity_checked = True
            return {}
        try:
            info = get_me()
        except Exception as exc:
            self._identity_attempts += 1
            self.log_line(f"دریافت شناسه‌ی ربات ناموفق بود: {self._redact(str(exc))}")
            if self._identity_attempts >= 3:
                self._identity_checked = True
            return {}
        self._identity_checked = True
        if not isinstance(info, dict):
            return {}
        try:
            if info.get("id"):
                self._bot_id = int(info["id"])
        except (TypeError, ValueError):
            pass
        if info.get("username"):
            self._bot_username = str(info["username"])
        try:
            self.store.set_bot(
                {
                    "id": self._bot_id,
                    "username": self._bot_username,
                    "first_name": str(info.get("first_name") or ""),
                }
            )
        except Exception:
            pass
        return dict(info)

    # --------------------------------------------------------------- public
    def poll_once(self) -> int:
        """یک دور Long Polling: دریافت، پردازش و ذخیره‌ی offset."""
        self.refresh_identity()
        offset = self.store.offset + 1
        updates = self.client.get_updates(
            offset=offset,
            timeout=self.cfg.poll_timeout,
            limit=100,
            allowed_updates=list(ALLOWED_UPDATES),
        )
        count = 0
        for update in updates or []:
            self.process(update)
            count += 1
            try:
                uid = int(getattr(update, "update_id", 0) or 0)
            except (TypeError, ValueError):
                uid = 0
            if uid:
                self.store.set_offset(uid + 1)
        return count

    def process(self, update: Any) -> dict[str, Any] | None:
        """پردازش یک آپدیت: مسیریابی، ثبت در صندوق ورودی، تحویل و ack.

        فقط آپدیت‌های «مالک» ثبت می‌شوند. اگر ``Decision.deliver`` نبود
        (پیام تیم/چت ناشناس) هیچ رکوردی نوشته نمی‌شود، هیچ شمارنده‌ای بالا
        نمی‌رود و ack هم فرستاده نمی‌شود.
        """
        try:
            decision = classify(
                update,
                self.cfg,
                bot_id=self._bot_id,
                bot_username=self._bot_username,
            )
            if not decision.deliver:
                return None
            kind = self._safe_prop(update, "kind", "unknown")
            uid = self._safe_int(self._safe_prop(update, "update_id", 0))
            reply_to_bot = self._is_reply_to_bot(update)
            media = self._safe_prop(update, "media", None)
            media_kind = ""
            if isinstance(media, dict):
                media_kind = str(media.get("kind") or "")
            item = {
                "update_id": uid,
                "kind": kind,
                "lane": decision.lane,
                "reason": decision.reason,
                "note": decision.note,
                "chat_id": self._safe_prop(update, "chat_id", None),
                "chat_type": self._safe_prop(update, "chat_type", ""),
                "message_id": self._safe_int(self._safe_prop(update, "message_id", 0)),
                "sender_id": self._safe_prop(update, "sender_id", None),
                "sender_name": self._sender_name(update),
                "text": str(self._safe_prop(update, "text", "") or ""),
                "reply_to_bot": reply_to_bot,
                "media_kind": media_kind,
                "decision": decision.as_dict(),
            }
            record = self.store.append_inbox(item)
            if record is None:
                return None
            if record.get("duplicate"):
                self.log_line(f"آپدیت تکراری نادیده گرفته شد (update_id={uid})")
                return record
            self.store.mark_delivered([record.get("id")])
            if self.ack and decision.lane.startswith("owner"):
                target = decision.reply_chat_id
                if target is None:
                    target = self.cfg.owner_id
                try:
                    self._enqueue(int(target), self.ack_text)
                    self._drain()
                except Exception as exc:  # ack هرگز پردازش را خراب نمی‌کند
                    self.log_line(f"ارسال تأییدیه ناموفق بود: {self._redact(str(exc))}")
            return record
        except Exception as exc:
            self.log_line(f"خطا در پردازش آپدیت: {self._redact(str(exc))}")
            return None

    def flush_outbox(self) -> int:
        """ارسال ردیف‌های در انتظار صف خروجی؛ تعداد ارسال موفق را برمی‌گرداند."""
        results = self._drain()
        return sum(1 for ok, _err, _resp in results.values() if ok)

    def run(self, *, once: bool = False, max_iterations: int | None = None) -> int:
        """حلقه‌ی اصلی. هرگز با استثنا نمی‌میرد؛ در توقف تعداد آپدیت‌ها را می‌دهد."""
        self._install_signals()
        if self._live_instance():
            self.log_line("نمونه‌ی دیگری از پل در حال اجراست — این نمونه کاری انجام نداد")
            return 0
        self._write_pid()
        iteration = 0
        total = 0
        try:
            limit = 1 if once else max_iterations
            while not self._stop.is_set():
                if limit is not None and iteration >= limit:
                    break
                iteration += 1
                self._iterations = iteration
                try:
                    count = self.poll_once()
                    total += count
                    self._total_updates += count
                    try:
                        self.flush_outbox()
                    except Exception as exc:
                        self.log_line(f"خطا در تخلیه‌ی صف خروجی: {self._redact(str(exc))}")
                    self._backoff = float(self.cfg.backoff_base)
                    self.store.heartbeat(
                        {
                            "iteration": iteration,
                            "updates": count,
                            "ok": True,
                            "backoff": self._backoff,
                            "pid": os.getpid(),
                        }
                    )
                    self.log_line(f"دور {iteration} تمام شد — {count} آپدیت")
                except Exception as exc:
                    wait = min(float(self._backoff), float(self.cfg.backoff_max))
                    self.log_line(
                        f"خطا در دور {iteration}: {self._redact(str(exc))} — تلاش مجدد پس از {wait:.1f} ثانیه"
                    )
                    self.store.heartbeat(
                        {
                            "iteration": iteration,
                            "ok": False,
                            "error": self._redact(str(exc)),
                            "backoff": wait,
                            "pid": os.getpid(),
                        }
                    )
                    self._sleep(wait)
                    self._backoff = min(self._backoff * 2, float(self.cfg.backoff_max))
                    continue
                if once:
                    break
                self._sleep(float(self.cfg.settle_seconds))
        except Exception as exc:  # تورِ نهایی: حلقه هیچ‌وقت نمی‌میرد
            self.log_line(f"خطای غیرمنتظره در حلقه: {self._redact(str(exc))}")
        finally:
            self._clear_pid()
            self._stop.clear()
        return total

    def stop(self) -> None:
        """درخواست خروج تمیز از حلقه."""
        self._stop.set()

    def send_owner(self, text: str, media: Any = None, reply_to: Any = None) -> dict[str, Any]:
        """ارسال فوری به پیوی مالک (اول صف، بعد تخلیه)."""
        return self._send_now(int(self.cfg.owner_id), text, media=media, reply_to=reply_to)

    def send_group(self, text: str, media: Any = None, reply_to: Any = None) -> dict[str, Any]:
        """ارسال فوری به گروه پروژه."""
        return self._send_now(int(self.cfg.group_id), text, media=media, reply_to=reply_to)

    def log_line(self, msg: str) -> None:
        """نوشتن در فایل لاگ + callback اختیاری؛ هیچ‌وقت استثنا نمی‌دهد."""
        line = f"{now_iso()} | {self._redact(str(msg))}"
        try:
            self.cfg.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.cfg.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass
        if self._external_log is not None:
            try:
                self._external_log(line)
            except Exception:
                pass

    # ------------------------------------------------------------- internals
    def _send_now(self, chat_id: int, text: str, *, media: Any = None, reply_to: Any = None) -> dict[str, Any]:
        record = self._enqueue(chat_id, text, media=media, reply_to=reply_to)
        results = self._drain()
        outcome = results.get(str(record.get("id")))
        if outcome is None:
            return {"ok": False, "error": "ارسال انجام نشد"}
        ok, err, resp = outcome
        if ok:
            if isinstance(resp, dict):
                return resp
            return {"ok": True, "result": resp}
        return {"ok": False, "error": err or "ارسال ناموفق"}

    def _enqueue(self, chat_id: int, text: str, *, media: Any = None, reply_to: Any = None) -> dict[str, Any]:
        return self.store.append_outbox(
            {
                "chat_id": int(chat_id),
                "text": str(text or ""),
                "media": str(media) if media else None,
                "reply_to": int(reply_to) if reply_to else None,
            }
        )

    def _drain(self) -> dict[str, tuple[bool, str, Any]]:
        """ارسال همه‌ی ردیف‌های در انتظار؛ نتیجه به‌ازای هر id."""
        results: dict[str, tuple[bool, str, Any]] = {}
        try:
            pending = self.store.take_pending_outbox()
        except Exception as exc:
            self.log_line(f"خواندن صف خروجی ناموفق بود: {self._redact(str(exc))}")
            return results
        for record in pending:
            rid = str(record.get("id"))
            try:
                ok, err, resp = self._send_record(record)
            except TelegramError as exc:
                ok, err, resp = False, self._redact(str(exc)), None
            except Exception as exc:
                ok, err, resp = False, self._redact(f"ارسال ناموفق: {exc}"), None
            try:
                self.store.mark_sent([rid], ok=ok, error="" if ok else err)
            except Exception as exc:
                self.log_line(f"ثبت نتیجه‌ی ارسال ناموفق بود: {self._redact(str(exc))}")
            if not ok:
                self.log_line(f"ارسال {rid} ناموفق: {err}")
            results[rid] = (ok, err, resp)
        return results

    def _send_record(self, record: dict[str, Any]) -> tuple[bool, str, Any]:
        chat_id = record.get("chat_id")
        if chat_id is None:
            return False, "شناسه‌ی چت نامعتبر است", None
        chat_id = int(chat_id)
        text = str(record.get("text") or "")
        reply_to = record.get("reply_to")
        media = record.get("media")
        media_path: Path | None = None
        if media:
            media_path = Path(str(media))
            if not media_path.exists():
                return False, f"فایل رسانه پیدا نشد: {media_path.name}", None
            try:
                size_mb = media_path.stat().st_size / (1024 * 1024)
            except OSError:
                size_mb = 0.0
            if size_mb > float(self.cfg.max_media_mb):
                return False, f"حجم فایل ({size_mb:.1f} مگابایت) بیش از حد مجاز است", None
        if media_path is not None:
            send_media = getattr(self.client, "send_media", None)
            if callable(send_media):
                try:
                    resp = send_media(chat_id, str(media_path), text, reply_to=reply_to)
                except TypeError:
                    resp = send_media(chat_id, str(media_path), text)
            else:
                resp = self._send_by_extension(chat_id, media_path, text, reply_to)
            self._last_response = resp if isinstance(resp, dict) else {"ok": True, "result": resp}
            return True, "", resp
        resp = self.client.send_message(chat_id, text, reply_to=reply_to)
        self._last_response = resp if isinstance(resp, dict) else {"ok": True, "result": resp}
        return True, "", resp

    def _send_by_extension(self, chat_id: int, path: Path, caption: str, reply_to: Any) -> Any:
        ext = path.suffix.lower()
        if ext in PHOTO_EXT:
            return self.client.send_photo(chat_id, str(path), caption, reply_to=reply_to)
        if ext in VIDEO_EXT:
            return self.client.send_video(chat_id, str(path), caption, reply_to=reply_to)
        return self.client.send_document(chat_id, str(path), caption, reply_to=reply_to)

    # ------------------------------------------------------------ small bits
    @staticmethod
    def _safe_prop(obj: Any, name: str, default: Any = None) -> Any:
        try:
            value = getattr(obj, name, default)
        except Exception:
            return default
        return default if value is None else value

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _is_reply_to_bot(self, update: Any) -> bool:
        if not self._bot_id:
            return False
        reply = self._safe_prop(update, "reply_to", {}) or {}
        if not isinstance(reply, dict):
            return False
        sender = reply.get("from")
        if not isinstance(sender, dict):
            return False
        try:
            return int(sender.get("id") or 0) == int(self._bot_id)
        except (TypeError, ValueError):
            return False

    def _sender_name(self, update: Any) -> str:
        sender = self._safe_prop(update, "sender", {}) or {}
        if not isinstance(sender, dict):
            return ""
        for key in ("first_name", "title", "username"):
            value = sender.get(key)
            if value:
                return str(value)
        return ""

    def _redact(self, text: str) -> str:
        token = str(self.cfg.token or "")
        if token and token in text:
            return text.replace(token, "bot<TOKEN>")
        return text

    def _sleep(self, seconds: float) -> None:
        try:
            time.sleep(max(0.0, float(seconds)))
        except Exception:
            pass

    # ------------------------------------------------------------- pid/signals
    def _write_pid(self) -> None:
        try:
            self.cfg.pid_path.parent.mkdir(parents=True, exist_ok=True)
            self.cfg.pid_path.write_text(str(os.getpid()), "utf-8")
        except Exception:
            pass

    def _clear_pid(self) -> None:
        try:
            path = self.cfg.pid_path
            if path.exists() and path.read_text("utf-8").strip() == str(os.getpid()):
                path.unlink()
        except Exception:
            pass

    def _live_instance(self) -> bool:
        try:
            raw = self.cfg.pid_path.read_text("utf-8").strip()
            pid = int(raw)
        except Exception:
            return False
        if pid <= 0 or pid == os.getpid():
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        except Exception:
            return False
        return True

    def _install_signals(self) -> None:
        def handler(signum: int, _frame: Any) -> None:
            self.log_line(f"سیگنال {signum} دریافت شد — خروج تمیز")
            self.stop()

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError, AttributeError, RuntimeError):
                continue

    # ------------------------------------------------------------- debugging
    def last_decision(self) -> dict[str, Any] | None:
        if self._last_response is None:
            return None
        return dict(self._last_response)
