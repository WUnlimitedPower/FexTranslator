"""Thin, defensive adapters between the Qt pages and ``FexService``.

The GUI only ever talks to the service facade (or a test/demo double that
implements the same surface).  Keeping the probing and normalisation here
means the pages stay declarative and small, and a slightly different repository
API never crashes a page.
"""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from fex.core.contracts import (
    GlossaryEntry,
    QualityResult,
    ServiceStatus,
    StyleResult,
    TranslationResult,
    normalize_style,
)
from fex.core.settings_schema import (
    RETENTION_LABELS,
    RETENTION_OPTIONS,
    get_setting,
    merge_settings,
)
from fex.gui.formatting import (
    count_chars,
    count_words,
    fmt_duration,
    fmt_speed_from_stats,
    safe_float,
    safe_int,
)

_TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{20,}")


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def redact_token(value: Any) -> str:
    """Never let a bot-token-shaped string reach the UI or logs."""
    return _TOKEN_RE.sub("[redacted token]", str(value or ""))


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value) and not isinstance(value, type):
        try:
            return asdict(value)
        except Exception:
            pass
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            result = to_dict()
            if isinstance(result, Mapping):
                return dict(result)
        except Exception:
            pass
    for name in ("as_dict", "dict"):
        method = getattr(value, name, None)
        if callable(method):
            try:
                result = method()
                if isinstance(result, Mapping):
                    return dict(result)
            except Exception:
                pass
    try:
        return dict(vars(value))
    except Exception:
        return {}


def _signature(method: Any) -> tuple[list[str], bool]:
    """Parameter names (excluding self) and whether ``**kwargs`` is accepted."""
    try:
        signature = inspect.signature(method)
    except (TypeError, ValueError):
        return [], False
    names: list[str] = []
    var_kw = False
    for parameter in signature.parameters.values():
        if parameter.name == "self":
            continue
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            var_kw = True
        elif parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            names.append(parameter.name)
    return names, var_kw


def _call_with_fallbacks(callables: Sequence[Any]) -> Any:
    last: Exception | None = None
    for func in callables:
        try:
            return func()
        except TypeError as exc:  # signature mismatch — try the next shape
            last = exc
    if last is not None:
        raise last
    raise TypeError("No supported call shape")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def settings_snapshot(service: Any) -> dict[str, Any]:
    """The full, default-merged settings document for ``service``."""
    data: Any = None
    manager = getattr(service, "settings", None)
    for name in ("all", "as_dict", "snapshot", "to_dict"):
        method = getattr(manager, name, None)
        if callable(method):
            try:
                candidate = method()
                if isinstance(candidate, Mapping):
                    data = candidate
                    break
            except Exception:
                continue
    if data is None and isinstance(manager, Mapping):
        data = manager
    if data is None:
        try:
            candidate = manager.get()  # type: ignore[union-attr]
            if isinstance(candidate, Mapping):
                data = candidate
        except Exception:
            data = None
    if not isinstance(data, Mapping) or not data:
        fallback = getattr(service, "_last_settings", None)
        data = fallback if isinstance(fallback, Mapping) else {}
    try:
        return merge_settings(dict(data))
    except Exception:
        return dict(data)


def setting(service: Any, dotted: str, default: Any = None) -> Any:
    return get_setting(settings_snapshot(service), dotted, default)


def update_settings(service: Any, changes: Mapping[str, Any]) -> dict[str, Any]:
    """Persist one or more dotted/merged settings and return the new snapshot."""
    changes = dict(changes or {})
    if not changes:
        return settings_snapshot(service)
    updater = getattr(service, "update_settings", None)
    if callable(updater):
        updater(changes)
        return settings_snapshot(service)
    manager = getattr(service, "settings", None)
    if manager is not None:
        update = getattr(manager, "update", None)
        if callable(update):
            update(changes)
            return settings_snapshot(service)
        setter = getattr(manager, "set", None)
        if callable(setter):
            for key, value in changes.items():
                setter(key, value)
            return settings_snapshot(service)
    raise RuntimeError("Settings are not available.")


