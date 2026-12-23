"""Engine registry and manager (``docs/ARCHITECTURE.md`` §5).

``EngineManager`` is the only object the pipeline, service and GUI talk to.  It
resolves ``"auto"`` to the first available engine (LocalTranslate, then the
optional Argos adapter), serialises every engine call, and exposes the
contract methods:

    list_engines() -> list[EngineInfo]
    get_engine(name="auto") -> TranslationEngine
    translate(text, options) -> str
    translate_batch(segments, options) -> list[str]
    status(name=None) -> EngineStatus
    unload_all() -> None

Resolution policy
-----------------
* ``"auto"`` (or an empty name) picks the first available engine in the
  configured order (default ``localtranslate`` → ``argos``).
* An explicit engine name is used when that engine is available.  When it is
  not, the manager falls back to ``"auto"`` so a missing optional engine never
  breaks translation; pass ``strict=True`` to ``get_engine`` / ``resolve_name``
  to raise :class:`EngineUnavailableError` instead.
* Unknown names behave like ``"auto"`` unless ``strict=True``.

The manager also exposes ``name`` (the resolved engine's name) and
``last_requested`` / ``last_resolved`` so callers can report which engine was
actually used.  Engine calls are guarded by a manager-level lock in addition to
each engine's own lock: one engine copy runs at a time (golden rule 3).
"""

from __future__ import annotations

import threading
from typing import Any, Mapping, Sequence

from fex.core.contracts import (
    EngineInfo,
    EngineStatus,
    TranslationOptions,
)
from fex.core.errors import EngineUnavailableError
from fex.engines.argos import ArgosEngine
from fex.engines.base import TranslationEngine, resolve_options
from fex.engines.localtranslate import LocalTranslateEngine

__all__ = ["EngineManager", "DEFAULT_ENGINE_ORDER"]

DEFAULT_ENGINE_ORDER: tuple[str, ...] = ("localtranslate", "argos")


