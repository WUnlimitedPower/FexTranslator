"""Tests for fex.language.style: StyleAnalyzer + marker lexicons."""

from __future__ import annotations

import time

import pytest

from fex.core.contracts import DetectedExpression, SentenceStyle, StyleResult
from fex.language.style import (
    CLASSES,
    COLLOQUIAL_MARKERS,
    FORMAL_MARKERS,
    NEUTRAL_MARKERS,
    StyleAnalyzer,
    colloquial_expressions,
    detect_expressions,
    formal_expressions,
    marker_registry,
    percentages_from_probabilities,
)
from fex.language.style.markers import normalize_with_map


@pytest.fixture(scope="module")
def analyzer() -> StyleAnalyzer:
    return StyleAnalyzer()


# ---------------------------------------------------------------------------
# Percentages & schema
# ---------------------------------------------------------------------------
def test_percentages_sum_exactly_100():
    for probs in ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [0.4, 0.35, 0.25], [0.2, 0.2, 0.6]):
        pct = percentages_from_probabilities(probs)
        assert set(pct) == {"conversational", "neutral", "formal"}
        assert sum(pct.values()) == 100.0
        assert all(value >= 0 for value in pct.values())


def test_analyze_result_shape_and_exact_100(analyzer):
    result = analyzer.analyze("من قادر به انجام این کار نیستم.")
    assert isinstance(result, StyleResult)
    assert set(result.percentages) == {"conversational", "neutral", "formal"}
    assert sum(result.percentages.values()) == 100.0
    assert result.percentages_sum() == 100.0
    assert result.dominant in CLASSES
    assert 0.0 <= result.confidence <= 1.0
    assert isinstance(result.uncertain, bool) and isinstance(result.mixed, bool)
    assert result.sample_size >= 1
    assert "logistic" in result.method
    # Serialisable contract.
    data = result.to_dict()
    assert data["percentages"] == result.percentages
    assert isinstance(result.sentences[0], SentenceStyle)


# ---------------------------------------------------------------------------
# Classification behaviour
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, expected",
    [
        ("من قادر به انجام این کار نیستم.", "formal"),
        ("با توجه به شرایط موجود، اتخاذ تصمیم مناسب ضروری است.", "formal"),
        ("خواهشمند است مساعدت لازم را مبذول فرمایید.", "formal"),
        ("لذا مقرر گردید جلسات به صورت هفتگی برگزار گردد.", "formal"),
        ("من نمی‌تونم این کار رو انجام بدم.", "conversational"),
        ("سلام! چطوری؟ خیلی وقته ندیدمت.", "conversational"),
        ("می‌خوام برم بیرون یه دوری بزنم.", "conversational"),
        ("بزن بریم، دیگه دیر شده.", "conversational"),
        ("واسه فردا برنامه‌ای داری؟", "conversational"),
        ("امروز هوا آفتابی است و برای پیاده‌روی مناسب است.", "neutral"),
        ("من هر روز صبح به مدرسه می‌روم و درس می‌خوانم.", "neutral"),
        ("قطار ساعت ده به ایستگاه می‌رسد.", "neutral"),
        ("این کتاب درباره‌ی تاریخ ایران است.", "neutral"),
    ],
)
def test_dominant_style(analyzer, text, expected):
    result = analyzer.analyze(text)
    assert result.dominant == expected, (text, result.percentages)


def test_clear_texts_are_confident(analyzer):
    formal = analyzer.analyze("خواهشمند است مساعدت لازم را مبذول فرمایید.")
    colloq = analyzer.analyze("دمت گرم، عالی بود!")
    assert not formal.uncertain
    assert not colloq.uncertain
    assert formal.confidence >= 0.6
    assert colloq.confidence >= 0.6


def test_detected_expressions(analyzer):
    result = analyzer.analyze("من نمی‌تونم این کار رو انجام بدم.")
    assert result.detected_expressions
    styles = {e.style for e in result.detected_expressions}
    assert "conversational" in styles
    assert any(e.text == "بدم" for e in result.detected_expressions)
    assert all(isinstance(e, DetectedExpression) for e in result.detected_expressions)

    formal = analyzer.analyze("با توجه به شرایط موجود، اتخاذ تصمیم مناسب ضروری است.")
    assert any(e.style == "formal" for e in formal.detected_expressions)


def test_formal_and_colloquial_marker_helpers():
    assert formal_expressions("من قادر به انجام این کار نیستم.")
    assert formal_expressions("من قادر به انجام این کار نیستم.", strong_only=True)
    assert not formal_expressions("من نمی‌تونم این کار رو انجام بدم.")
    assert colloquial_expressions("من نمی‌تونم این کار رو انجام بدم.")
    assert not colloquial_expressions("من قادر به انجام این کار نیستم.")
    assert any(e.style == "conversational" for e in detect_expressions("واسه فردا برنامه‌ای داری؟"))
    assert "قادر به" in FORMAL_MARKERS
    assert "میتونم" in COLLOQUIAL_MARKERS
    assert "میشود" in NEUTRAL_MARKERS
    registry = marker_registry()
    assert set(registry) == {"colloquial", "formal", "neutral"}


def test_normalize_with_map_handles_zwnj_and_arabic():
    text = "مي‌تونم كتاب"
    normalized, mapping = normalize_with_map(text)
    assert normalized == "میتونم کتاب"
    assert len(mapping) == len(normalized)
    assert mapping[0] == 0
    assert text[mapping[-1]] == "ب"


