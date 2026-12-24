"""Tests for fex.language.style.PersianRewriter."""

from __future__ import annotations

import pytest

from fex.core.contracts import RewriteChange, RewriteResult
from fex.language.style import PersianRewriter, formal_expressions
from fex.language.style.rewriter import _FORWARD_RULES, _REVERSE_RULES

ZW = "\u200c"
EXACT_INPUT = "من قادر به انجام این کار نیستم."
EXACT_OUTPUT = f"من نمی{ZW}تونم این کار رو انجام بدم."


@pytest.fixture(scope="module")
def rewriter() -> PersianRewriter:
    return PersianRewriter()


# ---------------------------------------------------------------------------
# The documented exact example
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("style", ["natural", "conversational", "strongly_colloquial", "colloquial", "default"])
def test_exact_formal_to_natural_example(rewriter, style):
    result = rewriter.rewrite(EXACT_INPUT, style=style)
    assert isinstance(result, RewriteResult)
    assert result.text == EXACT_OUTPUT
    assert result.changed is True
    assert result.changes
    assert result.style in {"natural", "conversational", "strongly_colloquial"}
    # Serialisable.
    data = result.to_dict()
    assert data["text"] == EXACT_OUTPUT
    assert data["changed"] is True


def test_exact_example_inside_dialogue(rewriter):
    result = rewriter.rewrite("او گفت: «من قادر به انجام این کار نیستم.»", style="natural")
    assert f"من نمی{ZW}تونم این کار رو انجام بدم." in result.text
    assert result.style == "natural"


def test_formal_and_literary_preserve_intentional_formality(rewriter):
    for style in ("formal", "literary"):
        result = rewriter.rewrite(EXACT_INPUT, style=style)
        assert result.text == EXACT_INPUT
        assert result.changed is False
        assert result.changes == []


def test_neutral_does_not_colloquialise_formal_text(rewriter):
    text = "با توجه به شرایط موجود، اتخاذ تصمیم مناسب ضروری است."
    for style in ("neutral", "formal", "literary"):
        assert rewriter.rewrite(text, style=style).text == text


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------
def test_preset_normalisation_and_aliases(rewriter):
    assert rewriter.rewrite("سلام", style="COLLOQUIAL").style == "conversational"
    assert rewriter.rewrite("سلام", style="bookish").style == "literary"
    assert rewriter.rewrite("سلام", style="unknown-style").style == "natural"


def test_natural_rewrites_formal_verbs(rewriter):
    result = rewriter.rewrite("او می‌تواند به خانه برود و بسیار خوب است.", style="natural")
    assert f"می{ZW}تونه" in result.text
    assert f"به خانه بره" in result.text
    assert "خیلی" in result.text
    assert "است" not in result.text


def test_conversational_adds_common_contractions(rewriter):
    result = rewriter.rewrite("آن‌ها برای من یک کتاب آوردند و خیلی خوب بود.", style="conversational")
    # "برای" -> "واسه" and "آن‌ها" -> "اونا" are tier-2 conversational forms.
    assert "واسه" in result.text
    assert "اونا" in result.text


def test_conversational_extends_natural(rewriter):
    text = "من می‌خواهم برای شما یک کتاب بخرم."
    natural = rewriter.rewrite(text, style="natural").text
    conv = rewriter.rewrite(text, style="conversational").text
    strong = rewriter.rewrite(text, style="strongly_colloquial").text
    # Natural keeps standard "برای" in narration; conversational/strongly use "واسه".
    assert "برای" in natural and "واسه" not in natural
    assert "واسه" in conv and "واسه" in strong
    for text_out in (natural, conv, strong):
        assert f"می{ZW}خوام" in text_out


def test_dialogue_vs_narration_context(rewriter):
    narration = "برای من یک کتاب بخر."
    dialogue = "او گفت: «برای من یک کتاب بخر.»"
    natural_narration = rewriter.rewrite(narration, style="natural").text
    natural_dialogue = rewriter.rewrite(dialogue, style="natural").text
    assert "برای" in natural_narration and "واسه" not in natural_narration
    assert "واسه" in natural_dialogue  # dialogue gets the conversational tier