def update_setting(service: Any, dotted: str, value: Any) -> dict[str, Any]:
    return update_settings(service, {dotted: value})


def reset_settings(service: Any, section: str | None = None) -> dict[str, Any]:
    manager = getattr(service, "settings", None)
    reset = getattr(manager, "reset", None)
    if callable(reset):
        try:
            if section is None:
                reset()
            else:
                reset(section)
        except TypeError:
            reset()
    else:
        raise RuntimeError("Settings could not be reset.")
    # Keep the service's cached copy and pipeline in sync where supported.
    refresher = getattr(service, "_on_settings_changed", None)
    if callable(refresher):
        try:
            refresher()
        except Exception:
            pass
    return settings_snapshot(service)


# ---------------------------------------------------------------------------
# Status / metrics
# ---------------------------------------------------------------------------
def service_status(service: Any) -> ServiceStatus | None:
    status = getattr(service, "status", None)
    if not callable(status):
        return None
    try:
        value = status()
    except Exception:
        return None
    return value if isinstance(value, ServiceStatus) else None


def engine_dict(service: Any) -> dict[str, Any]:
    """Normalised active-engine information; missing fields stay missing."""
    status = service_status(service)
    if status is not None:
        engine = status.engine
        data = _as_dict(engine)
        if data:
            data.setdefault("model_loaded", bool(getattr(status, "model_loaded", False)))
            data.setdefault("model_name", getattr(status, "model_name", "") or "")
            data.setdefault("model_size_bytes", int(getattr(status, "model_size_bytes", 0) or 0))
            return data
    try:
        manager = getattr(service, "engine_manager", None)
        if manager is not None:
            return _as_dict(manager.status())
    except Exception:
        pass
    engine_getter = getattr(service, "engine_status", None)
    if callable(engine_getter):
        try:
            return _as_dict(engine_getter())
        except Exception:
            pass
    return {}


def telegram_status(service: Any) -> dict[str, Any]:
    """Telegram status without any token-shaped values."""
    telegram = getattr(service, "telegram", None)
    if telegram is None:
        return {"available": False}
    try:
        data = _as_dict(telegram.status())
    except Exception:
        data = {}
    if not data:
        status = service_status(service)
        data = dict(getattr(status, "telegram", {}) or {}) if status is not None else {}
    data = dict(data or {})
    data["available"] = True
    for key in ("token", "token_masked", "token_value", "secret"):
        data.pop(key, None)
    return data


def metrics_snapshot(service: Any, recent_limit: int = 8) -> dict[str, Any]:
    """Real metrics from the service, or a collection failure marker."""
    metrics_method = getattr(service, "metrics", None)
    if callable(metrics_method):
        try:
            data = metrics_method(recent_limit=recent_limit)
        except TypeError:
            try:
                data = metrics_method()
            except Exception as exc:
                return {"_error": str(exc)}
        except Exception as exc:
            return {"_error": str(exc)}
        if isinstance(data, Mapping):
            return dict(data)
    try:
        from fex.monitoring.metrics import collect_metrics

        data = collect_metrics(service, recent_limit=recent_limit)
        if isinstance(data, Mapping):
            return dict(data)
    except Exception as exc:
        return {"_error": str(exc)}
    return {"_error": "Metrics are not available."}


# ---------------------------------------------------------------------------
# Translation / style / quality
# ---------------------------------------------------------------------------
def translate_text(
    service: Any,
    text: str,
    *,
    style: str = "natural",
    progress: Any = None,
) -> TranslationResult:
    return service.translate(text, style=normalize_style(style), progress=progress)


def analyze_style_text(service: Any, text: str) -> StyleResult:
    return service.analyze_style(text)


def check_quality_text(
    service: Any,
    source: str,
    translation: str,
    *,
    style: str = "natural",
) -> QualityResult:
    return service.check_quality(source, translation, style=normalize_style(style))


def translation_text(result: Any) -> str:
    if result is None:
        return ""
    value = getattr(result, "translation", None)
    if value is None:
        value = getattr(result, "text", "")
    return str(value or "")


