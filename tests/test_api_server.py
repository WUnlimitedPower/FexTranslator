from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.middleware.cors import CORSMiddleware

from fex.api.server import API_HOST, DEFAULT_PORT, app as module_app, create_app
from fex.core.contracts import (
    EngineStatus,
    QualityResult,
    RewriteResult,
    ServiceStatus,
    StyleResult,
    TranslationResult,
)
from fex.core.errors import EngineUnavailableError, ValidationError
from fex.core.paths import AppPaths
from fex.storage import open_storage
from fex.version import APP_VERSION

SECRET_TOKEN = "987654321:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefgh"


class FakeTelegram:
    def status(self) -> dict:
        return {
            "configured": True,
            "running": False,
            "token": SECRET_TOKEN,
            "token_path": "/secret/telegram_token",
        }


class FakeService:
    def __init__(self, root: Path, *, available: bool = True) -> None:
        self.paths = AppPaths.for_root(root)
        self.storage = open_storage(self.paths)
        self.db = self.storage.db
        self.settings = self.storage.settings
        self.history = self.storage.history
        self.glossary = self.storage.glossary
        self.style_examples = self.storage.style_examples
        self.stats = self.storage.stats
        self.corrections = self.storage.corrections
        self.telegram = FakeTelegram()
        self.available = available
        self.raise_unavailable = False
        self.calls: list[dict] = []

    def translate(
        self,
        text,
        *,
        style=None,
        options=None,
        progress=None,
        save_history=True,
        use_cache=True,
        glossary=None,
    ):
        self.calls.append(
            {
                "text": text,
                "style": style,
                "options": options,
                "save_history": save_history,
                "use_cache": use_cache,
                "glossary": glossary,
            }
        )
        if not str(text).strip():
            raise ValidationError("Text is empty.")
        if not self.available or self.raise_unavailable:
            raise EngineUnavailableError("The fake engine is unavailable.")
        opts = dict(options or {})
        resolved_style = style or opts.get("style") or "natural"
        engine = opts.get("engine") or "fake"
        result = TranslationResult(
            source=text,
            translation=f"ترجمه: {text}",
            style=resolved_style,
            engine=engine,
            counts={"source_words": len(str(text).split()), "source_chars": len(str(text))},
        )
        if save_history and opts.get("history", True) and self.settings.retention != 0:
            result.history_id = self.history.add(
                source_text=text,
                translation=result.translation,
                style=resolved_style,
                engine=engine,
            )
        self.stats.record_translation(
            words=len(str(text).split()),
            chars=len(str(text)),
            segments=1,
            duration_ms=10.0,
            style=resolved_style,
            engine=engine,
        )
        return result

    def analyze_style(self, text: str) -> StyleResult:
        if text == "bad":
            raise ValidationError("Unusable Persian text.")
        return StyleResult(
            percentages={"conversational": 70.0, "neutral": 20.0, "formal": 10.0},
            dominant="conversational",
            confidence=0.8,
            sample_size=1,
        )

    def rewrite(self, text: str, style: str = "natural") -> RewriteResult:
        return RewriteResult(text=f"{text}!", style=style, changed=True)

    def check_quality(self, source, translation, *, style="natural", protection=None, options=None) -> QualityResult:
        return QualityResult(score=95.0, status="acceptable", summary="ok")

    def add_style_example(self, text: str, label: str) -> dict:
        return {"example": self.style_examples.add(text, label), "retrained": True, "evaluation": {}}

    def retrain_style(self) -> dict:
        return {"retrained": True}

    def evaluate_style(self) -> dict:
        return {"accuracy": 0.9}

    def apply_history_retention(self) -> int:
        return self.history.enforce_retention()

    def update_settings(self, changes: dict) -> dict:
        return self.settings.update(changes)

    def status(self) -> ServiceStatus:
        engine = EngineStatus(
            name="fake",
            display_name="Fake Engine",
            available=self.available,
            state="ready" if self.available else "unavailable",
        )
        return ServiceStatus(
            version=APP_VERSION,
            engine=engine,
            history_count=self.history.count(),
            glossary_count=self.glossary.count(),
            database={
                "path": str(self.db.path),
                "schema_version": self.db.schema_version(),
                "size_bytes": self.db.size_bytes(),
            },
            telegram=self.telegram.status(),
        )

    def metrics(self) -> dict:
        return {
            "app": "Fex Translator",
            "stats": self.stats.summary(),
            "cache": {"entries": 0},
            "token_usage": {"supported": False, "value": None, "label": "N/A"},
            "telegram": self.telegram.status(),
        }

    def shutdown(self) -> None:
        self.db.close()