def test_dialogue_quote_forms_are_preserved(rewriter):
    text = "او گفت: «سلام!»"
    result = rewriter.rewrite(text, style="natural")
    assert "«" in result.text and "»" in result.text
    assert "سلام!" in result.text


# ---------------------------------------------------------------------------
# Reverse conversion: colloquial -> standard / formal
# ---------------------------------------------------------------------------
def test_colloquial_to_neutral(rewriter):
    text = "من نمی‌تونم این کار رو انجام بدم."
    result = rewriter.rewrite(text, style="neutral")
    assert result.text == f"من نمی{ZW}توانم این کار را انجام بدهم."
    assert result.changed


def test_colloquial_to_formal(rewriter):
    text = "من نمی‌تونم این کار رو انجام بدم."
    result = rewriter.rewrite(text, style="formal")
    assert result.text == f"من نمی{ZW}توانم این کار را انجام دهم."


def test_colloquial_words_upgraded(rewriter):
    text = "اون‌ها واسه من یه کتاب گذاشتن و دیگه برنمی‌گردن."
    neutral = rewriter.rewrite(text, style="neutral").text
    assert "آن‌ها" in neutral
    assert "برای" in neutral
    assert "یک" in neutral
    assert "دیگر" in neutral
    assert "نمی‌تونم" not in neutral


def test_imperative_and_third_person_bede(rewriter):
    imperative = rewriter.rewrite("این کار رو انجام بده.", style="formal").text
    assert imperative == "این کار را انجام دهید."
    third = rewriter.rewrite("اون باید انجام بده.", style="formal").text
    assert third == "او باید انجام دهد."
    neutral = rewriter.rewrite("این کار رو انجام بده.", style="neutral").text
    assert neutral == "این کار را انجام بدهید."


def test_ro_to_ra_keeps_imperative_and_prepositions(rewriter):
    assert rewriter.rewrite("کتاب رو بخون.", style="formal").text == "کتاب را بخوان."
    # "رو" as imperative / preposition is not the object marker.
    assert rewriter.rewrite("رو به جلو.", style="formal").text == "رو به جلو."
    assert rewriter.rewrite("از رو بخون.", style="formal").text == "از رو بخوان."


def test_pronoun_suffix_and_common_word_exclusions(rewriter):
    assert rewriter.rewrite("کتابمون رو خوندن.", style="formal").text.startswith("کتابمان را ")
    # "ستون" must not become "ستان".
    assert rewriter.rewrite("ستون بلند است.", style="formal").text == "ستون بلند است."
    assert rewriter.rewrite("قانون مهم است.", style="formal").text == "قانون مهم است."


def test_formal_text_unchanged_under_all_reverse_modes(rewriter):
    text = "با توجه به شرایط موجود، اتخاذ تصمیم مناسب ضروری است."
    for style in ("neutral", "formal", "literary"):
        assert rewriter.rewrite(text, style=style).text == text


def test_past_colloquial_forms_upgraded(rewriter):
    result = rewriter.rewrite("دیروز اومدم خونه و کتاب رو خوندم.", style="formal")
    assert "آمدم" in result.text
    assert "خانه" in result.text
    assert "خواندم" in result.text


# ---------------------------------------------------------------------------
# Preservation: meaning, names, numbers, formatting
# ---------------------------------------------------------------------------
def test_numbers_and_latin_names_are_preserved(rewriter):
    text = "Alice در سال 2024 حدود 3 بار به New York سفر کرد و می‌تواند دوباره برود."
    result = rewriter.rewrite(text, style="natural")
    for needle in ("Alice", "2024", "3", "New York"):
        assert needle in result.text
    assert f"می{ZW}تونه" in result.text