def translation_quality(result: Any) -> Any:
    return getattr(result, "quality", None)


def result_counts(result: Any) -> dict[str, int]:
    counts = _as_dict(getattr(result, "counts", None))
    source = str(getattr(result, "source", "") or "")
    target = translation_text(result)
    return {
        "source_words": safe_int(counts.get("source_words"), count_words(source)),
        "source_chars": safe_int(counts.get("source_chars"), count_chars(source)),
        "target_words": safe_int(counts.get("target_words"), count_words(target)),
        "target_chars": safe_int(counts.get("target_chars"), count_chars(target)),
        "segments": safe_int(counts.get("segments"), 0),
    }


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------
def normalize_history(raw: Any) -> dict[str, Any]:
    """Map a storage row / dict / dataclass to the fields the History page uses."""
    data = _as_dict(raw)
    if not data:
        return {}
    source = data.get("source_text")
    if source is None:
        source = data.get("source", "")
    translation = data.get("translation")
    if translation is None:
        translation = data.get("target", "")
    quality = data.get("quality")
    quality_score = data.get("quality_score")
    if quality_score is None and isinstance(quality, Mapping):
        quality_score = quality.get("score")
    return {
        "id": data.get("id", data.get("history_id")),
        "source": str(source or ""),
        "translation": str(translation or ""),
        "style": str(data.get("style") or "natural"),
        "engine": str(data.get("engine") or ""),
        "source_lang": str(data.get("source_lang") or "en"),
        "target_lang": str(data.get("target_lang") or "fa"),
        "quality_score": quality_score,
        "quality_status": str(data.get("quality_status") or ""),
        "duration_ms": safe_float(data.get("duration_ms"), 0.0),
        "word_count": safe_int(data.get("word_count"), 0),
        "char_count": safe_int(data.get("char_count"), 0),
        "segment_count": safe_int(data.get("segment_count"), 0),
        "created_at": data.get("created_at") or data.get("created") or "",
        "created_ts": data.get("created_ts"),
        "rewritten": bool(data.get("rewritten", False)),
    }


def _history_repo(service: Any) -> Any:
    return getattr(service, "history", None)


def history_entries(service: Any, *, query: str = "", limit: int | None = 500) -> list[dict[str, Any]]:
    repo = _history_repo(service)
    if repo is None:
        return []
    raw: Any = []
    lister = getattr(repo, "list", None)
    if callable(lister):
        query_text = str(query or "").strip()

        def call_list() -> Any:
            names, _ = _signature(lister)
            kwargs: dict[str, Any] = {}
            if "limit" in names:
                kwargs["limit"] = limit
            if "search" in names and query_text:
                kwargs["search"] = query_text
            elif "query" in names and query_text:
                kwargs["query"] = query_text
            return lister(**kwargs)

        try:
            raw = call_list()
        except TypeError:
            try:
                raw = lister()
            except Exception:
                raw = []
        except Exception:
            raw = []
    elif callable(getattr(repo, "recent", None)):
        try:
            raw = repo.recent(limit=limit or 200)
        except Exception:
            raw = []
    if not isinstance(raw, (list, tuple)):
        raw = []
    entries = [normalize_history(item) for item in raw]
    entries = [entry for entry in entries if entry]
    return entries


def history_count(service: Any) -> int:
    repo = _history_repo(service)
    if repo is None:
        return 0
    counter = getattr(repo, "count", None)
    if callable(counter):
        try:
            return int(counter())
        except Exception:
            pass
    return len(history_entries(service, limit=None))


def history_delete(service: Any, entry_id: Any) -> bool:
    repo = _history_repo(service)
    if repo is None:
        raise RuntimeError("History is not available.")
    for name in ("delete", "remove", "delete_entry"):
        method = getattr(repo, name, None)
        if callable(method):
            try:
                return bool(method(entry_id))
            except Exception:
                continue
    raise RuntimeError("History entries cannot be deleted.")