# ---------------------------------------------------------------------------
# Per-sentence analysis
# ---------------------------------------------------------------------------
def test_sentence_breakdown(analyzer):
    text = "سلام! چطوری؟ امروز هوا خوب است."
    result = analyzer.analyze(text)
    assert len(result.sentences) == result.sample_size
    assert len(result.sentences) >= 2
    for index, sentence in enumerate(result.sentences):
        assert sentence.index == index
        assert sentence.label in CLASSES
        assert sum(sentence.percentages.values()) == 100.0
        assert 0.0 <= sentence.confidence <= 1.0
        assert 0.0 <= sentence.influence <= 1.0
        assert sentence.text.strip()


def test_mixed_style_is_flagged(analyzer):
    mixed = "سلام! چطوری؟ با توجه به شرایط موجود، اتخاذ تصمیم مناسب ضروری است."
    result = analyzer.analyze(mixed)
    assert result.mixed is True
    assert result.uncertain is True
    assert result.confidence <= 0.6


def test_no_strong_markers_still_gives_valid_result(analyzer):
    result = analyzer.analyze("سلام دنیا")
    assert sum(result.percentages.values()) == 100.0
    assert result.dominant in CLASSES
    assert "logistic" in result.method


# ---------------------------------------------------------------------------
# Empty / non-Persian handling
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["", "   ", "\n\t", None])
def test_empty_text_defaults_to_neutral(analyzer, text):
    result = analyzer.analyze(text)
    assert result.percentages == {"conversational": 0.0, "neutral": 100.0, "formal": 0.0}
    assert result.percentages_sum() == 100.0
    assert result.dominant == "neutral"
    assert result.confidence == 0.0
    assert result.uncertain is True
    assert result.mixed is False
    assert result.sentences == []
    assert result.notes


def test_english_only_text_is_not_classified(analyzer):
    result = analyzer.analyze("Hello world, this is an English sentence.")
    assert result.dominant == "neutral"
    assert sum(result.percentages.values()) == 100.0
    assert result.uncertain is True
    assert any("persian" in note.lower() for note in result.notes)


# ---------------------------------------------------------------------------
# Training / retraining / evaluation
# ---------------------------------------------------------------------------
def test_retrain_learns_user_examples():
    analyzer = StyleAnalyzer()
    text = "این جمله یک نمونه آزمایشی منحصر به فرد برای آموزش مدل است."
    before = analyzer.analyze(text)
    report = analyzer.retrain([(text, "colloquial"), (text, "colloquial"), (text, "colloquial")])
    assert report["retrained"] is True
    assert report["user_examples"] == 3
    assert report["seed_examples"] > 0
    assert report["evaluation"]["samples"] >= 3
    assert 0.0 <= report["accuracy"] <= 1.0
    after = analyzer.analyze(text)
    assert after.percentages["conversational"] >= before.percentages["conversational"]
    assert after.dominant == "conversational"


def test_retrain_accepts_aliases_and_mappings(analyzer):
    examples = [
        {"text": "متن نمونه اول", "label": "colloquial"},
        {"text": "متن نمونه دوم", "label": "formal"},
        ("متن نمونه سوم", "neutral"),
        ("", "colloquial"),
        ("متن با برچسب نامعتبر", "unknown"),
    ]
    report = analyzer.retrain(examples)
    assert report["user_examples"] == 3
    assert report["retrained"] is True
    # Retraining with no examples resets to the seed corpus.
    report2 = analyzer.retrain([])
    assert report2["user_examples"] == 0
    ev = analyzer.evaluate()
    assert ev["accuracy"] >= 0.9
    assert ev["samples"] == len(analyzer.seed_examples)
    assert set(ev["confusion"]) == set(CLASSES)
    assert set(ev["per_class"]) == set(CLASSES)


def test_evaluate_on_custom_examples(analyzer):
    examples = [
        ("من نمی‌تونم این کار رو انجام بدم.", "colloquial"),
        ("من قادر به انجام این کار نیستم.", "formal"),
        ("امروز هوا خوب است و به پارک می‌روم.", "neutral"),
    ]
    result = analyzer.evaluate(examples)
    assert result["samples"] == 3
    assert result["accuracy"] == 1.0
    assert result["method"]
    assert sum(result["per_class"][c]["support"] for c in CLASSES) == 3


def test_user_examples_via_constructor():
    analyzer = StyleAnalyzer(extra_examples=[("متن آزمایشی", "formal")])
    assert len(analyzer.user_examples) == 1
    assert analyzer.analyze("متن آزمایشی").percentages_sum() == 100.0


def test_determinism_and_min_confidence():
    a1 = StyleAnalyzer()
    a2 = StyleAnalyzer()
    text = "امروز هوا خوب است و به پارک می‌روم."
    r1, r2 = a1.analyze(text), a2.analyze(text)
    assert r1.percentages == r2.percentages
    assert r1.confidence == r2.confidence
    strict = StyleAnalyzer(min_confidence=0.99)
    assert strict.analyze("امروز هوا خوب است و به پارک می‌روم.").uncertain is True


def test_analysis_is_fast(analyzer):
    text = "امروز هوا آفتابی است و برای پیاده‌روی مناسب است. " * 30
    started = time.perf_counter()
    for _ in range(10):
        analyzer.analyze(text)
    elapsed = (time.perf_counter() - started) / 10
    assert elapsed < 0.25, f"analysis took {elapsed * 1000:.1f} ms"


def test_marker_lexicons_have_no_common_word_collisions():
    # Common function words must never be colloquial/formal markers (they are
    # neutral vocabulary, or handled by word features only).
    for word in ("و", "به", "از", "در", "را", "این", "آن", "است", "انجام"):
        assert word not in COLLOQUIAL_MARKERS
        assert word not in FORMAL_MARKERS
    assert "رو" not in FORMAL_MARKERS
