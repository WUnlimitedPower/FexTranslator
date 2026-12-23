"""کلاینت Bot API تلگرام با کتابخانه‌ی استاندارد (بدون وابستگی جدید).

چرا urllib و نه telethon؟ این سرویس باید بی‌نهایت ساده و همیشه‌روشن بماند؛
پل فقط به Bot API نیاز دارد (sendMessage / sendPhoto / getUpdates) و نباید
به session کاربر یا حافظه‌ی زیاد وابسته باشد.

امکانات کلیدی:

* Long Polling با ``timeout`` (بدون مصرف زیاد).
* تلاش مجدد هوشمند روی خطای شبکه/۵xx/۴۲۹ (با احترام به ``retry_after``).
* آپلود چندبخشی (multipart) عکس/ویدیو/فایل با ``urllib``.
* لاگ امن: توکن هیچ‌وقت در پیام خطا ظاهر نمی‌شود.
"""
from __future__ import annotations

import json
import mimetypes
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .config import BridgeConfig
from .proxy import configure_socks_proxy

USER_AGENT = "TgBridge/1.0 (+https://core.telegram.org/bots/api)"


class TelegramError(RuntimeError):
    """خطای Bot API (پاسخ ``ok: false``)."""

    def __init__(self, method: str, code: int | None, description: str, retry_after: int = 0):
        self.method = method
        self.code = code
        self.description = description
        self.retry_after = int(retry_after or 0)
        super().__init__(f"{method} ناموفق ({code}): {description}")

    @property
    def retryable(self) -> bool:
        if self.retry_after:
            return True
        return self.code in (429, 500, 502, 503, 504)


@dataclass
class Update:
    """یک آپدیت تلگرام (فقط فیلدهای موردنیاز پل)."""

    update_id: int = 0
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        for key in (
            "message",
            "edited_message",
            "channel_post",
            "edited_channel_post",
            "callback_query",
            "inline_query",
            "my_chat_member",
        ):
            if key in self.raw:
                return key
        return "unknown"

    @property
    def payload(self) -> dict[str, Any]:
        data = self.raw.get(self.kind)
        if isinstance(data, dict):
            return data
        return self.raw

    @property
    def message(self) -> dict[str, Any]:
        p = self.payload
        if self.kind == "callback_query":
            inner = p.get("message")
            return inner if isinstance(inner, dict) else {}
        return p

    @property
    def text(self) -> str:
        return str(self.message.get("text") or self.message.get("caption") or "")

    @property
    def chat(self) -> dict[str, Any]:
        data = self.message.get("chat") or {}
        return data if isinstance(data, dict) else {}

    @property
    def chat_id(self) -> int | None:
        cid = self.chat.get("id")
        return int(cid) if isinstance(cid, int) else None

    @property
    def chat_type(self) -> str:
        return str(self.chat.get("type") or "")

    @property
    def message_id(self) -> int:
        return int(self.message.get("message_id") or 0)

    @property
    def sender(self) -> dict[str, Any]:
        if self.kind == "callback_query":
            data = self.payload.get("from") or {}
            return data if isinstance(data, dict) else {}
        for key in ("from", "sender_chat"):
            data = self.message.get(key)
            if isinstance(data, dict):
                return data
        return {}

    @property
    def sender_id(self) -> int | None:
        sid = self.sender.get("id")
        return int(sid) if isinstance(sid, int) else None

    @property
    def reply_to(self) -> dict[str, Any]:
        data = self.message.get("reply_to_message") or {}
        return data if isinstance(data, dict) else {}

    @property
    def media(self) -> dict[str, Any] | None:
        for key in ("photo", "video", "document", "voice", "audio", "animation", "sticker"):
            if key in self.message:
                value = self.message[key]
                return {"kind": key, "value": value}
        return None


def _ssl_context() -> ssl.SSLContext:
    try:
        return ssl.create_default_context()
    except Exception:  # pragma: no cover
        return ssl._create_unverified_context()  # type: ignore[attr-defined]


def safe_name(path: str | Path) -> str:
    """نام امن برای آپلود (بدون مسیر و بدون کاراکتر عجیب)."""
    p = Path(path)
    stem = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in p.stem)[:60] or "file"
    ext = "".join(ch for ch in p.suffix if ch.isalnum() or ch == ".")[:12]
    return f"{stem}{ext}"