def history_clear(service: Any) -> int:
    repo = _history_repo(service)
    if repo is None:
        raise RuntimeError("History is not available.")
    for name in ("clear", "clear_all"):
        method = getattr(repo, name, None)
        if callable(method):
            try:
                return int(method() or 0)
            except Exception:
                continue
    raise RuntimeError("History cannot be cleared.")


def history_retention(service: Any) -> int:
    value = setting(service, "history.retention", 10)
    number = safe_int(value, 10)
    return number if number in RETENTION_OPTIONS else 10


def retention_label(value: int) -> str:
    return RETENTION_LABELS.get(int(value), f"{value} records")


def set_history_retention(service: Any, value: int) -> int:
    """Persist retention and force immediate enforcement; return removed count."""
    value = int(value)
    before = history_count(service)
    update_setting(service, "history.retention", value)
    remover = getattr(service, "apply_history_retention", None)
    removed = 0
    if callable(remover):
        try:
            removed = int(remover() or 0)
        except Exception:
            removed = 0
    if not removed:
        repo = _history_repo(service)
        enforce = getattr(repo, "enforce_retention", None)
        if callable(enforce):
            try:
                removed = int(enforce(value) or 0)
            except Exception:
                removed = 0
    if not removed:
        removed = max(0, before - history_count(service))
    return removed


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------
def normalize_entry(raw: Any) -> GlossaryEntry | None:
    if raw is None:
        return None
    if isinstance(raw, GlossaryEntry):
        return raw
    data = _as_dict(raw)
    if not data or "source" not in data:
        return None
    try:
        return GlossaryEntry.from_mapping(data)
    except Exception:
        return None


def _glossary_repo(service: Any) -> Any:
    return getattr(service, "glossary", None)


def glossary_entries(service: Any, *, query: str = "") -> list[GlossaryEntry]:
    repo = _glossary_repo(service)
    if repo is None:
        return []
    text = str(query or "").strip()
    lister = getattr(repo, "list", None)
    raw: Any = []
    if callable(lister):
        try:
            names, _ = _signature(lister)
            if text and "query" in names:
                raw = lister(query=text)
            else:
                raw = lister()
        except TypeError:
            raw = lister()  # type: ignore[misc]
        except Exception:
            raw = []
    elif callable(getattr(repo, "search", None)):
        raw = repo.search(text) if text else repo.list()
    if not isinstance(raw, (list, tuple)):
        raw = []
    entries = [entry for entry in (normalize_entry(item) for item in raw) if entry is not None]
    if text:
        needle = text.casefold()
        entries = [
            entry
            for entry in entries
            if needle
            in " ".join(
                (entry.source, entry.target, entry.category, entry.notes)
            ).casefold()
        ]
    return entries


def glossary_count(service: Any) -> int:
    repo = _glossary_repo(service)
    if repo is None:
        return 0
    counter = getattr(repo, "count", None)
    if callable(counter):
        try:
            return int(counter())
        except Exception:
            pass
    return len(glossary_entries(service))


def glossary_add(service: Any, entry: GlossaryEntry) -> Any:
    repo = _glossary_repo(service)
    if repo is None:
        raise RuntimeError("The terminology repository is not available.")
    adder = getattr(repo, "add", None)
    if not callable(adder):
        upsert = getattr(repo, "upsert", None)
        if not callable(upsert):
            raise RuntimeError("New glossary terms cannot be saved.")
        return upsert(entry)
    names, var_kw = _signature(adder)
    payload = entry.to_dict()
    if "entry" in names or "item" in names:
        key = "entry" if "entry" in names else "item"
        return adder(**{key: entry})
    if "source" in names:
        fields = {
            key: value
            for key, value in payload.items()
            if key != "id" and (key in names or var_kw)
        }
        return adder(**fields)
    return adder(entry)


