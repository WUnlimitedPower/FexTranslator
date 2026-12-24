"""LocalTranslate CLI adapter — the primary Fex Translator engine.

LocalTranslate (Flatpak ``dev.ters.LocalTranslate``, 0.6.0) ships an official
CLI mode that reads text from stdin and writes translated lines to stdout::

    flatpak run --command=localtranslate dev.ters.LocalTranslate --from en --to fa

This module drives that CLI only — no GUI automation, no Flatpak internals and
no private APIs.  Everything observed about the CLI's behaviour (documented in
``docs/ENGINE_RESEARCH.md``) is encoded here:

* The model is loaded inside the short-lived CLI process and exits with it, so
  there is **no resident model** between calls.  ``get_memory_usage()`` reports
  the peak RSS of the CLI process tree sampled during calls instead of
  pretending the model stays loaded.
* Input is sent as ``"\\n".join(lines)`` (no trailing newline); the CLI answers
  one translated line per input line, followed by a single newline.
* Empty / whitespace-only input is never sent: the CLI answers blank stdin
  with ``Language pair "enfa" not available.`` on stdout and exit code 0.
* The CLI reports its own errors on **stdout** with exit code 0, so output is
  validated for known error patterns before it is trusted.
* Blank lines, indentation, numbers and placeholder-looking tokens survive the
  round trip and are preserved by the adapter.

Calls are serialised with a re-entrant lock.  Batch line mapping is validated;
if the CLI returns the wrong number of lines the adapter retries line by line
before failing, so translations are never shifted onto the wrong segment.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from fex.core.contracts import (
    EngineMemory,
    EngineStatus,
    TranslationOptions,
)
from fex.core.errors import (
    EngineError,
    EngineTimeoutError,
    EngineUnavailableError,
)
from fex.engines.base import (
    PeakRssSampler,
    TranslationEngine,
    clean_error_text,
    current_rss_bytes,
    resolve_options,
    wrap_engine_error,
)

__all__ = ["LocalTranslateEngine"]

DEFAULT_APP_ID = "dev.ters.LocalTranslate"
DEFAULT_COMMAND_NAME = "localtranslate"
DEFAULT_SOURCE_LANG = "en"
DEFAULT_TARGET_LANG = "fa"

#: Model files shipped for an ``en→fa`` pair inside the Flatpak (≈21.6 MB).
MODEL_DIR_RELATIVE = Path("files") / "share" / "localtranslate" / "models" / "firefox"

#: Default chunking limits for one CLI call.  A call costs ~1.5 s of Flatpak +
#: model start-up regardless of size, so generous chunks are much faster than
#: tiny ones; the limits only bound worst-case runtime and memory.
DEFAULT_MAX_LINES_PER_CALL = 500
DEFAULT_MAX_CHARS_PER_CALL = 60_000
DEFAULT_BASE_TIMEOUT = 20.0
MAX_TIMEOUT = 600.0
DEFAULT_PROBE_TTL = 30.0

_APP_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_COMMAND_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_LANG_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")

#: Output lines the CLI prints instead of a translation (exit code 0!).
_ERROR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"language pair\s+\"?[^\"]*\"?\s+not available", re.IGNORECASE),
    re.compile(r"language\s+<<.*not found", re.IGNORECASE),
    re.compile(r"^usage:", re.IGNORECASE),
    re.compile(r"unknown option", re.IGNORECASE),
    re.compile(r"^localtranslate:.*error", re.IGNORECASE),
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------
@dataclass
class _Probe:
    """Result of probing the Flatpak installation."""

    available: bool = False
    error: str = ""
    detail: str = ""
    version: str = ""
    install_dir: str = ""
    model_path: str = ""
    model_size_bytes: int = 0
    model_files: tuple[str, ...] = ()
    expected_model_files: tuple[str, ...] = ()


class _BatchMappingError(EngineError):
    """The CLI answered with a different number of lines than requested."""

    def __init__(self, message: str, *, raw: str = "", expected: int = 0, got: int = 0) -> None:
        super().__init__(message)
        self.raw = raw
        self.expected = expected
        self.got = got


def _looks_like_error(line: str) -> bool:
    text = (line or "").strip()
    if not text:
        return False
    return any(pattern.search(text) for pattern in _ERROR_PATTERNS)


def _find_error_line(text: str) -> str:
    for line in (text or "").splitlines():
        if _looks_like_error(line):
            return line.strip()
    return ""


def _mentions_unknown_option(text: str) -> bool:
    lowered = (text or "").lower()
    if "unknown option" in lowered:
        return True
    return "--env" in lowered and "unknown" in lowered


def _salvage_single_line(raw: str) -> str:
    """Join wrapped output for a single input line into one string."""
    lines = [line.strip() for line in (raw or "").splitlines() if line.strip()]
    return " ".join(lines)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class LocalTranslateEngine(TranslationEngine):
    """Official CLI adapter for the installed LocalTranslate Flatpak app."""

    name = "localtranslate"
    display_name = "LocalTranslate (Firefox models)"
    kind = "neural_mt"
    backend = "flatpak:dev.ters.LocalTranslate — localtranslate CLI"
    license = "GPL-3.0-only (LocalTranslate app); MPL-2.0 (Firefox translation models)"
    description = (
        "Offline English→Persian neural machine translation using the official CLI of the "
        "installed LocalTranslate Flatpak app (Firefox Translations models). The model is "
        "loaded per CLI call and released when the process exits."
    )
    offline = True
    supports_batch = True
    supports_context = False

    def __init__(
        self,
        *,
        app_id: str = DEFAULT_APP_ID,
        command_name: str = DEFAULT_COMMAND_NAME,
        source_lang: str = DEFAULT_SOURCE_LANG,
        target_lang: str = DEFAULT_TARGET_LANG,
        flatpak_bin: str | None = None,
        timeout_seconds: float | None = None,
        max_lines_per_call: int = DEFAULT_MAX_LINES_PER_CALL,
        max_chars_per_call: int = DEFAULT_MAX_CHARS_PER_CALL,
        use_taskset: bool = True,
        track_memory: bool = True,
        probe_ttl: float = DEFAULT_PROBE_TTL,
    ) -> None:
        super().__init__()
        # Validate every value that becomes a command-line argument.  The CLI
        # is always executed with ``shell=False``; this is a second layer that
        # also keeps ``--from``/``--to`` from looking like options.
        if not _APP_ID_RE.match(app_id or ""):
            raise ValueError(f"Invalid Flatpak application id: {app_id!r}")
        if not _COMMAND_RE.match(command_name or ""):
            raise ValueError(f"Invalid LocalTranslate command name: {command_name!r}")
        source = (source_lang or "").strip().lower()
        target = (target_lang or "").strip().lower()
        if not _LANG_RE.match(source) or not _LANG_RE.match(target):
            raise ValueError(f"Invalid language code(s): {source_lang!r} → {target_lang!r}")

        self.app_id = app_id
        self.command_name = command_name
        self.source_lang = source
        self.target_lang = target
        self.flatpak_bin = flatpak_bin
        self.timeout_seconds = None if timeout_seconds is None else max(1.0, float(timeout_seconds))
        self.max_lines_per_call = max(1, int(max_lines_per_call))
        self.max_chars_per_call = max(256, int(max_chars_per_call))
        self.use_taskset = bool(use_taskset)
        self.track_memory = bool(track_memory)
        self.probe_ttl = max(0.0, float(probe_ttl))

        self._probe_lock = threading.Lock()
        self._probe_cache: _Probe | None = None
        self._probe_at = 0.0
        self._last_peak_rss = 0
        self._active_sampler: PeakRssSampler | None = None
        # Flatpak ``run --env=...`` is supported by every current release, but
        # older Flatpak builds reject the option.  When that happens the
        # capability is disabled for the lifetime of this engine instance so
        # later calls do not repeat the failing command.
        self._env_flags_supported = True

    # ------------------------------------------------------------------ probe
    def _model_filenames(self) -> tuple[str, ...]:
        pair = f"{self.source_lang}{self.target_lang}"
        return (
            f"model.{pair}.intgemm.alphas.bin",
            f"lex.50.50.{pair}.s2t.bin",
            f"vocab.{pair}.spm",
        )

    def _flatpak_path(self) -> str | None:
        if self.flatpak_bin:
            return self.flatpak_bin
        return shutil.which("flatpak")

    def _taskset_path(self) -> str | None:
        if not self.use_taskset:
            return None
        return shutil.which("taskset")

    def _run_probe(self) -> _Probe:
        flatpak = self._flatpak_path()
        if not flatpak:
            return _Probe(
                available=False,
                error="flatpak is not installed",
                detail=(
                    "flatpak was not found on PATH. Install LocalTranslate "
                    f"(flatpak install flathub {self.app_id}) to enable the primary engine."
                ),
                expected_model_files=self._model_filenames(),
            )

        env = os.environ.copy()
        try:
            info = subprocess.run(
                [flatpak, "info", self.app_id],
                capture_output=True,
                text=True,
                timeout=10,
                env=env,
            )
        except FileNotFoundError:
            return _Probe(
                available=False,
                error="flatpak executable was not found",
                detail="The configured flatpak executable does not exist.",
                expected_model_files=self._model_filenames(),
            )
        except subprocess.TimeoutExpired:
            return _Probe(
                available=False,
                error="flatpak info timed out",
                detail="The Flatpak daemon did not answer within 10 seconds.",
                expected_model_files=self._model_filenames(),
            )
        except OSError as exc:
            return _Probe(
                available=False,
                error=clean_error_text(f"flatpak could not be executed: {exc}"),
                detail="Flatpak is installed but could not be started.",
                expected_model_files=self._model_filenames(),
            )

        if info.returncode != 0:
            return _Probe(
                available=False,
                error=f"LocalTranslate Flatpak app is not installed ({self.app_id})",
                detail=(
                    f"Install it with: flatpak install flathub {self.app_id}. "
                    f"Probe output: {clean_error_text(info.stderr or info.stdout, limit=200)}"
                ),
                expected_model_files=self._model_filenames(),
            )

        version = ""
        for line in (info.stdout or "").splitlines():
            if line.strip().lower().startswith("version:"):
                version = line.split(":", 1)[1].strip()
                break

        install_dir = ""
        try:
            location = subprocess.run(
                [flatpak, "info", "--show-location", self.app_id],
                capture_output=True,
                text=True,
                timeout=10,
                env=env,
            )
            if location.returncode == 0 and (location.stdout or "").strip():
                install_dir = location.stdout.strip().splitlines()[0].strip()
        except Exception:
            install_dir = ""

        model_path = ""
        model_size = 0
        found: list[str] = []
        expected = self._model_filenames()
        model_dir_exists = False
        registry_present = False
        if install_dir:
            model_dir = Path(install_dir) / MODEL_DIR_RELATIVE
            model_path = str(model_dir)
            try:
                model_dir_exists = model_dir.is_dir()
            except OSError:
                model_dir_exists = False
            for filename in expected:
                candidate = model_dir / filename
                try:
                    if candidate.is_file():
                        found.append(filename)
                        model_size += candidate.stat().st_size
                except OSError:
                    continue
            try:
                registry_present = (model_dir / "registry.json").is_file()
            except OSError:
                registry_present = False

        pair_label = f"{self.source_lang}→{self.target_lang}"
        if len(found) == len(expected) and registry_present:
            detail = (
                f"LocalTranslate {version or 'unknown version'} found; official CLI mode "
                f"(`flatpak run --command={self.command_name}`); model files: "
                f"{len(found)}/{len(expected)} ({model_size / 1_000_000:.1f} MB) under {model_path}."
            )
            error = ""
            available = True
        elif model_dir_exists:
            # The app is installed and its model directory is readable, but the
            # requested pair is missing or incomplete.  The CLI cannot serve it,
            # so report unavailable (this lets the manager fall back to another
            # engine instead of failing every translation).
            missing = [name for name in expected if name not in found]
            if not found:
                error = (
                    f"LocalTranslate {version or 'unknown version'} is installed but the "
                    f"{pair_label} model files are missing under {model_path}."
                )
            else:
                missing_label = ", ".join(missing) if missing else "registry.json"
                error = (
                    f"LocalTranslate {version or 'unknown version'} is installed but the "
                    f"{pair_label} model is incomplete under {model_path} "
                    f"(missing: {missing_label})."
                )
            detail = error + " Translation is unavailable until the Flatpak app is reinstalled."
            available = False
        else:
            # The installation directory (or its model directory) could not be
            # inspected — e.g. an unusual Flatpak layout or a permission issue.
            # Do not mark the engine unavailable on a guess: let the CLI itself
            # be the source of truth.
            detail = (
                f"LocalTranslate {version or 'unknown version'} found; official CLI mode "
                f"(`flatpak run --command={self.command_name}`). The {pair_label} model files "
                "could not be verified under the Flatpak install; the CLI will report an "
                "error if the model is missing."
            )
            error = ""
            available = True

        return _Probe(
            available=available,
            error=error,
            detail=detail,
            version=version,
            install_dir=install_dir,
            model_path=model_path,
            model_size_bytes=model_size,
            model_files=tuple(found),
            expected_model_files=expected,
        )

    def _probe(self, *, force: bool = False) -> _Probe:
        now = time.monotonic()
        with self._probe_lock:
            if (
                not force
                and self._probe_cache is not None
                and now - self._probe_at < self.probe_ttl
            ):
                return self._probe_cache
            probe = self._run_probe()
            self._probe_cache = probe
            self._probe_at = now
            return probe

    # ------------------------------------------------------------- contract
    def is_available(self) -> bool:
        return self._probe().available

    def initialize(self) -> None:
        with self._lock:
            probe = self._probe(force=True)
            if not probe.available:
                message = probe.error or probe.detail or "LocalTranslate is not available."
                self._record_error(message)
                self._initialized = False
                raise EngineUnavailableError(message)
            self._initialized = True
            self._record_success()

    def translate(self, text: str, options: TranslationOptions | None = None) -> str:
        if text is None:
            return ""
        if not isinstance(text, str):
            text = str(text)
        if not text.strip():
            # The CLI answers blank stdin with an error message on stdout, so
            # whitespace-only text is returned unchanged without spawning it.
            return text
        opts = resolve_options(options)
        with self._lock:
            self._ensure_ready()
            self._active_calls += 1
            try:
                eol, parts = self._split_text(text)
                translated_parts = self._translate_parts(parts, opts)
                result = eol.join(translated_parts)
                self._record_success()
                self._call_count += 1
                return result
            except EngineError as exc:
                self._record_error(str(exc))
                raise
            except Exception as exc:  # pragma: no cover - defensive
                error = wrap_engine_error(exc, engine=self.name)
                self._record_error(str(error))
                raise error from exc
            finally:
                self._active_calls -= 1

    def translate_batch(
        self, segments: Sequence[str], options: TranslationOptions | None = None
    ) -> list[str]:
        items = [
            "" if segment is None else (segment if isinstance(segment, str) else str(segment))
            for segment in segments
        ]
        if not items:
            return []
        opts = resolve_options(options)
        with self._lock:
            self._ensure_ready()
            self._active_calls += 1
            try:
                results = self._translate_segments(items, opts)
                self._record_success()
                self._call_count += 1
                return results
            except EngineError as exc:
                self._record_error(str(exc))
                raise
            except Exception as exc:  # pragma: no cover - defensive
                error = wrap_engine_error(exc, engine=self.name)
                self._record_error(str(error))
                raise error from exc
            finally:
                self._active_calls -= 1

    def get_status(self) -> EngineStatus:
        probe = self._probe()
        with self._lock:
            busy = self._active_calls > 0
            initialized = self._initialized
            last_error = self._last_error
        if not probe.available:
            state = "unavailable"
        elif busy:
            state = "busy"
        elif initialized:
            state = "ready"
        else:
            state = "idle"
        detail = (
            probe.detail
            + " The model loads inside each short-lived CLI process and exits with it; "
            "no model memory stays resident between calls."
        )
        return EngineStatus(
            name=self.name,
            display_name=self.display_name,
            available=probe.available,
            ready=bool(probe.available and initialized),
            model_loaded=busy,
            model_name=f"Firefox Translations {self.source_lang}→{self.target_lang} (intgemm alphas)",
            model_size_bytes=probe.model_size_bytes,
            model_path=probe.model_path,
            backend=self.backend,
            version=probe.version,
            error=last_error or probe.error,
            detail=detail.strip(),
            supports_batch=True,
            supports_context=False,
            kind=self.kind,
            license=self.license,
            offline=True,
            state=state,
        )

    def get_memory_usage(self) -> EngineMemory:
        probe = self._probe()
        sampler = self._active_sampler
        current_child = sampler.current if sampler is not None else 0
        peak = self._last_peak_rss
        if sampler is not None:
            peak = max(peak, sampler.peak)
        return EngineMemory(
            rss_bytes=current_rss_bytes(),
            child_rss_bytes=current_child,
            peak_rss_bytes=peak,
            model_bytes=probe.model_size_bytes,
            detail=(
                "LocalTranslate runs as a short-lived Flatpak CLI process per call; the model "
                "is not resident between calls. peak_rss_bytes is the peak RSS of the CLI "
                "process tree sampled during calls; model_bytes is the on-disk model size."
            ),
        )

    def unload(self) -> None:
        # Nothing stays loaded: each call's CLI process has already exited.
        # Waiting for the lock ensures an in-flight call finishes first.
        with self._lock:
            self._initialized = False

    # -------------------------------------------------------------- internals
    def _ensure_ready(self) -> None:
        try:
            self._ensure_available()
        except EngineError as exc:
            self._record_error(str(exc))
            raise
        self._initialized = True

    @staticmethod
    def _split_text(text: str) -> tuple[str, list[str]]:
        """Split text into lines, remembering whether it used CRLF endings."""
        uses_crlf = "\r\n" in text
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        eol = "\r\n" if uses_crlf else "\n"
        return eol, normalized.split("\n")

    def _translate_parts(self, parts: list[str], options: TranslationOptions) -> list[str]:
        indexes = [i for i, part in enumerate(parts) if part.strip()]
        if not indexes:
            return list(parts)
        translated = self._translate_lines([parts[i] for i in indexes], options)
        result = list(parts)
        for index, value in zip(indexes, translated):
            result[index] = value
        return result

    def _translate_segments(self, segments: list[str], options: TranslationOptions) -> list[str]:
        layouts: list[tuple[str, list[str]] | None] = [
            self._split_text(segment) if segment.strip() else None for segment in segments
        ]
        flat: list[str] = []
        refs: list[tuple[int, int]] = []
        for seg_index, layout in enumerate(layouts):
            if layout is None:
                continue
            _eol, parts = layout
            for part_index, part in enumerate(parts):
                if part.strip():
                    flat.append(part)
                    refs.append((seg_index, part_index))
        translated = self._translate_lines(flat, options) if flat else []
        if len(translated) != len(refs):
            raise EngineError(
                f"Internal batch mapping error: {len(translated)} translations for {len(refs)} lines."
            )
        rebuilt: dict[int, list[str]] = {}
        for seg_index, layout in enumerate(layouts):
            if layout is not None:
                rebuilt[seg_index] = list(layout[1])
        for (seg_index, part_index), value in zip(refs, translated):
            rebuilt[seg_index][part_index] = value
        results: list[str] = []
        for seg_index, segment in enumerate(segments):
            layout = layouts[seg_index]
            if layout is None:
                # Empty / whitespace-only segment: preserved untouched.
                results.append(segment)
            else:
                eol, _parts = layout
                results.append(eol.join(rebuilt[seg_index]))
        if len(results) != len(segments):
            raise EngineError(
                f"Internal batch mapping error: {len(results)} results for {len(segments)} segments."
            )
        return results

    def _chunk(self, lines: list[str]) -> Iterable[list[str]]:
        chunk: list[str] = []
        chars = 0
        for line in lines:
            size = len(line) + 1  # newline separator
            if chunk and (
                len(chunk) >= self.max_lines_per_call
                or chars + size > self.max_chars_per_call
            ):
                yield chunk
                chunk = []
                chars = 0
            chunk.append(line)
            chars += size
        if chunk:
            yield chunk

    def _translate_lines(self, lines: list[str], options: TranslationOptions) -> list[str]:
        """Translate non-blank single lines, preserving order and count."""
        if not lines:
            return []
        result: list[str] = []
        for chunk in self._chunk(lines):
            try:
                result.extend(self._invoke(chunk, options))
            except _BatchMappingError as exc:
                result.extend(self._fallback_per_line(chunk, options, exc))
        return result

    def _fallback_per_line(
        self, chunk: list[str], options: TranslationOptions, exc: _BatchMappingError
    ) -> list[str]:
        """Retry a mis-mapped chunk one line at a time (never shift segments)."""
        recovered: list[str] = []
        for line in chunk:
            try:
                recovered.append(self._invoke([line], options)[0])
            except _BatchMappingError as single_exc:
                salvaged = _salvage_single_line(single_exc.raw)
                if not salvaged:
                    raise EngineError(
                        "LocalTranslate returned no usable translation for a single input line."
                    ) from single_exc
                recovered.append(salvaged)
        return recovered

    def _timeout_for(self, payload: str) -> float:
        lines = payload.count("\n") + 1
        base = self.timeout_seconds if self.timeout_seconds is not None else DEFAULT_BASE_TIMEOUT
        timeout = base + lines * 0.1 + len(payload) / 500.0
        return max(1.0, min(MAX_TIMEOUT, timeout))

    def _cpu_list(self, threads: int) -> str:
        try:
            allowed = sorted(os.sched_getaffinity(0))
        except Exception:
            allowed = list(range(os.cpu_count() or max(1, threads)))
        if not allowed:
            allowed = list(range(max(1, threads)))
        selected = allowed[: max(1, min(threads, len(allowed)))]
        return ",".join(str(cpu) for cpu in selected)

    def _build_command(
        self, options: TranslationOptions, *, include_env_flags: bool = True
    ) -> tuple[list[str], dict[str, str], bool]:
        flatpak = self._flatpak_path()
        if not flatpak:
            raise EngineUnavailableError(
                "flatpak is not installed; install LocalTranslate (dev.ters.LocalTranslate) "
                "to enable the primary engine."
            )
        threads = max(1, int(options.cpu_threads or 2))
        argv: list[str] = []
        taskset = self._taskset_path()
        if taskset:
            argv += [taskset, "-c", self._cpu_list(threads)]
        argv += [flatpak, "run", f"--command={self.command_name}"]
        env = os.environ.copy()
        env["OMP_NUM_THREADS"] = str(threads)
        env["OPENBLAS_NUM_THREADS"] = str(threads)
        env["MKL_NUM_THREADS"] = str(threads)
        env["NUMEXPR_NUM_THREADS"] = str(threads)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        if include_env_flags:
            # Flatpak does not forward arbitrary host environment variables, so
            # the thread limits are passed explicitly into the sandbox.
            argv += [
                f"--env=OMP_NUM_THREADS={threads}",
                f"--env=OPENBLAS_NUM_THREADS={threads}",
                f"--env=MKL_NUM_THREADS={threads}",
            ]
        argv += [self.app_id, "--from", self.source_lang, "--to", self.target_lang]
        return argv, env, include_env_flags

    def _spawn(
        self, argv: list[str], payload: str, timeout: float, env: dict[str, str]
    ) -> tuple[int, str, str]:
        sampler = PeakRssSampler() if self.track_memory else None
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                # Own session/process group so a timeout or interrupt can kill
                # the whole flatpak→bwrap→localtranslate tree.
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise EngineUnavailableError(
                "The flatpak or taskset executable was not found."
            ) from exc
        except OSError as exc:
            raise EngineError(
                f"Could not start LocalTranslate: {clean_error_text(str(exc), limit=200)}"
            ) from exc

        if sampler is not None:
            sampler.start(proc.pid)
            self._active_sampler = sampler
        try:
            try:
                stdout, stderr = proc.communicate(input=payload, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                self._abort_and_reap(proc)
                raise EngineTimeoutError(
                    f"LocalTranslate did not finish within {timeout:.0f}s; "
                    "the engine may be busy or the input too large."
                ) from exc
            except BaseException:
                # KeyboardInterrupt / SystemExit / unexpected pipe error: never
                # leave the model process running in the background.
                self._abort_and_reap(proc)
                raise
        finally:
            self._active_sampler = None
            if sampler is not None:
                peak = sampler.stop()
                if peak > self._last_peak_rss:
                    self._last_peak_rss = peak
        return int(proc.returncode or 0), stdout or "", stderr or ""

    def _execute(
        self, payload: str, options: TranslationOptions
    ) -> tuple[int, str, str]:
        argv, env, used_env_flags = self._build_command(
            options, include_env_flags=self._env_flags_supported
        )
        timeout = self._timeout_for(payload)
        rc, stdout, stderr = self._spawn(argv, payload, timeout, env)
        if rc != 0 and used_env_flags and _mentions_unknown_option(stderr):
            # Older Flatpak releases do not know ``--env``: disable the option
            # for this instance and retry once with the host environment only.
            self._env_flags_supported = False
            argv, env, _ = self._build_command(options, include_env_flags=False)
            rc, stdout, stderr = self._spawn(argv, payload, timeout, env)
        return rc, stdout, stderr

    @staticmethod
    def _kill_process_tree(proc: subprocess.Popen) -> None:
        """Kill the CLI process and every descendant after an aborted call.

        ``flatpak run`` execs ``bwrap`` which in turn spawns the real
        ``localtranslate`` process.  Killing only the direct child can leave the
        model process running (and still burning CPU) after a timeout or a
        ``KeyboardInterrupt``.  The child is started in a new session, so its
        process group covers the whole tree.
        """
        try:
            pgid = os.getpgid(proc.pid)
        except Exception:
            pgid = None
        if pgid is not None and pgid == proc.pid:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except Exception:
                pass
        try:
            proc.kill()
        except Exception:
            pass

    def _abort_and_reap(self, proc: subprocess.Popen) -> None:
        self._kill_process_tree(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass

    def _invoke(self, lines: list[str], options: TranslationOptions) -> list[str]:
        payload = "\n".join(lines)
        if not payload.strip():
            return ["" for _ in lines]
        rc, stdout, stderr = self._execute(payload, options)
        error_line = _find_error_line(stdout)
        if rc != 0:
            detail_parts: list[str] = []
            if error_line:
                detail_parts.append(clean_error_text(error_line, limit=200))
            if stderr.strip():
                detail_parts.append(f"stderr: {clean_error_text(stderr, limit=200)}")
            if not detail_parts and stdout.strip():
                detail_parts.append(f"stdout: {clean_error_text(stdout, limit=160)}")
            detail = "; ".join(detail_parts) or "no diagnostics"
            raise EngineError(f"LocalTranslate CLI failed (exit code {rc}): {detail}")
        if error_line:
            raise EngineError(f"LocalTranslate reported: {clean_error_text(error_line, limit=200)}")

        text = stdout.replace("\r\n", "\n").replace("\r", "\n")
        out_lines = text.split("\n")
        if out_lines and out_lines[-1] == "":
            out_lines.pop()
        if len(out_lines) != len(lines):
            raise _BatchMappingError(
                f"LocalTranslate returned {len(out_lines)} lines for {len(lines)} input lines.",
                raw=stdout,
                expected=len(lines),
                got=len(out_lines),
            )
        return out_lines

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<LocalTranslateEngine app_id={self.app_id!r} "
            f"{self.source_lang}->{self.target_lang} initialized={self._initialized}>"
        )