class TelegramClient:
    """کلاینت Bot API با پولینگ و تلاش مجدد."""

    def __init__(
        self,
        config: BridgeConfig,
        *,
        opener: Callable[..., Any] | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        # Every Telegram request in this process goes through SOCKS5.  If the
        # proxy is unreachable or PySocks is missing, this raises; callers
        # must queue the report rather than fall back to a direct connection.
        configure_socks_proxy(getattr(config, "proxy", None))
        self._opener = opener or urllib.request.urlopen
        self._log = log or (lambda _msg: None)
        self._context = _ssl_context()

    # ------------------------------------------------------------ internals
    def _redact(self, text: str) -> str:
        token = self.config.token
        if token and token in text:
            return text.replace(token, "bot<TOKEN>")
        return text

    def _request(
        self,
        method: str,
        *,
        params: Mapping[str, Any] | None = None,
        data: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = self.config.api_url(method)
        hdrs = {"User-Agent": USER_AGENT}
        if headers:
            hdrs.update(headers)
        body = None
        if data is not None:
            body = data
        elif params is not None:
            body = urllib.parse.urlencode(
                {k: ("" if v is None else v) for k, v in params.items() if v is not None}
            ).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
        with self._opener(req, timeout=timeout or self.config.request_timeout, context=self._context) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except Exception as exc:
            raise TelegramError(method, None, f"پاسخ نامعتبر: {raw[:200]}") from exc
        if not payload.get("ok"):
            raise TelegramError(
                method,
                payload.get("error_code"),
                self._redact(str(payload.get("description") or "خطای نامشخص")),
                int(payload.get("parameters", {}).get("retry_after") or 0),
            )
        return payload.get("result")

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        files: Mapping[str, str | Path] | None = None,
        timeout: float | None = None,
        retries: int = 3,
    ) -> Any:
        """فراخوانی یک متد Bot API با تلاش مجدد.

        ``files`` نگاشت «نام فیلد → مسیر فایل» است؛ در آن صورت multipart می‌شود.
        """
        if files:
            data = self._multipart(params or {}, files)
            return self._with_retry(
                method,
                lambda: self._request(
                    method,
                    data=data,
                    headers={"Content-Type": f"multipart/form-data; boundary={self._boundary}"},
                    timeout=timeout,
                ),
                retries,
            )
        return self._with_retry(
            method,
            lambda: self._request(method, params=params, timeout=timeout),
            retries,
        )

    def _with_retry(self, method: str, do: Callable[[], Any], retries: int) -> Any:
        attempt = 0
        delay = self.config.backoff_base
        while True:
            try:
                return do()
            except TelegramError as exc:
                if not exc.retryable or attempt >= retries:
                    raise
                wait = exc.retry_after or delay
                self._log(f"⟳ {method}: {exc.description} — تلاش مجدد پس از {wait:.1f}s")
                time.sleep(min(wait, self.config.backoff_max))
                attempt += 1
                delay = min(delay * 2, self.config.backoff_max)
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                    self._log(f"⟳ {method}: HTTP {exc.code} — تلاش مجدد")
                    time.sleep(min(delay, self.config.backoff_max))
                    attempt += 1
                    delay = min(delay * 2, self.config.backoff_max)
                    continue
                raise TelegramError(method, exc.code, self._redact(str(exc))) from exc
            except urllib.error.URLError as exc:
                if attempt >= retries:
                    raise TelegramError(method, None, f"شبکه در دسترس نیست: {self._redact(str(exc.reason))}") from exc
                self._log(f"⟳ {method}: خطای شبکه — تلاش مجدد")
                time.sleep(min(delay, self.config.backoff_max))
                attempt += 1
                delay = min(delay * 2, self.config.backoff_max)

    # ------------------------------------------------------------ multipart
    _boundary = "----TgBridgeBoundary7d91"
    BOUNDARY = _boundary

    def _multipart(
        self, params: Mapping[str, Any], files: Mapping[str, str | Path]
    ) -> bytes:
        boundary = f"----TgBridgeBoundary{uuid.uuid4().hex}"
        self._boundary = boundary
        chunks: list[bytes] = []
        for key, value in params.items():
            if value is None:
                continue
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
            chunks.append(f"{value}\r\n".encode())
        for field_name, path in files.items():
            p = Path(path)
            payload = p.read_bytes()
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(
                f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name(p)}"\r\n'.encode()
            )
            chunks.append(f"Content-Type: {ctype}\r\n\r\n".encode())
            chunks.append(payload)
            chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode())
        return b"".join(chunks)

    # ------------------------------------------------------------- methods
    def get_me(self) -> dict[str, Any]:
        return self.call("getMe", retries=2)

    def get_updates(
        self,
        offset: int | None = None,
        *,
        timeout: int | None = None,
        limit: int = 100,
        allowed_updates: Sequence[str] | None = None,
    ) -> list[Update]:
        params: dict[str, Any] = {"limit": limit}
        if offset:
            params["offset"] = offset
        if timeout:
            params["timeout"] = timeout
        if allowed_updates:
            params["allowed_updates"] = json.dumps(list(allowed_updates))
        result = self.call(
            "getUpdates",
            params,
            timeout=(timeout or self.config.poll_timeout) + 10,
            retries=2,
        )
        out: list[Update] = []
        for item in result or []:
            if isinstance(item, dict):
                out.append(Update(update_id=int(item.get("update_id") or 0), raw=item))
        return out

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to: int | None = None,
        parse_mode: str | None = None,
        disable_preview: bool = True,
        reply_markup: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "link_preview_options": json.dumps({"is_disabled": bool(disable_preview)}),
        }
        if reply_to:
            params["reply_parameters"] = json.dumps(
                {"message_id": int(reply_to), "allow_sending_without_reply": True}
            )
        if parse_mode:
            params["parse_mode"] = parse_mode
        if reply_markup:
            params["reply_markup"] = json.dumps(dict(reply_markup))
        return self.call("sendMessage", params)

    def send_photo(self, chat_id: int, path: str | Path, caption: str = "", *, reply_to: int | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        if reply_to:
            params["reply_parameters"] = json.dumps({"message_id": int(reply_to)})
        return self.call("sendPhoto", params, files={"photo": path})

    def send_video(self, chat_id: int, path: str | Path, caption: str = "", *, reply_to: int | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        if reply_to:
            params["reply_parameters"] = json.dumps({"message_id": int(reply_to)})
        return self.call("sendVideo", params, files={"video": path})

    def send_document(self, chat_id: int, path: str | Path, caption: str = "", *, reply_to: int | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        if reply_to:
            params["reply_parameters"] = json.dumps({"message_id": int(reply_to)})
        return self.call("sendDocument", params, files={"document": path})

    def send_audio(
        self,
        chat_id: int,
        path: str | Path,
        caption: str = "",
        *,
        reply_to: int | None = None,
        title: str = "",
        performer: str = "",
    ) -> dict[str, Any]:
        """ارسال موزیک (در تلگرام به‌شکل پخش‌کننده‌ی صوتی نمایش داده می‌شود)."""
        params: dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        if title:
            params["title"] = title
        if performer:
            params["performer"] = performer
        if reply_to:
            params["reply_parameters"] = json.dumps({"message_id": int(reply_to)})
        return self.call("sendAudio", params, files={"audio": path})

    def send_media(self, chat_id: int, path: str | Path, caption: str = "", *, reply_to: int | None = None) -> dict[str, Any]:
        """بر اساس پسوند، عکس/ویدیو/موزیک/فایل را می‌فرستد."""
        p = Path(path)
        ext = p.suffix.lower()
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"):
            return self.send_photo(chat_id, p, caption, reply_to=reply_to)
        if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"):
            return self.send_video(chat_id, p, caption, reply_to=reply_to)
        if ext in (".mp3", ".m4a", ".aac", ".flac", ".wav", ".opus"):
            return self.send_audio(chat_id, p, caption, reply_to=reply_to)
        return self.send_document(chat_id, p, caption, reply_to=reply_to)

    def send_action(self, chat_id: int, action: str = "typing") -> Any:
        return self.call("sendChatAction", {"chat_id": chat_id, "action": action}, retries=1)

    def delete_webhook(self) -> Any:
        return self.call("deleteWebhook", {"drop_pending_updates": False}, retries=2)

    def answer_callback(self, callback_id: str, text: str = "") -> Any:
        params: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            params["text"] = text
        return self.call("answerCallbackQuery", params, retries=1)

    def set_commands(self, commands: Iterable[tuple[str, str]]) -> Any:
        payload = json.dumps([{"command": c, "description": d} for c, d in commands])
        return self.call("setMyCommands", {"commands": payload}, retries=1)

    # ------------------------------------------------------------- files
    def get_file(self, file_id: str) -> dict[str, Any]:
        return self.call("getFile", {"file_id": file_id}, retries=2)

    def file_url(self, file_path: str) -> str:
        return f"{API_BASE}/file/bot{self.config.token}/{file_path}"

    def download_file(self, file_id: str, dest_dir: str | Path) -> Path:
        """فایل ارسالی کاربر را دانلود می‌کند و مسیر محلی را برمی‌گرداند."""
        info = self.get_file(file_id)
        remote = str(info.get("file_path") or "")
        if not remote:
            raise TelegramError("getFile", None, "مسیر فایل از تلگرام نیامد")
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = safe_name(Path(remote).name) or "file"
        target = dest_dir / name
        if target.exists() and target.stat().st_size > 0:
            return target
        import urllib.request as _req

        request = _req.Request(self.file_url(remote), headers={"User-Agent": USER_AGENT})
        with self._opener(request, timeout=self.config.request_timeout, context=self._context) as resp:
            data = resp.read()
        target.write_bytes(data)
        return target

    def extract_file_id(self, update: "Update") -> str:
        """شناسه‌ی فایل از یک آپدیت رسانه‌ای (بزرگ‌ترین عکس/ویدیو/سند/ویس)."""
        media = update.media or {}
        value = media.get("value")
        if isinstance(value, list) and value:
            best = max(
                (item for item in value if isinstance(item, dict)),
                key=lambda item: int(item.get("file_size") or 0),
                default=None,
            )
            return str((best or {}).get("file_id") or "")
        if isinstance(value, dict):
            for key in ("file_id", "thumb"):
                if isinstance(value.get(key), dict):
                    return str(value[key].get("file_id") or "")
            return str(value.get("file_id") or "")
        return ""
