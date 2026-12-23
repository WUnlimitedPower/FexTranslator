"""خط فرمان پل دوطرفه‌ی تلگرام.

اجرا::

    ./.venv/bin/python -m tgbridge.cli <command> [options]

دستورها: ``run`` · ``send`` · ``notify`` · ``inbox`` · ``mark`` · ``status`` ·
``token set|show`` · ``stop`` · ``ping``

کدهای خروج:

* ``0`` موفق
* ``1`` خطای اجرا/شبکه/API
* ``2`` خطای ورودی یا نبود توکن

امنیت: توکن ربات هیچ‌وقت چاپ نمی‌شود؛ همه‌ی خروجی‌ها (از جمله پیام‌های خطا) از
:func:`tgbridge.agent.redact` عبور می‌کنند و توکن فقط به شکل ``1234…WX`` دیده
می‌شود.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import agent
from .config import BridgeConfig, load_config, read_token, save_token

OK = 0
FAIL = 1
USAGE = 2

PROG = "python -m tgbridge.cli"
TOKEN_RE = re.compile(r"^\d{6,}:[A-Za-z0-9_\-]{20,}$")
# نشانه‌ی «توقف عمدی» برای حلقه‌ی راه‌انداز مجدد در run_bridge.sh
STOP_FLAG_NAME = "bridge.stop"


def _stop_flag(cfg: BridgeConfig) -> Path:
    return cfg.home / STOP_FLAG_NAME


def _fix_stdio() -> None:
    """خروجی UTF-8 تا متن فارسی در ترمینال/لوله‌ی C خراب نشود."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass


def _out(text: str = "") -> None:
    print(text)


def _err(text: str = "") -> None:
    print(text, file=sys.stderr)


def _require_token(cfg: BridgeConfig) -> bool:
    if cfg.configured:
        return True
    _err("✗ توکن ربات تنظیم نشده است.")
    _err(f"  راهنما: {PROG} token set \"<TOKEN>\"")
    _err(f"  یا توکن را در این فایل بگذارید: {cfg.home / 'token.txt'}")
    return False


def _api_hint(code: Any, description: str = "") -> str:
    """راهنمای فارسی برای خطاهای رایج Bot API."""
    text = str(description or "")
    low = text.lower()
    if code == 409 or "conflict" in low:
        return ("دو نمونه‌ی هم‌زمان از ربات اجرا شده است (Long Polling تکراری). "
                "با «bash run_bridge.sh status» نمونه‌ها را ببینید و یکی را متوقف کنید.")
    if code == 401 or "unauthorized" in low:
        return ("توکن نامعتبر شده است. توکن ربات هر روز عوض می‌شود؛ توکن تازه را با "
                "«token set» ذخیره کنید.")
    if code == 400 and "chat not found" in low:
        return ("چت پیدا نشد؛ مالک باید اول خودش به ربات پیام بدهد (/start) و گروه هم "
                "ربات را عضو داشته باشد.")
    if code == 429 or "too many requests" in low:
        return "محدودیت نرخ تلگرام؛ چند دقیقه بعد دوباره تلاش کنید."
    if code in (500, 502, 503, 504):
        return "خطای موقت سرور تلگرام؛ خود کلاینت دوباره تلاش می‌کند."
    return ""


def _print_error(exc: BaseException, cfg: BridgeConfig, prefix: str = "✗") -> int:
    message = agent.redact(exc, cfg.token)
    code = getattr(exc, "code", None)
    _err(f"{prefix} خطا: {message}")
    hint = _api_hint(code, getattr(exc, "description", "") or message)
    if hint:
        _err(f"  راهنما: {hint}")
    return USAGE if code in (401, 403) else FAIL


def _looks_like_bridge(pid: int) -> bool:
    """آیا این pid واقعاً پل است؟ (جلوگیری از کشتن پروسه‌ی بی‌ربط)"""
    return agent.looks_like_bridge(pid)


# ------------------------------------------------------------------- commands
def _resolve_ack(args: argparse.Namespace, cfg: BridgeConfig) -> bool:
    """پاسخ خودکار «پیامت رسید» پیش‌فرض از ``cfg.ack`` می‌آید (پیش‌فرض: خاموش).

    ``--ack`` روشن و ``--no-ack`` خاموش می‌کند (برای سازگاری با اسکریپت‌های قدیمی).
    """
    explicit = getattr(args, "ack", None)
    if explicit is None:
        return bool(getattr(cfg, "ack", False))
    return bool(explicit)


