"""FexService — the single facade used by the GUI, CLI and local HTTP API."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Sequence

from fex.core.contracts import (
    STYLE_PRESETS,
    GlossaryEntry,
    ProgressCallback,
    ProtectionReport,
    QualityResult,
    RewriteResult,
    ServiceStatus,
    StyleResult,
    TranslationOptions,
    TranslationResult,
    normalize_style,
)
from fex.core.errors import FexError, StorageError, ValidationError
from fex.core.paths import AppPaths
from fex.monitoring.metrics import collect_metrics
from fex.pipeline.cache import TranslationCache
from fex.pipeline.translation import TranslationPipeline

APP_NAME = "Fex Translator"
APP_VERSION = "1.0.0"


def _all_settings(manager: Any) -> dict[str, Any]:
    for name in ("all", "as_dict", "snapshot", "data"):
        attr = getattr(manager, name, None)
        if callable(attr):
            try:
                value = attr()
                if isinstance(value, Mapping):
                    return dict(value)
            except Exception:
                pass
        elif isinstance(attr, Mapping):
            return dict(attr)
    if isinstance(manager, Mapping):
        return dict(manager)
    return {}


def _get_setting(manager: Any, dotted: str, default: Any = None) -> Any:
    try:
        if hasattr(manager, "get"):
            value = manager.get(dotted)
            if value is not None:
                return value
    except Exception:
        pass
    node: Any = _all_settings(manager)
    for part in dotted.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return default
        node = node[part]
    return node


def _open_storage(paths: AppPaths) -> Any:
    """Open the SQLite facade, tolerating small API differences."""
    try:
        from fex.storage import open_storage  # type: ignore[attr-defined]

        return open_storage(paths)
    except Exception:
        pass
    from fex.storage.corrections import CorrectionRepository
    from fex.storage.database import Database
    from fex.storage.glossary import GlossaryRepository
    from fex.storage.history import HistoryRepository
    from fex.storage.settings import SettingsManager
    from fex.storage.stats import StatsRepository
    from fex.storage.style_examples import StyleExampleRepository

    db = Database(paths)
    settings = SettingsManager(paths, db=db)
    return SimpleNamespace(
        db=db,
        settings=settings,
        history=HistoryRepository(db, settings),
        glossary=GlossaryRepository(db),
        style_examples=StyleExampleRepository(db),
        stats=StatsRepository(db),
        corrections=CorrectionRepository(db),
    )


class FexService:
    """Application facade.  All heavy resources are lazy; construction is cheap."""

    def __init__(
        self,
        paths: AppPaths | None = None,
        *,
        settings_manager: Any = None,
        engine_manager: Any = None,
        telegram: Any = None,
        cache_size: int = 256,
    ) -> None:
        self.paths = (paths or AppPaths.default()).ensure()
        self._closed = False
        self._storage = None
        self._engine_manager = engine_manager
        self._telegram = telegram
        self._settings_manager = settings_manager
        self._cache = TranslationCache(max_entries=cache_size)
        self._style_analyzer: Any = None
        self._rewriter: Any = None
        self._quality_checker: Any = None
        self._pipeline: TranslationPipeline | None = None
        self._last_settings: dict[str, Any] = {}
        self._init_services()

    # ------------------------------------------------------------- storage
    def _init_services(self) -> None:
        if self._settings_manager is None:
            self._storage = _open_storage(self.paths)
            self.db = self._storage.db
            self.settings = self._storage.settings
            self.history = self._storage.history
            self.glossary = self._storage.glossary
            self.style_examples = self._storage.style_examples
            self.stats = self._storage.stats
            self.corrections = self._storage.corrections
        else:
            self.settings = self._settings_manager
            # A caller-supplied settings manager is used by tests; repos are
            # still opened from the same paths.
            self._storage = _open_storage(self.paths)
            self.db = self._storage.db
            self.history = self._storage.history
            self.glossary = self._storage.glossary
            self.style_examples = self._storage.style_examples
            self.stats = self._storage.stats
            self.corrections = self._storage.corrections
        self._last_settings = _all_settings(self.settings)
        # Seed glossary defaults once on a fresh database.
        try:
            self.glossary.seed_defaults()
        except Exception:
            pass
        self._register_settings_callback()
        if self._engine_manager is None:
            self._engine_manager = self._make_engine_manager()
        self._init_language()
        self._telegram = self._make_telegram()
        self._reload_pipeline()

    def _make_engine_manager(self) -> Any:
        from fex.engines.manager import EngineManager

        try:
            return EngineManager(settings=self._last_settings)
        except TypeError:
            try:
                return EngineManager(self._last_settings)
            except TypeError:
                return EngineManager()

    def _make_telegram(self) -> Any:
        if self._telegram is not None:
            return self._telegram
        try:
            from fex.integrations.pbridge import TelegramService

            try:
                return TelegramService(paths=self.paths, settings_manager=self.settings)
            except TypeError:
                return TelegramService(self.paths)
        except Exception:
            return None

    def _register_settings_callback(self) -> None:
        cb = getattr(self.settings, "on_change", None)
        if callable(cb):
            try:
                cb(self._on_settings_changed)
            except Exception:
                pass

    def _on_settings_changed(self, *args: Any, **kwargs: Any) -> None:
        self._last_settings = _all_settings(self.settings)
        try:
            if hasattr(self.history, "enforce_retention"):
                self.history.enforce_retention()
        except Exception:
            pass
        try:
            self._reload_pipeline()
        except Exception:
            pass

    # ------------------------------------------------------------ language
    def _style_examples_for_training(self) -> list[tuple[str, str]]:
        try:
            rows = self.style_examples.list()
        except Exception:
            return []
        out: list[tuple[str, str]] = []
        for row in rows or []:
            if isinstance(row, Mapping):
                text = row.get("text") or row.get("sentence") or ""
                label = row.get("label") or row.get("style") or "neutral"
            else:
                text = getattr(row, "text", "") or getattr(row, "sentence", "")
                label = getattr(row, "label", "") or getattr(row, "style", "neutral")
            if text:
                out.append((str(text), str(label)))
        return out

    def _init_language(self) -> None:
        from fex.language.quality import QualityChecker
        from fex.language.style import PersianRewriter, StyleAnalyzer

        examples = self._style_examples_for_training()
        try:
            self._style_analyzer = StyleAnalyzer(extra_examples=examples)
        except TypeError:
            try:
                self._style_analyzer = StyleAnalyzer(examples)
            except TypeError:
                self._style_analyzer = StyleAnalyzer()
        try:
            self._rewriter = PersianRewriter()
        except TypeError:
            self._rewriter = PersianRewriter({})
        try:
            self._quality_checker = QualityChecker()
        except TypeError:
            self._quality_checker = QualityChecker

    def _reload_pipeline(self) -> None:
        if self._engine_manager is None:
            return
        self._pipeline = TranslationPipeline(
            self._engine_manager,
            cache=self._cache,
            settings=self._last_settings,
            style_analyzer=self._style_analyzer,
            rewriter=self._rewriter,
            quality_checker=self._quality_checker,
        )

    @property
    def engine_manager(self) -> Any:
        return self._engine_manager

    @property
    def pipeline(self) -> TranslationPipeline:
        if self._pipeline is None:
            self._reload_pipeline()
        assert self._pipeline is not None
        return self._pipeline

    @property
    def telegram(self) -> Any:
        return self._telegram

    @property
    def cache(self) -> TranslationCache:
        return self._cache

    @property
    def style_analyzer(self) -> Any:
        return self._style_analyzer

    @property
    def rewriter(self) -> Any:
        return self._rewriter

    @property
    def quality_checker(self) -> Any:
        return self._quality_checker

    # -------------------------------------------------------------- options
    def _build_options(
        self,
        style: str | None = None,
        overrides: TranslationOptions | Mapping[str, Any] | None = None,
    ) -> TranslationOptions:
        s = self._last_settings or _all_settings(self.settings)
        tr = s.get("translation", {}) if isinstance(s, Mapping) else {}
        q = s.get("quality", {}) if isinstance(s, Mapping) else {}
        opts = TranslationOptions(
            style=normalize_style(style or tr.get("default_style", "natural")),
            engine=str(tr.get("engine", "auto") or "auto"),
            cpu_threads=int(tr.get("cpu_threads", 2) or 2),
            batch_size=int(tr.get("batch_size", 4) or 4),
            max_input_length=int(tr.get("max_input_length", 20000) or 20000),
            segment_max_chars=int(tr.get("segment_max_chars", 400) or 400),
            use_glossary=bool(tr.get("glossary_enabled", True)),
            protect_names=bool(tr.get("protect_names", True)),
            protect_numbers=bool(tr.get("protect_numbers", True)),
            normalize_persian=bool(tr.get("normalize_persian", True)),
            rewrite=bool(tr.get("rewrite_enabled", True)),
            quality_check=bool(tr.get("quality_check", True)),
            preserve_formatting=bool(tr.get("preserve_formatting", True)),
            context=bool(tr.get("context", True)),
            custom_instruction=str(tr.get("custom_instruction", "") or ""),
            accept_threshold=float(q.get("accept_threshold", 80.0) or 80.0),
            review_threshold=float(q.get("review_threshold", 60.0) or 60.0),
        )
        if isinstance(overrides, TranslationOptions):
            opts = overrides
        elif isinstance(overrides, Mapping):
            base = opts.to_dict()
            base.update({k: v for k, v in overrides.items() if v is not None})
            opts = TranslationOptions.from_mapping(base)
        if style is not None and not (isinstance(overrides, Mapping) and "style" in overrides):
            opts = replace(opts, style=normalize_style(style))
        return opts

    def _glossary_entries(self, options: TranslationOptions) -> list[GlossaryEntry]:
        if not options.use_glossary:
            return []
        try:
            return list(self.glossary.list() or [])
        except Exception:
            return []

    # ------------------------------------------------------------ public API
    def translate(
        self,
        text: str,
        *,
        style: str | None = None,
        options: TranslationOptions | Mapping[str, Any] | None = None,
        progress: ProgressCallback | None = None,
        save_history: bool = True,
        use_cache: bool = True,
        glossary: Sequence[GlossaryEntry] | None = None,
    ) -> TranslationResult:
        """Translate *text* through the full pipeline.

        ``glossary`` overrides the saved glossary for this call only (used by
        the local API's per-request glossary option).  Passing ``None`` keeps
        the existing behaviour of loading the saved glossary.
        """
        opts = self._build_options(style, options)
        if not use_cache:
            opts = replace(opts, cache=False)
        glossary_entries = list(glossary) if glossary is not None else self._glossary_entries(opts)
        result = self.pipeline.translate(text, opts, progress=progress, glossary=glossary_entries)
        # Persist history (respecting retention) and stats.  Failures here must
        # not destroy a completed translation.
        retention = int(_get_setting(self.settings, "history.retention", 10) or 0)
        if save_history and opts.history and retention != 0:
            try:
                hist_id = self.history.add(
                    source_text=result.source,
                    translation=result.translation,
                    style=result.style,
                    engine=result.engine,
                    quality_score=float(result.quality.score) if result.quality else None,
                    quality_status=result.quality.status if result.quality else "",
                    duration_ms=result.duration_ms,
                    word_count=int(result.counts.get("source_words", 0)),
                    char_count=int(result.counts.get("source_chars", 0)),
                )
                result.history_id = hist_id
            except Exception as exc:
                result.warnings.append(f"History was not saved: {exc}")
        try:
            self.stats.record_translation(
                words=int(result.counts.get("source_words", 0)),
                chars=int(result.counts.get("source_chars", 0)),
                segments=int(result.counts.get("segments", 0)),
                duration_ms=float(result.duration_ms),
                target_words=int(result.counts.get("target_words", 0)),
                target_chars=int(result.counts.get("target_chars", 0)),
                style=result.style,
                engine=result.engine,
                quality_status=result.quality.status if result.quality else "",
                history_id=result.history_id,
            )
        except TypeError:
            try:
                self.stats.record_translation(
                    words=int(result.counts.get("source_words", 0)),
                    chars=int(result.counts.get("source_chars", 0)),
                    segments=int(result.counts.get("segments", 0)),
                    duration_ms=float(result.duration_ms),
                )
            except Exception:
                pass
        except Exception:
            pass
        return result

    def analyze_style(self, text: str) -> StyleResult:
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("Paste some Persian text to analyse.")
        return self._style_analyzer.analyze(text)

    def rewrite(self, text: str, style: str = "natural") -> RewriteResult:
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("Paste some Persian text to rewrite.")
        style = normalize_style(style)
        try:
            return self._rewriter.rewrite(text, style=style)
        except TypeError:
            return self._rewriter.rewrite(text, style)

    def check_quality(
        self,
        source: str,
        translation: str,
        *,
        style: str = "natural",
        protection: ProtectionReport | None = None,
        options: TranslationOptions | None = None,
    ) -> QualityResult:
        if not isinstance(translation, str) or not translation.strip():
            raise ValidationError("Paste a Persian translation to check.")
        opts = options or self._build_options(style)
        q = self._quality_checker.check(
            source or "",
            translation,
            style=normalize_style(style or opts.style),
            protection=protection,
            threshold_accept=opts.accept_threshold,
            threshold_review=opts.review_threshold,
            glossary=self._glossary_entries(opts),
        )
        return q

    # --------------------------------------------------------- style training
    def add_style_example(self, text: str, label: str) -> dict[str, Any]:
        label = str(label).strip().lower()
        if label not in {"colloquial", "neutral", "formal"}:
            raise ValidationError("Label must be colloquial, neutral or formal.")
        if not text.strip():
            raise ValidationError("Example text is empty.")
        row = self.style_examples.add(text, label)
        retrained = False
        evaluation: dict[str, Any] = {}
        if bool(_get_setting(self.settings, "style.retrain_on_new_examples", True)):
            try:
                examples = self._style_examples_for_training()
                result = self._style_analyzer.retrain(examples)
                retrained = True
                evaluation = result if isinstance(result, Mapping) else {}
            except Exception:
                retrained = False
        self._reload_pipeline()
        return {"example": row, "retrained": retrained, "evaluation": evaluation}

    def retrain_style(self) -> dict[str, Any]:
        examples = self._style_examples_for_training()
        try:
            result = self._style_analyzer.retrain(examples)
            self._reload_pipeline()
            return result if isinstance(result, Mapping) else {"retrained": True}
        except Exception as exc:
            return {"retrained": False, "error": str(exc)}

    def evaluate_style(self) -> dict[str, Any]:
        try:
            result = self._style_analyzer.evaluate()
            return result if isinstance(result, Mapping) else {"result": result}
        except Exception as exc:
            return {"error": str(exc)}

    # ------------------------------------------------------------- status
    def cache_stats(self) -> dict[str, Any]:
        return self._cache.stats_dict()

    def engine_status(self) -> Any:
        try:
            return self._engine_manager.status()
        except Exception:
            return None

    def status(self) -> ServiceStatus:
        engine = self.engine_status()
        engines: list[Any] = []
        try:
            engines = list(self._engine_manager.list_engines())
        except Exception:
            engines = []
        try:
            history_count = int(self.history.count())
        except Exception:
            history_count = 0
        try:
            glossary_count = int(self.glossary.count())
        except Exception:
            glossary_count = 0
        tg: dict[str, Any] = {}
        if self._telegram is not None:
            try:
                tg = self._telegram.status()
            except Exception:
                tg = {}
        db_info: dict[str, Any] = {"path": str(self.paths.db_path)}
        try:
            db_info["size_bytes"] = self.paths.db_path.stat().st_size
        except Exception:
            db_info["size_bytes"] = 0
        try:
            if hasattr(self.db, "schema_version"):
                db_info["schema_version"] = self.db.schema_version()
        except Exception:
            pass
        return ServiceStatus(
            app=APP_NAME,
            version=APP_VERSION,
            engine=engine,
            engines=engines,
            model_loaded=bool(getattr(engine, "model_loaded", False)),
            model_name=getattr(engine, "model_name", ""),
            model_size_bytes=int(getattr(engine, "model_size_bytes", 0) or 0),
            history_count=history_count,
            glossary_count=glossary_count,
            cache=self.cache_stats(),
            offline=True,
            telegram=tg,
            database=db_info,
        )

    def metrics(self, recent_limit: int = 8) -> dict[str, Any]:
        data = collect_metrics(self, recent_limit=recent_limit)
        data["service"] = {
            "name": APP_NAME,
            "version": APP_VERSION,
            "paths": {
                "config": str(self.paths.config_dir),
                "data": str(self.paths.data_dir),
                "cache": str(self.paths.cache_dir),
            },
            "settings_loaded": bool(self._last_settings),
        }
        return data

    # ------------------------------------------------------------ settings
    def update_settings(self, changes: Mapping[str, Any]) -> dict[str, Any]:
        if hasattr(self.settings, "update"):
            self.settings.update(changes)
        else:
            for key, value in changes.items():
                self.settings.set(key, value)
        self._last_settings = _all_settings(self.settings)
        try:
            if hasattr(self.history, "enforce_retention"):
                self.history.enforce_retention()
        except Exception:
            pass
        self._reload_pipeline()
        return self._last_settings

    def apply_history_retention(self) -> int:
        """Immediately enforce the configured history limit (0 = no history)."""
        try:
            return int(self.history.enforce_retention() or 0)
        except Exception:
            return 0

    def clear_application_data(self, *, keep_settings: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if hasattr(self.db, "clear_all"):
            try:
                result["database"] = self.db.clear_all(include_settings=not keep_settings)
            except TypeError:
                try:
                    result["database"] = self.db.clear_all()
                except Exception as exc:
                    result["database"] = {"error": str(exc)}
        if not keep_settings and hasattr(self.settings, "reset"):
            try:
                self.settings.reset()
                self._last_settings = _all_settings(self.settings)
            except Exception:
                pass
        self._cache.clear()
        self._reload_pipeline()
        return result

    # -------------------------------------------------------------- lifecycle
    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._engine_manager is not None and hasattr(self._engine_manager, "unload_all"):
                self._engine_manager.unload_all()
        except Exception:
            pass
        try:
            if self.db is not None and hasattr(self.db, "close"):
                self.db.close()
        except Exception:
            pass