def glossary_update(service: Any, entry: GlossaryEntry) -> Any:
    repo = _glossary_repo(service)
    if repo is None:
        raise RuntimeError("The terminology repository is not available.")
    if entry.id is None:
        return glossary_add(service, entry)

    def try_update() -> Any:
        method = getattr(repo, "update", None)
        if not callable(method):
            raise AttributeError
        names, var_kw = _signature(method)
        payload = entry.to_dict()
        fields = {
            key: value
            for key, value in payload.items()
            if key != "id" and (key in names or var_kw)
        }
        if "entry_id" in names or "id" in names:
            id_name = "entry_id" if "entry_id" in names else "id"
            return method(**{id_name: entry.id, **fields})
        if "entry" in names:
            return method(entry=entry)
        return method(entry.id, fields)

    def try_upsert() -> Any:
        method = getattr(repo, "upsert", None)
        if not callable(method):
            raise AttributeError
        names, var_kw = _signature(method)
        if "entry" in names or "item" in names:
            key = "entry" if "entry" in names else "item"
            return method(**{key: entry})
        return method(entry)

    def try_add() -> Any:
        return glossary_add(service, entry)

    return _call_with_fallbacks([try_update, try_upsert, try_add])


def glossary_delete(service: Any, entry_id: Any) -> bool:
    repo = _glossary_repo(service)
    if repo is None:
        raise RuntimeError("The terminology repository is not available.")
    for name in ("delete", "remove", "delete_entry"):
        method = getattr(repo, name, None)
        if callable(method):
            try:
                return bool(method(entry_id))
            except Exception:
                continue
    raise RuntimeError("Glossary terms cannot be deleted.")


def glossary_export(service: Any, path: str | Path, fmt: str) -> int:
    """Export glossary entries to JSON or CSV; returns exported count."""
    repo = _glossary_repo(service)
    if repo is None:
        raise RuntimeError("The terminology repository is not available.")
    fmt = str(fmt or "").lower().lstrip(".")
    if fmt not in {"json", "csv"}:
        raise ValueError("Unsupported glossary export format.")
    method = getattr(repo, f"export_{fmt}", None)
    if callable(method):
        result = method(path)
        if fmt == "json":
            return len(result) if isinstance(result, (list, tuple)) else glossary_count(service)
        return glossary_count(service)
    # Fallback: write the entries ourselves using the repository's list().
    entries = glossary_entries(service)
    target = Path(path)
    if fmt == "json":
        records = [
            {
                "source": entry.source,
                "target": entry.target,
                "preserve": entry.preserve,
                "case_sensitive": entry.case_sensitive,
                "category": entry.category,
                "notes": entry.notes,
                "enabled": entry.enabled,
            }
            for entry in entries
        ]
        target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        import csv

        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "source",
                    "target",
                    "preserve",
                    "case_sensitive",
                    "category",
                    "notes",
                    "enabled",
                ],
                lineterminator="\n",
            )
            writer.writeheader()
            for entry in entries:
                writer.writerow(
                    {
                        "source": entry.source,
                        "target": entry.target,
                        "preserve": str(entry.preserve).lower(),
                        "case_sensitive": str(entry.case_sensitive).lower(),
                        "category": entry.category,
                        "notes": entry.notes,
                        "enabled": str(entry.enabled).lower(),
                    }
                )
    return len(entries)


def glossary_import(service: Any, path: str | Path, fmt: str) -> dict[str, int]:
    """Import JSON/CSV; returns counts (imported/created/updated/skipped)."""
    repo = _glossary_repo(service)
    if repo is None:
        raise RuntimeError("The terminology repository is not available.")
    fmt = str(fmt or "").lower().lstrip(".")
    if fmt not in {"json", "csv"}:
        raise ValueError("Unsupported glossary import format.")
    method = getattr(repo, f"import_{fmt}", None)
    if not callable(method):
        raise RuntimeError(f"Glossary {fmt.upper()} import is not supported.")
    result = method(str(path))
    if isinstance(result, Mapping):
        return {
            "imported": safe_int(result.get("imported", result.get("total", 0))),
            "created": safe_int(result.get("created", 0)),
            "updated": safe_int(result.get("updated", 0)),
            "skipped": safe_int(result.get("skipped", 0)),
            "removed": safe_int(result.get("removed", 0)),
        }
    return {"imported": safe_int(result, 0), "created": 0, "updated": 0, "skipped": 0, "removed": 0}


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------
def _parse_detail(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, Mapping):
                return dict(parsed)
        except ValueError:
            return {}
    return {}


