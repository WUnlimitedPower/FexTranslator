"""Default settings, validation and safe merging.

Settings are persisted in SQLite (``settings`` table) as a single JSON
document, keyed by :data:`SETTINGS_KEY`.  The GUI and CLI both edit the same
document through :class:`fex.storage.settings.SettingsManager`.
"""

from __future__ import annotations

import copy
import os
from typing import Any, Mapping

SETTINGS_KEY = "app"
SETTINGS_VERSION = 3

RETENTION_OPTIONS: tuple[int, ...] = (0, 10, 25, 50, 100, -1)
RETENTION_LABELS: dict[int, str] = {
    0: "No history",
    10: "10 records (default)",
    25: "25 records",
    50: "50 records",
    100: "100 records",
    -1: "Unlimited",
}
THEMES: tuple[str, ...] = ("system", "dark", "light")
ACCENT_PRESETS: tuple[str, ...] = (
    "#22d3ee",  # aqua / cyan (default)
    "#38bdf8",  # sky
    "#34d399",  # emerald
    "#a78bfa",  # violet
    "#fb7185",  # rose
    "#f59e0b",  # amber
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "appearance": {
        "theme": "system",
        "accent": "#22d3ee",
        "animations": True,
        "reduced_motion": False,
        "sidebar_collapsed": False,
        "font_scale": 1.0,
    },
    "translation": {
        "default_style": "natural",
        "engine": "auto",
        "cpu_threads": 2,
        "batch_size": 16,
        "max_input_length": 20000,
        "segment_max_chars": 400,
        "sentence_segmentation": True,
        "glossary_enabled": True,
        "protect_names": True,
        "protect_numbers": True,
        "normalize_persian": True,
        "rewrite_enabled": True,
        "quality_check": True,
        "preserve_formatting": True,
        "context": True,
        "custom_instruction": "",
    },
    "performance": {
        "ram_warning_mb": 600,
        "unload_after_minutes": 10,
        "unload_on_idle": True,
        "low_memory_batch_size": 1,
        "background_activity": False,
        "auto_reduce_concurrency": True,
    },
    "history": {
        "retention": 10,
        "auto_cleanup": True,
    },
    "quality": {
        "accept_threshold": 80.0,
        "review_threshold": 60.0,
    },
    "privacy": {
        "diagnostics": False,
        "log_content": False,
        "telegram_content": False,
    },
    "telegram": {
        "enabled": False,
        # Configure real IDs locally; never commit personal Telegram IDs.
        "owner_id": 0,
        "group_id": 0,
        "notify_milestones": True,
        "notify_errors": True,
        "notify_tests": True,
        "notify_completion": True,
        "min_interval_seconds": 20,
        "queue_offline": True,
        "tested": False,
    },
    "api": {
        "host": "127.0.0.1",
        "port": 8765,
    },
    "documents": {
        "batch_segments": 16,
        "checkpoint_every": 1,
        "translate_metadata": False,
    },
    "style": {
        "min_confidence": 0.45,
        "retrain_on_new_examples": True,
    },
    "onboarding": {
        "seen": False,
        "telegram_prompt_seen": False,
    },
}


def default_settings() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_SETTINGS)


def _merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = _merge(out[key], value)  # type: ignore[arg-type]
        else:
            out[key] = copy.deepcopy(value)
    return out


