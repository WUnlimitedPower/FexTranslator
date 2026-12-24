"""Validation, masking and secure storage for the Telegram bot token.

The bot token is a credential.  It must never be printed, logged, committed or
placed in a report.  This module is the single place that validates the token
shape and writes/copies it with ``0600`` permissions so the setup script and
``TelegramService`` behave identically.

Public functions:

* :func:`validate_token` — enforce ``<digits>:<secret>`` and a sane length.
* :func:`mask_token` — produce the only representation safe to display.
* :func:`write_secret_token` — atomically write the ``0600`` secret file.
* :func:`link_bridge_token` — point PBridge's ``token.txt`` at that secret.
* :func:`store_token` — validate + write + link in one step.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Iterable

__all__ = [
    "TokenValidationError",
    "TOKEN_SHAPE_RE",
    "validate_token",
    "is_valid_token",
    "mask_token",
    "redact_token_shaped",
    "read_secret_token",
    "write_secret_token",
    "file_mode",
    "link_bridge_token",
    "store_token",
]

#: Telegram bot tokens look like ``123456789:AA...`` (the secret part is at
#: least 20 characters for real tokens; the lower bound keeps tests/proxies
#: from accepting obviously bogus values while tolerating shorter fixture ids).
TOKEN_SHAPE_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,}$")
_TOKEN_IN_TEXT_RE = re.compile(r"\b\d{5,15}:[A-Za-z0-9_-]{20,}\b")
MAX_TOKEN_LENGTH = 128


class TokenValidationError(ValueError):
    """The supplied value is not a valid Telegram bot token shape."""


def validate_token(token: object) -> str:
    """Return the stripped token or raise :class:`TokenValidationError`.

    Error messages intentionally never contain the rejected value.
    """
    text = str(token or "").strip()
    if not text:
        raise TokenValidationError("Telegram bot token is empty.")
    if len(text) > MAX_TOKEN_LENGTH or any(ch.isspace() for ch in text):
        raise TokenValidationError("Telegram bot token has an invalid shape.")
    if not TOKEN_SHAPE_RE.match(text):
        raise TokenValidationError(
            "Telegram bot token has an invalid shape (expected <digits>:<secret>)."
        )
    return text


def is_valid_token(token: object) -> bool:
    try:
        validate_token(token)
        return True
    except TokenValidationError:
        return False


def mask_token(token: object) -> str:
    """A short display form; never suitable for reconstruction."""
    text = str(token or "").strip()
    if not text:
        return ""
    head, sep, tail = text.partition(":")
    if sep and tail:
        return f"{head[:4]}…{tail[-2:]}"
    if len(text) <= 6:
        return "…"
    return f"{text[:4]}…{text[-2:]}"


def redact_token_shaped(text: object) -> str:
    """Replace anything token-shaped inside an error/log string."""
    return _TOKEN_IN_TEXT_RE.sub("<TELEGRAM_TOKEN>", str(text if text is not None else ""))


def read_secret_token(path: str | Path) -> str:
    """Read the secret file; return ``""`` on any error (never logs content)."""
    try:
        return str(Path(path).expanduser().read_text("utf-8")).strip()
    except Exception:
        return ""


def file_mode(path: str | Path) -> str:
    """Return an octal permission string such as ``"600"`` (``"missing"``/``"?"``)."""
    try:
        return f"{os.stat(Path(path).expanduser()).st_mode & 0o777:o}"
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "?"


def _ensure_private_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass


def write_secret_token(token: object, path: str | Path) -> Path:
    """Validate *token* and atomically write it to *path* with mode ``0600``."""
    clean = validate_token(token)
    target = Path(path).expanduser()
    _ensure_private_dir(target.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(clean + "\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return target
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def link_bridge_token(secret_path: str | Path, bridge_dir: str | Path) -> Path:
    """Make ``<bridge_dir>/token.txt`` a symlink to the secret file.

    A pre-existing regular token file is removed only *after* the caller has
    stored the validated token in the secret file, so no token is lost.
    """
    secret = Path(secret_path).expanduser()
    if not secret.is_file():
        raise FileNotFoundError("Telegram secret file does not exist yet.")
    directory = Path(bridge_dir).expanduser()
    _ensure_private_dir(directory)
    link = directory / "token.txt"
    desired = str(secret.absolute())
    try:
        if link.is_symlink() and os.path.realpath(link) == os.path.realpath(secret):
            return link
        if link.is_symlink() or link.exists():
            link.unlink()
    except OSError:
        raise
    os.symlink(desired, str(link))
    return link


def store_token(
    token: object,
    *,
    secret_path: str | Path,
    bridge_dirs: Iterable[str | Path],
) -> dict[str, object]:
    """Validate, write the ``0600`` secret and update every PBridge token link.

    Returns metadata only (masked token, paths, modes); never the full token.
    """
    clean = validate_token(token)
    secret = write_secret_token(clean, secret_path)
    links: list[dict[str, object]] = []
    errors: list[str] = []
    for directory in bridge_dirs:
        try:
            link = link_bridge_token(secret, directory)
            links.append({"path": str(link), "ok": True})
        except OSError as exc:
            errors.append(f"{Path(directory) / 'token.txt'}: {type(exc).__name__}")
    return {
        "ok": not errors,
        "configured": True,
        "token_masked": mask_token(clean),
        "token_path": str(secret),
        "token_mode": file_mode(secret),
        "bridge_links": links,
        "errors": errors,
    }
