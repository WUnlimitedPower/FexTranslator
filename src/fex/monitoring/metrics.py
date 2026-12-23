"""Real, local performance metrics for the Fex dashboard and CLI.

Nothing here invents values.  Token usage is reported as ``None`` because the
LocalTranslate engine does not expose a meaningful token metric; the dashboard
shows N/A and foregrounds words, characters and segments instead.
"""

from __future__ import annotations

import os
import platform
import time
from dataclasses import dataclass
from typing import Any


def _psutil() -> Any | None:
    try:
        import psutil

        return psutil
    except Exception:
        return None


def format_bytes(value: int | float | None) -> str:
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024.0:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} PB"


def process_metrics() -> dict[str, Any]:
    ps = _psutil()
    if ps is None:
        return {
            "pid": os.getpid(),
            "rss_bytes": None,
            "rss_mb": None,
            "cpu_percent": None,
            "threads": None,
            "available": False,
        }
    try:
        proc = ps.Process()
        rss = int(proc.memory_info().rss)
        try:
            cpu = float(proc.cpu_percent(interval=None))
        except Exception:
            cpu = 0.0
        return {
            "pid": os.getpid(),
            "rss_bytes": rss,
            "rss_mb": round(rss / (1024 * 1024), 1),
            "cpu_percent": round(cpu, 1),
            "threads": proc.num_threads(),
            "available": True,
        }
    except Exception:
        return {"pid": os.getpid(), "rss_bytes": None, "rss_mb": None, "available": False}


def system_metrics() -> dict[str, Any]:
    ps = _psutil()
    if ps is None:
        return {"available": False}
    try:
        vm = ps.virtual_memory()
        swap = ps.swap_memory()
        try:
            cpu = float(ps.cpu_percent(interval=None))
        except Exception:
            cpu = 0.0
        try:
            load = [round(x, 2) for x in os.getloadavg()]
        except Exception:
            load = []
        return {
            "available": True,
            "cpu_percent": round(cpu, 1),
            "cpu_count": ps.cpu_count(logical=True),
            "ram_total_bytes": int(vm.total),
            "ram_used_bytes": int(vm.used),
            "ram_available_bytes": int(vm.available),
            "ram_percent": round(float(vm.percent), 1),
            "swap_used_bytes": int(swap.used),
            "swap_total_bytes": int(swap.total),
            "loadavg": load,
            "platform": platform.platform(),
            "python": platform.python_version(),
        }
    except Exception:
        return {"available": False}


def token_usage() -> dict[str, Any]:
    """The local MT engine has no token accounting; never fabricate it."""
    return {
        "supported": False,
        "value": None,
        "label": "N/A",
        "note": "LocalTranslate is a neural MT model without token accounting; Fex reports words, characters and segments instead.",
    }


def provider_usage() -> dict[str, Any]:
    """DeepSeek Harness usage is separate and owned by the harness UI."""
    return {
        "available": False,
        "label": "N/A — see DeepSeek Harness",
        "note": "Fex does not have access to DSH provider token usage and does not invent it.",
    }


def collect_metrics(service: Any | None = None, *, recent_limit: int = 8) -> dict[str, Any]:
    """Build the dashboard/CLI metrics snapshot."""
    metrics: dict[str, Any] = {
        "timestamp": time.time(),
        "timestamp_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "app": "Fex Translator",
        "creator": "Unlimited Power (UP)",
        "process": process_metrics(),
        "system": system_metrics(),
        "token_usage": token_usage(),
        "deepseek_harness_usage": provider_usage(),
        "cache": {},
        "engine": {},
        "stats": {},
        "history_count": 0,
        "glossary_count": 0,
        "recent_activity": [],
        "offline": True,
    }
    if service is not None:
        try:
            metrics["cache"] = service.cache_stats()
        except Exception:
            metrics["cache"] = {}
        try:
            metrics["engine"] = service.status().engine.to_dict()
        except Exception:
            try:
                metrics["engine"] = service.engine_manager.status().to_dict()
            except Exception:
                metrics["engine"] = {}
        try:
            metrics["stats"] = service.stats.summary()
        except Exception:
            metrics["stats"] = {}
        try:
            metrics["history_count"] = int(service.history.count())
        except Exception:
            metrics["history_count"] = 0
        try:
            metrics["glossary_count"] = int(service.glossary.count())
        except Exception:
            metrics["glossary_count"] = 0
        try:
            metrics["recent_activity"] = service.stats.recent(limit=recent_limit)
        except Exception:
            metrics["recent_activity"] = []
        try:
            metrics["telegram"] = service.telegram.status() if getattr(service, "telegram", None) else {}
        except Exception:
            metrics["telegram"] = {}
    return metrics
