"""Loopback FastAPI server for Fex Translator.

The server binds only to ``127.0.0.1`` (default port 8765) and is intentionally
same-origin: no wildcard CORS middleware is installed.  The service facade is
created lazily, so ``/health`` and ``/docs`` remain usable while a local engine
is being prepared.
"""

from __future__ import annotations

import inspect
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, fields, is_dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from fex.api.schemas import (
    MAX_REQUEST_BYTES,
    AnalyzeStyleRequest,
    BatchTranslateRequest,
    BatchTranslateResponse,
    CheckQualityRequest,
    GlossaryCreateRequest,
    GlossaryImportRequest,
    GlossaryUpdateRequest,
    HealthResponse,
    RewriteRequest,
    StyleExampleRequest,
    TranslateRequest,
)
from fex.core.contracts import (
    STYLE_ALIASES,
    STYLE_PRESETS,
    GlossaryEntry,
    TranslationOptions,
    normalize_style,
)
from fex.core.errors import (
    EngineError,
    EngineTimeoutError,
    EngineUnavailableError,
    FexError,
    StorageError,
    ValidationError,
)
from fex.core.paths import AppPaths
from fex.storage.errors import DuplicateEntryError, NotFoundError
from fex.version import APP_NAME, APP_VERSION

API_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
#: Only one translation job (single or batch) runs at a time.  Engine calls are
#: serialized anyway; the gate prevents an unbounded backlog of API requests
#: from piling up in the AnyIO threadpool.
MAX_CONCURRENT_TRANSLATIONS = 1
_ALLOWED_OPTION_KEYS = {field.name for field in fields(TranslationOptions)}
_SECRET_KEYS = {
    "token",
    "bot_token",
    "telegram_token",
    "token_path",
    "token_file",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "private_key",
    "credentials",
}


# ---------------------------------------------------------------------------
# Serialisation / service helpers
# ---------------------------------------------------------------------------


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(item) for item in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _plain(to_dict())
        except Exception:
            pass
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _plain(model_dump())
        except Exception:
            pass
    if is_dataclass(value):
        return _plain(asdict(value))
    return str(value)


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _secret_key(key: Any) -> bool:
    clean = str(key).strip().lower().replace("-", "_")
    if clean in _SECRET_KEYS:
        return True
    return clean.endswith(("_token", "_secret", "_password", "_api_key", "_private_key"))


def _public(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _public(item)
            for key, item in value.items()
            if not _secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [_public(item) for item in value]
    return value


def _call_supported(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return func(*args, **kwargs)
    parameters = signature.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return func(*args, **kwargs)
    accepted = {
        name: value
        for name, value in kwargs.items()
        if name in parameters
        and parameters[name].kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return func(*args, **accepted)


def _get_service(app: FastAPI) -> Any:
    service = getattr(app.state, "service", None)
    if service is None:
        with app.state.lock:
            service = app.state.service
            if service is None:
                from fex.app.service import FexService

                service = FexService(paths=app.state.paths)
                app.state.service = service
                app.state.owned_service = True
    return service


def _engine_info(service: Any) -> tuple[bool | None, str]:
    try:
        status = service.status()
    except Exception:
        return None, ""
    engine = _get(status, "engine", None)
    if engine is None:
        return None, ""
    if isinstance(engine, Mapping):
        available = engine.get("available")
        state = str(engine.get("state") or "")
    else:
        available = getattr(engine, "available", None)
        state = str(getattr(engine, "state", "") or "")
    if available is None:
        return None, state
    return bool(available), state


def _require_engine(service: Any) -> None:
    available, state = _engine_info(service)
    if available is False or state.lower() == "error":
        raise HTTPException(
            status_code=503,
            detail="The translation engine is not available on this machine.",
        )


def _repo(service: Any, name: str, label: str) -> Any:
    repo = getattr(service, name, None)
    if repo is None:
        raise HTTPException(status_code=503, detail=f"{label} storage is not available.")
    return repo


def _validate_style(value: Any, *, field_name: str = "style") -> str:
    """Validate a style name instead of silently defaulting to ``natural``."""
    raw = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if raw in STYLE_PRESETS:
        return raw
    if raw in STYLE_ALIASES:
        return STYLE_ALIASES[raw]
    allowed = ", ".join(STYLE_PRESETS)
    raise HTTPException(
        status_code=422,
        detail=f"Invalid {field_name} {value!r}. Allowed presets: {allowed}.",
    )


def _language_pair(payload: Any) -> tuple[str, str]:
    source = str(getattr(payload, "source_language", None) or "en").strip().lower()
    target = str(getattr(payload, "target_language", None) or "fa").strip().lower()
    if (source, target) != ("en", "fa"):
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unsupported language pair {source!r} → {target!r}. "
                "The installed LocalTranslate engine supports English → Persian (en → fa) only; "
                "no other engine was substituted."
            ),
        )
    return source, target


def _ensure_requested_engine(service: Any, engine: Any) -> None:
    """Reject an explicitly requested engine that is not available.

    ``auto`` may resolve to any available engine and the result reports which
    one actually ran.  An explicit name must be honoured or the request fails;
    the manager's normal fallback would otherwise be a silent substitution.
    """
    name = str(engine or "").strip().lower()
    if not name or name in {"auto", "default", "any"}:
        return
    manager = getattr(service, "engine_manager", None)
    if manager is None:
        # Duck-typed test services may not expose a manager; the request still
        # reaches the service so its own tests can verify engine selection.
        return
    try:
        available = {str(item).strip().lower() for item in manager.available_engines()}
    except Exception:
        available = set()
    if name not in available:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Requested translation engine {name!r} is not available on this machine. "
                "No fallback engine was used."
            ),
        )


