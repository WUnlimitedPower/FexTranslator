"""Loopback FastAPI server for Fex Translator.

The server binds only to ``127.0.0.1`` (default port 8765) and is intentionally
same-origin: no wildcard CORS middleware is installed.  The service facade is
created lazily, so ``/health`` and ``/docs`` remain usable while a local engine
is being prepared.
"""

from __future__ import annotations

import inspect
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from fex.api.schemas import (
    AnalyzeStyleRequest,
    CheckQualityRequest,
    GlossaryCreateRequest,
    GlossaryImportRequest,
    GlossaryUpdateRequest,
    HealthResponse,
    RewriteRequest,
    StyleExampleRequest,
    TranslateRequest,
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
        lifespan=lifespan,
    )
    app.state.service = service
    app.state.paths = paths
    app.state.owned_service = False
    app.state.lock = threading.Lock()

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
        svc = _get_service(request.app)
        _require_engine(svc)
        options = dict(payload.options or {})
        if payload.engine is not None:
            options["engine"] = payload.engine
        if payload.threads is not None:
            options["cpu_threads"] = payload.threads
        result = _call_supported(
            svc.translate,
            payload.text,
            style=payload.style,
            options=options or None,
            save_history=payload.save_history,
            use_cache=payload.use_cache,
        )
        return _plain(result)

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


__all__ = ["create_app", "main", "app", "API_HOST", "DEFAULT_PORT"]