def normalize_activity(raw: Any) -> dict[str, Any]:
    data = _as_dict(raw)
    if not data:
        return {}
    detail = _parse_detail(data.get("detail"))
    meta = data.get("meta")
    if isinstance(meta, str):
        meta = _parse_detail(meta)
    if not isinstance(meta, Mapping):
        meta = {}
    words = detail.get("words")
    if words is None:
        match = re.search(r"Translated\s+([\d,]+)\s+word", str(data.get("message") or ""))
        if match:
            words = match.group(1).replace(",", "")
    return {
        "id": data.get("id"),
        "kind": str(data.get("kind") or ""),
        "message": str(data.get("message") or ""),
        "detail": detail,
        "meta": dict(meta),
        "words": safe_int(words) if words is not None else None,
        "chars": safe_int(detail.get("chars")) if detail.get("chars") is not None else None,
        "segments": safe_int(detail.get("segments")) if detail.get("segments") is not None else None,
        "style": str(meta.get("style") or detail.get("style") or ""),
        "quality_status": str(
            meta.get("quality_status") or detail.get("quality_status") or ""
        ),
        "created_at": data.get("created_at") or "",
        "created_ts": data.get("created_ts"),
    }


def extract_stats(summary: Any) -> dict[str, Any]:
    data = _as_dict(summary)
    translations = safe_int(
        data.get("translations", data.get("total_translations", data.get("count", 0)))
    )
    words = safe_int(data.get("words", data.get("total_words", data.get("word_count", 0))))
    chars = safe_int(data.get("chars", data.get("total_chars", data.get("char_count", 0))))
    segments = safe_int(data.get("segments", data.get("total_segments", 0)))
    duration_ms = safe_float(
        data.get(
            "duration_ms",
            data.get("total_duration_ms", data.get("duration", data.get("total_duration", 0.0))),
        ),
        0.0,
    )
    if duration_ms == 0.0 and data.get("duration_seconds") is not None:
        duration_ms = safe_float(data.get("duration_seconds"), 0.0) * 1000.0
    avg_duration_ms = safe_float(data.get("avg_duration_ms"), 0.0)
    if not avg_duration_ms and translations > 0:
        avg_duration_ms = duration_ms / translations
    speed_text = fmt_speed_from_stats(data)
    return {
        "translations": translations,
        "words": words,
        "chars": chars,
        "segments": segments,
        "duration_ms": duration_ms,
        "avg_duration_ms": avg_duration_ms,
        "speed_text": speed_text,
        "styles": data.get("styles") if isinstance(data.get("styles"), Mapping) else {},
        "engines": data.get("engines") if isinstance(data.get("engines"), Mapping) else {},
        "quality": data.get("quality") if isinstance(data.get("quality"), Mapping) else {},
        "has_data": bool(translations or words or chars or segments or duration_ms),
    }


def extract_system(metrics: Mapping[str, Any]) -> dict[str, Any]:
    system = metrics.get("system") if isinstance(metrics, Mapping) else None
    process = metrics.get("process") if isinstance(metrics, Mapping) else None
    system = system if isinstance(system, Mapping) else {}
    process = process if isinstance(process, Mapping) else {}
    return {
        "system_available": bool(system.get("available")),
        "cpu_percent": system.get("cpu_percent"),
        "cpu_count": system.get("cpu_count"),
        "ram_total_bytes": system.get("ram_total_bytes"),
        "ram_used_bytes": system.get("ram_used_bytes"),
        "ram_available_bytes": system.get("ram_available_bytes"),
        "ram_percent": system.get("ram_percent"),
        "loadavg": system.get("loadavg") or [],
        "process_available": bool(process.get("available")),
        "process_rss_bytes": process.get("rss_bytes"),
        "process_rss_mb": process.get("rss_mb"),
        "process_cpu_percent": process.get("cpu_percent"),
        "process_threads": process.get("threads"),
        "process_pid": process.get("pid"),
    }