def cmd_run(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    if not _require_token(cfg):
        return USAGE
    try:
        from .daemon import BridgeDaemon  # noqa: PLC0415 — import تنبل عمدی
    except Exception as exc:
        _err(f"✗ هسته‌ی پل در دسترس نیست (tgbridge.daemon): {agent.redact(exc, cfg.token)}")
        return FAIL
    daemon = BridgeDaemon(cfg, ack=_resolve_ack(args, cfg))
    mode = "یک دور" if args.once else "حلقه‌ی همیشه‌روشن"
    _out(f"⏳ پل شروع شد ({mode}) — برای توقف Ctrl+C")
    sys.stdout.flush()
    try:
        daemon.run(once=bool(args.once))
    except KeyboardInterrupt:
        _out("\n⏹ توقف با Ctrl+C")
        try:
            daemon.stop()
        except Exception:
            pass
        return OK
    except Exception as exc:
        return _print_error(exc, cfg)
    return OK


def _send_result(result: Mapping[str, Any], cfg: BridgeConfig, label: str) -> int:
    if not result.get("ok"):
        _err(f"✗ {label} ناموفق بود: {agent.redact(result.get('error') or 'خطای نامشخص', cfg.token)}")
        if result.get("hint"):
            _err(f"  راهنما: {result['hint']}")
        return FAIL
    if result.get("mode") == "direct":
        mid = result.get("message_id")
        extra = f" (message_id={mid})" if mid else ""
        _out(f"✓ {label} ارسال شد{extra} — chat_id={result['chat_id']}")
    else:
        oid = result.get("outbox_id")
        extra = f" (شناسه {oid})" if oid is not None else ""
        _out(f"✓ {label}: در صف ارسال ثبت شد{extra} — chat_id={result['chat_id']}")
        if result.get("hint"):
            _out(f"  ⚠ {result['hint']}")
        else:
            _out("  دیمن در حال اجرا است و پیام تا لحظاتی ارسال می‌شود.")
    if result.get("media"):
        _out(f"  📎 پیوست: {result['media']}")
    return OK


def cmd_send(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    if not _require_token(cfg):
        return USAGE
    text = args.text or ""
    if not text.strip() and not args.media:
        _err("✗ متن یا فایل لازم است: --text \"...\" یا --media PATH")
        return USAGE
    if args.chat == "group":
        result = (
            agent.send_to_group(text, media=args.media, reply_to=args.reply_to, cfg=cfg,
                                client=_direct_client(cfg) if args.direct else None)
        )
        label = "ارسال به گروه"
    else:
        result = (
            agent.notify_owner(text, media=args.media, reply_to=args.reply_to, cfg=cfg,
                               client=_direct_client(cfg) if args.direct else None)
        )
        label = "ارسال به مالک"
    return _send_result(result, cfg, label)


def cmd_notify(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    if not _require_token(cfg):
        return USAGE
    text = args.text or ""
    if not text.strip() and not args.media:
        _err("✗ متن یا فایل لازم است: --text \"...\" یا --media PATH")
        return USAGE
    result = agent.notify_owner(
        text,
        media=args.media,
        reply_to=args.reply_to,
        cfg=cfg,
        client=_direct_client(cfg) if args.direct else None,
    )
    return _send_result(result, cfg, "گزارش به مالک")


def _direct_client(cfg: BridgeConfig):
    from .api import TelegramClient  # noqa: PLC0415 — import تنبل عمدی

    return TelegramClient(cfg)


def _inbox_items(store: Any, limit: int, pending: bool) -> list[dict[str, Any]]:
    """خواندن صندوق ورودی؛ ``pending`` یعنی «در انتظار پاسخ» (منطق در Store)."""
    try:
        items = store.read_inbox(limit=limit, only_pending=pending)
    except TypeError:
        items = store.read_inbox(limit=limit)
        if pending:
            items = [i for i in (items or []) if isinstance(i, Mapping) and agent.awaiting_answer(i)]
    return [dict(i) for i in (items or []) if isinstance(i, Mapping)]


def cmd_inbox(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    try:
        store = agent._open_store(cfg)  # noqa: SLF001 — همان بسته
    except agent.BridgeUnavailable as exc:
        _err(f"✗ {agent.redact(exc, cfg.token)}")
        return FAIL
    limit = max(1, int(args.limit or 50))
    try:
        rows = _inbox_items(store, limit, bool(args.pending))
    except Exception as exc:
        return _print_error(exc, cfg)
    if args.as_json:
        payload = json.dumps(rows, ensure_ascii=False, indent=2, default=str)
        _out(agent.redact(payload, cfg.token))
    else:
        _out(agent.format_inbox(rows))
    return OK


def _normalize_inbox_ids(values: Sequence[str]) -> list[str]:
    """شناسه‌های کاربر را به شکل ذخیره‌شده تبدیل می‌کند: ``1`` → ``in-1``."""
    out: list[str] = []
    for raw in values or []:
        item = str(raw).strip()
        if item.startswith("#"):
            item = item[1:]
        if item.isdigit():
            item = f"in-{item}"
        if item:
            out.append(item)
    return out


def cmd_mark(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    delivered = _normalize_inbox_ids(args.delivered or [])
    answered = _normalize_inbox_ids(args.answered or [])
    if not delivered and not answered:
        _err("✗ یکی از --delivered یا --answered لازم است.")
        return USAGE
    try:
        store = agent._open_store(cfg)  # noqa: SLF001 — همان بسته
    except agent.BridgeUnavailable as exc:
        _err(f"✗ {agent.redact(exc, cfg.token)}")
        return FAIL
    try:
        if delivered:
            changed = store.mark_delivered(delivered)
            label = "تحویل‌شده"
            ids = delivered
        else:
            changed = store.mark_answered(answered)
            label = "پاسخ‌داده‌شده"
            ids = answered
    except Exception as exc:
        return _print_error(exc, cfg)
    sample = "، ".join(str(i) for i in ids[:8]) + ("…" if len(ids) > 8 else "")
    extra = f" (تغییر‌یافته: {changed})" if isinstance(changed, int) else ""
    _out(f"✓ {len(ids)} پیام «{label}» علامت خورد{extra}")
    _out(f"  شناسه‌ها: {sample}")
    return OK


def cmd_status(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    info = agent.status(cfg)
    if args.as_json:
        payload = json.dumps(info, ensure_ascii=False, indent=2, default=str)
        _out(agent.redact(payload, cfg.token))
        return OK

    daemon = info.get("daemon") or {}
    heartbeat = info.get("heartbeat") or {}
    _out("وضعیت پل تلگرام")
    _out("─" * 46)
    if info["configured"]:
        _out(f"  توکن: {info['token_masked']}  (تنظیم‌شده)")
    else:
        _out("  توکن: تنظیم نشده ⚠")
    bot = info.get("bot_username") or ""
    _out(f"  ربات: {'@' + str(bot) if bot else '(نامشخص)'}")
    _out(f"  مالک: {info['owner_id']}    گروه: {info['group_id']}")
    if daemon.get("running"):
        if daemon.get("source") == "heartbeat":
            _out(f"  دیمن: در حال اجرا (تأیید با ضربان، pid {daemon.get('pid')})")
        else:
            _out(f"  دیمن: در حال اجرا (pid {daemon.get('pid')})")
    elif daemon.get("stale"):
        extra = f" — pid {daemon.get('alive_pid')} زنده است ولی پل نیست" if daemon.get("alive") else ""
        _out(f"  دیمن: متوقف (pidfile قدیمی{extra})")
    else:
        _out("  دیمن: متوقف")
    if heartbeat:
        if heartbeat.get("stopped_at"):
            _out("  آخرین ضربان: — (دیمن با «stop» خاموش شده است)")
        else:
            beat = agent._fmt_time(  # noqa: SLF001 — همان بسته
                agent._first(heartbeat, "ts", "time", "timestamp", "last", "at")  # noqa: SLF001
            )
            age = info.get("heartbeat_age")
            if isinstance(age, (int, float)):
                _out(f"  آخرین ضربان: {beat} ({int(age)} ثانیه پیش)")
                if age > 120:
                    _out("  ⚠ ضربان قدیمی است — دیمن احتمالاً متوقف شده.")
            else:
                _out(f"  آخرین ضربان: {beat}")
    _out(f"  offset: {info['offset']}    در انتظار پاسخ: {info['pending']}    صف ارسال: {info['outbox_pending']}")
    _out(f"  مسیر داده: {info['home']}")
    if not info["configured"]:
        _out("")
        _out("⚠ توکن ربات تنظیم نشده است؛ پل کار نمی‌کند.")
        _out(f"  {PROG} token set \"<TOKEN>\"")
    for problem in info.get("errors") or []:
        _out(f"  ⚠ {problem}")
    return OK


def cmd_token(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    action = getattr(args, "token_action", None)
    if action == "set":
        raw = (getattr(args, "token", "") or "").strip()
        if not TOKEN_RE.match(raw):
            _err("✗ شکل توکن درست نیست. نمونه: 123456789:AAH...  (عدد:متن)")
            return USAGE
        path = save_token(raw, cfg.root)
        _out(f"✓ توکن ذخیره شد: {agent.mask_token(raw)}")
        _out(f"  فایل: {path}")
        _out("  یادآوری: توکن ربات هر روز عوض می‌شود؛ توکن تازه را دوباره همین‌جا ذخیره کنید.")
        return OK
    if action == "show":
        token = read_token(cfg.root)
        if not token:
            _err("✗ توکنی تنظیم نشده است.")
            _err(f"  راهنما: {PROG} token set \"<TOKEN>\"   (یا فایل {cfg.home / 'token.txt'})")
            return USAGE
        _out(f"توکن: {agent.mask_token(token)}")
        if not getattr(args, "masked", False):
            _out("  (نمایش کامل توکن به دلایل امنیتی غیرفعال است؛ فقط شکل ماسک‌شده نمایش داده می‌شود.)")
        return OK
    _err("✗ یکی از «token set <TOKEN>» یا «token show --masked» را بزنید.")
    return USAGE


def cmd_stop(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    info = agent.daemon_state(cfg)
    flag = _stop_flag(cfg)
    if not info.get("running"):
        if info.get("stale"):
            try:
                cfg.pid_path.unlink()
            except Exception:
                pass
            _out("ℹ دیمن در حال اجرا نیست (pidfile قدیمی پاک شد).")
        else:
            _out("ℹ دیمن در حال اجرا نیست (pidfile پیدا نشد).")
        agent.mark_stopped(cfg)  # ضربان کهنه تا status دوباره «زنده» نگوید
        try:
            if flag.exists():
                flag.unlink()
            else:
                _out("  اگر با systemd اجرا شده: systemctl --user stop tgbridge")
        except Exception:
            pass
        return OK
    pid = info.get("pid")
    if pid is None:
        _err("✗ دیمن فقط با ضربان تأیید می‌شود و pid مطمئنی در دسترس نیست.")
        _err("  برای توقف: bash run_bridge.sh stop   یا   systemctl --user stop tgbridge")
        return FAIL
    pid = int(pid)
    if pid in (os.getpid(), os.getppid()):
        _err(f"✗ pid {pid} خودِ همین فرایند/والد آن است؛ متوقف نکردم.")
        return FAIL
    if not info.get("pid_verified") or not _looks_like_bridge(pid):
        _err(f"✗ نمی‌توان pid {pid} را مطمئن تشخیص داد؛ برای احتیاط متوقف نکردم.")
        _err(f"  pidfile: {cfg.pid_path}")
        _err("  برای توقف مطمئن: bash run_bridge.sh stop   یا   systemctl --user stop tgbridge")
        return FAIL
    # نشانه‌گذاری قبل از SIGTERM تا حلقه‌ی راه‌انداز مجدد (run_bridge.sh) دوباره اجرا نکند
    try:
        flag.write_text(_now_stamp(), "utf-8")
    except Exception:
        pass
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception as exc:
        return _print_error(exc, cfg)
    for _ in range(80):
        if not agent._pid_alive(pid):  # noqa: SLF001 — همان بسته
            break
        time.sleep(0.1)
    if agent._pid_alive(pid):  # noqa: SLF001
        _out(f"⚠ SIGTERM به pid {pid} فرستاده شد ولی هنوز در حال خروج است.")
    else:
        _out(f"✓ پل متوقف شد (pid {pid}).")
    agent.mark_stopped(cfg)
    return OK


def _now_stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def cmd_ping(args: argparse.Namespace, cfg: BridgeConfig) -> int:
    if not _require_token(cfg):
        return USAGE
    from .api import TelegramClient  # noqa: PLC0415 — import تنبل عمدی

    client = TelegramClient(cfg)
    try:
        me = client.get_me() or {}
    except Exception as exc:
        return _print_error(exc, cfg)
    if not isinstance(me, Mapping):
        me = {}
    username = str(me.get("username") or "")
    who = f"@{username}" if username else "ربات"
    _out(f"✓ {who} زنده است (id={me.get('id')})")
    _out(f"  توکن: {agent.mask_token(cfg.token)}")
    return OK


# --------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="پل دوطرفه‌ی تلگرام (دیمن، ارسال، صندوق، توکن)",
    )
    parser.add_argument("--debug", action="store_true", help="نمایش ردیابی خطا برای عیب‌یابی")
    sub = parser.add_subparsers(dest="cmd", metavar="<command>")

    run = sub.add_parser("run", help="اجرای دیمن پل (حلقه‌ی همیشه‌روشن)")
    run.add_argument("--once", action="store_true", help="فقط یک دور پولینگ و خروج")
    ack_group = run.add_mutually_exclusive_group()
    ack_group.add_argument("--ack", dest="ack", action="store_true", default=None,
                           help="روشن‌کردن پاسخ خودکار «پیامت رسید»")
    ack_group.add_argument("--no-ack", dest="ack", action="store_false",
                           help="خاموش‌کردن پاسخ خودکار (پیش‌فرض سراسری)")
    run.set_defaults(func=cmd_run)

    send = sub.add_parser("send", help="ارسال پیام به مالک یا گروه")
    send.add_argument("--text", default="", help="متن پیام")
    send.add_argument("--chat", choices=["owner", "group"], default="owner", help="مقصد پیام")
    send.add_argument("--media", default=None, metavar="PATH", help="مسیر فایل عکس/ویدیو/سند")
    send.add_argument("--reply-to", dest="reply_to", type=int, default=None, metavar="ID",
                      help="شناسه‌ی پیام برای ریپلای")
    send.add_argument("--direct", action="store_true", help="ارسال مستقیم و بی‌درنگ (بدون صف)")
    send.set_defaults(func=cmd_send)

    notify = sub.add_parser("notify", help="گزارش به پیوی مالک")
    notify.add_argument("--text", default="", help="متن گزارش")
    notify.add_argument("--media", default=None, metavar="PATH", help="مسیر فایل پیوست")
    notify.add_argument("--reply-to", dest="reply_to", type=int, default=None, metavar="ID")
    notify.add_argument("--direct", action="store_true", help="ارسال مستقیم و بی‌درنگ")
    notify.set_defaults(func=cmd_notify)

    inbox = sub.add_parser("inbox", help="خواندن پیام‌های رسیده")
    inbox.add_argument("--pending", action="store_true",
                       help="فقط پیام‌های در انتظار پاسخ (مالک، تحویل‌شده و بی‌جواب)")
    inbox.add_argument("--json", action="store_true", dest="as_json", help="خروجی JSON")
    inbox.add_argument("--limit", type=int, default=50, metavar="N", help="حداکثر تعداد (پیش‌فرض 50)")
    inbox.set_defaults(func=cmd_inbox)

    mark = sub.add_parser("mark", help="علامت‌زدن پیام‌ها")
    group = mark.add_mutually_exclusive_group(required=True)
    group.add_argument("--delivered", nargs="+", type=str, metavar="ID",
                       help="علامت تحویل‌شده (in-3 یا ۳)")
    group.add_argument("--answered", nargs="+", type=str, metavar="ID",
                       help="علامت پاسخ‌داده‌شده (in-3 یا ۳)")
    mark.set_defaults(func=cmd_mark)

    status = sub.add_parser("status", help="وضعیت پل (توکن ماسک‌شده)")
    status.add_argument("--json", action="store_true", dest="as_json", help="خروجی JSON")
    status.set_defaults(func=cmd_status)

    token = sub.add_parser("token", help="مدیریت توکن ربات")
    token_sub = token.add_subparsers(dest="token_action", metavar="<set|show>")
    token_set = token_sub.add_parser("set", help="ذخیره‌ی توکن تازه")
    token_set.add_argument("token", help="توکن ربات (هیچ‌وقت چاپ نمی‌شود)")
    token_set.set_defaults(func=cmd_token)
    token_show = token_sub.add_parser("show", help="نمایش توکن ماسک‌شده")
    token_show.add_argument("--masked", action="store_true", help="فقط شکل ماسک‌شده")
    token_show.set_defaults(func=cmd_token)
    token.set_defaults(func=cmd_token)

    stop = sub.add_parser("stop", help="توقف دیمن با SIGTERM")
    stop.set_defaults(func=cmd_stop)

    ping = sub.add_parser("ping", help="بررسی زنده‌بودن ربات (getMe)")
    ping.set_defaults(func=cmd_ping)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _fix_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return USAGE
    cfg = load_config()
    try:
        return int(func(args, cfg))
    except KeyboardInterrupt:
        _out("\nلغو شد.")
        return 130
    except Exception as exc:
        if getattr(args, "debug", False):
            raise
        return _print_error(exc, cfg, prefix="✗ خطای غیرمنتظره:")


if __name__ == "__main__":
    sys.exit(main())
