"""ذخیره‌سازی حالت پل: offset، صندوق ورودی/خروجی و آمار.

طراحی:

* ``state.json`` — وضعیت کوچک و پرتغییر (offset، پرچم‌های delivered/answered/sent،
  شمارنده‌ها، heartbeat). هر بار **اتمی** نوشته می‌شود (temp + ``os.replace``)
  تا قطع برق فایل را نصفه نکند.
* ``inbox.jsonl`` / ``outbox.jsonl`` — append-only؛ هیچ‌وقت در جریان کار بازنویسی
  نمی‌شوند (فقط :meth:`Store.drop_out_of_scope` با بکاپ، آن هم به‌صورت اتمی).
  پرچم‌ها در ``state.json`` نگه داشته می‌شوند و هنگام خواندن با رکوردها ادغام
  می‌شوند؛ چون CLI/agent و دیمن هر کدام ``Store`` جدا دارند، ``state.json``
  هر بار که mtime عوض شده باشد دوباره خوانده می‌شود تا پرچم‌ها فوری دیده شوند.

* «در انتظار» (pending) یعنی «پیام مالک که تحویل شده ولی هنوز جواب نگرفته»؛
  رکوردهای team/ignore هرگز pending حساب نمی‌شوند.

فایل خراب یا نبودِ فایل هیچ‌وقت استثنا پرت نمی‌کند؛ از حالت تازه شروع می‌شود.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import BridgeConfig

MAX_ATTEMPTS = 5
_SEEN_LIMIT = 5000
_FLAG_LIMIT = 20000


def is_owner_lane(lane: Any) -> bool:
    """آیا این رکورد از مالک است؟ (lane های ``owner_*``)"""
    return str(lane or "").startswith("owner")

INBOX_FIELDS: dict[str, Any] = {
    "update_id": 0,
    "kind": "",
    "lane": "",
    "reason": "",
    "note": "",
    "chat_id": None,
    "chat_type": "",
    "message_id": 0,
    "sender_id": None,
    "sender_name": "",
    "text": "",
    "media": "",
    "reply_to_bot": False,
    "media_kind": "",
    "callback_id": "",
    "delivered": False,
    "answered": False,
}

OUTBOX_FIELDS: dict[str, Any] = {
    "chat_id": None,
    "text": "",
    "media": None,
    "reply_to": None,
    "sent": False,
    "error": "",
    "sent_at": None,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _default_state() -> dict[str, Any]:
    return {
        "offset": 0,
        "started_at": now_iso(),
        "bot": {},
        "heartbeat": {},
        "counters": {
            "in_seq": 0,
            "out_seq": 0,
            "inbox": 0,
            "outbox": 0,
            "delivered": 0,
            "answered": 0,
            "sent": 0,
            "failed": 0,
            "duplicates": 0,
        },
        "delivered": [],
        "answered": [],
        "sent": [],
        "failed": [],
        "out_attempts": {},
        "out_errors": {},
        "sent_at": {},
        "seen_updates": [],
    }


class Store:
    """خواندن/نوشتن حالت پل روی دیسک."""

    MAX_ATTEMPTS = MAX_ATTEMPTS

    def __init__(self, cfg: BridgeConfig) -> None:
        self.cfg = cfg
        self._lock = threading.RLock()
        self.state_path = Path(cfg.state_path)
        self.inbox_path = Path(cfg.inbox_path)
        self.outbox_path = Path(cfg.outbox_path)
        self._state_stamp: tuple[int, int] | None = None
        self._state = self._load_state()
        self._save_state()

    # ------------------------------------------------------------- state io
    def _load_state(self) -> dict[str, Any]:
        state = _default_state()
        try:
            if self.state_path.exists():
                raw = json.loads(self.state_path.read_text("utf-8"))
                if isinstance(raw, dict):
                    for key, value in raw.items():
                        if key == "counters" and isinstance(value, dict):
                            merged = state["counters"]
                            for ck, cv in value.items():
                                try:
                                    merged[ck] = int(cv)
                                except (TypeError, ValueError):
                                    pass
                        elif key in ("out_attempts", "out_errors", "sent_at") and isinstance(value, dict):
                            state[key] = dict(value)
                        elif key in ("delivered", "answered", "sent", "failed", "seen_updates") and isinstance(value, list):
                            state[key] = list(value)
                        elif key in state:
                            state[key] = value
        except Exception:
            state = _default_state()
        return state

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.parent / (self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, self.state_path)
            try:
                st = self.state_path.stat()
                self._state_stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                self._state_stamp = None
        except Exception:
            pass

    def _reload_if_stale(self) -> None:
        """اگر پروسه‌ی دیگری ``state.json`` را عوض کرده، دوباره می‌خواند.

        صندوق‌های ورودی/خروجی فقط append هستند و پرچم‌ها (delivered/answered/
        sent) در ``state.json`` نگه داشته می‌شوند. پس CLI/agent و دیمن که هر
        کدام ``Store`` جدا دارند باید تغییرات همدیگر را ببینند؛ وگرنه یک
        instance قدیمی تا ری‌استارت، «پاسخ داده‌شده» را نمی‌بیند.
        """
        try:
            st = self.state_path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            return
        if stamp == self._state_stamp:
            return
        self._state = self._load_state()
        self._state_stamp = stamp

    def _append_jsonl(self, path: Path, record: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    @staticmethod
    def _read_jsonl(path: Path) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            if not path.exists():
                return out
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(rec, dict):
                        out.append(rec)
        except Exception:
            return out
        return out

    # --------------------------------------------------------------- offset
    @property
    def offset(self) -> int:
        self._reload_if_stale()
        try:
            return int(self._state.get("offset") or 0)
        except (TypeError, ValueError):
            return 0

    def set_offset(self, value: int) -> None:
        with self._lock:
            self._reload_if_stale()
            try:
                self._state["offset"] = int(value)
            except (TypeError, ValueError):
                return
            self._save_state()

    # ---------------------------------------------------------------- inbox
    @staticmethod
    def _ids(ids: Any) -> list[str]:
        if ids is None:
            return []
        if isinstance(ids, (str, int)):
            return [str(ids)]
        try:
            return [str(i) for i in ids]
        except TypeError:
            return [str(ids)]

    def append_inbox(self, item: dict[str, Any]) -> dict[str, Any]:
        """ثبت یک پیام ورودی؛ آپدیت تکراری دوباره ثبت نمی‌شود."""
        item = item if isinstance(item, dict) else {}
        with self._lock:
            self._reload_if_stale()
            uid = item.get("update_id") or 0
            try:
                uid = int(uid)
            except (TypeError, ValueError):
                uid = 0
            if uid:
                seen = self._state["seen_updates"]
                if uid in seen:
                    self._state["counters"]["duplicates"] = int(
                        self._state["counters"].get("duplicates") or 0
                    ) + 1
                    for rec in reversed(self._read_jsonl(self.inbox_path)):
                        if rec.get("update_id") == uid:
                            rec = dict(rec)
                            rec["duplicate"] = True
                            self._save_state()
                            return rec
                    self._save_state()
                    return {"id": f"dup-{uid}", "update_id": uid, "duplicate": True}

            seq = int(self._state["counters"].get("in_seq") or 0) + 1
            self._state["counters"]["in_seq"] = seq
            rec = dict(INBOX_FIELDS)
            rec["id"] = f"in-{seq}"
            rec["ts"] = now_iso()
            for key, value in item.items():
                rec[key] = value
            rec["id"] = f"in-{seq}"
            rec.setdefault("ts", now_iso())
            rec["update_id"] = uid
            rec["delivered"] = bool(rec.get("delivered"))
            rec["answered"] = bool(rec.get("answered"))
            self._state["counters"]["inbox"] = int(self._state["counters"].get("inbox") or 0) + 1
            if uid:
                seen.append(uid)
                if len(seen) > _SEEN_LIMIT:
                    del seen[: len(seen) - _SEEN_LIMIT]
            self._append_jsonl(self.inbox_path, rec)
            self._save_state()
            return rec

    def _inbox_records(self) -> list[dict[str, Any]]:
        self._reload_if_stale()
        delivered = set(self._state["delivered"])
        answered = set(self._state["answered"])
        records: list[dict[str, Any]] = []
        for rec in self._read_jsonl(self.inbox_path):
            item = dict(rec)
            rid = str(item.get("id") or "")
            item["delivered"] = bool(item.get("delivered")) or rid in delivered
            item["answered"] = bool(item.get("answered")) or rid in answered
            records.append(item)
        return records

    @staticmethod
    def _awaiting_answer(rec: dict[str, Any]) -> bool:
        """«در انتظار» = پیام مالک که تحویل شده ولی هنوز جواب نگرفته است.

        رکوردهای team/ignore هرگز در انتظار حساب نمی‌شوند (حتی اگر قدیمی و
        تحویل‌شده باشند).
        """
        return (
            is_owner_lane(rec.get("lane"))
            and bool(rec.get("delivered"))
            and not bool(rec.get("answered"))
        )

    def read_inbox(self, limit: int = 50, only_pending: bool = False) -> list[dict[str, Any]]:
        records = self._inbox_records()
        if only_pending:
            records = [r for r in records if self._awaiting_answer(r)]
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 50
        if limit > 0:
            records = records[-limit:]
        return records

    def mark_delivered(self, ids: Any) -> int:
        return self._mark_flag("delivered", "delivered", ids)

    def mark_answered(self, ids: Any) -> int:
        return self._mark_flag("answered", "answered", ids)

    def _mark_flag(self, list_key: str, counter_key: str, ids: Any) -> int:
        count = 0
        with self._lock:
            self._reload_if_stale()
            bucket = self._state[list_key]
            known = set(bucket)
            for rid in self._ids(ids):
                if rid in known:
                    continue
                bucket.append(rid)
                known.add(rid)
                self._state["counters"][counter_key] = int(
                    self._state["counters"].get(counter_key) or 0
                ) + 1
                count += 1
            if len(bucket) > _FLAG_LIMIT:
                del bucket[: len(bucket) - _FLAG_LIMIT]
            self._save_state()
        return count

    def pending_count(self) -> int:
        """تعداد پیام‌های مالک که تحویل شده‌اند و هنوز جواب نگرفته‌اند."""
        return sum(1 for rec in self._inbox_records() if self._awaiting_answer(rec))

    # ------------------------------------------------------------- cleanup
    @staticmethod
    def _line_count(path: Path) -> int:
        try:
            if not path.exists():
                return 0
            with path.open("r", encoding="utf-8") as fh:
                return sum(1 for line in fh if line.strip())
        except Exception:
            return 0

    def drop_out_of_scope(self) -> dict[str, Any]:
        """حذف رکوردهای غیرمالک (team/ignore) از ``inbox.jsonl``.

        * قبل از هر تغییر یک نسخه‌ی پشتیبان ``inbox.jsonl.bak`` گرفته می‌شود.
        * بازنویسی اتمی است و پرچم‌های state برای رکوردهای حذف‌شده پاک می‌شوند.
        * idempotent است: اگر چیزی برای حذف نباشد، فایل/بکاپ دست نمی‌خورد.
        """
        with self._lock:
            self._reload_if_stale()
            total_lines = self._line_count(self.inbox_path)
            records = self._read_jsonl(self.inbox_path)
            keep = [r for r in records if is_owner_lane(r.get("lane"))]
            dropped = total_lines - len(keep)
            result: dict[str, Any] = {
                "changed": False,
                "kept": len(keep),
                "dropped": max(0, dropped),
                "backup": None,
                "path": str(self.inbox_path),
            }
            if dropped <= 0:
                return result

            backup: Path | None = self.inbox_path.parent / (self.inbox_path.name + ".bak")
            try:
                shutil.copy2(self.inbox_path, backup)
            except Exception:
                backup = None

            tmp = self.inbox_path.parent / (self.inbox_path.name + ".tmp")
            try:
                self.inbox_path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(
                    "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep),
                    "utf-8",
                )
                os.replace(tmp, self.inbox_path)
            except Exception:
                try:
                    tmp.unlink()
                except Exception:
                    pass
                result["error"] = "نوشتن فایل صندوق ورودی ناموفق بود"
                return result

            dropped_ids = {
                str(r.get("id"))
                for r in records
                if not is_owner_lane(r.get("lane"))
            }
            for key in ("delivered", "answered"):
                self._state[key] = [i for i in self._state[key] if str(i) not in dropped_ids]
            self._state["counters"]["delivered"] = len(self._state["delivered"])
            self._state["counters"]["answered"] = len(self._state["answered"])
            self._state["counters"]["inbox"] = len(keep)
            self._save_state()

            result["changed"] = True
            result["backup"] = str(backup) if backup else None
            return result

    def compact_owner_only(self) -> dict[str, Any]:
        """نام مستعار خوانا برای :meth:`drop_out_of_scope`."""
        return self.drop_out_of_scope()

    # --------------------------------------------------------------- outbox
    def append_outbox(self, rec: dict[str, Any]) -> dict[str, Any]:
        rec = rec if isinstance(rec, dict) else {}
        with self._lock:
            self._reload_if_stale()
            seq = int(self._state["counters"].get("out_seq") or 0) + 1
            self._state["counters"]["out_seq"] = seq
            record = dict(OUTBOX_FIELDS)
            record["id"] = f"out-{seq}"
            record["ts"] = now_iso()
            for key, value in rec.items():
                record[key] = value
            record["id"] = f"out-{seq}"
            record.setdefault("ts", now_iso())
            self._state["counters"]["outbox"] = int(self._state["counters"].get("outbox") or 0) + 1
            self._append_jsonl(self.outbox_path, record)
            self._save_state()
            return record

    def _outbox_records(self) -> list[dict[str, Any]]:
        self._reload_if_stale()
        sent = set(self._state["sent"])
        failed = set(self._state["failed"])
        attempts = self._state["out_attempts"]
        errors = self._state["out_errors"]
        sent_at = self._state["sent_at"]
        records: list[dict[str, Any]] = []
        for rec in self._read_jsonl(self.outbox_path):
            item = dict(rec)
            rid = str(item.get("id") or "")
            item["sent"] = bool(item.get("sent")) or rid in sent
            item["failed"] = rid in failed
            try:
                item["attempts"] = int(attempts.get(rid, item.get("attempts") or 0))
            except (TypeError, ValueError):
                item["attempts"] = 0
            if rid in errors:
                item["error"] = errors[rid]
            if rid in sent_at:
                item["sent_at"] = sent_at[rid]
            records.append(item)
        return records

    def read_outbox(self, limit: int = 50) -> list[dict[str, Any]]:
        records = self._outbox_records()
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 50
        if limit > 0:
            records = records[-limit:]
        return records

    def take_pending_outbox(self) -> list[dict[str, Any]]:
        pending: list[dict[str, Any]] = []
        for rec in self._outbox_records():
            if rec.get("sent") or rec.get("failed"):
                continue
            try:
                attempts = int(rec.get("attempts") or 0)
            except (TypeError, ValueError):
                attempts = 0
            if attempts >= self.MAX_ATTEMPTS:
                continue
            pending.append(rec)
        return pending

    def mark_sent(self, ids: Any, ok: bool = True, error: str = "") -> int:
        count = 0
        with self._lock:
            self._reload_if_stale()
            for rid in self._ids(ids):
                attempts = int(self._state["out_attempts"].get(rid, 0)) + 1
                self._state["out_attempts"][rid] = attempts
                if ok:
                    if rid not in self._state["sent"]:
                        self._state["sent"].append(rid)
                        self._state["counters"]["sent"] = int(
                            self._state["counters"].get("sent") or 0
                        ) + 1
                    self._state["sent_at"][rid] = now_iso()
                    self._state["out_errors"].pop(rid, None)
                else:
                    self._state["out_errors"][rid] = str(error or "ارسال ناموفق")
                    self._state["counters"]["failed"] = int(
                        self._state["counters"].get("failed") or 0
                    ) + 1
                    if attempts >= self.MAX_ATTEMPTS and rid not in self._state["failed"]:
                        self._state["failed"].append(rid)
                count += 1
            sent_list = self._state["sent"]
            if len(sent_list) > _FLAG_LIMIT:
                del sent_list[: len(sent_list) - _FLAG_LIMIT]
            self._save_state()
        return count

    # ---------------------------------------------------------------- misc
    def set_bot(self, info: dict[str, Any] | None) -> None:
        with self._lock:
            self._reload_if_stale()
            self._state["bot"] = dict(info or {})
            self._save_state()

    def bot(self) -> dict[str, Any]:
        self._reload_if_stale()
        return dict(self._state.get("bot") or {})

    def stats(self) -> dict[str, Any]:
        inbox = self._inbox_records()
        outbox = self._outbox_records()
        delivered = sum(1 for r in inbox if r.get("delivered"))
        answered = sum(1 for r in inbox if r.get("answered"))
        out_of_scope = sum(1 for r in inbox if not is_owner_lane(r.get("lane")))
        undelivered = sum(
            1 for r in inbox if is_owner_lane(r.get("lane")) and not r.get("delivered")
        )
        sent = sum(1 for r in outbox if r.get("sent"))
        failed = sum(1 for r in outbox if r.get("failed"))
        # در انتظار = پیام مالک، تحویل‌شده، بی‌جواب (نه پیام تیم)
        pending_in = sum(1 for r in inbox if self._awaiting_answer(r))
        pending_out = sum(1 for r in outbox if not r.get("sent") and not r.get("failed"))
        return {
            "offset": self.offset,
            "started_at": self._state.get("started_at"),
            "bot": self.bot(),
            "heartbeat": dict(self._state.get("heartbeat") or {}),
            # میان‌برهای سطح‌بالا برای CLI/agent
            "pending": pending_in,
            "outbox_pending": pending_out,
            "delivered": delivered,
            "answered": answered,
            "sent": sent,
            "failed": failed,
            "inbox": {
                "total": len(inbox),
                "pending": pending_in,
                "delivered": delivered,
                "answered": answered,
                "undelivered": undelivered,
                "out_of_scope": out_of_scope,
            },
            "outbox": {
                "total": len(outbox),
                "pending": pending_out,
                "sent": sent,
                "failed": failed,
            },
            "counters": dict(self._state.get("counters") or {}),
        }

    def heartbeat(self, patch: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            self._reload_if_stale()
            hb = dict(self._state.get("heartbeat") or {})
            if isinstance(patch, dict):
                for key, value in patch.items():
                    if key in ("token", "api_url"):
                        continue
                    hb[key] = value
            hb["ts"] = now_iso()
            hb["at"] = time.time()
            hb["pid"] = os.getpid()
            self._state["heartbeat"] = hb
            self._save_state()
            return dict(hb)