def extract_model(metrics: Mapping[str, Any], engine: Mapping[str, Any] | None = None) -> dict[str, Any]:
    data = _as_dict(metrics.get("engine")) if isinstance(metrics, Mapping) else {}
    if not data and engine:
        data = dict(engine)
    return {
        "name": data.get("name") or "",
        "display_name": data.get("display_name") or data.get("name") or "",
        "available": data.get("available"),
        "ready": data.get("ready"),
        "state": data.get("state") or "",
        "model_name": data.get("model_name") or "",
        "model_size_bytes": data.get("model_size_bytes"),
        "backend": data.get("backend") or "",
        "version": data.get("version") or "",
        "error": data.get("error") or "",
        "detail": data.get("detail") or "",
    }


def extract_cache(metrics: Mapping[str, Any]) -> dict[str, Any]:
    cache = metrics.get("cache") if isinstance(metrics, Mapping) else None
    cache = cache if isinstance(cache, Mapping) else {}
    hits = cache.get("hits")
    misses = cache.get("misses")
    hit_rate = cache.get("hit_rate")
    if hit_rate is None and hits is not None and misses is not None and (hits + misses) > 0:
        hit_rate = hits / (hits + misses)
    return {
        "hits": hits,
        "misses": misses,
        "entries": cache.get("entries"),
        "max_entries": cache.get("max_entries"),
        "evictions": cache.get("evictions"),
        "hit_rate": hit_rate,
    }