@pytest.fixture()
def api(tmp_path):
    service = FakeService(tmp_path)
    app = create_app(service=service)
    with TestClient(app) as client:
        yield client, service
    service.shutdown()


# ------------------------------------------------------------- system routes


def test_health_status_and_metrics(api):
    client, service = api

    health = client.get("/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["app"] == "Fex Translator"
    assert payload["engine_available"] is True
    assert payload["offline"] is True

    status = client.get("/status")
    assert status.status_code == 200
    payload = status.json()
    assert payload["engine"]["name"] == "fake"
    assert payload["engine"]["available"] is True
    assert payload["history_count"] == 0
    assert payload["glossary_count"] > 0
    # The fake telegram status deliberately contains a token; it must be dropped.
    assert "token" not in payload["telegram"]
    assert "token_path" not in payload["telegram"]
    assert SECRET_TOKEN not in status.text

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    payload = metrics.json()
    assert payload["stats"]["translations"] == 0
    assert payload["token_usage"]["value"] is None
    assert SECRET_TOKEN not in metrics.text


def test_translate_success_options_and_history(api):
    client, service = api
    response = client.post(
        "/translate",
        json={
            "text": "Hello",
            "style": "formal",
            "engine": "argos",
            "threads": 3,
            "save_history": True,
            "use_cache": True,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["translation"] == "ترجمه: Hello"
    assert payload["style"] == "formal"
    assert payload["engine"] == "argos"
    assert isinstance(payload["history_id"], int)
    assert service.history.count() == 1
    call = service.calls[-1]
    assert call["style"] == "formal"
    assert call["options"] == {"engine": "argos", "cpu_threads": 3}
    assert call["save_history"] is True
    assert call["use_cache"] is True

    response = client.post(
        "/translate",
        json={"text": "No history", "save_history": False, "use_cache": False},
    )
    assert response.status_code == 200
    assert response.json()["history_id"] is None
    assert service.history.count() == 1
    assert service.calls[-1]["save_history"] is False
    assert service.calls[-1]["use_cache"] is False

    response = client.post(
        "/translate",
        json={"text": "With options", "options": {"engine": "localtranslate", "cpu_threads": 2}},
    )
    assert response.status_code == 200
    assert service.calls[-1]["options"] == {"engine": "localtranslate", "cpu_threads": 2}


def test_translate_engine_unavailable_and_validation(api):
    client, service = api
    service.available = False
    response = client.post("/translate", json={"text": "Hello"})
    assert response.status_code == 503
    assert "engine" in response.json()["detail"].lower()
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["engine_available"] is False

    service.available = True
    service.raise_unavailable = True
    response = client.post("/translate", json={"text": "Hello"})
    assert response.status_code == 503
    assert response.json()["error"]["type"] == "engine_unavailable"
    service.raise_unavailable = False

    assert client.post("/translate", json={"text": ""}).status_code == 422
    assert client.post("/translate", json={}).status_code == 422
    assert client.post("/translate", json={"text": "   "}).status_code == 400
    assert client.post("/translate", json={"text": "Hello", "threads": 0}).status_code == 422


def test_language_endpoints_and_error_mapping(api):
    client, service = api

    response = client.post("/analyze-style", json={"text": "من نمی‌دونم"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["dominant"] == "conversational"
    assert sum(payload["percentages"].values()) == 100.0

    response = client.post("/rewrite", json={"text": "سلام", "style": "formal"})
    assert response.status_code == 200
    assert response.json()["text"] == "سلام!"
    assert response.json()["style"] == "formal"

    response = client.post("/check-quality", json={"source": "Hello", "translation": "سلام"})
    assert response.status_code == 200
    assert response.json()["score"] == 95.0

    assert client.post("/analyze-style", json={"text": ""}).status_code == 422
    assert client.post("/rewrite", json={"text": ""}).status_code == 422
    assert client.post("/check-quality", json={"translation": ""}).status_code == 422

    # A Fex ValidationError raised inside the service maps to a 400 envelope.
    response = client.post("/analyze-style", json={"text": "bad"})
    assert response.status_code == 400
    assert response.json()["error"]["type"] == "validation_error"


# ------------------------------------------------------------------ glossary


def test_glossary_crud_search_and_import_export(api):
    client, service = api

    listed = client.get("/glossary")
    assert listed.status_code == 200
    assert len(listed.json()) >= 10

    created = client.post(
        "/glossary",
        json={
            "source": "Hello",
            "target": "سلام",
            "preserve": True,
            "case_sensitive": True,
            "category": "test",
            "notes": "greeting",
        },
    )
    assert created.status_code == 201
    entry = created.json()
    ident = entry["id"]
    assert entry["source"] == "Hello"
    assert entry["target"] == "سلام"
    assert entry["preserve"] is True
    assert entry["case_sensitive"] is True
    assert entry["category"] == "test"
    assert entry["notes"] == "greeting"

    # Duplicate source -> 409 from DuplicateEntryError.
    duplicate = client.post("/glossary", json={"source": "Hello", "target": "x"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["type"] == "duplicate"

    assert client.get(f"/glossary/{ident}").json()["source"] == "Hello"
    assert client.get("/glossary/999999").status_code == 404

    found = client.get("/glossary", params={"search": "Hello"})
    assert found.status_code == 200
    assert [row["source"] for row in found.json()] == ["Hello"]
    filtered = client.get("/glossary", params={"category": "test", "enabled_only": "true"})
    assert [row["source"] for row in filtered.json()] == ["Hello"]

    updated = client.put(
        f"/glossary/{ident}", json={"target": "درود", "notes": "updated", "enabled": False}
    )
    assert updated.status_code == 200
    assert updated.json()["target"] == "درود"
    assert updated.json()["enabled"] is False
    assert client.put(f"/glossary/{ident}", json={}).status_code == 400
    enabled_rows = client.get("/glossary", params={"enabled_only": "true"}).json()
    assert all(row["source"] != "Hello" for row in enabled_rows)

    exported = client.get("/glossary/export")
    assert exported.status_code == 200
    exported_json = exported.json()
    assert any(row["source"] == "Hello" for row in exported_json)
    assert all("id" not in row for row in exported_json)

    csv_response = client.get("/glossary/export", params={"format": "csv"})
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    assert csv_response.text.splitlines()[0] == (
        "source,target,preserve,case_sensitive,category,notes,enabled"
    )

    imported = client.post(
        "/glossary/import",
        json={
            "format": "json",
            "data": json.dumps([{"source": "Imported", "target": "واردشده"}]),
            "replace": True,
        },
    )
    assert imported.status_code == 200
    report = imported.json()
    assert report["format"] == "json"
    assert report["created"] == 1
    assert report["removed"] >= 1
    assert [row["source"] for row in client.get("/glossary").json()] == ["Imported"]

    csv_import = client.post(
        "/glossary/import",
        json={
            "format": "csv",
            "data": "source,target\nFrom CSV,از سی‌اس‌وی\n",
            "replace": True,
        },
    )
    assert csv_import.status_code == 200
    assert csv_import.json()["created"] == 1
    assert client.get("/glossary", params={"search": "From CSV"}).json()[0]["target"] == "از سی‌اس‌وی"

    bad_import = client.post(
        "/glossary/import", json={"format": "json", "data": "{not json", "replace": False}
    )
    assert bad_import.status_code == 400

    deleted = client.delete(f"/glossary/{ident}")
    assert deleted.status_code == 404  # already replaced away
    current = client.get("/glossary").json()[0]
    assert client.delete(f"/glossary/{current['id']}").json()["deleted"] is True
    assert client.get("/glossary").json() == []


# ------------------------------------------------------------------- history


def test_history_endpoints_and_retention(api):
    client, service = api
    for text in ("One", "Two", "Three"):
        assert client.post("/translate", json={"text": text}).status_code == 200
    assert service.history.count() == 3

    listing = client.get("/history", params={"limit": 2})
    assert listing.status_code == 200
    rows = listing.json()
    assert len(rows) == 2
    assert rows[0]["source"] == "Three"

    assert client.get("/history", params={"search": "Two"}).json()[0]["source"] == "Two"
    assert client.get("/history/count").json() == {"count": 3}
    assert client.get("/history", params={"limit": "abc"}).status_code == 422

    ident = rows[0]["id"]
    assert client.get(f"/history/{ident}").json()["source"] == "Three"
    assert client.delete(f"/history/{ident}").json() == {"deleted": True, "id": ident}
    assert client.get(f"/history/{ident}").status_code == 404
    assert client.delete(f"/history/{ident}").status_code == 404
    assert client.get("/history/count").json() == {"count": 2}

    applied = client.post("/history/apply-retention")
    assert applied.status_code == 200
    assert applied.json()["retention"] == 10
    assert applied.json()["count"] == 2

    # Setting retention to 0 trims immediately and disables new history rows.
    response = client.put("/settings", json={"history": {"retention": 0}})
    assert response.status_code == 200
    assert response.json()["history"]["retention"] == 0
    assert client.get("/history/count").json() == {"count": 0}
    response = client.post("/translate", json={"text": "Not stored"})
    assert response.status_code == 200
    assert response.json()["history_id"] is None
    assert client.get("/history").json() == []

    # With history enabled again, DELETE /history clears everything.
    client.put("/settings", json={"history": {"retention": 10}})
    client.post("/translate", json={"text": "Stored"})
    assert client.delete("/history").json() == {"deleted": 1}
    assert client.get("/history/count").json() == {"count": 0}


# --------------------------------------------------------------------- style


def test_style_examples_and_training(api):
    client, service = api
    assert client.get("/style/examples").json() == []

    created = client.post(
        "/style/examples", json={"text": "من نمی‌دونم", "label": "colloquial"}
    )
    assert created.status_code == 201
    payload = created.json()
    assert payload["example"]["label"] == "colloquial"
    assert payload["retrained"] is True
    assert payload["example"]["text"] == "من نمی‌دونم"

    second = client.post("/style/examples", json={"text": "من نمی‌دانم", "label": "neutral"})
    assert second.status_code == 201
    assert client.post(
        "/style/examples", json={"text": "x", "label": "slang"}
    ).status_code == 422
    assert client.post("/style/examples", json={"text": "", "label": "neutral"}).status_code == 422

    listed = client.get("/style/examples").json()
    assert len(listed) == 2
    assert [row["label"] for row in client.get("/style/examples", params={"label": "neutral"}).json()] == [
        "neutral"
    ]
    ident = listed[0]["id"]
    assert client.delete(f"/style/examples/{ident}").json()["deleted"] is True
    assert client.delete(f"/style/examples/{ident}").status_code == 404

    assert client.post("/style/train").json()["retrained"] is True
    assert client.get("/style/evaluate").json()["accuracy"] == 0.9
    assert client.delete("/style/examples").json()["deleted"] == 1
    assert service.style_examples.count() == 0


# ---------------------------------------------------------- settings/telegram


def test_settings_and_telegram_status(api):
    client, service = api
    settings = client.get("/settings")
    assert settings.status_code == 200
    assert settings.json()["appearance"]["theme"] == "system"

    updated = client.put("/settings", json={"appearance": {"theme": "dark"}})
    assert updated.status_code == 200
    assert updated.json()["appearance"]["theme"] == "dark"
    assert client.get("/settings").json()["appearance"]["theme"] == "dark"

    wrapped = client.put("/settings", json={"settings": {"appearance": {"theme": "light"}}})
    assert wrapped.status_code == 200
    assert wrapped.json()["appearance"]["theme"] == "light"

    # Invalid values are clamped by the shared schema; API never exposes non-loopback.
    clamped = client.put(
        "/settings",
        json={"history": {"retention": 7}, "api": {"host": "0.0.0.0", "port": 99999}},
    )
    assert clamped.status_code == 200
    payload = clamped.json()
    assert payload["history"]["retention"] == 10
    assert payload["api"]["host"] == "127.0.0.1"
    assert payload["api"]["port"] == 65535

    reset = client.post("/settings/reset", params={"section": "appearance"})
    assert reset.status_code == 200
    assert reset.json()["appearance"]["theme"] == "system"
    assert client.post("/settings/reset", params={"section": "nope"}).status_code == 400

    telegram = client.get("/telegram/status")
    assert telegram.status_code == 200
    payload = telegram.json()
    assert payload["available"] is True
    assert payload["configured"] is True
    assert "token" not in payload
    assert "token_path" not in payload
    assert SECRET_TOKEN not in telegram.text

    service.telegram = None
    unavailable = client.get("/telegram/status").json()
    assert unavailable == {"available": False, "configured": False}


# ---------------------------------------------------------- docs / security


def test_docs_openapi_and_no_wildcard_cors(tmp_path):
    # Isolated paths ensure the lazy service never touches the real user DB.
    app = create_app(paths=AppPaths.for_root(tmp_path))
    assert API_HOST == "127.0.0.1"
    assert DEFAULT_PORT == 8765
    assert app.state.service is None

    paths = {route.path for route in app.routes}
    required = {
        "/health",
        "/status",
        "/translate",
        "/translate/batch",
        "/analyze-style",
        "/rewrite",
        "/check-quality",
        "/glossary",
        "/history",
        "/metrics",
        "/style/examples",
        "/telegram/status",
        "/docs",
        "/openapi.json",
    }
    assert required.issubset(paths)

    with TestClient(app) as client:
        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "swagger" in docs.text.lower()
        spec = client.get("/openapi.json")
        assert spec.status_code == 200
        assert "/translate" in spec.json()["paths"]
        assert "/glossary" in spec.json()["paths"]
        assert "/style/examples" in spec.json()["paths"]

        # No CORS middleware was installed and no wildcard origin is echoed.
        response = client.get("/health", headers={"Origin": "http://example.invalid"})
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers
        options = client.options(
            "/translate", headers={"Origin": "http://example.invalid"}
        )
        assert "access-control-allow-origin" not in options.headers

    middleware_classes = [getattr(item, "cls", None) for item in app.user_middleware]
    assert CORSMiddleware not in middleware_classes


def test_create_app_is_lazy_and_accepts_paths(tmp_path):
    root = tmp_path / "profile"
    app = create_app(paths=AppPaths.for_root(root))
    assert app.state.service is None
    assert app.state.paths.data_dir == root / "data"

    # A Path is accepted too and converted to an isolated AppPaths profile.
    app2 = create_app(paths=root)
    assert app2.state.service is None
    assert app2.state.paths.data_dir == root / "data"

    # /health must stay usable even while FexService/dependencies are unavailable.
    with TestClient(app2) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["offline"] is True


def test_module_level_app_is_configured():
    assert module_app.title == "Fex Translator API"
    assert module_app.version == APP_VERSION


# --------------------------------------------------------- batch / limits


class _SlowService(FakeService):
    """FakeService that records how many translate calls overlap."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self._state_lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def translate(self, text, **kwargs):
        with self._state_lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.25)
            return super().translate(text, **kwargs)
        finally:
            with self._state_lock:
                self.active -= 1


def test_translate_batch_success_order_and_style(api):
    client, service = api
    response = client.post(
        "/translate/batch",
        json={
            "texts": ["Batch one", "Batch two", "Batch three"],
            "style": "conversational",
            "source_language": "en",
            "target_language": "fa",
            "save_history": False,
            "use_cache": False,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 3
    assert payload["style"] == "conversational"
    assert payload["source_language"] == "en"
    assert payload["target_language"] == "fa"
    assert [item["source"] for item in payload["results"]] == [
        "Batch one",
        "Batch two",
        "Batch three",
    ]
    assert [item["translation"] for item in payload["results"]] == [
        "ترجمه: Batch one",
        "ترجمه: Batch two",
        "ترجمه: Batch three",
    ]
    assert len(service.calls) == 3
    assert [call["text"] for call in service.calls] == ["Batch one", "Batch two", "Batch three"]
    assert all(call["style"] == "conversational" for call in service.calls)
    assert all(call["save_history"] is False for call in service.calls)
    assert service.history.count() == 0
    assert payload["duration_ms"] >= 0


def test_translate_batch_validation_limits(api):
    client, _service = api
    assert client.post("/translate/batch", json={"texts": []}).status_code == 422
    assert client.post("/translate/batch", json={"texts": ["ok"] * 21}).status_code == 422
    assert client.post("/translate/batch", json={"texts": ["x" * 20_001]}).status_code == 422
    # 3 x 20,000 = 60,000 > total 50,000 cap even though each item is valid.
    response = client.post("/translate/batch", json={"texts": ["x" * 20_000] * 3})
    assert response.status_code == 422
    # A raw oversized body is rejected by the request-size middleware.
    response = client.post("/translate", json={"text": "x" * 300_000})
    assert response.status_code == 413
    assert response.json()["error"]["type"] == "request_too_large"


def test_translate_language_style_and_option_validation(api):
    client, _service = api
    # Unsupported pairs are rejected explicitly; no engine substitution occurs.
    response = client.post(
        "/translate",
        json={"text": "Hello", "source_language": "fa", "target_language": "fa"},
    )
    assert response.status_code == 422
    assert "Unsupported language pair" in response.json()["detail"]
    assert "no other engine was substituted" in response.json()["detail"].lower()
    assert (
        client.post(
            "/translate",
            json={"text": "Hello", "source_language": "en", "target_language": "en"},
        ).status_code
        == 422
    )
    assert client.post("/translate", json={"text": "Hello", "source_language": "de"}).status_code == 422
    assert client.post("/translate", json={"text": "Hello", "style": "not-a-style"}).status_code == 422
    response = client.post(
        "/translate",
        json={"text": "Hello", "options": {"style": "not-a-style"}},
    )
    assert response.status_code == 422
    assert "Invalid options.style" in response.json()["detail"]
    response = client.post(
        "/translate",
        json={"text": "Hello", "options": {"unknown_option": 1}},
    )
    assert response.status_code == 422
    assert "Unknown translation option" in response.json()["detail"]


def test_translate_glossary_context_and_explicit_engine(api):
    client, service = api
    response = client.post(
        "/translate",
        json={
            "text": "The Quest begins.",
            "save_history": False,
            "glossary": [
                {
                    "source": "Quest",
                    "target": "مأموریت",
                    "category": "game",
                    "notes": "per-request override",
                }
            ],
            "context": False,
            "options": {"batch_size": 8},
        },
    )
    assert response.status_code == 200
    call = service.calls[-1]
    assert call["options"] == {"batch_size": 8, "context": False}
    assert call["glossary"] is not None
    assert len(call["glossary"]) == 1
    assert call["glossary"][0].source == "Quest"
    assert call["glossary"][0].target == "مأموریت"
    assert call["glossary"][0].category == "game"
    # An explicit empty list means "no glossary for this request".
    response = client.post(
        "/translate",
        json={"text": "Hello", "save_history": False, "glossary": []},
    )
    assert response.status_code == 200
    assert service.calls[-1]["glossary"] == []
    # Explicit unavailable engine: 503, never silently served by another engine.
    service.engine_manager = SimpleNamespace(available_engines=lambda: ["localtranslate"])
    response = client.post(
        "/translate",
        json={"text": "Hello", "engine": "argos", "save_history": False},
    )
    assert response.status_code == 503
    assert "No fallback engine was used" in response.json()["detail"]
    # Explicit available engine still works.
    response = client.post(
        "/translate",
        json={"text": "Hello", "engine": "localtranslate", "save_history": False},
    )
    assert response.status_code == 200
    assert response.json()["engine"] == "localtranslate"


def test_batch_requests_are_serialized_by_the_translation_gate(tmp_path):
    service = _SlowService(tmp_path)
    app = create_app(service=service)
    try:
        with TestClient(app) as client:
            def call(text: str):
                return client.post("/translate", json={"text": text, "save_history": False})

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(call, "First"), pool.submit(call, "Second")]
                responses = [future.result(timeout=10) for future in futures]
            assert [response.status_code for response in responses] == [200, 200]
            assert service.max_active == 1, "the API gate allowed overlapping engine jobs"
            assert len(service.calls) == 2
    finally:
        service.shutdown()


@pytest.mark.integration
def test_real_engine_batch_through_api(tmp_path):
    """End-to-end: FastAPI -> FexService -> pipeline -> LocalTranslate."""
    from fex.app.service import FexService
    from fex.engines.manager import EngineManager

    manager = EngineManager()
    try:
        manager.resolve_name("auto")
    except Exception as exc:  # pragma: no cover - machine without the engine
        pytest.skip(f"LocalTranslate unavailable: {exc}")
    service = FexService(paths=AppPaths.for_root(tmp_path / "live-profile"), engine_manager=manager)
    app = create_app(service=service)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/translate/batch",
                json={
                    "texts": ["Hello, how are you?", "The guards are coming!"],
                    "style": "natural",
                    "save_history": False,
                    "use_cache": False,
                },
            )
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["count"] == 2
            assert payload["style"] == "natural"
            assert all(item["engine"] == "localtranslate" for item in payload["results"])
            assert all(
                any("؀" <= ch <= "ۿ" for ch in item["translation"])
                for item in payload["results"]
            )
            assert "نمی" in payload["results"][1]["translation"] or "نگهبان" in payload["results"][1]["translation"]

            # A per-request glossary override reaches the real pipeline.
            response = client.post(
                "/translate",
                json={
                    "text": "The Quest begins in Eldoria.",
                    "save_history": False,
                    "use_cache": False,
                    "glossary": [
                        {"source": "Quest", "target": "مأموریت"},
                        {"source": "Eldoria", "target": "الدوریا"},
                    ],
                },
            )
            assert response.status_code == 200, response.text
            translation = response.json()["translation"]
            assert "مأموریت" in translation and "الدوریا" in translation
    finally:
        service.shutdown()