def merge_settings(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge a stored (possibly older) settings document over defaults."""
    merged = _merge(DEFAULT_SETTINGS, raw or {})
    return validate_settings(merged)


def validate_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Clamp/repair values; never raise for a user-editable setting."""
    out = copy.deepcopy(dict(settings))

    appearance = out.setdefault("appearance", {})
    if appearance.get("theme") not in THEMES:
        appearance["theme"] = "system"
    accent = str(appearance.get("accent") or "#22d3ee")
    if not (accent.startswith("#") and len(accent) in (4, 7)):
        accent = "#22d3ee"
    appearance["accent"] = accent
    for key in ("animations", "reduced_motion", "sidebar_collapsed"):
        appearance[key] = bool(appearance.get(key, DEFAULT_SETTINGS["appearance"][key]))
    try:
        appearance["font_scale"] = min(1.4, max(0.85, float(appearance.get("font_scale", 1.0))))
    except (TypeError, ValueError):
        appearance["font_scale"] = 1.0

    translation = out.setdefault("translation", {})
    if translation.get("default_style") not in {
        "natural",
        "conversational",
        "strongly_colloquial",
        "neutral",
        "formal",
        "literary",
    }:
        translation["default_style"] = "natural"
    if not translation.get("engine"):
        translation["engine"] = "auto"
    cpu_count = os.cpu_count() or 4
    try:
        translation["cpu_threads"] = min(cpu_count, max(1, int(translation.get("cpu_threads", 2))))
    except (TypeError, ValueError):
        translation["cpu_threads"] = 2
    try:
        translation["batch_size"] = min(32, max(1, int(translation.get("batch_size", 16))))
    except (TypeError, ValueError):
        translation["batch_size"] = 16
    try:
        translation["max_input_length"] = min(
            200_000, max(500, int(translation.get("max_input_length", 20000)))
        )
    except (TypeError, ValueError):
        translation["max_input_length"] = 20000
    try:
        translation["segment_max_chars"] = min(
            2000, max(80, int(translation.get("segment_max_chars", 400)))
        )
    except (TypeError, ValueError):
        translation["segment_max_chars"] = 400
    for key in (
        "sentence_segmentation",
        "glossary_enabled",
        "protect_names",
        "protect_numbers",
        "normalize_persian",
        "rewrite_enabled",
        "quality_check",
        "preserve_formatting",
        "context",
    ):
        translation[key] = bool(translation.get(key, DEFAULT_SETTINGS["translation"][key]))
    translation["custom_instruction"] = str(translation.get("custom_instruction") or "")[:500]

    performance = out.setdefault("performance", {})
    try:
        performance["ram_warning_mb"] = min(
            7000, max(128, int(performance.get("ram_warning_mb", 600)))
        )
    except (TypeError, ValueError):
        performance["ram_warning_mb"] = 600
    try:
        performance["unload_after_minutes"] = min(
            240, max(0, int(performance.get("unload_after_minutes", 10)))
        )
    except (TypeError, ValueError):
        performance["unload_after_minutes"] = 10
    for key in ("unload_on_idle", "background_activity", "auto_reduce_concurrency"):
        performance[key] = bool(performance.get(key, DEFAULT_SETTINGS["performance"][key]))
    try:
        performance["low_memory_batch_size"] = min(
            8, max(1, int(performance.get("low_memory_batch_size", 1)))
        )
    except (TypeError, ValueError):
        performance["low_memory_batch_size"] = 1

    history = out.setdefault("history", {})
    try:
        retention = int(history.get("retention", 10))
    except (TypeError, ValueError):
        retention = 10
    if retention not in RETENTION_OPTIONS:
        retention = 10
    history["retention"] = retention
    history["auto_cleanup"] = bool(history.get("auto_cleanup", True))

    quality = out.setdefault("quality", {})
    try:
        accept = min(100.0, max(0.0, float(quality.get("accept_threshold", 80.0))))
        review = min(100.0, max(0.0, float(quality.get("review_threshold", 60.0))))
    except (TypeError, ValueError):
        accept, review = 80.0, 60.0
    if review > accept:
        review = accept
    quality["accept_threshold"] = accept
    quality["review_threshold"] = review

    privacy = out.setdefault("privacy", {})
    for key in ("diagnostics", "log_content", "telegram_content"):
        privacy[key] = bool(privacy.get(key, False))

    telegram = out.setdefault("telegram", {})
    telegram["enabled"] = bool(telegram.get("enabled", False))
    try:
        telegram["owner_id"] = int(telegram.get("owner_id", 0))
    except (TypeError, ValueError):
        telegram["owner_id"] = 0
    try:
        telegram["group_id"] = int(telegram.get("group_id", 0))
    except (TypeError, ValueError):
        telegram["group_id"] = 0
    for key in (
        "notify_milestones",
        "notify_errors",
        "notify_tests",
        "notify_completion",
        "queue_offline",
        "tested",
    ):
        telegram[key] = bool(telegram.get(key, DEFAULT_SETTINGS["telegram"][key]))
    try:
        telegram["min_interval_seconds"] = min(
            3600, max(0, int(telegram.get("min_interval_seconds", 20)))
        )
    except (TypeError, ValueError):
        telegram["min_interval_seconds"] = 20

    api = out.setdefault("api", {})
    if api.get("host") != "127.0.0.1":
        api["host"] = "127.0.0.1"  # never expose the API beyond loopback by default
    try:
        api["port"] = min(65535, max(1024, int(api.get("port", 8765))))
    except (TypeError, ValueError):
        api["port"] = 8765

    documents = out.setdefault("documents", {})
    try:
        documents["batch_segments"] = min(32, max(1, int(documents.get("batch_segments", 16))))
    except (TypeError, ValueError):
        documents["batch_segments"] = 16
    try:
        documents["checkpoint_every"] = min(50, max(1, int(documents.get("checkpoint_every", 1))))
    except (TypeError, ValueError):
        documents["checkpoint_every"] = 1
    documents["translate_metadata"] = bool(documents.get("translate_metadata", False))

    style = out.setdefault("style", {})
    try:
        style["min_confidence"] = min(0.95, max(0.0, float(style.get("min_confidence", 0.45))))
    except (TypeError, ValueError):
        style["min_confidence"] = 0.45
    style["retrain_on_new_examples"] = bool(style.get("retrain_on_new_examples", True))

    onboarding = out.setdefault("onboarding", {})
    for key in ("seen", "telegram_prompt_seen"):
        onboarding[key] = bool(onboarding.get(key, False))

    out["version"] = SETTINGS_VERSION
    return out


def get_setting(settings: Mapping[str, Any], dotted: str, default: Any = None) -> Any:
    """Read ``section.key`` from a settings mapping."""
    node: Any = settings
    for part in dotted.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return default
        node = node[part]
    return node


def set_setting(settings: Mapping[str, Any], dotted: str, value: Any) -> dict[str, Any]:
    """Return a validated copy with ``section.key`` set."""
    out = copy.deepcopy(dict(settings))
    parts = dotted.split(".")
    node = out
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value
    return validate_settings(out)
