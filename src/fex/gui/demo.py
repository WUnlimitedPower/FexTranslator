"""In-memory demo service used by GUI tests and the screenshot tooling.

This module is **not** used by ``fex.gui.app.main()``: the shipped application
always uses :class:`fex.app.service.FexService`.  The demo double exists so the
desktop UI can be developed and verified while the real engine/language stack
is being finished, and so screenshots can show populated pages.

The statistics/cache/history numbers created when ``populate=True`` are
illustrative fixtures for screenshots, not benchmarks.  System/process
CPU/RAM values still come from the real :mod:`fex.monitoring.metrics` collector.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import re
import tempfile
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from fex.core.contracts import (
    DetectedExpression,
    EngineInfo,
    EngineStatus,
    GlossaryEntry,
    ProgressEvent,
    QualityIssue,
    QualityResult,
    SentenceStyle,
    ServiceStatus,
    SegmentResult,
    StyleResult,
    TranslationResult,
    normalize_style,
)
from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.core.settings_schema import (
    RETENTION_OPTIONS,
    default_settings,
    get_setting,
    merge_settings,
    set_setting,
)
from fex.gui.formatting import count_chars, count_words
from fex.monitoring.metrics import collect_metrics
from fex.pipeline.cache import TranslationCache

APP_NAME = "Fex Translator"
DEMO_TELEGRAM_TOKEN_PLACEHOLDER = "not-a-real-token"

# A handful of English→Persian samples used by screenshots and smoke tests.
# They are deliberately clearly-marked demo content, not an engine.
DEMO_TRANSLATIONS: dict[str, str] = {
    "Hello world.": "سلام دنیا.",
    "Hello, world!": "سلام، دنیا!",
    "Good morning.": "صبح بخیر.",
    "The quick brown fox jumps over the lazy dog.": "روباه قهوه‌ای تیزپا از روی سگ تنبل پرید.",
    (
        "Welcome to the guild, traveler. Your first quest begins at dawn, and the old "
        "blacksmith has a new sword waiting for you."
    ): (
        "به گیلد خوش آمدی، مسافر. اولین مأموریت تو هنگام سپیده‌دم آغاز می‌شود و آهنگر پیر "
        "شمشیر تازه‌ای برایت آماده کرده است."
    ),
    (
        "The server will restart at 23:00 and all players must leave the match."
    ): "سرور در ساعت 23:00 راه‌اندازی مجدد می‌شود و همهٔ بازیکنان باید مسابقه را ترک کنند.",
}
DEMO_FALLBACK_TRANSLATION = "این ترجمهٔ نمایشی برای پیش‌نمایش رابط کاربری است."

DEMO_STYLE_SAMPLE = (
    "بچه‌ها، من دیگه نمی‌تونم این کار رو انجام بدم. راستش خیلی خسته‌ام و دلم می‌خواد "
    "زودتر برم خونه."
)
DEMO_QUALITY_SOURCE = (
    "The server will restart at 23:00 and all players must leave the match."
)
DEMO_QUALITY_GOOD = (
    "سرور در ساعت 23:00 راه‌اندازی مجدد می‌شود و همهٔ بازیکنان باید مسابقه را ترک کنند."
)
DEMO_QUALITY_WARNING = "سرور به‌زودی restart می‌شود و همه playerها باید match را ترک کنند."

_COLLOQUIAL_MARKERS = (
    "بچه‌ها",
    "بچه ها",
    "دیگه",
    "نمی‌تونم",
    "نمی تونم",
    "می‌خوام",
    "میخوام",
    "نمی‌خوام",
    "نمیخوام",
    "رو",
    "تو",
    "یه",
    "آره",
    "الان",
    "دلم می‌خواد",
    "برم",
    "خونه",
    "چی",
    "کجا",
    "این‌طوری",
    "اصلاً",
)
_FORMAL_MARKERS = (
    "می‌باشد",
    "میباشد",
    "گردید",
    "لذا",
    "لکن",
    "خواهشمند",
    "بدین",
    "در خصوص",
    "مقتضی",
    "احتراماً",
    "مرقوم",
    "مذکور",
    "شایان ذکر",
    "استدعا",
    "به‌گونه‌ای",
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟])\s+|\n+")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _normalise_style_share(values: Mapping[str, float]) -> dict[str, float]:
    keys = ("conversational", "neutral", "formal")
    total = sum(max(0.0, float(values.get(key, 0.0))) for key in keys)
    if total <= 0:
        return {"conversational": 0.0, "neutral": 100.0, "formal": 0.0}
    rounded = {key: round(max(0.0, float(values.get(key, 0.0))) * 100.0 / total, 1) for key in keys}
    # Make the three displayed values add to exactly 100.0.
    residual = round(100.0 - sum(rounded.values()), 1)
    if residual:
        biggest = max(keys, key=lambda key: rounded[key])
        rounded[biggest] = round(rounded[biggest] + residual, 1)
    return rounded


# ---------------------------------------------------------------------------
# Settings store
# ---------------------------------------------------------------------------
class DemoStore:
    def __init__(self, overrides: Mapping[str, Any] | None = None) -> None:
        self._data = merge_settings(overrides or {})
        self._listeners: list[Any] = []

    def all(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def get(self, dotted: str | None = None, default: Any = None) -> Any:
        if dotted in (None, ""):
            return self.all()
        return copy.deepcopy(get_setting(self._data, str(dotted), default))

    def on_change(self, callback: Any) -> None:
        if callable(callback):
            self._listeners.append(callback)

    def _commit(self, new: dict[str, Any]) -> dict[str, Any]:
        if new != self._data:
            self._data = new
            for callback in list(self._listeners):
                try:
                    callback(copy.deepcopy(self._data))
                except Exception:
                    pass
        return self.all()

    def update(self, values: Mapping[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        merged = dict(values or {})
        merged.update(kwargs)
        new = copy.deepcopy(self._data)
        for key, value in merged.items():
            key = str(key)
            if "." in key:
                new = set_setting(new, key, value)
            elif isinstance(value, Mapping) and isinstance(new.get(key), Mapping):
                section = dict(new[key])
                section.update(value)
                new = set_setting(new, key, section)
            else:
                new = set_setting(new, key, value)
        return self._commit(new)

    def set(self, dotted: str, value: Any) -> dict[str, Any]:
        return self._commit(set_setting(self._data, str(dotted), value))

    def reset(self, section: str | None = None) -> dict[str, Any]:
        defaults = merge_settings(default_settings())
        if section is None:
            return self._commit(defaults)
        section = str(section)
        new = copy.deepcopy(self._data)
        new[section] = defaults.get(section, {})
        return self._commit(merge_settings(new))


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------
class DemoHistory:
    def __init__(self, store: DemoStore) -> None:
        self._store = store
        self._rows: list[dict[str, Any]] = []
        self._next_id = 1

    def _retention(self) -> int:
        value = int(self._store.get("history.retention", 10) or 0)
        return value if value in RETENTION_OPTIONS else 10

    def count(self) -> int:
        return len(self._rows)

    def add(
        self,
        source_text: str = "",
        translation: str = "",
        *,
        style: str = "natural",
        engine: str = "",
        quality_score: float | None = None,
        quality_status: str = "",
        duration_ms: float = 0.0,
        word_count: int = 0,
        char_count: int = 0,
        segment_count: int = 0,
        rewritten: bool = False,
        created_at: str | None = None,
        created_ts: float | None = None,
        **_: Any,
    ) -> int | None:
        if not str(source_text or "").strip():
            raise ValidationError("History source text cannot be empty.")
        if self._retention() == 0:
            return None
        now = _now()
        row = {
            "id": self._next_id,
            "created_at": created_at or _iso(now),
            "created_ts": float(created_ts if created_ts is not None else now.timestamp()),
            "source": str(source_text),
            "translation": str(translation or ""),
            "style": style or "natural",
            "engine": engine or "",
            "source_lang": "en",
            "target_lang": "fa",
            "quality_score": quality_score,
            "quality_status": quality_status or "",
            "duration_ms": float(duration_ms or 0.0),
            "word_count": int(word_count or 0),
            "char_count": int(char_count or 0),
            "segment_count": int(segment_count or 0),
            "rewritten": bool(rewritten),
        }
        self._rows.append(row)
        self._next_id += 1
        self.enforce_retention()
        return row["id"]

    def enforce_retention(self, retention: int | None = None) -> int:
        limit = self._retention() if retention is None else int(retention)
        if limit not in RETENTION_OPTIONS:
            limit = 10
        before = len(self._rows)
        if limit == 0:
            self._rows = []
        elif limit > 0 and len(self._rows) > limit:
            self._rows.sort(key=lambda row: (row["created_ts"], row["id"]))
            self._rows = self._rows[-limit:]
        return before - len(self._rows)

    def list(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = sorted(self._rows, key=lambda row: (row["created_ts"], row["id"]), reverse=True)
        if search:
            needle = str(search).casefold()
            rows = [
                row
                for row in rows
                if needle in row["source"].casefold()
                or needle in row["translation"].casefold()
                or needle in row["engine"].casefold()
            ]
        if offset:
            rows = rows[int(offset) :]
        if limit is not None:
            rows = rows[: max(0, int(limit))]
        return [copy.deepcopy(row) for row in rows]

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        return self.list(limit=limit)

    def get(self, history_id: Any) -> dict[str, Any] | None:
        for row in self._rows:
            if row["id"] == history_id:
                return copy.deepcopy(row)
        return None

    def delete(self, history_id: Any) -> bool:
        for index, row in enumerate(self._rows):
            if row["id"] == history_id:
                del self._rows[index]
                return True
        return False

    def clear(self) -> int:
        count = len(self._rows)
        self._rows = []
        return count


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------
_GLOSSARY_FIELDS = (
    "source",
    "target",
    "preserve",
    "case_sensitive",
    "category",
    "notes",
    "enabled",
)


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _entry_data(value: Any) -> dict[str, Any]:
    if isinstance(value, GlossaryEntry):
        data = value.to_dict()
    elif isinstance(value, Mapping):
        data = dict(value)
    else:
        data = {"source": value}
    source = str(data.get("source") or "").strip()
    if not source:
        raise ValidationError("Glossary source term cannot be empty.")
    return {
        "source": source,
        "target": str(data.get("target") or "").strip(),
        "preserve": _bool(data.get("preserve", False)),
        "case_sensitive": _bool(data.get("case_sensitive", False)),
        "category": str(data.get("category") or "").strip()[:100],
        "notes": str(data.get("notes") or "").strip(),
        "enabled": _bool(data.get("enabled", True)),
    }


class DemoGlossary:
    def __init__(self) -> None:
        self._rows: list[GlossaryEntry] = []
        self._next_id = 1

    def _find_by_source(self, source: str) -> GlossaryEntry | None:
        for entry in self._rows:
            if entry.source == source:
                return entry
        return None

    def list(
        self,
        *,
        category: str | None = None,
        enabled_only: bool = False,
        query: str | None = None,
        limit: int | None = None,
    ) -> list[GlossaryEntry]:
        rows = list(self._rows)
        if category:
            rows = [entry for entry in rows if entry.category == category]
        if enabled_only:
            rows = [entry for entry in rows if entry.enabled]
        if query:
            needle = str(query).casefold()
            rows = [
                entry
                for entry in rows
                if needle
                in " ".join((entry.source, entry.target, entry.category, entry.notes)).casefold()
            ]
        rows.sort(key=lambda entry: (entry.source.casefold(), entry.id or 0))
        if limit is not None:
            rows = rows[: max(0, int(limit))]
        return [copy.deepcopy(entry) for entry in rows]

    def search(self, query: str, *, limit: int | None = None) -> list[GlossaryEntry]:
        return self.list(query=query, limit=limit)

    def count(self) -> int:
        return len(self._rows)

    def get(self, entry_id: Any = None, *, source: str | None = None) -> GlossaryEntry | None:
        if entry_id is not None:
            for entry in self._rows:
                if entry.id == entry_id:
                    return copy.deepcopy(entry)
            return None
        if source is not None:
            found = self._find_by_source(str(source))
            return copy.deepcopy(found) if found is not None else None
        return None

    def enabled_entries(self) -> list[GlossaryEntry]:
        return self.list(enabled_only=True)

    def add(self, source: Any = None, target: str | None = None, **kwargs: Any) -> GlossaryEntry:
        data = _entry_data(source)
        if target is not None:
            data["target"] = str(target).strip()
        for field in _GLOSSARY_FIELDS:
            if field in kwargs and kwargs[field] is not None:
                data[field] = kwargs[field] if field in {"preserve", "case_sensitive", "enabled"} else str(kwargs[field]).strip()
        if self._find_by_source(data["source"]) is not None:
            raise ValueError(f"Glossary term already exists: {data['source']}")
        entry = GlossaryEntry(id=self._next_id, **data)
        self._next_id += 1
        self._rows.append(entry)
        return copy.deepcopy(entry)

    def upsert(self, entry: Any, **kwargs: Any) -> tuple[GlossaryEntry, bool]:
        data = _entry_data(entry)
        for field in _GLOSSARY_FIELDS:
            if field in kwargs and kwargs[field] is not None:
                data[field] = kwargs[field] if field in {"preserve", "case_sensitive", "enabled"} else str(kwargs[field]).strip()
        existing = self._find_by_source(data["source"])
        if existing is None:
            return self.add(data), True
        updated = self.update(existing.id or 0, data)
        return updated, False

    def update(
        self,
        entry_id: int,
        values: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> GlossaryEntry:
        current = None
        for entry in self._rows:
            if entry.id == entry_id:
                current = entry
                break
        if current is None:
            raise ValueError(f"Glossary entry {entry_id} was not found.")
        merged = current.to_dict()
        if values is not None:
            merged.update({key: value for key, value in dict(values).items() if key in _GLOSSARY_FIELDS})
        merged.update({key: value for key, value in kwargs.items() if key in _GLOSSARY_FIELDS})
        data = _entry_data(merged)
        for entry in self._rows:
            if entry.id != entry_id and entry.source == data["source"]:
                raise ValueError(f"Glossary term already exists: {data['source']}")
        updated = GlossaryEntry(id=entry_id, **data)
        for index, entry in enumerate(self._rows):
            if entry.id == entry_id:
                self._rows[index] = updated
                break
        return copy.deepcopy(updated)

    def delete(self, entry_id: int) -> bool:
        for index, entry in enumerate(self._rows):
            if entry.id == entry_id:
                del self._rows[index]
                return True
        return False

    def clear(self) -> int:
        count = len(self._rows)
        self._rows = []
        return count

    # ---------------------------------------------------------- import/export
    def export_records(self) -> list[dict[str, Any]]:
        return [
            {key: entry.to_dict().get(key) for key in _GLOSSARY_FIELDS} for entry in self._rows
        ]

    def export_json(self, path: str | Path | None = None, **_: Any) -> list[dict[str, Any]]:
        records = self.export_records()
        if path is not None:
            Path(path).write_text(
                json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        return records

    def export_csv(self, path: str | Path | None = None, **_: Any) -> str:
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(
            buffer, fieldnames=list(_GLOSSARY_FIELDS), extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        for record in self.export_records():
            writer.writerow(
                {
                    **record,
                    "preserve": "true" if record["preserve"] else "false",
                    "case_sensitive": "true" if record["case_sensitive"] else "false",
                    "enabled": "true" if record["enabled"] else "false",
                }
            )
        text = buffer.getvalue()
        if path is not None:
            Path(path).write_text(text, encoding="utf-8")
        return text

    def import_json(self, source: Any, *, replace: bool = False) -> dict[str, int]:
        text = Path(source).read_text(encoding="utf-8-sig") if str(source) and Path(str(source)).is_file() else str(source)
        try:
            payload = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Glossary JSON import is not valid JSON.") from exc
        if isinstance(payload, Mapping):
            for key in ("glossary", "entries", "terms"):
                if key in payload:
                    payload = payload[key]
                    break
            else:
                payload = [payload] if "source" in payload else []
        if not isinstance(payload, list):
            raise ValidationError("Glossary JSON must contain a list of entries.")
        return self._import(payload, replace=replace)

    def import_csv(self, source: Any, *, replace: bool = False) -> dict[str, int]:
        text = Path(source).read_text(encoding="utf-8-sig") if str(source) and Path(str(source)).is_file() else str(source)
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValidationError("Glossary CSV has no header row.")
        aliases = {
            "source": ("source", "english", "term", "key", "en"),
            "target": ("target", "persian", "translation", "value", "fa"),
            "preserve": ("preserve",),
            "case_sensitive": ("case_sensitive", "case-sensitive", "case"),
            "category": ("category",),
            "notes": ("notes", "note"),
            "enabled": ("enabled",),
        }
        rows: list[dict[str, Any]] = []
        for row in reader:
            lowered = {str(key).strip().lower(): value for key, value in row.items() if key is not None}
            clean: dict[str, Any] = {}
            for field, names in aliases.items():
                for name in names:
                    if name in lowered:
                        clean[field] = lowered[name]
                        break
            rows.append(clean)
        return self._import(rows, replace=replace)

    def _import(self, payload: Iterable[Any], *, replace: bool = False) -> dict[str, int]:
        prepared: list[dict[str, Any]] = []
        skipped = 0
        for item in payload:
            try:
                prepared.append(_entry_data(item))
            except ValidationError:
                skipped += 1
        removed = self.clear() if replace else 0
        created = updated = 0
        for data in prepared:
            _entry, was_created = self.upsert(data)
            if was_created:
                created += 1
            else:
                updated += 1
        return {
            "imported": created + updated,
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "removed": removed,
        }

    # --------------------------------------------------------------- seeding
    def seed_defaults(self) -> int:
        seeded = 0
        for entry in (
            {"source": "guild", "target": "گیلد", "category": "Games", "notes": "Gaming community term."},
            {"source": "hit points", "target": "نقطهٔ سلامتی", "category": "Games", "notes": "HP; keep the abbreviation in source."},
            {"source": "patch notes", "target": "یادداشت‌های وصله", "category": "Games"},
            {"source": "player_name", "target": "", "preserve": True, "case_sensitive": True, "category": "Placeholders"},
            {"source": "NPC", "target": "", "preserve": True, "case_sensitive": True, "category": "Games"},
            {"source": "Firefox", "target": "فایرفاکس", "category": "Technical"},
        ):
            if self._find_by_source(str(entry["source"])) is None:
                self.add(**entry)
                seeded += 1
        return seeded


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------
class DemoStats:
    def __init__(self) -> None:
        self._counters: dict[str, float] = {}
        self._activity: list[dict[str, Any]] = []
        self._next_id = 1

    def _increment(self, key: str, amount: float) -> None:
        self._counters[key] = float(self._counters.get(key, 0.0)) + float(amount)

    def record_translation(
        self,
        words: Any = 0,
        chars: Any = 0,
        segments: Any = 0,
        duration_ms: Any = 0.0,
        target_words: Any = 0,
        target_chars: Any = 0,
        style: str = "",
        engine: str = "",
        quality_status: str = "",
        history_id: int | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        counts = {
            "words": int(words or 0),
            "chars": int(chars or 0),
            "segments": int(segments or 0),
            "duration_ms": float(duration_ms or 0.0),
            "target_words": int(target_words or 0),
            "target_chars": int(target_chars or 0),
        }
        self._increment("translations", 1)
        for key, value in counts.items():
            self._increment(key, value)
        if style:
            self._increment(f"style:{style}", 1)
        if engine:
            self._increment(f"engine:{engine}", 1)
        if quality_status:
            self._increment(f"quality:{quality_status}", 1)
        now = _now()
        record = {
            "id": self._next_id,
            "kind": "translation",
            "message": f"Translated {counts['words']} word{'s' if counts['words'] != 1 else ''}",
            "detail": json.dumps(counts, ensure_ascii=False),
            "meta": {
                "style": style,
                "engine": engine,
                "quality_status": quality_status,
                "history_id": history_id,
            },
            "created_at": _iso(now),
            "created_ts": now.timestamp(),
        }
        self._next_id += 1
        self._activity.append(record)
        return copy.deepcopy(record)

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        rows = sorted(self._activity, key=lambda row: (row["created_ts"], row["id"]), reverse=True)
        return [copy.deepcopy(row) for row in rows[: max(0, int(limit))]]

    def summary(self) -> dict[str, Any]:
        raw = self._counters
        translations = int(raw.get("translations", 0))
        duration_ms = float(raw.get("duration_ms", 0.0))
        styles = {key[len("style:") :]: int(value) for key, value in raw.items() if key.startswith("style:")}
        engines = {key[len("engine:") :]: int(value) for key, value in raw.items() if key.startswith("engine:")}
        quality = {"acceptable": 0, "needs_review": 0, "not_acceptable": 0}
        for key, value in raw.items():
            if key.startswith("quality:"):
                quality[key[len("quality:") :]] = int(value)
        recent = self.recent(limit=1)
        return {
            "translations": translations,
            "words": int(raw.get("words", 0)),
            "chars": int(raw.get("chars", 0)),
            "segments": int(raw.get("segments", 0)),
            "duration_ms": duration_ms,
            "duration_seconds": duration_ms / 1000.0,
            "avg_duration_ms": duration_ms / translations if translations else 0.0,
            "target_words": int(raw.get("target_words", 0)),
            "target_chars": int(raw.get("target_chars", 0)),
            "styles": styles,
            "engines": engines,
            "quality": quality,
            "activity_count": len(self._activity),
            "last_activity": recent[0] if recent else None,
            "recent": recent,
            "history_independent": True,
        }

    def reset(self) -> dict[str, int]:
        counters = len(self._counters)
        activity = len(self._activity)
        self._counters = {}
        self._activity = []
        return {"counters": counters, "activity": activity}


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
class DemoTelegram:
    def __init__(self, store: DemoStore) -> None:
        self._store = store
        self._configured = False
        self._reporter_running = False
        self._last_error = ""
        self.test_ok = True
        self.token = ""  # never exposed through status()

    def status(self) -> dict[str, Any]:
        return {
            "configured": self._configured,
            "token_valid": self._configured,
            "token_permissions_ok": self._configured,
            "proxy": "socks5h://127.0.0.1:10808",
            "proxy_scheme": "socks5h",
            "proxy_valid": True,
            "owner_id": get_setting(self._store.all(), "telegram.owner_id", 0),
            "group_id": get_setting(self._store.all(), "telegram.group_id", 0),
            "reporter_running": self._reporter_running,
            "queue": {"pending": 0, "failed": 0},
            "settings": {
                "enabled": bool(get_setting(self._store.all(), "telegram.enabled", False)),
                "tested": bool(get_setting(self._store.all(), "telegram.tested", False)),
            },
            "last_error": self._last_error,
        }

    def configure_token(self, token: str) -> dict[str, Any]:
        clean = str(token or "").strip()
        if not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", clean):
            raise ValueError("That does not look like a Telegram bot token.")
        self.token = clean
        self._configured = True
        self._store.update({"telegram.tested": False})
        return {"ok": True, "permissions_ok": True}

    def test_connection(self) -> dict[str, Any]:
        if not self._configured:
            return {"ok": False, "error": "Telegram bot token is not configured.", "message_id": None}
        if not self.test_ok:
            return {"ok": False, "error": "Demo connection test failed (simulated).", "message_id": None}
        self._store.update({"telegram.tested": True})
        return {
            "ok": True,
            "message_id": 1,
            "error": "",
            "bot_username": "fex_demo_bot",
            "stage": "done",
            "proxy": "socks5h://127.0.0.1:10808",
        }

    def start_reporter(self) -> bool:
        self._reporter_running = True
        return True

    def stop_reporter(self) -> bool:
        self._reporter_running = False
        return True

    def reporter_running(self) -> bool:
        return self._reporter_running


# ---------------------------------------------------------------------------
# Demo service
# ---------------------------------------------------------------------------
class _DemoEngineManager:
    def __init__(self, engine: EngineStatus) -> None:
        self._engine = engine

    def status(self) -> EngineStatus:
        return self._engine

    def list_engines(self) -> list[EngineInfo]:
        return [
            EngineInfo(
                name="localtranslate",
                display_name="LocalTranslate",
                description="Offline English→Persian neural MT via the installed LocalTranslate CLI (demo).",
                kind="neural_mt",
                available=True,
                model_size_bytes=self._engine.model_size_bytes,
                offline=True,
            )
        ]


class DemoService:
    """Duck-typed stand-in for :class:`fex.app.service.FexService`."""

    def __init__(self, *, populate: bool = True, translate_delay: float = 0.0) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fex-gui-demo-")
        self.paths = AppPaths.for_root(Path(self._tmp.name)).ensure()
        self.settings = DemoStore()
        self._last_settings = self.settings.all()
        self.glossary = DemoGlossary()
        self.history = DemoHistory(self.settings)
        self.stats = DemoStats()
        self.telegram = DemoTelegram(self.settings)
        self._cache = TranslationCache(max_entries=256)
        self.translate_delay = max(0.0, float(translate_delay))
        self.translate_calls: list[dict[str, Any]] = []
        self._engine = EngineStatus(
            name="localtranslate",
            display_name="LocalTranslate",
            available=True,
            ready=True,
            model_loaded=False,
            model_name="Firefox Translations en→fa (intgemm alphas)",
            model_size_bytes=21_600_000,
            backend="flatpak CLI",
            version="0.6.0",
            state="ready",
            kind="neural_mt",
            license="MPL-2.0",
            offline=True,
            detail="Demo service: the model is not actually loaded.",
        )
        self.engine_manager = _DemoEngineManager(self._engine)
        self.pipeline = None
        self._closed = False
        if populate:
            self._populate()

    # ------------------------------------------------------------- population
    def _populate(self) -> None:
        self.glossary.seed_defaults()
        samples = [
            (
                "Welcome to the guild, traveler. Your first quest begins at dawn, and the old "
                "blacksmith has a new sword waiting for you.",
                DEMO_TRANSLATIONS[
                    "Welcome to the guild, traveler. Your first quest begins at dawn, and the old "
                    "blacksmith has a new sword waiting for you."
                ],
                "natural",
                96.0,
                "acceptable",
                842.0,
                27,
                128,
                2,
                -6,
            ),
            (
                "The quick brown fox jumps over the lazy dog.",
                DEMO_TRANSLATIONS["The quick brown fox jumps over the lazy dog."],
                "natural",
                100.0,
                "acceptable",
                412.0,
                9,
                44,
                1,
                -24,
            ),
            (
                "The server will restart at 23:00 and all players must leave the match.",
                DEMO_TRANSLATIONS[
                    "The server will restart at 23:00 and all players must leave the match."
                ],
                "conversational",
                91.0,
                "acceptable",
                655.0,
                13,
                69,
                1,
                -73,
            ),
            (
                "Press the button to continue.",
                "برای ادامه دکمه را فشار دهید.",
                "formal",
                84.0,
                "acceptable",
                308.0,
                6,
                27,
                1,
                -2 * 60,
            ),
            (
                "Boss fight incoming!",
                "نبرد با غول نزدیک است!",
                "conversational",
                78.0,
                "needs_review",
                1204.0,
                4,
                20,
                1,
                -7 * 60,
            ),
        ]
        base = _now()
        for index, sample in enumerate(samples):
            source, translation, style, score, status, duration, words, chars, segments, minutes = sample
            history_id = self.history.add(
                source_text=source,
                translation=translation,
                style=style,
                engine="localtranslate",
                quality_score=score,
                quality_status=status,
                duration_ms=duration,
                word_count=words,
                char_count=chars,
                segment_count=segments,
                created_at=_iso(base + timedelta(minutes=minutes)),
                created_ts=(base + timedelta(minutes=minutes)).timestamp(),
            )
            self.stats.record_translation(
                words=words,
                chars=chars,
                segments=segments,
                duration_ms=duration,
                target_words=max(1, words - 2),
                target_chars=max(1, chars - 10),
                style=style,
                engine="localtranslate",
                quality_status=status,
                history_id=history_id,
            )
        # Cumulative counters make the dashboard representative for screenshots.
        # These are *demo fixtures*, not measured product/benchmark numbers.
        for key, value in {
            "translations": 128,
            "words": 18420,
            "chars": 104338,
            "segments": 1907,
            "duration_ms": 1_762_430.0,
            "target_words": 17480,
            "target_chars": 98120,
            "style:natural": 78,
            "style:conversational": 38,
            "style:formal": 12,
            "engine:localtranslate": 128,
            "quality:acceptable": 113,
            "quality:needs_review": 15,
        }.items():
            self.stats._counters[key] = float(value)
        # Seed the real in-memory LRU so cache hit/miss stats are non-zero for
        # the demo (the cache itself is the production implementation).
        for sample_text in ("Hello world.", "Good morning.", "The quick brown fox jumps over the lazy dog."):
            key = self._cache.make_key(sample_text, engine="localtranslate", threads=2, salt="natural")
            self._cache.put(key, DEMO_TRANSLATIONS[sample_text])
            self._cache.get(key)

    # ---------------------------------------------------------------- helpers
    def cache_stats(self) -> dict[str, Any]:
        return self._cache.stats_dict()

    def engine_status(self) -> EngineStatus:
        return self._engine

    def status(self) -> ServiceStatus:
        return ServiceStatus(
            app=APP_NAME,
            version="1.0.0",
            engine=self._engine,
            engines=self.engine_manager.list_engines(),
            model_loaded=self._engine.model_loaded,
            model_name=self._engine.model_name,
            model_size_bytes=self._engine.model_size_bytes,
            history_count=self.history.count(),
            glossary_count=self.glossary.count(),
            cache=self.cache_stats(),
            offline=True,
            telegram=self.telegram.status(),
            database={"path": str(self.paths.db_path), "size_bytes": 0},
        )

    def metrics(self, recent_limit: int = 8) -> dict[str, Any]:
        data = collect_metrics(self, recent_limit=recent_limit)
        data["service"] = {
            "name": APP_NAME,
            "version": "1.0.0",
            "settings_loaded": True,
            "paths": {"data": str(self.paths.data_dir), "config": str(self.paths.config_dir)},
        }
        return data

    def update_settings(self, changes: Mapping[str, Any]) -> dict[str, Any]:
        self.settings.update(changes)
        self._last_settings = self.settings.all()
        self.history.enforce_retention()
        return self._last_settings

    def apply_history_retention(self) -> int:
        return self.history.enforce_retention()

    def clear_application_data(self, *, keep_settings: bool = False) -> dict[str, Any]:
        removed = {
            "history": self.history.clear(),
            "glossary": self.glossary.clear(),
            "activity": self.stats.reset().get("activity", 0),
        }
        self._cache.clear()
        if not keep_settings:
            self.settings.reset()
        return removed

    # -------------------------------------------------------------- translate
    @staticmethod
    def _emit(progress: Any, stage: str, current: int, total: int, message: str, done: bool = False) -> None:
        if progress is None:
            return
        try:
            progress(
                ProgressEvent(
                    stage=stage,
                    current=current,
                    total=total,
                    message=message,
                    done=done,
                )
            )
        except Exception:
            pass

    def _delay_step(self) -> None:
        if self.translate_delay > 0:
            time.sleep(self.translate_delay / 5.0)

    def translate(
        self,
        text: str,
        *,
        style: str | None = None,
        options: Any = None,
        progress: Any = None,
        save_history: bool = True,
        use_cache: bool = True,
    ) -> TranslationResult:
        if not isinstance(text, str):
            text = str(text or "")
        if not text.strip():
            raise ValidationError("Enter English text to translate.")
        if "\x00" in text:
            raise ValidationError("Input contains a NUL character.")
        style_value = normalize_style(style or get_setting(self._last_settings, "translation.default_style", "natural"))
        self.translate_calls.append({"text": text, "style": style_value})
        started = time.perf_counter()
        self._emit(progress, "prepare", 1, 5, "Preparing text")
        self._delay_step()
        self._emit(progress, "segment", 2, 5, "Splitting into segments")
        self._delay_step()
        cache_key = self._cache.make_key(text, engine="localtranslate", threads=2, salt=style_value)
        cached = self._cache.get(cache_key) if use_cache else None
        if cached is None:
            self._emit(progress, "engine", 3, 5, "Translating with LocalTranslate")
            self._delay_step()
            translation = DEMO_TRANSLATIONS.get(text.strip(), DEMO_FALLBACK_TRANSLATION)
            if use_cache:
                self._cache.put(cache_key, translation)
            cache_hit = False
        else:
            translation = cached
            cache_hit = True
        self._emit(progress, "rewrite", 4, 5, "Applying Persian style")
        self._delay_step()
        self._emit(progress, "quality", 5, 5, "Checking quality")
        self._delay_step()
        quality = self.check_quality(text, translation, style=style_value)
        style_analysis = self.analyze_style(translation)
        duration_ms = max(0.1, (time.perf_counter() - started) * 1000.0)
        counts = {
            "source_words": count_words(text),
            "source_chars": len(text),
            "target_words": count_words(translation),
            "target_chars": len(translation),
            "segments": max(1, len([line for line in text.splitlines() if line.strip()])),
            "protected": 0,
        }
        history_id = None
        if save_history and self.history._retention() != 0:
            history_id = self.history.add(
                source_text=text,
                translation=translation,
                style=style_value,
                engine="localtranslate",
                quality_score=float(quality.score),
                quality_status=quality.status,
                duration_ms=duration_ms,
                word_count=counts["source_words"],
                char_count=counts["source_chars"],
                segment_count=counts["segments"],
            )
        self.stats.record_translation(
            words=counts["source_words"],
            chars=counts["source_chars"],
            segments=counts["segments"],
            duration_ms=duration_ms,
            target_words=counts["target_words"],
            target_chars=counts["target_chars"],
            style=style_value,
            engine="localtranslate",
            quality_status=quality.status,
            history_id=history_id,
        )
        self._emit(progress, "done", 5, 5, "Translation complete", done=True)
        return TranslationResult(
            source=text,
            translation=translation,
            style=style_value,
            engine="localtranslate",
            engine_display_name="LocalTranslate",
            duration_ms=round(duration_ms, 2),
            timings_ms={"total_ms": round(duration_ms, 2)},
            counts=counts,
            style_analysis=style_analysis,
            quality=quality,
            segments=[
                SegmentResult(
                    index=i,
                    source=line,
                    translated=line,
                    kind="line",
                )
                for i, line in enumerate(text.splitlines())
                if line.strip()
            ],
            cache_hit=cache_hit,
            rewritten=False,
            warnings=[],
            options={"style": style_value, "engine": "localtranslate"},
            history_id=history_id,
        )

    # ----------------------------------------------------------- style/quality
    def analyze_style(self, text: str) -> StyleResult:
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("Paste some Persian text to analyse.")
        sentences = [part.strip() for part in _SENTENCE_SPLIT.split(text) if part.strip()]
        if not sentences:
            sentences = [text.strip()]
        total_words = max(1, count_words(text))

        def classify(sentence: str) -> tuple[str, dict[str, float], float]:
            lowered = sentence
            coll = sum(1 for marker in _COLLOQUIAL_MARKERS if marker in lowered)
            formal = sum(1 for marker in _FORMAL_MARKERS if marker in lowered)
            neutral = 1.0
            raw = {
                "conversational": float(coll) ** 1.15 + 0.15,
                "neutral": neutral * 1.4,
                "formal": float(formal) ** 1.15 + 0.15,
            }
            if coll == 0 and formal == 0:
                raw = {"conversational": 14.0, "neutral": 72.0, "formal": 14.0}
            elif coll and not formal:
                raw = {"conversational": 22.0 + coll * 18.0, "neutral": 16.0, "formal": 6.0}
            elif formal and not coll:
                raw = {"conversational": 5.0, "neutral": 18.0, "formal": 24.0 + formal * 18.0}
            percentages = _normalise_style_share(raw)
            label = max(percentages, key=lambda key: percentages[key])
            confidence = 0.52 + min(0.4, 0.14 * (coll + formal))
            return label, percentages, confidence

        per_sentence: list[tuple[str, dict[str, float], float]] = [classify(sentence) for sentence in sentences]
        totals = {"conversational": 0.0, "neutral": 0.0, "formal": 0.0}
        for sentence, (_label, percentages, _confidence) in zip(sentences, per_sentence):
            weight = max(1, count_words(sentence))
            for key in totals:
                totals[key] += percentages[key] * weight
        percentages = _normalise_style_share(totals)
        dominant = max(percentages, key=lambda key: percentages[key])
        marker_counts: dict[str, int] = {}
        for sentence in sentences:
            for marker in _COLLOQUIAL_MARKERS:
                if marker in sentence:
                    marker_counts[marker] = marker_counts.get(marker, 0) + 1
            for marker in _FORMAL_MARKERS:
                if marker in sentence:
                    marker_counts[marker] = marker_counts.get(marker, 0) + 1
        expressions = [
            DetectedExpression(
                text=marker,
                category="colloquialism" if marker in _COLLOQUIAL_MARKERS else "formality",
                style="conversational" if marker in _COLLOQUIAL_MARKERS else "formal",
                weight=round(min(1.0, 0.35 + 0.2 * count), 2),
                count=count,
            )
            for marker, count in sorted(marker_counts.items(), key=lambda item: (-item[1], item[0]))
        ]
        sentence_styles: list[SentenceStyle] = []
        for index, (sentence, (label, sentence_percentages, confidence)) in enumerate(
            zip(sentences, per_sentence)
        ):
            influence = round(count_words(sentence) / total_words, 3)
            sentence_styles.append(
                SentenceStyle(
                    index=index,
                    text=sentence,
                    label=label,
                    percentages=sentence_percentages,
                    confidence=round(confidence, 2),
                    influence=influence,
                )
            )
        max_share = max(percentages.values())
        min_share = min(percentages.values())
        confidence = round(min(0.98, 0.48 + (max_share - min_share) / 160.0), 2)
        return StyleResult(
            percentages=percentages,
            dominant=dominant,
            confidence=confidence,
            uncertain=confidence < 0.5,
            mixed=max_share < 55.0,
            detected_expressions=expressions,
            sentences=sentence_styles,
            method="demo-heuristic-v1",
            sample_size=len(sentences),
            notes=["Demo analyzer used by the GUI test harness; the real analyzer is fex.language.style."],
        )

    def check_quality(
        self,
        source: str,
        translation: str,
        *,
        style: str = "natural",
        protection: Any = None,
        options: Any = None,
    ) -> QualityResult:
        if not isinstance(translation, str) or not translation.strip():
            raise ValidationError("Paste a Persian translation to check.")
        accept = float(get_setting(self._last_settings, "quality.accept_threshold", 80.0))
        review = float(get_setting(self._last_settings, "quality.review_threshold", 60.0))
        issues: list[QualityIssue] = []
        checks: dict[str, bool] = {}

        def add_issue(code: str, severity: str, message: str, suggestion: str, penalty: float) -> None:
            issues.append(
                QualityIssue(
                    code=code,
                    severity=severity,
                    message=message,
                    suggestion=suggestion,
                    penalty=penalty,
                )
            )

        english_words = re.findall(r"\b[A-Za-z]{4,}\b", translation)
        checks["no_untranslated_english"] = len(english_words) <= 1
        if len(english_words) > 1:
            sample = ", ".join(dict.fromkeys(word.lower() for word in english_words[:5]))
            add_issue(
                "untranslated_english",
                "warning",
                f"Possible untranslated English in the Persian text: {sample}.",
                "Translate these words or mark them in the glossary as preserved terms.",
                14.0,
            )
        source_numbers = set(re.findall(r"\d+(?:[.,:]\d+)*", source or ""))
        translation_numbers = set(re.findall(r"\d+(?:[.,:]\d+)*", translation))
        missing_numbers = sorted(source_numbers - translation_numbers)
        checks["numbers_preserved"] = not missing_numbers
        if missing_numbers:
            add_issue(
                "missing_numbers",
                "warning",
                "Some numbers from the source are missing: " + "، ".join(missing_numbers[:6]) + ".",
                "Restore the original numbers at the matching positions.",
                10.0,
            )
        source_words = count_words(source or "")
        translation_words = count_words(translation)
        coverage_ok = not source_words or translation_words >= max(1, int(source_words * 0.35))
        checks["coverage"] = coverage_ok
        if not coverage_ok:
            add_issue(
                "coverage",
                "critical",
                "The translation is much shorter than the source.",
                "Check whether a sentence or paragraph was skipped.",
                24.0,
            )
        repeated = re.search(r"\b([\u0600-\u06FF]{3,})\s+\1\b", translation)
        checks["no_repeated_words"] = repeated is None
        if repeated:
            add_issue(
                "repeated_word",
                "info",
                f"Repeated word near “{repeated.group(1)}”.",
                "Review the sentence for a duplicated word.",
                3.0,
            )
        punctuation_source = set(re.findall(r"[.!?؟]", source or ""))
        punctuation_target = set(re.findall(r"[.!?؟]", translation))
        punctuation_ok = not punctuation_source or bool(punctuation_target)
        checks["punctuation"] = punctuation_ok
        if not punctuation_ok:
            add_issue(
                "punctuation",
                "info",
                "Sentence punctuation looks different from the source.",
                "Check that sentences end with suitable Persian punctuation.",
                4.0,
            )
        score = max(0.0, min(100.0, 100.0 - sum(issue.penalty for issue in issues)))
        if any(issue.severity == "critical" for issue in issues):
            score = min(score, accept - 1.0 if accept > 0 else 0.0)
        status = (
            "acceptable"
            if score >= accept
            else "needs_review"
            if score >= review
            else "not_acceptable"
        )
        summary = (
            "No measurable issues were found."
            if not issues
            else f"{len(issues)} measurable issue{'s' if len(issues) != 1 else ''} found; review the suggestions."
        )
        return QualityResult(
            score=round(score, 1),
            status=status,
            issues=issues,
            checks=checks,
            threshold_accept=accept,
            threshold_review=review,
            summary=summary,
            method="demo-heuristic-v1",
            metrics={
                "source_words": source_words,
                "translation_words": translation_words,
                "source_chars": len(source or ""),
                "translation_chars": len(translation),
            },
        )

    def add_style_example(self, text: str, label: str) -> dict[str, Any]:
        if label not in {"colloquial", "neutral", "formal"}:
            raise ValidationError("Label must be colloquial, neutral or formal.")
        if not text.strip():
            raise ValidationError("Example text is empty.")
        return {"example": {"text": text, "label": label}, "retrained": False, "evaluation": {}}

    def retrain_style(self) -> dict[str, Any]:
        return {"retrained": False, "error": "The demo service has no trainable analyzer."}

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._tmp.cleanup()
        except Exception:
            pass