def test_protected_terms_are_never_rewritten(rewriter):
    text = "من قادر به انجام این کار نیستم و باید بروم."
    result = rewriter.rewrite(text, style="natural", protected_terms=["نیستم"])
    # The protected span is kept verbatim (so the "unable" pattern that needs
    # the literal word نیستم cannot fire), while unprotected text still changes.
    assert "نیستم" in result.text
    assert "برم" in result.text
    assert "بروم" not in result.text
    assert result.changed


def test_urls_code_placeholders_and_markdown_untouched(rewriter):
    text = (
        "می‌توانم بگویم {player_name} با [لینک](https://example.com/a_b) "
        "و `می‌توانم` و **مهم** کار می‌کند."
    )
    result = rewriter.rewrite(text, style="formal")
    for needle in (
        "{player_name}",
        "https://example.com/a_b",
        "`می‌توانم`",
        "**مهم**",
    ):
        assert needle in result.text, needle


def test_english_identifiers_inside_rewritten_text_survive(rewriter):
    text = "من می‌توانم با Python و config.json کار کنم."
    result = rewriter.rewrite(text, style="natural")
    assert "Python" in result.text
    assert "config.json" in result.text
    assert f"می{ZW}تونم" in result.text


def test_text_without_rewritable_rules_is_unchanged(rewriter):
    plain = "سلام دنیا و خداحافظ."
    unchanged = rewriter.rewrite(plain, style="natural")
    assert unchanged.text == plain
    assert unchanged.changed is False
    assert unchanged.changes == []


# ---------------------------------------------------------------------------
# Changes reporting, custom phrases, edge cases
# ---------------------------------------------------------------------------
def test_changes_report_rule_names_and_counts(rewriter):
    result = rewriter.rewrite("می‌توانم و می‌توانم و می‌توانم.", style="natural")
    assert result.text == f"می{ZW}تونم و می{ZW}تونم و می{ZW}تونم."
    changes = [c for c in result.changes if c.rule == "verb_present_توانستن"]
    assert changes
    assert all(isinstance(c, RewriteChange) for c in result.changes)
    assert changes[0].before == "می‌توانم"
    assert changes[0].after == f"می{ZW}تونم"
    assert sum(c.count for c in changes) == 3


def test_change_details_are_unmasked(rewriter):
    result = rewriter.rewrite("Alice می‌تواند بیاید.", style="natural")
    for change in result.changes:
        assert "\ue000" not in change.before
        assert "\ue000" not in change.after


def test_custom_phrases():
    r = PersianRewriter({"می‌خوام": "مایل هستم", "بچه‌ها": "دوستان"})
    result = r.rewrite("بچه‌ها می‌خوام برم.", style="natural")
    assert "دوستان" in result.text
    assert "مایل هستم" in result.text
    assert any(c.rule.startswith("custom_phrase") for c in result.changes)


def test_custom_phrases_accept_pairs():
    r = PersianRewriter([("فکس", "Fex"), ("ترجمه", "ترجمهٔ")])
    assert r.rewrite("فکس ترجمه", style="formal").text == "Fex ترجمهٔ"


@pytest.mark.parametrize("text", ["", "   ", "\n", None])
def test_empty_text(rewriter, text):
    result = rewriter.rewrite(text, style="natural")
    assert result.changed is False
    assert result.changes == []
    assert result.text == ("" if text is None else text)


def test_non_string_text_is_coerced(rewriter):
    result = rewriter.rewrite(12345, style="natural")  # type: ignore[arg-type]
    assert result.text == "12345"
    assert result.changed is False


def test_rule_tables_are_non_trivial():
    assert len(_FORWARD_RULES) >= 30
    assert len(_REVERSE_RULES) >= 30
    # Formal markers are exposed for the quality checker.
    assert formal_expressions("من قادر به انجام این کار نیستم.")
    assert "قادر به" in formal_expressions("من قادر به انجام این کار نیستم.")[0].text


def test_no_crash_on_long_mixed_text(rewriter):
    text = ("می‌توانم بگویم که او به خانه می‌رود و من قادر به انجام این کار نیستم. " * 40).strip()
    result = rewriter.rewrite(text, style="natural")
    assert result.text
    assert result.changed
    assert len(result.text) > 500
