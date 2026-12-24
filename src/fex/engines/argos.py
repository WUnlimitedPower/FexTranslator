"""Optional Argos Translate adapter.

Argos Translate is **not** a required dependency.  Fex Translator's primary
engine (LocalTranslate) is always preferred; this adapter only becomes usable
when both ``argostranslate`` and an English→Persian Argos package are
installed in the running environment (``pip install 'fex-translator[argos]'``
plus an ``en→fa`` ``.argosmodel`` package).

Nothing here imports ``argostranslate`` at module import time, so importing
``fex.engines`` never pulls in torch/stanza/ctranslate2.  On the development
machine Argos is intentionally not installed: its dependency tree (torch with
CUDA wheels, stanza, ctranslate2, spacy, …) is multiple gigabytes for an
optional fallback whose primary engine already works offline.  See
``docs/ENGINE_RESEARCH.md`` for the measured dry-run footprint and licensing.

The adapter is exercised in tests with a small fake ``argostranslate`` module
injected into ``sys.modules``.
"""

from __future__ import annotations

import gc
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from fex.core.contracts import EngineMemory, EngineStatus, TranslationOptions
from fex.core.errors import (
    EngineError,
    EngineUnavailableError,
)
from fex.engines.base import (
    TranslationEngine,
    clean_error_text,
    current_rss_bytes,
    resolve_options,
    wrap_engine_error,
)

__all__ = ["ArgosEngine"]

DEFAULT_SOURCE_LANG = "en"
DEFAULT_TARGET_LANG = "fa"
DEFAULT_PROBE_TTL = 30.0
INSTALL_HINT = (
    "Optional engine: install argostranslate and an English→Persian Argos package, "
    "e.g. `pip install 'fex-translator[argos]'` and `argospm install translate-en_fa`."
)


@dataclass
class _Probe:
    available: bool = False
    error: str = ""
    detail: str = ""
    version: str = ""
    model_path: str = ""
    model_size_bytes: int = 0
    installed_languages: tuple[str, ...] = ()


