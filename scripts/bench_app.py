#!/usr/bin/env python3
"""Measure the real Fex application path (pipeline + service + LocalTranslate).

This complements ``scripts/bench_engine.py``: it measures translation latency,
cache behaviour, throughput and peak process-tree memory while running through
``FexService`` exactly as the CLI/API/GUI do.  A synthetic, disposable SQLite
profile is used; the user's data is never touched.  Numbers are measured, never
estimated.

Usage::

    .venv/bin/python scripts/bench_app.py
    .venv/bin/python scripts/bench_app.py --out docs/app_benchmark.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import psutil  # noqa: E402

from fex.app.service import FexService  # noqa: E402
from fex.core.paths import AppPaths  # noqa: E402
from fex.engines.manager import EngineManager  # noqa: E402

SHORT_TEXTS = [
    "Hello, how are you?",
    "I can't do this. The guards are coming!",
    "The ancient sword of Eldoria lies beneath the mountain.",
]
FIFTY = [f"This is test sentence number {i + 1} for throughput measurement." for i in range(50)]


class TreeSampler:
    def __init__(self, pid: int, interval: float = 0.02) -> None:
        self.pid = pid
        self.interval = interval
        self.peak_total = 0
        self.peak_self = 0
        self.peak_children = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _sample(self) -> None:
        try:
            proc = psutil.Process(self.pid)
            rss_self = proc.memory_info().rss
            children = proc.children(recursive=True)
            rss_children = 0
            for child in children:
                try:
                    rss_children += child.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            self.peak_self = max(self.peak_self, rss_self)
            self.peak_children = max(self.peak_children, rss_children)
            self.peak_total = max(self.peak_total, rss_self + rss_children)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    def _run(self) -> None:
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self.interval)

    def start(self) -> "TreeSampler":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)


def mb(value: int) -> float:
    return round(value / (1024 * 1024), 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark the Fex application path")
    parser.add_argument("--out", default=str(ROOT / "docs" / "app_benchmark.json"))
    args = parser.parse_args(argv)
    tmp = tempfile.TemporaryDirectory(prefix="fex-bench-app-")
    paths = AppPaths.for_root(Path(tmp.name)).ensure()
    manager = EngineManager()
    try:
        manager.resolve_name("auto")
    except Exception as exc:
        print(f"LocalTranslate is unavailable: {exc}", file=sys.stderr)
        return 2

    idle_before = psutil.Process().memory_info().rss
    service = FexService(paths=paths, engine_manager=manager)
    idle_after = psutil.Process().memory_info().rss
    sampler = TreeSampler(psutil.Process().pid).start()
    try:
        # Short translations: median of 3 (disable cache so each hits the engine).
        short_ms: list[float] = []
        short_results = []
        for text in SHORT_TEXTS:
            start = time.perf_counter()
            result = service.translate(text, style="natural", save_history=False, use_cache=False)
            short_ms.append((time.perf_counter() - start) * 1000)
            short_results.append({
                "source": text,
                "translation": result.translation,
                "quality": result.quality.status if result.quality else "",
                "duration_ms": result.duration_ms,
            })

        # 50-segment batch with the default batch size (16).
        start = time.perf_counter()
        result50 = service.translate("\n".join(FIFTY), style="natural", save_history=False, use_cache=False)
        batch_ms = (time.perf_counter() - start) * 1000

        # Cache hit: second call for the same text with cache enabled.
        start = time.perf_counter()
        first = service.translate("The cache should remember this sentence.", style="natural", save_history=False)
        first_ms = (time.perf_counter() - start) * 1000
        start = time.perf_counter()
        second = service.translate("The cache should remember this sentence.", style="natural", save_history=False)
        cached_ms = (time.perf_counter() - start) * 1000

        sampler.stop()
        status = service.status()
        summary = service.stats.summary()
        cache = service.cache_stats()
    finally:
        try:
            sampler.stop()
        except Exception:
            pass
        service.shutdown()
        tmp.cleanup()

    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {
            "platform": psutil.os.uname().sysname + " " + psutil.os.uname().release if hasattr(psutil, "os") else "",
            "cpu_count": psutil.cpu_count(logical=True),
            "ram_total_mb": mb(psutil.virtual_memory().total),
            "ram_available_mb_at_end": mb(psutil.virtual_memory().available),
        },
        "engine": {
            "name": status.engine.name if status.engine else "",
            "model_size_mb": round((status.model_size_bytes or 0) / (1024 * 1024), 2),
            "model_name": status.model_name,
        },
        "memory_mb": {
            "cli_process_idle_before_service": mb(idle_before),
            "cli_process_idle_after_service_init": mb(idle_after),
            "peak_service_process": mb(sampler.peak_self),
            "peak_engine_child_tree": mb(sampler.peak_children),
            "peak_process_plus_engine": mb(sampler.peak_total),
        },
        "short_translations": {
            "count": len(short_ms),
            "wall_ms": [round(x, 1) for x in short_ms],
            "median_wall_ms": round(statistics.median(short_ms), 1),
            "results": short_results,
        },
        "batch_50_segments": {
            "segments": 50,
            "batch_size_setting": service._build_options().batch_size,
            "wall_ms": round(batch_ms, 1),
            "segments_per_second": round(50 / (batch_ms / 1000.0), 2),
            "chars": result50.counts.get("source_chars", 0),
            "chars_per_second": round(result50.counts.get("source_chars", 0) / (batch_ms / 1000.0), 1),
            "quality": result50.quality.status if result50.quality else "",
            "segments_processed": result50.counts.get("segments", 0),
        },
        "cache": {
            "first_call_ms": round(first_ms, 1),
            "second_call_ms": round(cached_ms, 1),
            "first_cache_hit": first.cache_hit,
            "second_cache_hit": second.cache_hit,
            "stats": cache,
        },
        "stats_summary": {
            "translations": summary.get("translations"),
            "words": summary.get("words"),
            "chars": summary.get("chars"),
            "segments": summary.get("segments"),
        },
        "notes": [
            "Measured on the real FexService pipeline with LocalTranslate CLI; model is loaded per call and exits.",
            "Peak process-tree memory is sampled every 20 ms (psutil) and includes the Fex process plus engine descendants.",
            "Screenshots use DemoService fixtures; these numbers do not.",
        ],
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), "utf-8")

    print("Fex application-path benchmark (measured)")
    print(f"engine                : {out['engine']['name']} / {out['engine']['model_size_mb']} MB")
    print(f"CLI process idle      : {out['memory_mb']['cli_process_idle_after_service_init']} MB")
    print(f"peak Fex process      : {out['memory_mb']['peak_service_process']} MB")
    print(f"peak engine children  : {out['memory_mb']['peak_engine_child_tree']} MB")
    print(f"peak combined RSS     : {out['memory_mb']['peak_process_plus_engine']} MB")
    print(f"short translation     : median {out['short_translations']['median_wall_ms']} ms")
    print(f"50-segment batch      : {out['batch_50_segments']['wall_ms']} ms ({out['batch_50_segments']['segments_per_second']} seg/s)")
    print(f"cache first/second    : {out['cache']['first_call_ms']} / {out['cache']['second_call_ms']} ms (hit={out['cache']['second_cache_hit']})")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
