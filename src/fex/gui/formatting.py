"""Small, dependency-free formatting helpers for the Fex desktop UI."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

_WORD_RE = re.compile(r"[\w\u0600-\u06FF]+(?:['’\-][\w\u0600-\u06FF]+)*", re.UNICODE)


def count_words(text: str) -> int:
    """Count words the same way the pipeline does for both scripts."""
    return len(_WORD_RE.findall(text or ""))


def count_chars(text: str) -> int:
    return len(text or "")


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or isinstance(value, bool):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or isinstance(value, bool):
            return default
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            return default
        return number
    except (TypeError, ValueError):
        return default


def first_value(mapping: Mapping[str, Any] | Any, keys: Iterable[str], default: Any = None) -> Any:
    """Return the first present, non-None value among ``keys``."""
    if isinstance(mapping, Mapping):
        for key in keys:
            if key in mapping and mapping[key] is not None:
                return mapping[key]
        return default
    for key in keys:
        value = getattr(mapping, key, None)
        if value is not None:
            return value
    return default


def fmt_int(value: Any, default: str = "0") -> str:
    if value is None:
        return default
    try:
        return f"{int(round(float(value))):,}"
    except (TypeError, ValueError):
        return default


def fmt_float(value: Any, digits: int = 1, default: str = "—") -> str:
    try:
        if value is None:
            return default
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            return default
        return f"{number:,.{int(digits)}f}"
    except (TypeError, ValueError):
        return default


def fmt_percent(value: Any, digits: int = 0, default: str = "N/A") -> str:
    """Format a 0..1 ratio as a percentage (or a 0..100 value when > 1)."""
    number = safe_float(value, default=float("nan")) if value is not None else float("nan")
    if math.isnan(number):
        return default
    if 0.0 <= number <= 1.0:
        number *= 100.0
    return f"{number:.{int(digits)}f}%"


def fmt_bytes(value: Any, default: str = "N/A") -> str:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number is None or math.isnan(number) or number < 0:
        return default
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while number >= 1024.0 and index < len(units) - 1:
        number /= 1024.0
        index += 1
    if index == 0:
        return f"{number:.0f} {units[index]}"
    return f"{number:.1f} {units[index]}"


def fmt_mb_from_bytes(value: Any, default: str = "N/A") -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return f"{number / (1024 * 1024):,.1f} MB"


def fmt_duration(ms: Any, default: str = "—") -> str:
    """Human duration from milliseconds."""
    try:
        if ms is None:
            return default
        value = float(ms)
    except (TypeError, ValueError):
        return default
    if math.isnan(value) or value < 0:
        return default
    if value < 1000.0:
        return f"{value:.0f} ms"
    seconds = value / 1000.0
    if seconds < 60.0:
        return f"{seconds:.2f} s" if seconds < 10.0 else f"{seconds:.1f} s"
    minutes, remainder = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m {remainder:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def fmt_speed(words: Any, duration_ms: Any, default: str = "—") -> str:
    """Average words/second, computed only when both inputs are real."""
    word_count = safe_float(words, default=float("nan")) if words is not None else float("nan")
    duration = safe_float(duration_ms, default=0.0) if duration_ms is not None else 0.0
    if math.isnan(word_count) or duration <= 0:
        return default
    speed = word_count / (duration / 1000.0)
    if not math.isfinite(speed):
        return default
    if speed >= 100:
        return f"{speed:,.0f} words/s"
    return f"{speed:,.1f} words/s"


def fmt_speed_from_stats(stats: Mapping[str, Any] | None) -> str:
    """Derive average speed from a stats summary without inventing values."""
    if not isinstance(stats, Mapping):
        return "—"
    for key in ("avg_words_per_second", "words_per_second", "avg_speed", "speed_wps"):
        value = stats.get(key)
        if value is not None:
            number = safe_float(value, default=float("nan"))
            if not math.isnan(number):
                return f"{number:,.1f} words/s"
    words = first_value(stats, ("words", "total_words", "word_count"))
    duration = first_value(
        stats, ("duration_ms", "total_duration_ms", "duration", "total_duration")
    )
    return fmt_speed(words, duration)


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e12:  # milliseconds
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                parsed = None
        if parsed is None:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fmt_relative_time(value: Any, now: datetime | None = None) -> str:
    parsed = _parse_datetime(value)
    if parsed is None:
        return "—"
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    seconds = (reference - parsed).total_seconds()
    if seconds < 0:
        seconds = 0
    if seconds < 45:
        return "just now"
    if seconds < 3600:
        minutes = int(seconds // 60)
        return f"{minutes} min ago" if minutes != 1 else "1 min ago"
    if seconds < 86400:
        hours = int(seconds // 3600)
        return f"{hours} h ago" if hours != 1 else "1 h ago"
    if seconds < 86400 * 7:
        days = int(seconds // 86400)
        return f"{days} days ago" if days != 1 else "1 day ago"
    return parsed.astimezone().strftime("%Y-%m-%d")


def fmt_datetime(value: Any, default: str = "—") -> str:
    parsed = _parse_datetime(value)
    if parsed is None:
        return default
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M")


def truncate(text: Any, limit: int = 80, ellipsis: str = "…") -> str:
    value = str(text or "")
    limit = max(4, int(limit))
    if len(value) <= limit:
        return value
    return value[: max(1, limit - len(ellipsis))].rstrip() + ellipsis


def one_line(text: Any, limit: int | None = None) -> str:
    value = " ".join(str(text or "").split())
    return truncate(value, limit) if limit else value


def style_label(style: str) -> str:
    from fex.core.contracts import STYLE_LABELS

    return STYLE_LABELS.get(str(style or ""), str(style or "—").title())


def quality_status_label(status: str) -> str:
    from fex.core.contracts import QUALITY_STATUS_LABELS

    return QUALITY_STATUS_LABELS.get(str(status or ""), str(status or "—").replace("_", " ").title())


def quality_kind(status: str) -> str:
    return {
        "acceptable": "success",
        "needs_review": "warning",
        "not_acceptable": "danger",
    }.get(str(status or ""), "neutral")


def style_kind(style: str) -> str:
    return {
        "conversational": "accent",
        "neutral": "info",
        "formal": "violet",
    }.get(str(style or ""), "neutral")