def _translation_arguments(service: Any, payload: Any) -> tuple[str | None, dict[str, Any] | None, list[GlossaryEntry] | None]:
    """Validate a translation request and build service arguments."""
    _language_pair(payload)
    options = dict(payload.options or {})
    unknown = sorted(set(options) - _ALLOWED_OPTION_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                "Unknown translation option(s): "
                + ", ".join(unknown)
                + ". Allowed options: "
                + ", ".join(sorted(_ALLOWED_OPTION_KEYS))
                + "."
            ),
        )
    if "style" in options:
        options["style"] = _validate_style(options["style"], field_name="options.style")
    if payload.engine is not None:
        options["engine"] = payload.engine
    if payload.threads is not None:
        options["cpu_threads"] = payload.threads
    if payload.context is not None:
        options["context"] = bool(payload.context)
    if "style" in options and payload.style is not None:
        # The explicit top-level style wins over the options bag.
        options["style"] = payload.style
    requested_engine = options.get("engine")
    _ensure_requested_engine(service, requested_engine)

    glossary: list[GlossaryEntry] | None = None
    if payload.glossary is not None:
        glossary = [
            GlossaryEntry(
                source=item.source,
                target=item.target,
                preserve=item.preserve,
                case_sensitive=item.case_sensitive,
                category=item.category,
                notes=item.notes,
                enabled=item.enabled,
            )
            for item in payload.glossary
        ]
    return payload.style, (options or None), glossary


