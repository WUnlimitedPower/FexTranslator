"""FexService integration tests (real engine, isolated SQLite profile)."""

from __future__ import annotations

import pytest

from fex.app.service import FexService
from fex.core.contracts import GlossaryEntry
from fex.core.paths import AppPaths
from fex.engines.manager import EngineManager


@pytest.fixture()
def service(tmp_path):
    manager = EngineManager()
    try:
        manager.resolve_name("auto")
    except Exception as exc:
        pytest.skip(f"LocalTranslate engine unavailable: {exc}")
    svc = FexService(paths=AppPaths.for_root(tmp_path / "profile"), engine_manager=manager)
    try:
        yield svc
    finally:
        svc.shutdown()


@pytest.mark.integration
def test_translate_and_persistence(service):
    result = service.translate("Hello, how are you?", style="natural")
    assert result.translation.strip()
    assert result.quality is not None
    assert result.engine
    assert service.history.count() == 1
    summary = service.stats.summary()
    assert summary["translations"] == 1
    assert summary["words"] >= 3
    assert summary["chars"] >= 10
    assert summary["segments"] >= 1
    row = service.history.list(limit=1)[0]
    assert row["translation"] == result.translation
    assert row["source"] == "Hello, how are you?"
    # Status / metrics are real and include the engine + cache.
    st = service.status()
    assert st.engine is not None
    assert st.history_count == 1
    metrics = service.metrics()
    assert metrics["stats"]["translations"] == 1
    assert metrics["cache"]["lookups"] >= 1
    assert metrics["token_usage"]["supported"] is False
    assert metrics["engine"]["name"]


@pytest.mark.integration
def test_history_retention_is_immediate(service):
    service.update_settings({"history.retention": 25})
    for i in range(15):
        service.history.add(source_text=f"Source {i}", translation=f"ترجمه {i}", style="natural")
    assert service.history.count() == 15
    service.update_settings({"history.retention": 10})
    assert service.history.count() == 10
    service.update_settings({"history.retention": 0})
    assert service.history.count() == 0
    service.update_settings({"history.retention": 10})
    service.history.add(source_text="After re-enabling history.", translation="پس از فعال‌سازی", style="natural")
    assert service.history.count() == 1
    assert service.apply_history_retention() == 0


@pytest.mark.integration
def test_style_rewrite_and_quality_direct(service):
    style = service.analyze_style("سلام! حالت چطوره؟ خیلی خوبم، مرسی.")
    assert abs(style.percentages_sum() - 100.0) < 0.01
    assert style.dominant in {"conversational", "neutral", "formal"}
    rewritten = service.rewrite("من قادر به انجام این کار نیستم.", "natural")
    assert "نمی‌تونم" in rewritten.text or "نمی‌تونم" in rewritten.text
    quality = service.check_quality(
        "I can't do this.", "من نمی‌تونم این کار رو انجام بدم.", style="natural"
    )
    assert 0 <= quality.score <= 100
    assert quality.status in {"acceptable", "needs_review", "not_acceptable"}


@pytest.mark.integration
def test_clear_application_data_keeps_settings_by_default(service):
    service.update_settings({"appearance.theme": "dark", "history.retention": 10})
    service.translate("Clear me later.", style="natural")
    assert service.history.count() == 1
    service.clear_application_data(keep_settings=True)
    assert service.history.count() == 0
    assert service.settings.get("appearance.theme") == "dark"
    assert service.stats.summary()["translations"] == 0


@pytest.mark.integration
def test_per_request_glossary_override_is_not_persisted(service):
    saved_count = service.glossary.count()
    result = service.translate(
        "The Quest begins in Eldoria. Talk to the guild master.",
        style="natural",
        save_history=False,
        glossary=[
            GlossaryEntry(source="Quest", target="مأموریت", category="game"),
            GlossaryEntry(source="Eldoria", target="الدوریا", category="place"),
        ],
    )
    assert "مأموریت" in result.translation
    assert "الدوریا" in result.translation
    assert "Quest" not in result.translation
    assert service.glossary.count() == saved_count
    # A later call without an override uses the saved glossary again, not the
    # temporary entries.
    assert service.glossary.list(query="Quest") == []