def extract_recent(metrics: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = metrics.get("recent_activity") if isinstance(metrics, Mapping) else None
    if not isinstance(raw, (list, tuple)):
        return []
    return [item for item in (normalize_activity(entry) for entry in raw) if item]


# ---------------------------------------------------------------------------
# Telegram actions
# ---------------------------------------------------------------------------
def telegram_available(service: Any) -> bool:
    return getattr(service, "telegram", None) is not None


def telegram_save_token(service: Any, token: str) -> dict[str, Any]:
    telegram = getattr(service, "telegram", None)
    if telegram is None:
        raise RuntimeError("Telegram integration is not available.")
    clean = str(token or "").strip()
    if not clean:
        raise ValueError("Enter a bot token first.")
    configure = getattr(telegram, "configure_token", None)
    if not callable(configure):
        raise RuntimeError("This build cannot save a Telegram token.")
    result = _as_dict(configure(clean))
    # Never return anything token-shaped, even if a backend echoes it.
    safe: dict[str, Any] = {}
    for key, value in result.items():
        if any(part in key.lower() for part in ("token", "secret")) and not isinstance(value, bool):
            continue
        safe[key] = value
    return safe


def telegram_test(service: Any) -> dict[str, Any]:
    telegram = getattr(service, "telegram", None)
    if telegram is None:
        raise RuntimeError("Telegram integration is not available.")
    tester = getattr(telegram, "test_connection", None)
    if not callable(tester):
        raise RuntimeError("This build cannot test the Telegram connection.")
    result = _as_dict(tester())
    error = redact_token(result.get("error", ""))
    return {
        "ok": bool(result.get("ok")),
        "error": error,
        "message_id": result.get("message_id"),
        "bot_username": result.get("bot_username", ""),
        "stage": result.get("stage", ""),
        "proxy": result.get("proxy", ""),
    }


def telegram_set_enabled(service: Any, enabled: bool) -> str:
    """Persist the enable switch and start/stop the reporter when possible."""
    enabled = bool(enabled)
    update_setting(service, "telegram.enabled", enabled)
    telegram = getattr(service, "telegram", None)
    note = ""
    if telegram is None:
        return "Saved, but Telegram integration is not available in this build."
    status = telegram_status(service)
    configured = bool(status.get("configured"))
    if enabled:
        if not configured:
            return "Enabled, but no bot token is saved yet."
        starter = getattr(telegram, "start_reporter", None)
        if callable(starter):
            try:
                started = bool(starter())
                note = "Reporter started." if started else "Reporter could not be started."
            except Exception as exc:
                note = f"Reporter could not be started: {redact_token(exc)}"
    else:
        stopper = getattr(telegram, "stop_reporter", None)
        if callable(stopper):
            try:
                stopper()
                note = "Reporter stopped."
            except Exception:
                note = ""
    return note


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
PLAIN_TEXT_EXTENSIONS: tuple[str, ...] = (".txt", ".text", ".md", ".markdown")


def documents_api() -> Any | None:
    """Return ``fex.documents.api`` when Agent 7's package is importable."""
    try:
        import importlib

        return importlib.import_module("fex.documents.api")
    except Exception:
        return None


def supported_document_extensions() -> list[str]:
    api = documents_api()
    extensions = getattr(api, "SUPPORTED_EXTENSIONS", None) if api is not None else None
    if extensions is None:
        return [suffix.lstrip(".") for suffix in PLAIN_TEXT_EXTENSIONS]
    try:
        return [
            str(ext).lower().lstrip(".")
            for ext in extensions
        ]
    except Exception:
        return [suffix.lstrip(".") for suffix in PLAIN_TEXT_EXTENSIONS]


def read_text_file(path: str | Path) -> str:
    target = Path(path)
    attempts = ("utf-8-sig", "utf-8", "cp1256", "latin-1")
    last: Exception | None = None
    for encoding in attempts:
        try:
            return target.read_text(encoding=encoding)
        except UnicodeDecodeError as exc:
            last = exc
            continue
    if last is not None:
        raise last
    return ""


def _document_text(document: Any) -> str:
    if document is None:
        return ""
    if isinstance(document, str):
        return document
    for attr in ("text", "plain_text", "content"):
        value = getattr(document, attr, None)
        if isinstance(value, str) and value.strip():
            return value
    # Document models may expose blocks / segments / units with .text attributes.
    for attr in ("blocks", "segments", "units", "items"):
        value = getattr(document, attr, None)
        if isinstance(value, (list, tuple)) and value:
            parts: list[str] = []
            for item in value:
                if isinstance(item, str):
                    parts.append(item)
                else:
                    text = getattr(item, "text", None)
                    if text is None:
                        text = getattr(item, "source", None)
                    if text is not None:
                        parts.append(str(text))
            joined = "\n".join(parts).strip()
            if joined:
                return joined
    to_text = getattr(document, "to_text", None)
    if callable(to_text):
        result = to_text()
        if isinstance(result, str):
            return result
    return ""


def load_input_text(path: str | Path) -> str:
    """Read a plain-text file, or import any supported document if available."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix in PLAIN_TEXT_EXTENSIONS:
        return read_text_file(target)
    api = documents_api()
    if api is not None and callable(getattr(api, "load_document", None)):
        document = api.load_document(str(target))
        text = _document_text(document)
        if text.strip():
            return text
        raise RuntimeError("The document contains no extractable text.")
    supported = ", ".join("." + ext for ext in supported_document_extensions())
    raise RuntimeError(
        f"Only plain text files (.txt, .md) can be opened in this build. Supported: {supported}."
    )


def write_text_file(path: str | Path, text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(text or ""), encoding="utf-8")
    return target


def open_document_dialogs_available() -> bool:
    api = documents_api()
    return api is not None and callable(getattr(api, "translate_document", None))


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------
def safe_shutdown(service: Any) -> None:
    shutdown = getattr(service, "shutdown", None)
    if callable(shutdown):
        try:
            shutdown()
        except Exception:
            pass


def version_info(service: Any) -> dict[str, str]:
    from fex.version import APP_BUILD, APP_NAME, APP_VERSION, COPYRIGHT, CREATOR, DESCRIPTION

    status = service_status(service)
    version = APP_VERSION
    if status is not None and getattr(status, "app", ""):
        version = str(getattr(status, "version", "") or APP_VERSION)
    return {
        "name": APP_NAME,
        "version": version,
        "build": APP_BUILD,
        "creator": CREATOR,
        "copyright": COPYRIGHT,
        "description": DESCRIPTION,
    }
