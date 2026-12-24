#!/usr/bin/env python3
"""Real hardware benchmark for the Fex Translator engine layer.

Runs the real LocalTranslate Flatpak CLI through ``LocalTranslateEngine`` on
this machine and records measured numbers only — no estimates are fabricated.
The script measures:

* probe / availability time (``flatpak info`` + ``--show-location`` + model check)
* CLI launch time (``flatpak run ... --version``, no translation)
* short-text latency (each call spawns a fresh CLI + loads the model)
* batch throughput for 1 / 10 / 50 single-line segments
* batch line mapping and placeholder survival on real translations
* throughput when the pipeline's default ``batch_size=4`` splits 50 segments
  into 13 CLI calls (for comparison with one 50-segment call)
* CPU-thread sweep (1 / 2 / 4 threads)
* peak RSS of the flatpak → bwrap → localtranslate process tree and CPU time
  sampled from the process tree (GNU ``time``/``RUSAGE_CHILDREN`` only see the
  flatpak launcher, so a polling sampler is required for honest numbers)

Outputs a JSON file and a readable Markdown table.  Example::

    .venv/bin/python scripts/bench_engine.py
    .venv/bin/python scripts/bench_engine.py --runs-short 3 --runs-batch 2

The machine should be reasonably idle for stable numbers; ``loadavg`` is
recorded before and after the run so noise from concurrent work is visible.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fex.core.contracts import TranslationOptions  # noqa: E402
from fex.engines import LocalTranslateEngine  # noqa: E402
from fex.engines.base import current_rss_bytes  # noqa: E402

APP_ID = "dev.ters.LocalTranslate"

# ---------------------------------------------------------------------------
# Workload
# ---------------------------------------------------------------------------
SHORT_TEXT = "Hello, world!"

#: 50 representative single-line segments: dialogue, fantasy/narrative,
#: technical/UI, numbers, inline placeholders and long sentences.  Batches use
#: the first 1 / 10 / 50 entries so results are directly comparable.
SEGMENTS: tuple[str, ...] = (
    # Dialogue
    '"Good morning," she said. "Are you ready?"',
    '"Where are you going?" asked the old man.',
    '"I don\'t know yet," she replied. "But I have to try."',
    '"Don\'t touch that lever!" he shouted.',
    '"We should leave before sunrise," said the captain.',
    '"Is this the road to the village?" she asked.',
    '"Thank you for your help," he said with a smile.',
    '"Wait for me!" the child called from the doorway.',
    '"I thought you were gone," she whispered.',
    '"Let\'s get some food and rest for a while."',
    # Fantasy / narrative
    "The ancient dragon guarded the golden sword beneath the mountain.",
    "A cold wind swept across the valley as the lanterns went out.",
    "The knight drew his blade and stepped into the darkness.",
    "Beyond the forest, the ruins of an old kingdom waited in silence.",
    "The wizard opened the book and read the first line aloud.",
    "Long ago, the river ran red under the light of the moon.",
    "The ship drifted through the storm without a single sail.",
    "Her eyes shone like stars in the frozen night.",
    "The map led them to a door that had no handle.",
    "Every hundred years, the sleeping giant turned in its cave.",
    # Technical / UI
    "Enable the cache to reduce repeated model startup cost.",
    "The application runs completely offline on the local machine.",
    "Click Save to store the translated text in the history.",
    "Open the settings page and choose the CPU thread count.",
    "The update failed because the disk was full.",
    "Restart the service after changing the configuration file.",
    "This function returns an empty list when no records are found.",
    "Use batch mode to translate many segments at once.",
    "The report was exported as a PDF document.",
    "Please check the log file for more details.",
    # Numbers / dates
    "Version 2.4.1 was released on 2026-06-07 at 10:30.",
    "The total cost is $1,250.75 for 3 items.",
    "Transfer 500 MB of data to the backup folder.",
    "The meeting is scheduled for Monday, March 15, at 14:00.",
    "Temperature: 23.5 C; pressure: 1013 hPa.",
    # Inline placeholders / markup
    "Open [[FEX_0]] to start the game.",
    "Hello [[FEX_0]], welcome back!",
    "Use {player_name} to enter the castle.",
    "Set %s to 5 and $var to 7.",
    "Run `print(1)` in the terminal.",
    "Visit https://example.com/docs for more information.",
    "Press {{FEX_0}} to continue.",
    "Press ⟦FEX_0⟧ to continue.",
    "Email support@example.com if the problem persists.",
    "Edit the file config/settings.yaml and save it.",
    # Long sentences
    "The ancient dragon, whose scales shimmered like molten gold under the pale moonlight, slowly unfurled its enormous wings and rose above the burning towers of the forgotten city.",
    "Although the rain had stopped hours earlier, the streets remained wet and the lamps reflected in every puddle along the narrow road.",
    "Our team spent the entire afternoon reviewing the benchmark results and discussing how to improve the translation quality without adding new dependencies.",
    "When the last train left the station, the platform became quiet except for the sound of footsteps and a distant announcement over the speakers.",
    "The library contains thousands of rare manuscripts, and visitors are asked to wear gloves when handling any of the oldest volumes.",
)

#: Batch mapping check: ten distinct numbers must stay on their own line.
MAPPING_SEGMENTS: tuple[str, ...] = tuple(
    f"The reference number is {100 + index}." for index in range(10)
)

#: Short placeholder samples; engine-level survival (pipeline protection is separate).
PLACEHOLDER_SAMPLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Click [[FEX_0]] now.", ("[[FEX_0]]",)),
    ("Press {{FEX_0}} to continue.", ("{{FEX_0}}",)),
    ("Press ⟦FEX_0⟧ to continue.", ("⟦FEX_0⟧",)),
    ("Use {player_name} to enter the castle.", ("{player_name}",)),
    ("Set %s to 5 and $var to 7.", ("%s", "$var")),
    ("Visit https://example.com/docs now.", ("https://example.com/docs",)),
    ("Run `print(1)` in the terminal.", ("`print(1)`",)),
)

#: Four representative samples (dialogue, fantasy, technical, placeholders).
REPRESENTATIVE_SAMPLES: tuple[str, ...] = (
    '"Good morning," she said. "Are you ready?"',
    "The ancient dragon guarded the golden sword beneath the mountain.",
    "Enable the cache to reduce repeated model startup cost.",
    "Click [[FEX_0]] to save version 2.4.1 on 2026-06-07.",
)

CPU_CHOICES = (1, 2, 4)


# ---------------------------------------------------------------------------
# Process-tree sampling
# ---------------------------------------------------------------------------
class ProcessTreeSampler:
    """Poll the RSS and CPU time of a process tree while it runs.

    ``GNU time`` / ``RUSAGE_CHILDREN`` only account for the direct ``flatpak``
    launcher (~20 MB, ~0.1 s CPU).  The real work happens in
    ``bwrap → localtranslate`` descendants, so this sampler polls the tree with
    ``psutil`` and keeps:

    * peak summed RSS of all currently alive tree processes;
    * the sum over every process ever seen of its maximum (user + system) CPU
      time, tracked by ``(pid, create_time)`` so PID reuse cannot double count.

    CPU time is therefore approximate (processes that start and exit inside one
    polling interval are missed), but the long-lived localtranslate/bwrap
    processes are captured.  With ``include_root=False`` it samples only the
    descendants of the given PID — used to watch the CLI tree spawned by the
    engine from inside the benchmark process.
    """

    def __init__(
        self, root_pid: int, *, interval: float = 0.02, include_root: bool = True
    ) -> None:
        self.root_pid = int(root_pid)
        self.interval = max(0.005, float(interval))
        self.include_root = bool(include_root)
        self._peak_rss = 0
        self._last_rss = 0
        self._per_process_cpu: dict[tuple[int, float], float] = {}
        self._samples = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._psutil: Any = None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> "ProcessTreeSampler":
        import psutil  # imported lazily so --help works without psutil

        self._psutil = psutil
        self._sample()
        self._thread = threading.Thread(
            target=self._loop, name="fex-bench-tree-sampler", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self._sample()
        with self._lock:
            return {
                "peak_rss_bytes": int(self._peak_rss),
                "last_rss_bytes": int(self._last_rss),
                "cpu_seconds": round(sum(self._per_process_cpu.values()), 4),
                "process_count": len(self._per_process_cpu),
                "samples": int(self._samples),
            }

    # -- sampling ----------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self._sample()

    def _sample(self) -> None:
        if self._psutil is None:
            return
        psutil = self._psutil
        try:
            root = psutil.Process(self.root_pid)
            children = root.children(recursive=True)
            processes = ([root] + children) if self.include_root else children
        except Exception:
            return
        rss = 0
        for proc in processes:
            try:
                rss += int(proc.memory_info().rss)
                cpu = proc.cpu_times()
                total_cpu = float(cpu.user) + float(cpu.system)
                key = (int(proc.pid), round(float(proc.create_time()), 3))
                previous = self._per_process_cpu.get(key, 0.0)
                if total_cpu > previous:
                    self._per_process_cpu[key] = total_cpu
            except Exception:
                continue
        with self._lock:
            self._samples += 1
            self._last_rss = rss
            if rss > self._peak_rss:
                self._peak_rss = rss


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _run(cmd: Sequence[str], *, timeout: float = 30.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd), capture_output=True, text=True, timeout=timeout
        )
        return int(proc.returncode), proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", f"{type(exc).__name__}: {exc}"


def _stats(values: Iterable[float | int]) -> dict[str, Any]:
    numbers = [float(value) for value in values]
    if not numbers:
        return {"n": 0, "min": 0.0, "median": 0.0, "mean": 0.0, "max": 0.0, "stdev": 0.0}
    return {
        "n": len(numbers),
        "min": round(min(numbers), 3),
        "median": round(statistics.median(numbers), 3),
        "mean": round(statistics.fmean(numbers), 3),
        "max": round(max(numbers), 3),
        "stdev": round(statistics.stdev(numbers), 3) if len(numbers) > 1 else 0.0,
    }


def summarize(samples: Sequence[dict[str, Any]], keys: Sequence[str]) -> dict[str, Any]:
    summary: dict[str, Any] = {"runs": len(samples)}
    for key in keys:
        values = [sample[key] for sample in samples if key in sample]
        if values:
            summary[key] = _stats(values)
    return summary


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mb(value: float | int) -> float:
    return round(float(value) / 1_048_576, 1)


def _ms_to_s(value_ms: float) -> float:
    return round(float(value_ms) / 1000.0, 3)


def _loadavg() -> list[float]:
    try:
        return [round(value, 2) for value in os.getloadavg()]
    except OSError:
        return []


def _cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _os_pretty_name() -> str:
    try:
        with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.platform()


def parse_flatpak_info(text: str) -> dict[str, str]:
    """Parse ``flatpak info <app>`` key/value lines into a dict."""
    fields: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\s*([A-Za-z][A-Za-z ]*?):\s*(.*\S)\s*$", line)
        if not match:
            continue
        key = match.group(1).strip().lower()
        fields.setdefault(key, match.group(2).strip())
    return fields


def collect_git_info() -> dict[str, Any]:
    code, out, _err = _run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], timeout=5)
    commit = out.strip() if code == 0 else ""
    code, status, _err = _run(["git", "-C", str(ROOT), "status", "--porcelain"], timeout=5)
    return {"commit": commit, "dirty": bool(status.strip()) if code == 0 else False}


def collect_environment() -> dict[str, Any]:
    memory: dict[str, Any] = {}
    psutil_version = ""
    try:
        import psutil

        psutil_version = psutil.__version__
        vm = psutil.virtual_memory()
        memory = {
            "total_bytes": int(vm.total),
            "available_bytes": int(vm.available),
            "used_bytes": int(vm.used),
        }
    except Exception:
        pass
    return {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "os": _os_pretty_name(),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "memory": memory,
        "loadavg_start": _loadavg(),
        "python": platform.python_version(),
        "psutil": psutil_version,
        "git": collect_git_info(),
        "flatpak_version": _run(["flatpak", "--version"], timeout=10)[1].strip(),
        "taskset_path": shutil.which("taskset") or "",
        "flatpak_path": shutil.which("flatpak") or "",
    }


def collect_engine_info(engine: LocalTranslateEngine) -> dict[str, Any]:
    status = engine.get_status()
    model_path = Path(status.model_path) if status.model_path else None
    files: list[dict[str, Any]] = []
    model_license: dict[str, Any] = {}
    if model_path is not None and model_path.is_dir():
        for path in sorted(model_path.iterdir()):
            if not path.is_file():
                continue
            if not (_is_model_artifact(path.name)):
                continue
            entry: dict[str, Any] = {
                "name": path.name,
                "size_bytes": int(path.stat().st_size),
                "sha256": _sha256(path),
            }
            files.append(entry)
        license_path = model_path / "LICENSE"
        if license_path.is_file():
            first_line = ""
            try:
                first_line = license_path.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()[0].strip()
            except OSError:
                pass
            model_license = {
                "path": str(license_path),
                "size_bytes": int(license_path.stat().st_size),
                "first_line": first_line,
                "sha256": _sha256(license_path),
            }
    info: dict[str, Any] = {
        "status": status.to_dict(),
        "name": status.name,
        "display_name": status.display_name,
        "version": status.version,
        "license": status.license,
        "backend": status.backend,
        "model_name": status.model_name,
        "model_path": status.model_path,
        "model_size_bytes": int(status.model_size_bytes),
        "model_files": files,
        "model_license": model_license,
    }
    # Raw `flatpak info` fields (ref, commit, runtime, origin, installation).
    code, out, _err = _run(["flatpak", "info", APP_ID], timeout=15)
    if code == 0:
        info["flatpak_info"] = parse_flatpak_info(out)
    else:
        info["flatpak_info"] = {}
    return info


def _is_model_artifact(name: str) -> bool:
    lower = name.lower()
    return (
        "enfa" in lower
        or lower in {"registry.json", "license"}
    )


def collect_workload() -> dict[str, Any]:
    lengths = [len(segment) for segment in SEGMENTS]
    return {
        "short_text": SHORT_TEXT,
        "batch_sizes": [1, 10, 50],
        "segments_total": len(SEGMENTS),
        "characters_total": sum(lengths),
        "characters_mean": round(statistics.fmean(lengths), 1),
        "characters_min": min(lengths),
        "characters_max": max(lengths),
        "categories": {
            "dialogue": "segments 1-10",
            "fantasy_narrative": "segments 11-20",
            "technical_ui": "segments 21-30",
            "numbers_dates": "segments 31-35",
            "placeholders_markup": "segments 36-45",
            "long_sentences": "segments 46-50",
        },
    }


# ---------------------------------------------------------------------------
# Measurement primitives
# ---------------------------------------------------------------------------
def new_engine(*, threads: int = 2, probe_ttl: float = 30.0) -> LocalTranslateEngine:
    """Create a fresh engine instance (isolates per-call peak RSS accounting)."""
    engine = LocalTranslateEngine(probe_ttl=probe_ttl, use_taskset=True, track_memory=True)
    engine.initialize()
    return engine


def timed_engine_call(
    engine: LocalTranslateEngine, function: Callable[[], Any]
) -> tuple[Any, float, dict[str, Any]]:
    """Time ``function`` and sample the CLI descendants of this process."""
    sampler = ProcessTreeSampler(os.getpid(), interval=0.02, include_root=False).start()
    started = time.perf_counter()
    try:
        result = function()
    finally:
        wall = time.perf_counter() - started
        tree = sampler.stop()
    return result, wall, tree


def _engine_sample(
    engine: LocalTranslateEngine,
    wall: float,
    tree: dict[str, Any],
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    memory = engine.get_memory_usage()
    sample: dict[str, Any] = {
        "wall_ms": round(wall * 1000.0, 1),
        "cpu_seconds": tree["cpu_seconds"],
        "cpu_percent": round(
            (tree["cpu_seconds"] / wall * 100.0) if wall > 0 else 0.0, 1
        ),
        # Adapter's own PeakRssSampler (root + all descendants, 40 ms interval).
        "peak_rss_bytes": int(memory.peak_rss_bytes),
        # Independent benchmark sampler over CLI descendants (20 ms interval).
        "tree_peak_rss_bytes": int(tree["peak_rss_bytes"]),
        "parent_rss_bytes": int(current_rss_bytes()),
        "model_bytes": int(memory.model_bytes),
        "child_rss_after_bytes": int(memory.child_rss_bytes),
    }
    if extra:
        sample.update(extra)
    return sample


# -- probe / CLI launch -----------------------------------------------------
def measure_probe(runs: int) -> dict[str, Any]:
    samples: list[dict[str, Any]] = []
    for _ in range(runs):
        engine = LocalTranslateEngine(probe_ttl=0.0)
        started = time.perf_counter()
        available = engine.is_available()
        wall = time.perf_counter() - started
        samples.append({"wall_ms": round(wall * 1000.0, 1), "available": bool(available)})
    return {
        "description": "is_available(): flatpak info + flatpak info --show-location + model file stat",
        "available": all(sample["available"] for sample in samples),
        "summary": summarize(samples, ["wall_ms"]),
        "samples": samples,
    }


def measure_cli_startup(runs: int, threads: int) -> dict[str, Any]:
    """Measure ``flatpak run --command=localtranslate ... --version``."""
    engine = new_engine(threads=threads)
    argv, env, used_env_flags = engine._build_command(TranslationOptions(cpu_threads=threads))
    argv = list(argv) + ["--version"]
    samples: list[dict[str, Any]] = []
    for _ in range(runs):
        started = time.perf_counter()
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            samples.append(
                {
                    "wall_ms": round((time.perf_counter() - started) * 1000.0, 1),
                    "cpu_seconds": 0.0,
                    "peak_rss_bytes": 0,
                    "returncode": 1,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        sampler = ProcessTreeSampler(proc.pid, interval=0.02, include_root=True).start()
        try:
            stdout, stderr = proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate(timeout=5)
        wall = time.perf_counter() - started
        tree = sampler.stop()
        samples.append(
            {
                "wall_ms": round(wall * 1000.0, 1),
                "cpu_seconds": tree["cpu_seconds"],
                "cpu_percent": round(
                    (tree["cpu_seconds"] / wall * 100.0) if wall > 0 else 0.0, 1
                ),
                "peak_rss_bytes": int(tree["peak_rss_bytes"]),
                "returncode": int(proc.returncode or 0),
                "stdout": (stdout or "").strip(),
                "stderr": (stderr or "").strip()[:200],
            }
        )
    return {
        "description": (
            "Fresh `flatpak run --command=localtranslate ... --version` process; includes "
            "Flatpak/bubblewrap/Qt startup and registry scan but no translation."
        ),
        "command": argv,
        "used_env_flags": used_env_flags,
        "summary": summarize(
            samples,
            ["wall_ms", "cpu_seconds", "cpu_percent", "peak_rss_bytes"],
        ),
        "samples": samples,
    }


# -- short text / batches ---------------------------------------------------
def measure_short_latency(runs: int, threads: int) -> dict[str, Any]:
    # One unrecorded warm-up call so the on-disk model is in the page cache.
    warm_engine = new_engine(threads=threads)
    warm_output = warm_engine.translate(SHORT_TEXT)
    samples: list[dict[str, Any]] = []
    for _ in range(runs):
        engine = new_engine(threads=threads)
        output, wall, tree = timed_engine_call(engine, lambda: engine.translate(SHORT_TEXT))
        samples.append(
            _engine_sample(
                engine,
                wall,
                tree,
                extra={"output": output, "output_chars": len(output)},
            )
        )
    return {
        "description": (
            "One short sentence per CLI call (fresh process + model load each call); "
            "median is the headline latency."
        ),
        "text": SHORT_TEXT,
        "warmup_output": warm_output,
        "summary": summarize(
            samples,
            [
                "wall_ms",
                "cpu_seconds",
                "cpu_percent",
                "peak_rss_bytes",
                "tree_peak_rss_bytes",
            ],
        ),
        "samples": samples,
    }


def measure_batch_sample(segments_count: int, threads: int) -> dict[str, Any]:
    payload = list(SEGMENTS[:segments_count])
    characters = sum(len(segment) for segment in payload)
    engine = new_engine(threads=threads)
    outputs, wall, tree = timed_engine_call(engine, lambda: engine.translate_batch(payload))
    returned = len(outputs)
    return _engine_sample(
        engine,
        wall,
        tree,
        extra={
            "segments": segments_count,
            "characters": characters,
            "returned_count": returned,
            "length_ok": returned == segments_count,
            "non_empty_outputs": sum(1 for value in outputs if value.strip()),
            "per_segment_ms": round(wall * 1000.0 / segments_count, 1),
            "segments_per_second": round(segments_count / wall, 2) if wall > 0 else 0.0,
            "chars_per_second": round(characters / wall, 1) if wall > 0 else 0.0,
        },
    )


def build_batch_entry(segments_count: int, samples: Sequence[dict[str, Any]]) -> dict[str, Any]:
    payload = SEGMENTS[:segments_count]
    return {
        "segments": segments_count,
        "characters": sum(len(segment) for segment in payload),
        "summary": summarize(
            samples,
            [
                "wall_ms",
                "per_segment_ms",
                "segments_per_second",
                "chars_per_second",
                "cpu_seconds",
                "cpu_percent",
                "peak_rss_bytes",
                "tree_peak_rss_bytes",
            ],
        ),
        "samples": list(samples),
    }


def measure_pipeline_batching(
    chunk_size: int, segments_count: int, threads: int
) -> dict[str, Any]:
    """Emulate the pipeline calling ``translate_batch`` in ``batch_size`` chunks."""
    payload = list(SEGMENTS[:segments_count])
    engine = new_engine(threads=threads)
    chunks = [payload[index : index + chunk_size] for index in range(0, len(payload), chunk_size)]

    def run_all() -> list[str]:
        collected: list[str] = []
        for chunk in chunks:
            collected.extend(engine.translate_batch(chunk))
        return collected

    outputs, wall, tree = timed_engine_call(engine, run_all)
    sample = _engine_sample(
        engine,
        wall,
        tree,
        extra={
            "segments": segments_count,
            "characters": sum(len(segment) for segment in payload),
            "batch_size": chunk_size,
            "cli_calls": len(chunks),
            "returned_count": len(outputs),
            "length_ok": len(outputs) == segments_count,
            "per_segment_ms": round(wall * 1000.0 / segments_count, 1),
            "segments_per_second": round(segments_count / wall, 2) if wall > 0 else 0.0,
        },
    )
    return {
        "description": (
            f"{segments_count} segments sent as {len(chunks)} calls of {chunk_size} segments "
            "(the current pipeline default batch_size=4). Each CLI call pays full startup "
            "and model-load cost."
        ),
        "summary": {"runs": 1, "single_sample": sample},
        "samples": [sample],
    }


def measure_thread_sweep(runs: int, threads_list: Sequence[int], segments_count: int = 10) -> list[dict[str, Any]]:
    payload = list(SEGMENTS[:segments_count])
    results: list[dict[str, Any]] = []
    for threads in threads_list:
        samples: list[dict[str, Any]] = []
        for _ in range(runs):
            engine = new_engine(threads=threads)
            outputs, wall, tree = timed_engine_call(
                engine, lambda: engine.translate_batch(payload)
            )
            samples.append(
                _engine_sample(
                    engine,
                    wall,
                    tree,
                    extra={
                        "threads": threads,
                        "segments": segments_count,
                        "returned_count": len(outputs),
                        "per_segment_ms": round(wall * 1000.0 / segments_count, 1),
                    },
                )
            )
        results.append(
            {
                "cpu_threads": threads,
                "segments": segments_count,
                "summary": summarize(
                    samples,
                    [
                        "wall_ms",
                        "per_segment_ms",
                        "cpu_seconds",
                        "cpu_percent",
                        "peak_rss_bytes",
                        "tree_peak_rss_bytes",
                    ],
                ),
                "samples": samples,
            }
        )
    return results


# -- correctness / representative outputs ----------------------------------
def measure_mapping_check(threads: int) -> dict[str, Any]:
    payload = list(MAPPING_SEGMENTS)
    engine = new_engine(threads=threads)
    outputs, wall, tree = timed_engine_call(
        engine, lambda: engine.translate_batch(payload)
    )
    rows: list[dict[str, Any]] = []
    matched = 0
    for index, (source, output) in enumerate(zip(payload, outputs)):
        expected = str(100 + index)
        ok = expected in output and len(outputs) == len(payload)
        matched += int(ok)
        rows.append(
            {
                "index": index,
                "source": source,
                "expected_number": expected,
                "output": output,
                "matched": ok,
            }
        )
    sample = _engine_sample(
        engine,
        wall,
        tree,
        extra={"segments": len(payload), "returned_count": len(outputs)},
    )
    return {
        "description": (
            "Batch line mapping: ten lines each carry a unique number; every output "
            "position must contain its own number (detects shifted lines)."
        ),
        "passed": matched == len(payload),
        "matched": matched,
        "total": len(payload),
        "summary": {"runs": 1, "single_sample": sample},
        "rows": rows,
    }


def measure_placeholder_survival(threads: int) -> dict[str, Any]:
    payload = [source for source, _markers in PLACEHOLDER_SAMPLES]
    engine = new_engine(threads=threads)
    outputs, wall, tree = timed_engine_call(
        engine, lambda: engine.translate_batch(payload)
    )
    rows: list[dict[str, Any]] = []
    for (source, markers), output in zip(PLACEHOLDER_SAMPLES, outputs):
        found = [marker for marker in markers if marker in output]
        missing = [marker for marker in markers if marker not in output]
        rows.append(
            {
                "source": source,
                "expected_markers": list(markers),
                "output": output,
                "found": found,
                "missing": missing,
            }
        )
    sample = _engine_sample(
        engine,
        wall,
        tree,
        extra={"segments": len(payload), "returned_count": len(outputs)},
    )
    return {
        "description": (
            "Engine-level placeholder survival on short synthetic sentences. The tiny "
            "model can drop/corrupt tokens in longer sentences; the pipeline's token "
            "protection, alternate styles and split-around fallback handle that, not "
            "the raw engine."
        ),
        "markers_found": sum(len(row["found"]) for row in rows),
        "markers_expected": sum(len(row["expected_markers"]) for row in rows),
        "summary": {"runs": 1, "single_sample": sample},
        "rows": rows,
    }


def measure_representative_samples(threads: int) -> dict[str, Any]:
    payload = list(REPRESENTATIVE_SAMPLES)
    engine = new_engine(threads=threads)
    outputs, wall, tree = timed_engine_call(
        engine, lambda: engine.translate_batch(payload)
    )
    rows = [
        {
            "category": category,
            "source": source,
            "output": output,
        }
        for category, source, output in zip(
            ("dialogue", "fantasy", "technical", "placeholders"), payload, outputs
        )
    ]
    sample = _engine_sample(
        engine,
        wall,
        tree,
        extra={"segments": len(payload), "returned_count": len(outputs)},
    )
    return {
        "description": "Representative en→fa outputs from one real batch call.",
        "summary": {"runs": 1, "single_sample": sample},
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 1) -> str:
    if value is None:
        return "–"
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _rss_mb(summary: dict[str, Any], *keys: str) -> str:
    values: list[float] = []
    for key in keys:
        block = summary.get(key)
        if isinstance(block, dict) and block.get("max"):
            values.append(float(block["max"]))
    return _fmt(max(values) / 1_048_576, 1) if values else "–"


def render_markdown(data: dict[str, Any]) -> str:
    env = data["environment"]
    engine = data["engine"]
    results = data["results"]
    lines: list[str] = []
    add = lines.append

    add("# Fex Translator — Engine Benchmark (measured)")
    add("")
    add(f"- Generated: `{data['generated_at']}` (UTC)")
    add(f"- Benchmark duration: {_fmt(data['duration_seconds'], 1)} s")
    add(f"- CPU: {env['cpu_model']} — {env['cpu_count']} logical CPUs, CPU-only")
    add(f"- OS / kernel: {env['os']} / {env['kernel']}")
    mem = env.get("memory") or {}
    if mem:
        add(
            f"- RAM: {_fmt(mem.get('total_bytes', 0) / 1_073_741_824, 1)} GiB total, "
            f"{_fmt(mem.get('available_bytes', 0) / 1_073_741_824, 1)} GiB available at start"
        )
    add(f"- Load average at start / end: {env.get('loadavg_start')} / {env.get('loadavg_end')}")
    add(f"- Python {env['python']}, psutil {env['psutil']}, Flatpak {env['flatpak_version']}")
    add(f"- Git: `{env.get('git', {}).get('commit', '')}` (dirty={env.get('git', {}).get('dirty')})")
    add("")
    add("## Engine and model")
    add("")
    add(f"- Engine: `{engine['name']}` — {engine['display_name']} v{engine['version']}")
    add(f"- License: {engine['license']}")
    add(f"- Backend: `{engine['backend']}`")
    add(f"- Model: {engine['model_name']}, {_fmt(engine['model_size_bytes'] / 1_000_000, 2)} MB on disk")
    add(f"- Model directory: `{engine['model_path']}`")
    flatpak_info = engine.get("flatpak_info") or {}
    if flatpak_info:
        add(
            "- Installed app: "
            + ", ".join(
                f"{label}={flatpak_info.get(key_key)}"
                for label, key_key in (
                    ("version", "version"),
                    ("license", "license"),
                    ("ref", "ref"),
                    ("origin", "origin"),
                    ("installation", "installation"),
                    ("commit", "commit"),
                )
                if flatpak_info.get(key_key)
            )
        )
    add("")
    add("| Model artifact | Size (bytes) | Size (MB) | SHA-256 |")
    add("|---|---:|---:|---|")
    for entry in engine.get("model_files", []):
        add(
            f"| `{entry['name']}` | {entry['size_bytes']:,} | "
            f"{entry['size_bytes'] / 1_000_000:.2f} | `{entry['sha256']}` |"
        )
    license_info = engine.get("model_license") or {}
    if license_info:
        add("")
        add(
            f"Model bundle license file: `{license_info.get('path')}` — "
            f"first line: `{license_info.get('first_line')}`"
        )
    add("")

    startup = results["cli_startup"]["summary"]
    probe = results["probe"]["summary"]
    short = results["short_text_latency"]["summary"]
    add("## Startup and latency")
    add("")
    add(
        "| Measurement | Runs | Min ms | Median ms | Mean ms | Max ms | Median CPU s | Median CPU % | Peak RSS (MB) |"
    )
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    add(
        f"| Probe (availability check) | {probe.get('runs', 0)} | "
        f"{_fmt(probe.get('wall_ms', {}).get('min'))} | "
        f"{_fmt(probe.get('wall_ms', {}).get('median'))} | "
        f"{_fmt(probe.get('wall_ms', {}).get('mean'))} | "
        f"{_fmt(probe.get('wall_ms', {}).get('max'))} | – | – | – |"
    )
    add(
        f"| CLI startup (`--version`, no translation) | {startup.get('runs', 0)} | "
        f"{_fmt(startup.get('wall_ms', {}).get('min'))} | "
        f"{_fmt(startup.get('wall_ms', {}).get('median'))} | "
        f"{_fmt(startup.get('wall_ms', {}).get('mean'))} | "
        f"{_fmt(startup.get('wall_ms', {}).get('max'))} | "
        f"{_fmt(startup.get('cpu_seconds', {}).get('median'), 3)} | "
        f"{_fmt(startup.get('cpu_percent', {}).get('median'))} | "
        f"{_rss_mb(startup, 'peak_rss_bytes')} |"
    )
    add(
        f"| Short text (`{results['short_text_latency']['text']}`) | {short.get('runs', 0)} | "
        f"{_fmt(short.get('wall_ms', {}).get('min'))} | "
        f"{_fmt(short.get('wall_ms', {}).get('median'))} | "
        f"{_fmt(short.get('wall_ms', {}).get('mean'))} | "
        f"{_fmt(short.get('wall_ms', {}).get('max'))} | "
        f"{_fmt(short.get('cpu_seconds', {}).get('median'), 3)} | "
        f"{_fmt(short.get('cpu_percent', {}).get('median'))} | "
        f"{_rss_mb(short, 'peak_rss_bytes', 'tree_peak_rss_bytes')} |"
    )
    add("")
    derived = None
    try:
        derived = float(short["wall_ms"]["median"]) - float(startup["wall_ms"]["median"])
    except Exception:
        derived = None
    if derived is not None:
        add(
            f"Derived model-load + inference overhead per short call: "
            f"**{_fmt(derived)} ms** (short-text median − CLI-startup median). "
            "Each call spawns a fresh process, so every call pays this cost."
        )
        add("")
    add(f"Short-text output: `{results['short_text_latency']['warmup_output']}`")
    add("")

    add("## Batch throughput")
    add("")
    add(
        "| Segments in one call | Runs | Median wall ms | Median per-segment ms | Median segments/s | Median chars/s | Median CPU s | Median CPU % | Peak RSS (MB) |"
    )
    add("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for size in ("1", "10", "50"):
        entry = results["batch_throughput"][size]
        summary = entry["summary"]
        add(
            f"| {size} | {summary.get('runs', 0)} | "
            f"{_fmt(summary.get('wall_ms', {}).get('median'))} | "
            f"{_fmt(summary.get('per_segment_ms', {}).get('median'))} | "
            f"{_fmt(summary.get('segments_per_second', {}).get('median'), 2)} | "
            f"{_fmt(summary.get('chars_per_second', {}).get('median'))} | "
            f"{_fmt(summary.get('cpu_seconds', {}).get('median'), 3)} | "
            f"{_fmt(summary.get('cpu_percent', {}).get('median'))} | "
            f"{_rss_mb(summary, 'peak_rss_bytes', 'tree_peak_rss_bytes')} |"
        )
    add("")
    add(
        "Batch lengths validated: "
        + ", ".join(
            f"{size}→{results['batch_throughput'][size]['samples'][0]['length_ok']}"
            for size in ("1", "10", "50")
        )
        + "."
    )
    add("")

    pipeline = results.get("pipeline_batching")
    if pipeline:
        add("## Pipeline-default batching (`batch_size=4`)")
        add("")
        sample = pipeline["samples"][0]
        single = results["batch_throughput"].get("50", {}).get("summary", {})
        add(
            "| Mode | Segments | CLI calls | Wall ms | Per-segment ms | CPU s | CPU % | Peak RSS (MB) |"
        )
        add("|---|---:|---:|---:|---:|---:|---:|---:|")
        add(
            f"| One batch call | 50 | 1 | "
            f"{_fmt(single.get('wall_ms', {}).get('median'))} | "
            f"{_fmt(single.get('per_segment_ms', {}).get('median'))} | "
            f"{_fmt(single.get('cpu_seconds', {}).get('median'), 3)} | "
            f"{_fmt(single.get('cpu_percent', {}).get('median'))} | "
            f"{_rss_mb(single, 'peak_rss_bytes', 'tree_peak_rss_bytes')} |"
        )
        add(
            f"| Pipeline chunks of {sample['batch_size']} | {sample['segments']} | "
            f"{sample['cli_calls']} | {_fmt(sample['wall_ms'])} | "
            f"{_fmt(sample['per_segment_ms'])} | {_fmt(sample['cpu_seconds'], 3)} | "
            f"{_fmt(sample['cpu_percent'])} | "
            f"{_rss_mb({'p': {'max': max(sample['peak_rss_bytes'], sample['tree_peak_rss_bytes'])}}, 'p')} |"
        )
        add("")
        add(pipeline["description"])
        add("")

    add("## CPU thread sweep (10-segment batch)")
    add("")
    add("| CPU threads | Runs | Median wall ms | Median per-segment ms | Median CPU s | Median CPU % | Peak RSS (MB) |")
    add("|---:|---:|---:|---:|---:|---:|---:|")
    for entry in results["thread_sweep"]:
        summary = entry["summary"]
        add(
            f"| {entry['cpu_threads']} | {summary.get('runs', 0)} | "
            f"{_fmt(summary.get('wall_ms', {}).get('median'))} | "
            f"{_fmt(summary.get('per_segment_ms', {}).get('median'))} | "
            f"{_fmt(summary.get('cpu_seconds', {}).get('median'), 3)} | "
            f"{_fmt(summary.get('cpu_percent', {}).get('median'))} | "
            f"{_rss_mb(summary, 'peak_rss_bytes', 'tree_peak_rss_bytes')} |"
        )
    add("")

    mapping = results["batch_mapping_check"]
    add("## Batch mapping check")
    add("")
    add(
        f"**{'PASS' if mapping['passed'] else 'FAIL'}** — {mapping['matched']}/{mapping['total']} "
        "positions carried their own number."
    )
    add("")
    add("| # | Source | Output | Matched |")
    add("|---:|---|---|---|")
    for row in mapping["rows"]:
        add(
            f"| {row['index']} | {row['source']} | {row['output']} | "
            f"{'yes' if row['matched'] else 'NO'} |"
        )
    add("")

    placeholders = results["placeholder_survival"]
    add("## Engine-level placeholder survival")
    add("")
    add(
        f"**{placeholders['markers_found']}/{placeholders['markers_expected']}** expected markers "
        "survived on short sentences (raw engine; pipeline protection is separate)."
    )
    add("")
    add("| Source | Output | Missing markers |")
    add("|---|---|---|")
    for row in placeholders["rows"]:
        add(
            f"| {row['source']} | {row['output']} | "
            f"{', '.join(row['missing']) if row['missing'] else '—'} |"
        )
    add("")

    representative = results["representative_samples"]
    add("## Representative translations")
    add("")
    add("| Category | Source | Output |")
    add("|---|---|---|")
    for row in representative["rows"]:
        add(f"| {row['category']} | {row['source']} | {row['output']} |")
    add("")
    add("## Notes")
    add("")
    for note in data.get("notes", []):
        add(f"- {note}")
    add("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure the real Fex Translator engine on this machine and write JSON + Markdown."
    )
    parser.add_argument(
        "--json",
        default="docs/engine_benchmark.json",
        help="Path for the JSON results ('' disables writing; default: docs/engine_benchmark.json).",
    )
    parser.add_argument(
        "--table",
        default="docs/engine_benchmark_table.md",
        help="Path for the Markdown table ('' disables writing; default: docs/engine_benchmark_table.md).",
    )
    parser.add_argument("--runs-short", type=int, default=5, help="Short-text latency runs (default 5).")
    parser.add_argument(
        "--runs-batch",
        type=int,
        default=5,
        help="Rounds per batch size; batch sizes are interleaved within each round (default 5).",
    )
    parser.add_argument("--runs-startup", type=int, default=3, help="CLI startup runs (default 3).")
    parser.add_argument("--runs-probe", type=int, default=3, help="Probe runs (default 3).")
    parser.add_argument("--runs-threads", type=int, default=2, help="Runs per thread setting (default 2).")
    parser.add_argument(
        "--threads",
        default="1,2,4",
        help="Comma-separated CPU thread counts for the sweep (default 1,2,4).",
    )
    parser.add_argument("--cpu-threads", type=int, default=2, help="Default threads for all other runs (default 2).")
    parser.add_argument(
        "--pipeline-batch-size",
        type=int,
        default=4,
        help="Chunk size for the pipeline-default batching run (default 4).",
    )
    parser.add_argument(
        "--skip-pipeline-batching",
        action="store_true",
        help="Skip the extra 50-segment run split into pipeline-sized chunks.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        import psutil  # noqa: F401
    except Exception:
        print("psutil is required for process-tree sampling.", file=sys.stderr)
        return 2
    try:
        threads_list = [int(part.strip()) for part in str(args.threads).split(",") if part.strip()]
    except ValueError:
        print("--threads must be a comma-separated list of integers.", file=sys.stderr)
        return 2
    if not threads_list:
        threads_list = [1, 2, 4]

    started_at = time.perf_counter()
    env = collect_environment()
    probe_engine = LocalTranslateEngine(probe_ttl=0.0)
    if not probe_engine.is_available():
        print(
            "LocalTranslate engine is not available: "
            + (probe_engine.get_status().error or probe_engine.get_status().detail),
            file=sys.stderr,
        )
        return 2
    engine_info = collect_engine_info(probe_engine)
    workload = collect_workload()

    def progress(message: str) -> None:
        print(f"[bench] {message}", flush=True)

    progress(f"engine {engine_info['name']} {engine_info['version']} | model {engine_info['model_size_bytes'] / 1_000_000:.1f} MB")

    progress("probe / availability")
    probe = measure_probe(max(1, args.runs_probe))
    progress(f"  median {probe['summary']['wall_ms']['median']:.0f} ms")

    progress("CLI startup (--version)")
    startup = measure_cli_startup(max(1, args.runs_startup), args.cpu_threads)
    progress(f"  median {startup['summary']['wall_ms']['median']:.0f} ms")

    progress("short-text latency")
    short = measure_short_latency(max(1, args.runs_short), args.cpu_threads)
    progress(f"  median {short['summary']['wall_ms']['median']:.0f} ms, peak RSS {_rss_mb(short['summary'], 'peak_rss_bytes', 'tree_peak_rss_bytes')} MB")

    batch_samples: dict[str, list[dict[str, Any]]] = {"1": [], "10": [], "50": []}
    for round_index in range(max(1, args.runs_batch)):
        for size in (1, 10, 50):
            progress(f"batch of {size} segments (round {round_index + 1}/{max(1, args.runs_batch)})")
            sample = measure_batch_sample(size, args.cpu_threads)
            batch_samples[str(size)].append(sample)
            progress(
                f"  {sample['wall_ms']:.0f} ms, {sample['per_segment_ms']:.1f} ms/segment, "
                f"peak RSS {max(sample['peak_rss_bytes'], sample['tree_peak_rss_bytes']) / 1_048_576:.1f} MB"
            )
    batch_results = {
        str(size): build_batch_entry(size, batch_samples[str(size)])
        for size in (1, 10, 50)
    }
    for size in (1, 10, 50):
        summary = batch_results[str(size)]["summary"]
        progress(
            f"batch {size} median: {summary['wall_ms']['median']:.0f} ms, "
            f"{summary['per_segment_ms']['median']:.1f} ms/segment, "
            f"peak RSS {_rss_mb(summary, 'peak_rss_bytes', 'tree_peak_rss_bytes')} MB"
        )

    progress("CPU thread sweep")
    thread_sweep = measure_thread_sweep(max(1, args.runs_threads), threads_list)

    pipeline_batching = None
    if not args.skip_pipeline_batching:
        progress(f"pipeline-default batching ({args.pipeline_batch_size}-segment chunks over 50 segments)")
        pipeline_batching = measure_pipeline_batching(
            max(1, args.pipeline_batch_size), 50, args.cpu_threads
        )
        sample = pipeline_batching["samples"][0]
        progress(
            f"  {sample['cli_calls']} CLI calls, {sample['wall_ms']:.0f} ms total, "
            f"{sample['per_segment_ms']:.1f} ms/segment"
        )

    progress("batch mapping check")
    mapping = measure_mapping_check(args.cpu_threads)
    progress(f"  {'PASS' if mapping['passed'] else 'FAIL'} ({mapping['matched']}/{mapping['total']})")

    progress("engine-level placeholder survival")
    placeholder = measure_placeholder_survival(args.cpu_threads)
    progress(
        f"  {placeholder['markers_found']}/{placeholder['markers_expected']} markers survived"
    )

    progress("representative samples")
    representative = measure_representative_samples(args.cpu_threads)

    env["loadavg_end"] = _loadavg()
    try:
        import psutil

        vm = psutil.virtual_memory()
        env["memory_end"] = {
            "available_bytes": int(vm.available),
            "used_bytes": int(vm.used),
        }
    except Exception:
        env["memory_end"] = {}
    env["git"] = collect_git_info()

    duration = time.perf_counter() - started_at
    data: dict[str, Any] = {
        "schema": "fex-engine-benchmark/1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_seconds": round(duration, 1),
        "environment": env,
        "engine": engine_info,
        "workload": workload,
        "configuration": {
            "cpu_threads": int(args.cpu_threads),
            "threads_sweep": threads_list,
            "runs_short": int(args.runs_short),
            "runs_batch": int(args.runs_batch),
            "runs_startup": int(args.runs_startup),
            "runs_probe": int(args.runs_probe),
            "runs_threads": int(args.runs_threads),
            "pipeline_batch_size": int(args.pipeline_batch_size),
            "pipeline_batching_measured": pipeline_batching is not None,
            "sampler_interval_seconds": 0.02,
            "warmup_policy": "one unrecorded short-text call before short/batch measurements",
        },
        "results": {
            "probe": probe,
            "cli_startup": startup,
            "short_text_latency": short,
            "batch_throughput": batch_results,
            "thread_sweep": thread_sweep,
            "pipeline_batching": pipeline_batching,
            "batch_mapping_check": mapping,
            "placeholder_survival": placeholder,
            "representative_samples": representative,
        },
        "notes": [
            "All numbers are measured on this machine in one sequential run; nothing is estimated or invented.",
            "LocalTranslate loads the model inside each short-lived CLI process, so every call pays CLI startup + model load; there is no warm resident model.",
            "CPU seconds and process-tree peak RSS come from a 20 ms psutil poller over the CLI descendants; CPU is approximate for very short-lived helper processes.",
            "GNU time / RUSAGE_CHILDREN only see the direct flatpak launcher (~20 MB RSS, ~0.1 s CPU) and are not used for the headline numbers.",
            "The short-text latency includes a preceding unrecorded warm-up call; batches were measured after that warm-up without per-batch warm-up.",
            "Batch sizes 1/10/50 are measured in interleaved rounds (1, 10, 50, 1, 10, 50, …) so drift in system load affects all sizes similarly.",
            "Thread limits are applied with taskset (selected CPUs) plus OMP_NUM_THREADS / OPENBLAS_NUM_THREADS / MKL_NUM_THREADS (host and Flatpak --env).",
            "Load average before/after is recorded because other work on the desktop can add noise; compare medians rather than single runs.",
            "The batch_mapping_check and placeholder_survival results are single runs used as correctness/quality evidence, not timing benchmarks.",
        ],
    }

    table = render_markdown(data)

    print()
    print(table)

    written: list[str] = []
    if args.json:
        json_path = Path(args.json)
        if not json_path.is_absolute():
            json_path = ROOT / json_path
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        written.append(str(json_path))
    if args.table:
        table_path = Path(args.table)
        if not table_path.is_absolute():
            table_path = ROOT / table_path
        table_path.parent.mkdir(parents=True, exist_ok=True)
        table_path.write_text(table + "\n", encoding="utf-8")
        written.append(str(table_path))
    if written:
        print()
        print("Wrote:")
        for path in written:
            print(f"  {path}")
    print(f"\nDone in {duration:.1f} s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
