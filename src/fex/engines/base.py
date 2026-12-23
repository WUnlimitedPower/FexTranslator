"""Base contract and shared helpers for Fex Translator translation engines.

Every engine is a small, offline adapter that turns English text into Persian.
The public surface is defined by :class:`fex.core.contracts.TranslationEngineProtocol`
and documented in ``docs/ARCHITECTURE.md`` §5.

The helpers here deliberately contain no engine-specific logic:

* :func:`resolve_options` normalises the loosely-typed ``options`` argument that
  the pipeline, CLI and tests may pass (``None``, a mapping, a dataclass or any
  duck-typed settings object).
* :func:`current_rss_bytes` reports the memory of the *current* Python process.
* :class:`PeakRssSampler` samples the resident set size of a short-lived child
  process tree (LocalTranslate runs as a CLI child per call) without adding a
  hard dependency on ``psutil``.

Nothing in this module imports Qt, the pipeline, storage or the network.
"""

from __future__ import annotations

import abc
import os
import threading
import time
from dataclasses import dataclass, fields
from typing import Any, Mapping, Sequence

from fex.core.contracts import (
    EngineInfo,
    EngineMemory,
    EngineStatus,
    TranslationOptions,
)
from fex.core.errors import EngineError, EngineUnavailableError

__all__ = [
    "TranslationEngine",
    "PeakRssSampler",
    "current_rss_bytes",
    "resolve_options",
    "clean_error_text",
]


# ---------------------------------------------------------------------------
# Options normalisation
# ---------------------------------------------------------------------------
def resolve_options(options: Any = None) -> TranslationOptions:
    """Return a :class:`TranslationOptions` for ``None`` / mapping / duck types.

    The engine layer must never fail because a caller passed a plain dict or a
    settings object instead of the shared dataclass.  Unknown keys are ignored
    by :meth:`TranslationOptions.from_mapping`.
    """
    if options is None:
        return TranslationOptions()
    if isinstance(options, TranslationOptions):
        return options
    if isinstance(options, Mapping):
        return TranslationOptions.from_mapping(options)
    # Duck-typed object (SimpleNamespace, a settings model, ...).  Only copy
    # fields that the shared contract knows about.
    known = {f.name for f in fields(TranslationOptions)}
    data: dict[str, Any] = {}
    for name in known:
        if hasattr(options, name):
            value = getattr(options, name)
            if value is not None:
                data[name] = value
    return TranslationOptions.from_mapping(data) if data else TranslationOptions()


def clean_error_text(text: str, *, limit: int = 400) -> str:
    """Collapse whitespace and truncate engine diagnostics.

    Error messages are shown in the GUI and stored in logs; they must stay
    short and must never include the user's source text.  Callers only pass
    stderr/stdout diagnostics of the CLI process here.
    """
    cleaned = " ".join((text or "").split())
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned


# ---------------------------------------------------------------------------
# Memory helpers
# ---------------------------------------------------------------------------
def current_rss_bytes() -> int:
    """Resident set size of the current Python process, in bytes."""
    try:
        import psutil  # type: ignore

        return int(psutil.Process().memory_info().rss)
    except Exception:
        pass
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            pages = int(handle.read().split()[1])
        return pages * int(os.sysconf("SC_PAGE_SIZE"))
    except Exception:
        return 0