def _require_batch_items(payload: Any) -> None:
    # Pydantic already enforces the item and total caps; this guard makes the
    # contract explicit for any future request class reusing the endpoint.
    if not payload.texts:
        raise HTTPException(status_code=422, detail="The batch must contain at least one text.")


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app(service: Any = None, paths: Any = None) -> FastAPI:
    """Create the loopback API app.

    ``service`` is normally a :class:`fex.app.service.FexService`; passing a
    compatible fake is supported for tests.  The app never installs CORS
    middleware, so no cross-origin origin (wildcard or otherwise) is allowed.
    """
    if paths is not None and not hasattr(paths, "data_dir"):
        paths = AppPaths.for_root(Path(paths))
    if paths is None and service is not None:
        paths = getattr(service, "paths", None)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if getattr(app.state, "owned_service", False):
            owned = getattr(app.state, "service", None)
            if owned is not None and hasattr(owned, "shutdown"):
                try:
                    owned.shutdown()
                except Exception:
                    pass

    app = FastAPI(
        title="Fex Translator API",
        version=APP_VERSION,
        description=(
            "Local API for Fex Translator (English → Persian). The server is "
            "loopback-only and has no cloud AI features. Translation content is "
            "never logged or sent to Telegram."
        ),
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        servers=[
            {"url": f"http://{API_HOST}:{DEFAULT_PORT}", "description": "Loopback only"},
        ],
        lifespan=lifespan,
    )
    app.state.service = service
    app.state.paths = paths
    app.state.owned_service = False
    app.state.lock = threading.Lock()
    app.state.translation_gate = threading.BoundedSemaphore(MAX_CONCURRENT_TRANSLATIONS)

    # -- request size guard -------------------------------------------------
    @app.middleware("http")
    async def _limit_request_body(request: Request, call_next: Any) -> Any:
        """Reject oversized JSON bodies early with a stable error envelope.

        Pydantic enforces the per-field/batch limits as well.  This guard is a
        cheap first line of defence for large raw payloads on the loopback API.
        """
        header = request.headers.get("content-length")
        if header:
            try:
                length = int(header)
            except ValueError:
                length = 0
            if length > MAX_REQUEST_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={
                        "error": {
                            "type": "request_too_large",
                            "message": (
                                f"Request body is {length:,} bytes; the maximum is "
                                f"{MAX_REQUEST_BYTES:,} bytes."
                            ),
                        }
                    },
                )
        return await call_next(request)

    # -- error mapping -----------------------------------------------------
    @app.exception_handler(FexError)
    async def _fex_error_handler(_request: Request, exc: FexError) -> JSONResponse:
        if isinstance(exc, EngineUnavailableError):
            status_code, kind = 503, "engine_unavailable"
        elif isinstance(exc, EngineTimeoutError):
            status_code, kind = 504, "engine_timeout"
        elif isinstance(exc, EngineError):
            status_code, kind = 502, "engine_error"
        elif isinstance(exc, ValidationError):
            status_code, kind = 400, "validation_error"
        elif isinstance(exc, NotFoundError):
            status_code, kind = 404, "not_found"
        elif isinstance(exc, DuplicateEntryError):
            status_code, kind = 409, "duplicate"
        elif isinstance(exc, StorageError):
            status_code, kind = 500, "storage_error"
        else:
            status_code, kind = 400, "fex_error"
        return JSONResponse(
            status_code=status_code,
            content={"error": {"type": kind, "message": str(exc)}},
        )

    # -- health / status / metrics ----------------------------------------
    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health(request: Request) -> dict[str, Any]:
        svc = request.app.state.service
        if svc is None:
            try:
                svc = _get_service(request.app)
            except Exception:
                svc = None
        available: bool | None = None
        state = ""
        if svc is not None:
            available, state = _engine_info(svc)
        return {
            "status": "ok",
            "app": APP_NAME,
            "version": APP_VERSION,
            "engine_available": available,
            "engine_state": state,
            "offline": True,
        }

    @app.get("/status", tags=["system"])
    def status(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        return _public(_plain(svc.status()))

    @app.get("/metrics", tags=["system"])
    def metrics(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        return _public(_plain(svc.metrics()))

    # -- translation / language -------------------------------------------
    @app.post("/translate", tags=["translation"])
    def translate(payload: TranslateRequest, request: Request) -> dict[str, Any]:
        """Translate one English text into Persian.

        The request is executed in a worker thread (FastAPI sync endpoint) and
        serialized by ``translation_gate`` so concurrent HTTP clients cannot
        run multiple engine jobs at once.
        """
        svc = _get_service(request.app)
        _require_engine(svc)
        style, options, glossary = _translation_arguments(svc, payload)
        with request.app.state.translation_gate:
            result = _call_supported(
                svc.translate,
                payload.text,
                style=style,
                options=options,
                save_history=payload.save_history,
                use_cache=payload.use_cache,
                glossary=glossary,
            )
        return _plain(result)

    @app.post(
        "/translate/batch",
        response_model=BatchTranslateResponse,
        tags=["translation"],
    )
    def translate_batch(payload: BatchTranslateRequest, request: Request) -> dict[str, Any]:
        """Translate several independent texts, in order, one engine job at a time.

        Each text is passed through the full pipeline independently (no shared
        context between items).  Hidden/Markdown structure is preserved within
        an item, just like ``/translate``.
        """
        svc = _get_service(request.app)
        _require_engine(svc)
        _require_batch_items(payload)
        style, options, glossary = _translation_arguments(svc, payload)
        started = time.perf_counter()
        results: list[dict[str, Any]] = []
        with request.app.state.translation_gate:
            for text in payload.texts:
                result = _call_supported(
                    svc.translate,
                    text,
                    style=style,
                    options=options,
                    save_history=payload.save_history,
                    use_cache=payload.use_cache,
                    glossary=glossary,
                )
                results.append(_plain(result))
        actual_style = payload.style
        if actual_style is None and results:
            actual_style = str(results[0].get("style") or "natural")
        return {
            "results": results,
            "count": len(results),
            "source_language": "en",
            "target_language": "fa",
            "style": actual_style or "natural",
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    @app.post("/analyze-style", tags=["language"])
    def analyze_style(payload: AnalyzeStyleRequest, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        return _plain(svc.analyze_style(payload.text))

    @app.post("/rewrite", tags=["language"])
    def rewrite(payload: RewriteRequest, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        result = _call_supported(svc.rewrite, payload.text, style=payload.style)
        return _plain(result)

    @app.post("/check-quality", tags=["language"])
    def check_quality(payload: CheckQualityRequest, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        result = _call_supported(
            svc.check_quality,
            payload.source,
            payload.translation,
            style=payload.style,
            protection=None,
            options=None,
        )
        return _plain(result)

    # -- glossary ----------------------------------------------------------
    @app.get("/glossary", tags=["glossary"])
    def list_glossary(
        request: Request,
        search: str | None = Query(default=None),
        category: str | None = Query(default=None),
        enabled_only: bool = Query(default=False),
        limit: int | None = Query(default=None, ge=0, le=5000),
    ) -> list[dict[str, Any]]:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        entries = repo.list(
            category=category, enabled_only=enabled_only, query=search, limit=limit
        )
        return [_plain(entry) for entry in entries]

    @app.post("/glossary", status_code=201, tags=["glossary"])
    def create_glossary_entry(
        payload: GlossaryCreateRequest, request: Request
    ) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        entry = repo.add(
            payload.source,
            payload.target,
            preserve=payload.preserve,
            case_sensitive=payload.case_sensitive,
            category=payload.category,
            notes=payload.notes,
            enabled=payload.enabled,
        )
        return _plain(entry)

    @app.get("/glossary/export", tags=["glossary"])
    def export_glossary(
        request: Request,
        format: str = Query(default="json", pattern="^(json|csv)$"),
        category: str | None = Query(default=None),
        enabled_only: bool = Query(default=False),
    ) -> Any:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        if format == "csv":
            text = repo.export_csv(category=category, enabled_only=enabled_only)
            return PlainTextResponse(text, media_type="text/csv; charset=utf-8")
        return repo.export_json(category=category, enabled_only=enabled_only)

    @app.post("/glossary/import", tags=["glossary"])
    def import_glossary(
        payload: GlossaryImportRequest, request: Request
    ) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        if payload.format == "csv":
            report = repo.import_csv(payload.data, replace=payload.replace)
        else:
            report = repo.import_json(payload.data, replace=payload.replace)
        return {"format": payload.format, **report}

    @app.get("/glossary/{entry_id:int}", tags=["glossary"])
    def get_glossary_entry(entry_id: int, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        entry = repo.get(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Glossary entry not found.")
        return _plain(entry)

    @app.put("/glossary/{entry_id:int}", tags=["glossary"])
    def update_glossary_entry(
        entry_id: int, payload: GlossaryUpdateRequest, request: Request
    ) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        values = payload.model_dump(exclude_none=True)
        if not values:
            raise HTTPException(status_code=400, detail="No glossary fields were supplied.")
        return _plain(repo.update(entry_id, **values))

    @app.delete("/glossary/{entry_id:int}", tags=["glossary"])
    def delete_glossary_entry(entry_id: int, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "glossary", "Glossary")
        if not repo.delete(entry_id):
            raise HTTPException(status_code=404, detail="Glossary entry not found.")
        return {"deleted": True, "id": entry_id}

    # -- history -----------------------------------------------------------
    @app.get("/history", tags=["history"])
    def list_history(
        request: Request,
        limit: int = Query(default=50, ge=0, le=500),
        offset: int = Query(default=0, ge=0),
        search: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        svc = _get_service(request.app)
        repo = _repo(svc, "history", "History")
        records = repo.list(limit=limit, offset=offset, search=search)
        return [_plain(record) for record in records]

    @app.delete("/history", tags=["history"])
    def clear_history(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "history", "History")
        return {"deleted": int(repo.clear())}

    @app.get("/history/count", tags=["history"])
    def count_history(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "history", "History")
        return {"count": int(repo.count())}

    @app.post("/history/apply-retention", tags=["history"])
    def apply_history_retention(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "history", "History")
        deleted = 0
        if hasattr(svc, "apply_history_retention"):
            deleted = int(svc.apply_history_retention() or 0)
        else:
            deleted = int(repo.enforce_retention())
        retention: Any = None
        settings = getattr(svc, "settings", None)
        if settings is not None:
            try:
                retention = settings.get("history.retention", None)
            except Exception:
                retention = None
        return {"deleted": deleted, "retention": retention, "count": int(repo.count())}

    @app.get("/history/{history_id:int}", tags=["history"])
    def get_history_record(history_id: int, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "history", "History")
        record = repo.get(history_id)
        if record is None:
            raise HTTPException(status_code=404, detail="History record not found.")
        return _plain(record)

    @app.delete("/history/{history_id:int}", tags=["history"])
    def delete_history_record(history_id: int, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "history", "History")
        if not repo.delete(history_id):
            raise HTTPException(status_code=404, detail="History record not found.")
        return {"deleted": True, "id": history_id}

    # -- style examples / training ----------------------------------------
    @app.get("/style/examples", tags=["style"])
    def list_style_examples(
        request: Request,
        label: str | None = Query(default=None),
        limit: int | None = Query(default=None, ge=0, le=5000),
    ) -> list[dict[str, Any]]:
        svc = _get_service(request.app)
        repo = _repo(svc, "style_examples", "Style example")
        return [_plain(row) for row in repo.list(label=label, limit=limit)]

    @app.post("/style/examples", status_code=201, tags=["style"])
    def add_style_example(
        payload: StyleExampleRequest, request: Request
    ) -> dict[str, Any]:
        svc = _get_service(request.app)
        if hasattr(svc, "add_style_example"):
            return _plain(svc.add_style_example(payload.text, payload.label))
        repo = _repo(svc, "style_examples", "Style example")
        return _plain(repo.add(payload.text, payload.label))

    @app.delete("/style/examples", tags=["style"])
    def clear_style_examples(
        request: Request, label: str | None = Query(default=None)
    ) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "style_examples", "Style example")
        return {"deleted": int(repo.clear(label=label))}

    @app.delete("/style/examples/{example_id:int}", tags=["style"])
    def delete_style_example(example_id: int, request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        repo = _repo(svc, "style_examples", "Style example")
        if not repo.delete(example_id):
            raise HTTPException(status_code=404, detail="Style example not found.")
        return {"deleted": True, "id": example_id}

    @app.post("/style/train", tags=["style"])
    def retrain_style(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        if not hasattr(svc, "retrain_style"):
            raise HTTPException(status_code=501, detail="Style retraining is not available.")
        return _plain(svc.retrain_style())

    @app.get("/style/evaluate", tags=["style"])
    def evaluate_style(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        if not hasattr(svc, "evaluate_style"):
            raise HTTPException(status_code=501, detail="Style evaluation is not available.")
        return _plain(svc.evaluate_style())

    # -- settings ----------------------------------------------------------
    @app.get("/settings", tags=["settings"])
    def get_settings(request: Request) -> Any:
        svc = _get_service(request.app)
        settings = getattr(svc, "settings", None)
        if settings is None:
            raise HTTPException(status_code=503, detail="Settings are not available.")
        for name in ("export", "all"):
            getter = getattr(settings, name, None)
            if callable(getter):
                return _public(_plain(getter()))
        return _public(_plain(settings))

    @app.put("/settings", tags=["settings"])
    def update_settings(
        request: Request, payload: dict[str, Any] = Body(...)
    ) -> Any:
        svc = _get_service(request.app)
        changes = payload
        if set(changes.keys()) == {"settings"} and isinstance(changes.get("settings"), Mapping):
            changes = dict(changes["settings"])
        if hasattr(svc, "update_settings"):
            return _public(_plain(svc.update_settings(changes)))
        settings = getattr(svc, "settings", None)
        if settings is None:
            raise HTTPException(status_code=503, detail="Settings are not available.")
        return _public(_plain(settings.update(changes)))

    @app.post("/settings/reset", tags=["settings"])
    def reset_settings(
        request: Request, section: str | None = Query(default=None)
    ) -> Any:
        svc = _get_service(request.app)
        settings = getattr(svc, "settings", None)
        if settings is None:
            raise HTTPException(status_code=503, detail="Settings are not available.")
        return _public(_plain(settings.reset(section)))

    # -- telegram ----------------------------------------------------------
    @app.get("/telegram/status", tags=["telegram"])
    def telegram_status(request: Request) -> dict[str, Any]:
        svc = _get_service(request.app)
        telegram = getattr(svc, "telegram", None)
        if telegram is None:
            return {"available": False, "configured": False}
        try:
            status = _public(_plain(telegram.status()))
        except Exception as exc:
            return {"available": False, "configured": False, "error": str(exc)}
        if isinstance(status, dict):
            status.setdefault("available", True)
            return status
        return {"available": True, "status": status}

    return app


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``fex-api`` console script (delegates to ``fex serve``)."""
    import sys

    from fex.cli.main import main as cli_main

    arguments = list(sys.argv[1:] if argv is None else argv)
    return cli_main(["serve", *arguments])


# ``uvicorn fex.api.server:app`` support; the service is created on first use.
app = create_app()


__all__ = [
    "create_app",
    "main",
    "app",
    "API_HOST",
    "DEFAULT_PORT",
    "MAX_CONCURRENT_TRANSLATIONS",
]
