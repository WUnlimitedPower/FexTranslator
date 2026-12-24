from __future__ import annotations

import pytest

from fex.app.service import FexService
from fex.core.contracts import EngineStatus, QualityResult, TranslationResult
from fex.core.paths import AppPaths


class _FakePipeline:
    def translate(self, text, options, progress=None, glossary=None):
        return TranslationResult(
            source=text,
            translation=f"سلام {text}",
            style=options.style,
            engine="fake",
            duration_ms=5.0,
            counts={
                "source_words": 2,
                "source_chars": len(text),
                "segments": 1,
                "target_words": 2,
                "target_chars": 10,
            },
            quality=QualityResult(score=88.0, status="acceptable"),
        )


class _FakeEngineManager:
    def status(self):
        return EngineStatus(name="fake", display_name="Fake", available=True, state="ready")

    def list_engines(self):
        return []

    def unload_all(self):
        pass


class _StorageOnlyService(FexService):
    """FexService with the optional language layer stubbed out.

    This keeps the test focused on the storage/CLI/API alignment contract while
    Agent 3's language package is still landing.
    """

    def _init_language(self):
        self._style_analyzer = None
        self._rewriter = None
        self._quality_checker = None

    def _reload_pipeline(self):
        if not hasattr(self, "_fake_pipeline"):
            self._fake_pipeline = _FakePipeline()
        self._pipeline = self._fake_pipeline

    def _make_telegram(self):
        return None


@pytest.fixture()
def service(tmp_path):
    svc = _StorageOnlyService(
        AppPaths.for_root(tmp_path), engine_manager=_FakeEngineManager()
    )
    yield svc
    svc.shutdown()


def test_service_translate_persists_history_and_stats(service):
    result = service.translate("Hello world")
    assert result.history_id is not None
    assert service.history.count() == 1
    row = service.history.list()[0]
    assert row["source"] == "Hello world"
    assert row["translation"] == "سلام Hello world"
    assert row["quality_score"] == 88.0
    assert row["quality_status"] == "acceptable"
    assert row["word_count"] == 2
    assert row["char_count"] == 11
    assert row["engine"] == "fake"

    summary = service.stats.summary()
    assert summary["translations"] == 1
    assert summary["words"] == 2
    assert summary["chars"] == 11
    assert summary["quality"]["acceptable"] == 1

    # ServiceStatus calls db.schema_version() as a method; the database property
    # is callable so both styles agree.
    status = service.status()
    assert status.database["schema_version"] == service.db.schema_version == 1
    assert status.history_count == 1
    assert status.glossary_count == service.glossary.count()


def test_service_retention_zero_disables_history_but_keeps_stats(service):
    service.translate("One")
    service.settings.set("history.retention", 0)
    assert service.history.count() == 0

    result = service.translate("Two")
    assert result.history_id is None
    assert service.history.count() == 0
    assert service.stats.summary()["translations"] == 2

    service.update_settings({"history": {"retention": 10}})
    result = service.translate("Three")
    assert result.history_id is not None
    assert service.history.count() == 1


def test_service_clear_application_data_keep_settings(service):
    service.settings.set("appearance.theme", "dark")
    service.translate("Hello")
    service.glossary.add("Custom", "سفارشی")
    assert service.stats.summary()["translations"] == 1

    service.clear_application_data(keep_settings=True)
    assert service.settings.get("appearance.theme") == "dark"
    assert service.settings.retention == 10
    assert service.history.count() == 0
    assert service.glossary.count() == 0
    assert service.stats.summary()["translations"] == 0
    assert service.db.meta_get("glossary_seeded") is None

    service.translate("Again")
    service.clear_application_data(keep_settings=False)
    assert service.settings.get("appearance.theme") == "system"
    assert service.settings.retention == 10
    assert service.history.count() == 0
    # The settings row is re-written immediately, not only on next launch.
    row = service.db.fetch_one("SELECT value FROM settings WHERE key = 'app'")
    assert row is not None
