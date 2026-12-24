"""Small filesystem and text helpers shared by document handlers."""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

CHUNK_SIZE = 1024 * 1024


# --------------------------------------------------------------------------- io
def file_sha256(path: str | Path, chunk_size: int = CHUNK_SIZE) -> str:
    """Streaming SHA-256 of a file (never loads it whole)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def atomic_write_bytes(
    path: str | Path,
    data: bytes,
    *,
    mode: int | None = None,
) -> Path:
    """Write ``data`` atomically (temp file in the same directory + rename)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        if mode is not None:
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    try:  # best-effort directory durability
        dir_fd = os.open(str(target.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass
    return target


def atomic_write_text(
    path: str | Path,
    text: str,
    *,
    encoding: str = "utf-8",
    mode: int | None = None,
) -> Path:
    return atomic_write_bytes(path, text.encode(encoding), mode=mode)


def atomic_write_json(
    path: str | Path,
    payload: Any,
    *,
    mode: int | None = 0o600,
    indent: int | None = None,
) -> Path:
    data = json.dumps(payload, ensure_ascii=False, indent=indent, sort_keys=False)
    return atomic_write_bytes(path, data.encode("utf-8"), mode=mode)


def ensure_private_dir(path: str | Path, mode: int = 0o700) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, mode)
    except OSError:
        pass
    return directory


# ------------------------------------------------------------------------ text
def detect_text_encoding(path: str | Path, sample_size: int = 65536) -> tuple[str, bool]:
    """Return ``(encoding, has_bom)`` for a text file.

    BOMs win; then a UTF-8 probe; finally cp1252, which never raises on the
    bytes it is handed.  UTF-16/32 are only selected when a BOM is present.
    """
    with open(path, "rb") as handle:
        sample = handle.read(sample_size)
    if sample.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", True
    if sample.startswith(codecs.BOM_UTF32_LE) or sample.startswith(codecs.BOM_UTF32_BE):
        return "utf-32", True
    if sample.startswith(codecs.BOM_UTF16_LE) or sample.startswith(codecs.BOM_UTF16_BE):
        return "utf-16", True
    try:
        sample.decode("utf-8")
        return "utf-8", False
    except UnicodeDecodeError:
        # The probe may end in the middle of a multi-byte sequence.
        try:
            sample.decode("utf-8", errors="ignore")
            return "utf-8", False
        except Exception:
            return "cp1252", False


def encoding_can_encode(encoding: str, text: str) -> bool:
    try:
        text.encode(encoding)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def document_encoding_supports(encoding: str, document: Any) -> bool:
    """True when every unit's output text can be encoded with ``encoding``."""
    try:
        for unit in document.units:
            unit.text.encode(encoding)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def pick_output_encoding(encoding: str, sample: str) -> str:
    """Use the source encoding when it can represent the translated sample."""
    if encoding and encoding_can_encode(encoding, sample):
        return encoding
    return "utf-8-sig" if encoding == "utf-8-sig" else "utf-8"


def read_text(path: str | Path) -> tuple[str, str, bool]:
    """Read a text file preserving line endings; return (text, encoding, bom)."""
    encoding, has_bom = detect_text_encoding(path)
    with open(path, "r", encoding=encoding, newline="") as handle:
        text = handle.read()
    return text, encoding, has_bom


def split_line_ending(line: str) -> tuple[str, str]:
    """Split one physical line into (body, exact line ending)."""
    for ending in ("\r\n", "\n", "\r"):
        if line.endswith(ending):
            return line[: -len(ending)], ending
    return line, ""


def split_leading_trailing(text: str) -> tuple[str, str, str]:
    """Split ``text`` into (leading whitespace, core, trailing whitespace)."""
    stripped_left = text.lstrip()
    leading = text[: len(text) - len(stripped_left)]
    stripped_right = stripped_left.rstrip()
    trailing = stripped_left[len(stripped_right) :]
    return leading, stripped_right, trailing


# ----------------------------------------------------------------------- parts
def iter_template_parts(document: Any, parts: Iterable[Any]) -> Iterable[str]:
    """Yield raw strings and unit output for a template parts list.

    ``parts`` is a sequence where ``str`` items are literal structural text and
    ``int`` items are indexes into ``document.units``.
    """
    units = document.units
    for part in parts:
        if isinstance(part, str):
            yield part
        else:
            yield units[int(part)].text


def write_parts(
    path: str | Path,
    document: Any,
    parts: Iterable[Any],
    *,
    encoding: str = "utf-8",
) -> None:
    """Stream a parts template to ``path`` without building a full string."""
    with open(path, "w", encoding=encoding, newline="") as handle:
        for chunk in iter_template_parts(document, parts):
            handle.write(chunk)