class ArgosEngine(TranslationEngine):
    """Optional Argos Translate engine (only active when installed)."""

    name = "argos"
    display_name = "Argos Translate (optional)"
    kind = "neural_mt"
    backend = "argostranslate (Python package, optional)"
    license = (
        "MIT or CC0-1.0 (Argos Translate is dual-licensed); the installed en→fa model "
        "package carries its own terms (the Argos package index declares no license field)"
    )
    description = (
        "Optional fallback engine backed by Argos Translate. Only available when the "
        "argostranslate Python package and an English→Persian package are installed; "
        "never required for normal operation."
    )
    offline = True
    supports_batch = True
    supports_context = False

    def __init__(
        self,
        *,
        source_lang: str = DEFAULT_SOURCE_LANG,
        target_lang: str = DEFAULT_TARGET_LANG,
        probe_ttl: float = DEFAULT_PROBE_TTL,
    ) -> None:
        super().__init__()
        self.source_lang = (source_lang or "").strip().lower()
        self.target_lang = (target_lang or "").strip().lower()
        self.probe_ttl = max(0.0, float(probe_ttl))
        self._probe_lock = threading.Lock()
        self._probe_cache: _Probe | None = None
        self._probe_at = 0.0
        self._translation: Any = None
        self._peak_rss = 0
        self._load_seconds = 0.0

    # ------------------------------------------------------------------ probe
    @staticmethod
    def _import_modules() -> tuple[Any, Any]:
        import argostranslate.package as argos_package  # type: ignore
        import argostranslate.translate as argos_translate  # type: ignore

        return argos_package, argos_translate

    def _locate_package_dir(self) -> tuple[str, int]:
        """Best-effort location/size of the installed en→fa Argos package."""
        candidates: list[Path] = []
        env = os.environ.get("ARGOS_PACKAGES_DIR", "").strip()
        if env:
            candidates.append(Path(env).expanduser())
        candidates.append(Path.home() / ".local" / "share" / "argos-translate" / "packages")
        pair = f"{self.source_lang}_{self.target_lang}"
        for base in candidates:
            try:
                if not base.is_dir():
                    continue
                for entry in sorted(base.iterdir()):
                    if not entry.is_dir() or pair not in entry.name:
                        continue
                    size = 0
                    for child in entry.rglob("*"):
                        try:
                            if child.is_file():
                                size += child.stat().st_size
                        except OSError:
                            continue
                    return str(entry), size
            except OSError:
                continue
        return "", 0

    def _run_probe(self) -> _Probe:
        try:
            _package, translate = self._import_modules()
        except Exception as exc:
            return _Probe(
                available=False,
                error="argostranslate is not installed (optional engine)",
                detail=(
                    "argostranslate is not installed in this environment; the optional "
                    f"Argos engine is inactive. {INSTALL_HINT} ({type(exc).__name__})"
                ),
            )

        try:
            import argostranslate  # type: ignore

            version = str(getattr(argostranslate, "__version__", "") or "")
        except Exception:
            version = ""

        try:
            languages = list(translate.get_installed_languages() or [])
        except Exception as exc:
            return _Probe(
                available=False,
                error=clean_error_text(f"Argos could not list installed languages: {exc}", limit=200),
                detail="argostranslate is installed but its package list could not be read.",
                version=version,
            )

        codes = tuple(str(getattr(lang, "code", "") or "") for lang in languages)
        source = next((lang for lang in languages if getattr(lang, "code", "") == self.source_lang), None)
        target = next((lang for lang in languages if getattr(lang, "code", "") == self.target_lang), None)
        if source is None or target is None:
            missing = [
                code
                for code, lang in ((self.source_lang, source), (self.target_lang, target))
                if lang is None
            ]
            return _Probe(
                available=False,
                error=(
                    f"No installed Argos package for {self.source_lang}→{self.target_lang} "
                    f"(missing: {', '.join(missing)})"
                ),
                detail=(
                    f"argostranslate {version or ''} is installed but no {self.source_lang}→"
                    f"{self.target_lang} package was found. {INSTALL_HINT}"
                ).strip(),
                version=version,
                installed_languages=codes,
            )

        try:
            translation = source.get_translation(target)
        except Exception as exc:
            return _Probe(
                available=False,
                error=clean_error_text(f"Argos translation could not be created: {exc}", limit=200),
                detail=f"argostranslate {version or ''} could not create a {self.source_lang}→{self.target_lang} translation.",
                version=version,
                installed_languages=codes,
            )
        if translation is None:
            return _Probe(
                available=False,
                error=f"No installed Argos translation for {self.source_lang}→{self.target_lang}",
                detail=f"argostranslate {version or ''} reports no translation object for the pair. {INSTALL_HINT}".strip(),
                version=version,
                installed_languages=codes,
            )

        model_path, model_size = self._locate_package_dir()
        return _Probe(
            available=True,
            detail=(
                f"argostranslate {version or 'unknown version'} with {self.source_lang}→"
                f"{self.target_lang} package"
                + (f" ({model_size / 1_048_576:.1f} MB at {model_path})" if model_path else "")
                + "."
            ),
            version=version,
            model_path=model_path,
            model_size_bytes=model_size,
            installed_languages=codes,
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
                message = probe.error or probe.detail or "Argos Translate is not available."
                self._record_error(message)
                self._initialized = False
                raise EngineUnavailableError(message)
            self._initialized = True
            self._record_success()

    def _load_translation(self) -> Any:
        if self._translation is not None:
            return self._translation
        probe = self._probe()
        if not probe.available:
            raise EngineUnavailableError(probe.error or probe.detail or "Argos Translate is not available.")
        started = time.perf_counter()
        try:
            _package, translate = self._import_modules()
            languages = list(translate.get_installed_languages() or [])
            source = next(
                (lang for lang in languages if getattr(lang, "code", "") == self.source_lang), None
            )
            target = next(
                (lang for lang in languages if getattr(lang, "code", "") == self.target_lang), None
            )
            if source is None or target is None:
                raise EngineUnavailableError(
                    f"No installed Argos package for {self.source_lang}→{self.target_lang}."
                )
            translation = source.get_translation(target)
            if translation is None:
                raise EngineUnavailableError(
                    f"No installed Argos translation for {self.source_lang}→{self.target_lang}."
                )
        except EngineError:
            raise
        except Exception as exc:
            raise EngineError(
                f"Argos Translate could not load the model: {clean_error_text(str(exc), limit=200)}"
            ) from exc
        self._translation = translation
        self._load_seconds = time.perf_counter() - started
        return translation

    @staticmethod
    def _split_text(text: str) -> tuple[str, list[str]]:
        uses_crlf = "\r\n" in text
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        return ("\r\n" if uses_crlf else "\n"), normalized.split("\n")

    def _translate_parts(self, parts: list[str], translation: Any) -> list[str]:
        result = list(parts)
        for index, part in enumerate(parts):
            if not part.strip():
                continue
            try:
                translated = translation.translate(part)
            except Exception as exc:
                raise EngineError(
                    f"Argos Translate failed: {clean_error_text(str(exc), limit=200)}"
                ) from exc
            if translated is None:
                translated = ""
            result[index] = str(translated)
        return result

    def translate(self, text: str, options: TranslationOptions | None = None) -> str:
        if text is None:
            return ""
        if not isinstance(text, str):
            text = str(text)
        if not text.strip():
            return text
        opts = resolve_options(options)
        del opts  # Argos has no per-call tuning knobs; kept for API parity.
        with self._lock:
            self._active_calls += 1
            try:
                translation = self._load_translation()
                self._initialized = True
                eol, parts = self._split_text(text)
                result = eol.join(self._translate_parts(parts, translation))
                self._sample_own_rss()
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
        del opts
        with self._lock:
            self._active_calls += 1
            try:
                translation = self._load_translation()
                self._initialized = True
                results: list[str] = []
                for segment in items:
                    if not segment.strip():
                        results.append(segment)
                        continue
                    eol, parts = self._split_text(segment)
                    results.append(eol.join(self._translate_parts(parts, translation)))
                if len(results) != len(items):
                    raise EngineError(
                        f"Internal batch mapping error: {len(results)} results for {len(items)} segments."
                    )
                self._sample_own_rss()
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
            loaded = self._translation is not None
            last_error = self._last_error
        if not probe.available:
            state = "unavailable"
        elif busy:
            state = "busy"
        elif initialized or loaded:
            state = "ready"
        else:
            state = "idle"
        return EngineStatus(
            name=self.name,
            display_name=self.display_name,
            available=probe.available,
            ready=bool(probe.available and (initialized or loaded)),
            model_loaded=loaded,
            model_name=f"Argos Translate {self.source_lang}→{self.target_lang}",
            model_size_bytes=probe.model_size_bytes,
            model_path=probe.model_path,
            backend=self.backend,
            version=probe.version,
            error=last_error or probe.error,
            detail=(
                probe.detail
                + " The Argos model loads inside the Fex Python process on first use."
            ).strip(),
            supports_batch=True,
            supports_context=False,
            kind=self.kind,
            license=self.license,
            offline=True,
            state=state,
        )

    def _sample_own_rss(self) -> None:
        rss = current_rss_bytes()
        if rss > self._peak_rss:
            self._peak_rss = rss

    def get_memory_usage(self) -> EngineMemory:
        probe = self._probe()
        self._sample_own_rss()
        with self._lock:
            loaded = self._translation is not None
        return EngineMemory(
            rss_bytes=current_rss_bytes(),
            child_rss_bytes=0,
            peak_rss_bytes=self._peak_rss,
            model_bytes=probe.model_size_bytes if loaded else 0,
            detail=(
                "Argos loads its model inside this Python process on first use; rss_bytes "
                "includes the model memory while loaded."
                if loaded
                else "Argos model is not loaded; no model memory is held."
            ),
        )

    def unload(self) -> None:
        with self._lock:
            self._translation = None
            self._initialized = False
            self._peak_rss = 0
        gc.collect()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<ArgosEngine {self.source_lang}->{self.target_lang} "
            f"available={self._probe_cache.available if self._probe_cache else 'unknown'}>"
        )