class EngineManager:
    """Registry, resolver and serialised entry point for translation engines."""

    def __init__(
        self,
        settings: Any = None,
        *,
        engines: Sequence[TranslationEngine] | None = None,
        engine_order: Sequence[str] | None = None,
    ) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._call_lock = threading.RLock()
        if engines is None:
            engines = [LocalTranslateEngine(), ArgosEngine()]
        self._engines: dict[str, TranslationEngine] = {}
        for engine in engines:
            name = str(getattr(engine, "name", "") or "").strip().lower()
            if not name:
                raise ValueError(f"Engine {engine!r} has no name")
            self._engines[name] = engine

        if engine_order:
            order = [str(n).strip().lower() for n in engine_order]
        else:
            order = list(DEFAULT_ENGINE_ORDER)
        # Registered engines that are not in the explicit order go last.
        for name in self._engines:
            if name not in order:
                order.append(name)
        self._order: list[str] = [name for name in order if name in self._engines]

        self._last_requested = ""
        self._last_resolved = ""
        self._last_fallback = False

    # ------------------------------------------------------------------ info
    @property
    def name(self) -> str:
        """Name of the active engine (resolved), for status/labels."""
        with self._lock:
            if self._last_resolved and self._last_resolved in self._engines:
                return self._last_resolved
        try:
            return self.resolve_name(self._configured_engine())
        except EngineUnavailableError:
            return self._order[0] if self._order else "none"

    @property
    def last_requested(self) -> str:
        return self._last_requested

    @property
    def last_resolved(self) -> str:
        return self._last_resolved

    @property
    def last_fallback(self) -> bool:
        """True when the last explicit engine request fell back to ``auto``."""
        return self._last_fallback

    @property
    def engine_order(self) -> tuple[str, ...]:
        return tuple(self._order)

    def registered_names(self) -> list[str]:
        return list(self._order)

    # ------------------------------------------------------------- settings
    def _configured_engine(self) -> str:
        """Read ``translation.engine`` from the optional settings object."""
        settings = self._settings
        if settings is None:
            return "auto"
        try:
            if isinstance(settings, Mapping):
                translation = settings.get("translation", settings)
                if isinstance(translation, Mapping):
                    return str(translation.get("engine", "auto") or "auto")
                return "auto"
            # SettingsManager-like objects: try dotted access first, then nested.
            getter = getattr(settings, "get", None)
            if callable(getter):
                try:
                    value = getter("translation.engine")
                except Exception:
                    value = None
                if isinstance(value, str) and value.strip():
                    return value.strip()
                try:
                    translation = getter("translation")
                except Exception:
                    translation = None
                if isinstance(translation, Mapping):
                    value = translation.get("engine")
                    if isinstance(value, str) and value.strip():
                        return value.strip()
                if translation is not None and hasattr(translation, "engine"):
                    value = getattr(translation, "engine")
                    if isinstance(value, str) and value.strip():
                        return value.strip()
            translation = getattr(settings, "translation", None)
            if isinstance(translation, Mapping):
                value = translation.get("engine")
                if isinstance(value, str) and value.strip():
                    return value.strip()
            if translation is not None and hasattr(translation, "engine"):
                value = getattr(translation, "engine")
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except Exception:
            pass
        return "auto"

    def _requested_for(self, options: TranslationOptions | None) -> str:
        """Pick the engine request: options.engine, then settings, then auto."""
        raw = ""
        if options is not None:
            raw = str(getattr(options, "engine", "") or "").strip().lower()
        if not raw or raw == "auto":
            configured = self._configured_engine().strip().lower()
            if configured and configured != "auto":
                raw = configured
        return raw or "auto"

    # ----------------------------------------------------------- resolution
    def _is_available(self, engine: TranslationEngine) -> bool:
        try:
            return bool(engine.is_available())
        except Exception:
            return False

    def _unavailable_message(self) -> str:
        details: list[str] = []
        for name in self._order:
            engine = self._engines[name]
            try:
                status = engine.get_status()
                reason = status.error or status.detail or "not available"
            except Exception as exc:  # pragma: no cover - defensive
                reason = f"status check failed: {exc}"
            details.append(f"{name}: {reason}")
        joined = "; ".join(details) if details else "no engines registered"
        return (
            "No translation engine is available. "
            f"Primary engine 'localtranslate' requires the LocalTranslate Flatpak app "
            f"(flatpak install flathub dev.ters.LocalTranslate). Details — {joined}"
        )

    def resolve_name(self, name: str = "auto", *, strict: bool = False) -> str:
        """Return the engine name that would serve ``name``.

        With ``strict=False`` (default) an explicit but unavailable/unknown
        engine falls back to the first available engine.
        """
        key = str(name or "auto").strip().lower()
        if key in {"auto", "default", "any"}:
            for candidate in self._order:
                engine = self._engines.get(candidate)
                if engine is not None and self._is_available(engine):
                    return candidate
            raise EngineUnavailableError(self._unavailable_message())

        engine = self._engines.get(key)
        if engine is None:
            if strict:
                available = ", ".join(self._order) or "none"
                raise EngineUnavailableError(
                    f"Unknown translation engine {name!r}. Registered engines: {available}."
                )
            return self.resolve_name("auto")
        if self._is_available(engine):
            return key
        if strict:
            try:
                status = engine.get_status()
                reason = status.error or status.detail or "not available"
            except Exception as exc:  # pragma: no cover - defensive
                reason = str(exc)
            raise EngineUnavailableError(
                f"Translation engine {key!r} is not available: {reason}"
            )
        return self.resolve_name("auto")

    def get_engine(self, name: str = "auto", *, strict: bool = False) -> TranslationEngine:
        """Return the engine instance for ``name`` (``"auto"`` by default)."""
        requested = str(name or "auto").strip().lower()
        resolved = self.resolve_name(requested, strict=strict)
        with self._lock:
            self._last_requested = requested
            self._last_resolved = resolved
            self._last_fallback = bool(
                requested not in {"auto", "default", "any"} and requested != resolved
            )
            return self._engines[resolved]

    # -------------------------------------------------------------- registry
    def list_engines(self) -> list[EngineInfo]:
        """Describe every registered engine (available or not)."""
        infos: list[EngineInfo] = []
        for name in self._order:
            engine = self._engines[name]
            try:
                infos.append(engine.info())
            except Exception as exc:  # pragma: no cover - defensive
                infos.append(
                    EngineInfo(
                        name=name,
                        display_name=getattr(engine, "display_name", name),
                        description=getattr(engine, "description", ""),
                        available=False,
                        offline=bool(getattr(engine, "offline", True)),
                    )
                )
        return infos

    def available_engines(self) -> list[str]:
        """Names of engines whose :meth:`is_available` is currently true."""
        return [name for name in self._order if self._is_available(self._engines[name])]

    # ------------------------------------------------------------ translate
    def translate(self, text: str, options: TranslationOptions | None = None) -> str:
        opts = resolve_options(options)
        requested = self._requested_for(opts)
        with self._call_lock:
            engine = self.get_engine(requested)
            return engine.translate(text, opts)

    def translate_batch(
        self, segments: Sequence[str], options: TranslationOptions | None = None
    ) -> list[str]:
        items = list(segments)
        if not items:
            return []
        opts = resolve_options(options)
        requested = self._requested_for(opts)
        with self._call_lock:
            engine = self.get_engine(requested)
            results = list(engine.translate_batch(items, opts))
            if len(results) != len(items):
                raise EngineUnavailableError(
                    f"Engine {engine.name!r} returned {len(results)} results for {len(items)} segments."
                )
            return results

    def status(self, name: str | None = None) -> EngineStatus:
        """Status of one engine, or of the active engine when ``name`` is None.

        Before any call has been made, the active engine is the configured one
        (or ``"auto"`` resolution).  After a call it is the engine that served
        the most recent call.
        """
        key = str(name).strip().lower() if name is not None else ""
        if key and key not in {"auto", "default", "any"}:
            engine = self._engines.get(key)
            if engine is not None:
                return engine.get_status()
            return EngineStatus(
                name=key,
                display_name=key,
                available=False,
                error=f"Unknown translation engine: {name!r}",
                detail=f"Registered engines: {', '.join(self._order) or 'none'}",
                state="unavailable",
            )

        with self._lock:
            last = self._last_resolved
        if key in {"auto", "default", "any"} or not last:
            # Explicit "auto" or no previous call: use configured engine.
            try:
                resolved = self.resolve_name(self._configured_engine())
            except EngineUnavailableError:
                resolved = ""
            if not resolved and last in self._engines:
                resolved = last
            if resolved:
                return self._engines[resolved].get_status()
        elif last in self._engines:
            return self._engines[last].get_status()

        # Nothing is available: report the primary engine's (unavailable) status.
        if self._order:
            return self._engines[self._order[0]].get_status()
        return EngineStatus(
            name="none",
            display_name="No engine",
            available=False,
            error=self._unavailable_message(),
            state="unavailable",
        )

    def unload_all(self) -> None:
        """Unload every engine (waits for in-flight calls to finish)."""
        with self._call_lock:
            for name in self._order:
                engine = self._engines[name]
                try:
                    engine.unload()
                except Exception:
                    continue
            with self._lock:
                self._last_resolved = ""
                self._last_requested = ""
                self._last_fallback = False

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<EngineManager order={self._order!r} "
            f"last_resolved={self._last_resolved!r}>"
        )