class PeakRssSampler:
    """Sample the summed RSS of a child process tree while it runs.

    ``LocalTranslate`` is a Flatpak CLI: ``flatpak run`` spawns ``bwrap`` and
    the real ``localtranslate`` process, and the model is loaded into that
    grandchild.  ``resource.getrusage(RUSAGE_CHILDREN).ru_maxrss`` only sees
    the direct ``flatpak`` launcher (~19 MB on the development machine), which
    would badly under-report the real footprint.  Polling the process tree with
    ``psutil`` gives an honest peak (~180–220 MB measured; see
    ``docs/ENGINE_RESEARCH.md``).

    If ``psutil`` is unavailable the sampler degrades to a no-op and reports 0.
    """

    def __init__(self, interval: float = 0.04) -> None:
        self._interval = max(0.01, float(interval))
        self._pid: int | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._peak = 0
        self._current = 0
        self._available = False

    # -- lifecycle ---------------------------------------------------------
    def start(self, pid: int) -> "PeakRssSampler":
        self._pid = int(pid)
        try:
            import psutil  # type: ignore  # noqa: F401

            self._available = True
        except Exception:
            self._available = False
            return self
        self._stop.clear()
        self._sample()
        self._thread = threading.Thread(
            target=self._loop, name="fex-engine-rss", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> int:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None
        self._sample()
        return self.peak

    # -- sampling ----------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self._sample()

    def _sample(self) -> None:
        if not self._available or self._pid is None:
            return
        try:
            import psutil  # type: ignore

            root = psutil.Process(self._pid)
            processes = [root]
            try:
                processes.extend(root.children(recursive=True))
            except Exception:
                pass
            total = 0
            for proc in processes:
                try:
                    if proc.is_running():
                        total += int(proc.memory_info().rss)
                except Exception:
                    continue
            with self._lock:
                self._current = total
                if total > self._peak:
                    self._peak = total
        except Exception:
            # Process already exited (normal for a short CLI call).
            return

    @property
    def peak(self) -> int:
        with self._lock:
            return self._peak

    @property
    def current(self) -> int:
        with self._lock:
            return self._current


# ---------------------------------------------------------------------------
# Engine base class
# ---------------------------------------------------------------------------
@dataclass
class EngineCapabilities:
    """Static description of an engine, used by the manager and About page."""

    supports_batch: bool = True
    supports_context: bool = False
    offline: bool = True
    kind: str = "neural_mt"


class TranslationEngine(abc.ABC):
    """Abstract translation engine (see ``docs/ARCHITECTURE.md`` §5).

    Subclasses implement the seven contract methods.  The base class provides
    the shared lock, call accounting and error bookkeeping so that every
    engine serialises its calls (golden rule 3: one engine copy at a time).
    """

    name: str = "base"
    display_name: str = "Base engine"
    kind: str = "neural_mt"
    license: str = ""
    backend: str = ""
    description: str = ""
    offline: bool = True
    supports_batch: bool = True
    supports_context: bool = False

    def __init__(self) -> None:
        # Re-entrant so a fallback inside ``translate_batch`` may call
        # ``translate`` on the same engine without deadlocking.
        self._lock = threading.RLock()
        self._initialized = False
        self._last_error = ""
        self._active_calls = 0
        self._call_count = 0

    # -- contract ----------------------------------------------------------
    @abc.abstractmethod
    def initialize(self) -> None:
        """Probe the engine and prepare it for use.

        Raises :class:`EngineUnavailableError` when the engine cannot be used.
        """

    @abc.abstractmethod
    def is_available(self) -> bool:
        """Cheap, cached availability probe (binary + model present)."""

    @abc.abstractmethod
    def translate(self, text: str, options: TranslationOptions | None = None) -> str:
        """Translate ``text`` (may be multi-line) and return Persian text."""

    @abc.abstractmethod
    def translate_batch(
        self, segments: Sequence[str], options: TranslationOptions | None = None
    ) -> list[str]:
        """Translate single-line ``segments``; returns exactly ``len(segments)``."""

    @abc.abstractmethod
    def get_status(self) -> EngineStatus:
        """Current status for the dashboard / About page."""

    @abc.abstractmethod
    def get_memory_usage(self) -> EngineMemory:
        """Honest memory report for the monitoring layer."""

    @abc.abstractmethod
    def unload(self) -> None:
        """Release any resident model / state held by the engine."""

    # -- shared conveniences ----------------------------------------------
    def info(self) -> EngineInfo:
        """Lightweight :class:`EngineInfo` built from the current status."""
        status = self.get_status()
        return EngineInfo(
            name=status.name or self.name,
            display_name=status.display_name or self.display_name,
            kind=status.kind or self.kind,
            description=self.description,
            license=status.license or self.license,
            backend=status.backend or self.backend,
            offline=bool(status.offline),
            model_size_bytes=int(status.model_size_bytes or 0),
            model_path=status.model_path or "",
            available=bool(status.available),
        )

    def _ensure_available(self) -> None:
        """Raise :class:`EngineUnavailableError` when the engine cannot run."""
        if not self.is_available():
            detail = self._last_error or self._unavailable_reason()
            raise EngineUnavailableError(detail)

    def _unavailable_reason(self) -> str:
        try:
            status = self.get_status()
        except Exception:  # pragma: no cover - defensive
            return f"{self.display_name} is not available."
        return status.error or status.detail or f"{self.display_name} is not available."

    def _record_error(self, message: str) -> None:
        self._last_error = clean_error_text(message) if message else ""

    def _record_success(self) -> None:
        self._last_error = ""

    @property
    def initialized(self) -> bool:
        return self._initialized

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def call_count(self) -> int:
        return self._call_count

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} name={self.name!r} initialized={self._initialized}>"


def wrap_engine_error(exc: BaseException, *, engine: str) -> EngineError:
    """Convert an unexpected exception into an :class:`EngineError`.

    Keeps the original exception as ``__cause__`` and never leaks user text
    into the message (only the exception class and a short description).
    """
    if isinstance(exc, EngineError):
        return exc
    detail = clean_error_text(f"{type(exc).__name__}: {exc}", limit=200)
    return EngineError(f"{engine} failed: {detail}")


def utc_timestamp() -> str:
    """ISO-8601 UTC timestamp for benchmark records and diagnostics."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
