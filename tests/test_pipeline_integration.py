"""End-to-end pipeline tests using the real LocalTranslate engine.

These tests are marked ``integration`` and require the installed LocalTranslate
Flatpak.  They are skipped cleanly when the engine is unavailable.
"""

from __future__ import annotations

import pytest

from fex.core.contracts import GlossaryEntry, TranslationOptions
from fex.engines.manager import EngineManager
from fex.pipeline.translation import TranslationPipeline


@pytest.fixture(scope="module")
def manager():
    m = EngineManager()
    try:
        m.status()
    except Exception:
        pytest.skip("engine manager unavailable")
    try:
        available = m.resolve_name("auto")
    except Exception:
        pytest.skip("LocalTranslate Flatpak is not available")
    if not available:
        pytest.skip("LocalTranslate Flatpak is not available")
    return m


@pytest.fixture(scope="module")
def pipeline(manager):
    return TranslationPipeline(manager)


@pytest.mark.integration
def test_short_translation_returns_persian_with_style_and_quality(pipeline):
    result = pipeline.translate(
        "Hello, how are you?",
        TranslationOptions(style="natural", cpu_threads=2, batch_size=2),
    )
    assert result.translation.strip()
    assert any("\u0600" <= ch <= "\u06ff" for ch in result.translation)
    assert result.quality is not None
    assert result.style_analysis is not None
    assert abs(result.style_analysis.percentages_sum() - 100.0) < 0.01
    assert result.counts["segments"] >= 1
    assert result.duration_ms > 0


@pytest.mark.integration
def test_placeholders_names_numbers_and_markup_survive(pipeline):
    source = (
        "Press {player_name} to continue. You have 30 gold and 3 health. "
        "Talk to John in Eldoria at https://example.com/help or support@example.com. "
        "Use $variable, %s and {0}. Press §a to open <color=red>settings</color>."
    )
    result = pipeline.translate(source, TranslationOptions(style="natural", batch_size=2))
    out = result.translation
    for original in (
        "{player_name}",
        "30",
        "3",
        "John",
        "Eldoria",
        "https://example.com/help",
        "support@example.com",
        "$variable",
        "%s",
        "{0}",
        "§a",
        "<color=red>",
        "</color>",
    ):
        assert original in out, f"missing protected value {original!r} in {out!r}"
    assert result.protection.ok, result.protection.warnings
    assert "[[FEX_" not in out
    assert "FEX_" not in out


@pytest.mark.integration
def test_glossary_is_applied_and_preserved(pipeline):
    glossary = [
        GlossaryEntry(source="Quest", target="مأموریت", category="game"),
        GlossaryEntry(source="Eldoria", target="الدوریا", preserve=False, category="place"),
    ]
    result = pipeline.translate(
        "The Quest begins in Eldoria. Talk to the guild master.",
        TranslationOptions(style="natural", batch_size=2),
        glossary=glossary,
    )
    out = result.translation
    assert "مأموریت" in out
    assert "الدوریا" in out
    assert "Quest" not in out
    assert any(item.kind == "glossary" for item in result.protection.items)
    assert {item.original for item in result.protection.items} >= {"مأموریت", "الدوریا"}


@pytest.mark.integration
def test_normalization_fixes_common_zwnj_from_engine(pipeline):
    # LocalTranslate tends to emit "نمی تونم" and "نگهبان ها" with spaces.
    result = pipeline.translate(
        "I can't do this. The guards are coming!",
        TranslationOptions(style="natural", batch_size=2, rewrite=False),
    )
    out = result.translation
    assert "نمی تونم" not in out
    assert "نمی‌تونم" in out or "نمی‌توانم" in out or "نتونم" in out
    assert "نگهبان ها" not in out
    assert "نگهبان‌ها" in out or "نگهبان" in out


@pytest.mark.integration
def test_segmentation_and_code_fences_are_preserved(pipeline):
    source = (
        "First paragraph.\n\n"
        "```python\n"
        "print('this code must stay untouched')\n"
        "```\n\n"
        "Last paragraph.\n"
    )
    result = pipeline.translate(source, TranslationOptions(style="natural", batch_size=2))
    out = result.translation
    assert "print('this code must stay untouched')" in out
    assert out.endswith("\n")
    assert "\n\n```python\n" in out
    assert "```" in out


@pytest.mark.integration
def test_cache_hits_on_repeated_segment(pipeline):
    options = TranslationOptions(style="natural", batch_size=1)
    first = pipeline.translate("The cache should remember this sentence.", options)
    second = pipeline.translate("The cache should remember this sentence.", options)
    assert first.translation == second.translation
    assert second.cache_hit or any(s.cache_hit for s in second.segments)
    assert pipeline.cache.stats_dict()["hits"] >= 1
