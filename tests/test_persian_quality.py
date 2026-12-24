"""Tests for fex.language.quality.QualityChecker."""

from __future__ import annotations

import pytest

from fex.core.contracts import GlossaryEntry, ProtectionReport
from fex.language import QualityChecker, TermProtector
from fex.language.quality import METHOD

ZW = "\u200c"


@pytest.fixture(scope="module")
def checker() -> QualityChecker:
    return QualityChecker()


def _codes(result) -> list[str]:
    return [issue.code for issue in result.issues]


def _has(result, code: str) -> bool:
    return any(issue.code == code for issue in result.issues)


# ---------------------------------------------------------------------------
# Clean translations & result contract
# ---------------------------------------------------------------------------
def test_clean_translation_is_acceptable(checker):
    result = checker.check(
        "Hello world. How are you?",
        "سلام دنیا. حال شما چطور است؟",
        style="natural",
    )
    assert result.score == 100.0
    assert result.status == "acceptable"
    assert result.issues == []
    assert all(result.checks.values())
    assert result.threshold_accept == 80.0
    assert result.threshold_review == 60.0
    assert "heuristic" in result.method.lower()
    assert "not a grammar oracle" in result.method.lower()
    assert "acceptable" in result.summary.lower()
    data = result.to_dict()
    assert data["status"] == "acceptable"
    assert data["checks"] == result.checks
    assert isinstance(result.metrics, dict)


def test_checks_dict_has_all_documented_keys(checker):
    result = checker.check("Hello.", "سلام.", style="natural")
    expected = {
        "empty_translation",
        "missing_sentences",
        "empty_segments",
        "untranslated_english",
        "punctuation",
        "placeholders",
        "protected_items",
        "terminology",
        "repeated_words",
        "structure_preserved",
        "suspicious_structure",
        "style_match",
        "normalization",
        "coverage",
    }
    assert expected <= set(result.checks)
    assert all(isinstance(value, bool) for value in result.checks.values())


def test_method_matches_module_constant(checker):
    assert checker.method == METHOD
    assert checker.check("Hello.", "سلام.").method == METHOD


# ---------------------------------------------------------------------------
# Empty input / empty translation
# ---------------------------------------------------------------------------
def test_empty_translation_is_critical(checker):
    result = checker.check("Hello world.", "   ", style="natural")
    assert result.score == 0.0
    assert result.status == "not_acceptable"
    assert _has(result, "empty_translation")
    assert result.checks["empty_translation"] is False
    assert result.warnings()


def test_none_inputs_do_not_crash(checker):
    result = checker.check(None, None)
    assert result.status == "not_acceptable"
    result2 = checker.check(None, "سلام")
    assert result2.status in {"acceptable", "needs_review", "not_acceptable"}


# ---------------------------------------------------------------------------
# Untranslated English
# ---------------------------------------------------------------------------
def test_fully_untranslated_english_is_not_acceptable(checker):
    result = checker.check("The weather is nice today.", "The weather is nice today.", style="natural")
    assert _has(result, "untranslated_english")
    assert result.status == "not_acceptable"
    assert result.checks["untranslated_english"] is False
    issue = next(i for i in result.issues if i.code == "untranslated_english")
    assert issue.severity == "critical"
    assert issue.suggestion


def test_english_phrase_left_in_persian_is_critical(checker):
    result = checker.check("Hello world.", "سلام Hello world.", style="natural")
    assert _has(result, "untranslated_english")
    assert result.checks["untranslated_english"] is False
    assert result.score < 80.0


def test_single_common_english_word_is_a_warning(checker):
    result = checker.check("Hello world.", "سلام Hello.", style="natural")
    assert _has(result, "untranslated_english")
    issue = next(i for i in result.issues if i.code == "untranslated_english")
    assert issue.severity == "warning"
    assert result.checks["untranslated_english"] is False


def test_brand_names_kept_in_latin_are_not_flagged(checker):
    result = checker.check(
        "Fex Translator is local and fast.",
        "Fex Translator محلی و سریع است.",
        style="natural",
        protection=ProtectionReport(token_style="brackets"),
    )
    assert not _has(result, "untranslated_english")
    assert result.status == "acceptable"


def test_protected_names_are_allowed_in_translation(checker):
    protector = TermProtector()
    protected = protector.protect("I met Alice today.")
    assert len(protected.items) == 1
    translated = protected.items[0].token + " را دیدم."
    restored, report = protector.restore(protected, translated)
    assert restored == "Alice را دیدم."
    result = checker.check("I met Alice today.", restored, style="natural", protection=report)
    assert not _has(result, "untranslated_english")
    assert result.checks["protected_items"] is True


def test_urls_and_code_are_not_treated_as_english(checker):
    result = checker.check(
        "Visit https://example.com and run `pip install requests`.",
        "به https://example.com سر بزن و `pip install requests` را اجرا کن.",
        style="natural",
    )
    assert not _has(result, "untranslated_english")


# ---------------------------------------------------------------------------
# Missing sentences / segments / coverage
# ---------------------------------------------------------------------------
def test_missing_sentences_are_critical(checker):
    result = checker.check("One. Two. Three.", "یک.", style="natural")
    assert _has(result, "missing_sentences")
    issue = next(i for i in result.issues if i.code == "missing_sentences")
    assert issue.severity == "critical"
    assert result.checks["missing_sentences"] is False
    assert result.status != "acceptable"


def test_missing_lines_are_critical(checker):
    result = checker.check("Line one.\nLine two.\nLine three.", "خط یک.", style="natural")
    assert _has(result, "missing_segments")
    assert result.checks["empty_segments"] is False
    assert result.checks["structure_preserved"] is False
    assert result.status != "acceptable"


def test_multiline_translation_preserving_lines_passes_structure(checker):
    result = checker.check(
        "First line.\nSecond line.",
        "خط اول.\nخط دوم.",
        style="natural",
    )
    assert result.checks["structure_preserved"] is True
    assert result.checks["missing_sentences"] is True
    assert not _has(result, "missing_segments")


def test_low_coverage_is_flagged(checker):
    long_source = " ".join(["The quick brown fox jumps over the lazy dog."] * 4)
    result = checker.check(long_source, "روباه.", style="natural")
    assert _has(result, "coverage_low")
    assert result.checks["coverage"] is False
    assert result.status != "acceptable"


def test_excessive_length_is_flagged(checker):
    result = checker.check(
        "Hello world, this is a short sentence.",
        "سلام دنیا " + "و این یک جمله بسیار طولانی اضافی است " * 12 + ".",
        style="natural",
    )
    assert _has(result, "coverage_high")


# ---------------------------------------------------------------------------
# Punctuation
# ---------------------------------------------------------------------------
def test_missing_final_punctuation_warns(checker):
    result = checker.check("Hello world.", "سلام دنیا", style="natural")
    assert _has(result, "punctuation_damage")
    assert result.checks["punctuation"] is False
    issue = next(i for i in result.issues if i.code == "punctuation_damage")
    assert issue.severity == "warning"
    assert result.score < 100.0


def test_question_mark_lost_warns(checker):
    result = checker.check("How are you?", "حال شما خوب است.", style="natural")
    assert _has(result, "punctuation_damage")
    assert any("question" in i.message.lower() for i in result.issues)


def test_unbalanced_parentheses_warn(checker):
    result = checker.check("Hello (world).", "سلام (دنیا.", style="natural")
    assert _has(result, "punctuation_damage")
    assert result.checks["punctuation"] is False


def test_dangling_comma_warns(checker):
    result = checker.check("Hello world.", "سلام دنیا،", style="natural")
    assert _has(result, "punctuation_damage")


# ---------------------------------------------------------------------------
# Placeholders / protected identifiers
# ---------------------------------------------------------------------------
def test_residual_fex_token_is_critical(checker):
    result = checker.check("Hello {player_name}.", "سلام [[FEX_0]].", style="natural")
    assert _has(result, "residual_placeholders")
    assert result.checks["placeholders"] is False
    assert result.status == "not_acceptable"


def test_corrupted_protection_report_is_critical(checker):
    report = ProtectionReport(ok=False, corrupted=["[[FEX_0]"], repaired=["[[FEX_0]]"])
    result = checker.check("Press Start.", "Start را فشار دهید.", style="natural", protection=report)
    assert _has(result, "broken_placeholders")
    assert result.checks["placeholders"] is False
    assert result.status != "acceptable"


def test_duplicated_protected_item_warns(checker):
    report = ProtectionReport(ok=False, duplicated=["Start"])
    result = checker.check(
        "Press Start.", "Start را فشار دهید Start.", style="natural", protection=report
    )
    assert _has(result, "duplicated_protected_item")


def test_missing_protected_name_from_report_is_critical(checker):
    protector = TermProtector()
    protected = protector.protect("I met Alice in New York.")
    tokens = [item.token for item in protected.items]
    # The translation keeps New York but drops Alice.
    translated = f"من در {tokens[1]} دیدم."
    _restored, report = protector.restore(protected, translated)
    assert not report.ok
    result = checker.check(
        "I met Alice in New York.",
        f"من در {protected.items[1].original} دیدم.",
        style="natural",
        protection=report,
    )
    assert _has(result, "missing_protected_names")
    issue = next(i for i in result.issues if i.code == "missing_protected_names")
    assert issue.severity == "critical"
    assert "Alice" in issue.message
    assert result.checks["protected_items"] is False
    assert result.status != "acceptable"


def test_missing_protected_numbers_are_flagged(checker):
    protector = TermProtector()
    protected = protector.protect("I have 42 apples and 7 pears.")
    _restored, report = protector.restore(protected, "من 7 گلابی دارم.")
    result = checker.check(
        "I have 42 apples and 7 pears.",
        "من 7 گلابی دارم.",
        style="natural",
        protection=report,
    )
    assert _has(result, "missing_protected_names")
    assert any("42" in i.message for i in result.issues)


def test_missing_placeholder_detected_without_protection(checker):
    result = checker.check("Hello {player_name}, welcome!", "سلام، خوش آمدید!", style="natural")
    assert _has(result, "missing_protected_names")
    assert result.checks["placeholders"] is False


def test_missing_name_without_protection_is_not_guessed(checker):
    # Transliterated names should not be flagged when no protection report is
    # supplied (the checker cannot know whether "آلیس" is the intended output).
    result = checker.check("I met Alice in New York.", "من آلیس را در نیویورک دیدم.", style="natural")
    assert not _has(result, "missing_protected_names")


# ---------------------------------------------------------------------------
# Glossary / terminology
# ---------------------------------------------------------------------------
def test_glossary_consistency_passes(checker):
    entries = [GlossaryEntry(source="Quest", target="مأموریت")]
    result = checker.check(
        "The Quest starts.", "مأموریت شروع می‌شود.", style="natural", glossary=entries
    )
    assert result.checks["terminology"] is True
    assert result.status == "acceptable"


def test_glossary_mismatch_is_flagged(checker):
    entries = [GlossaryEntry(source="Quest", target="مأموریت")]
    result = checker.check(
        "The Quest starts.",
        "ماجرا شروع می‌شود.",
        style="natural",
        glossary=entries,
        protection=ProtectionReport(token_style="brackets"),
    )
    assert _has(result, "inconsistent_terminology")
    assert result.checks["terminology"] is False


def test_untranslated_glossary_source_is_flagged(checker):
    entries = [GlossaryEntry(source="Quest", target="مأموریت")]
    result = checker.check(
        "The Quest starts.",
        "Quest شروع می‌شود.",
        style="natural",
        glossary=entries,
        protection=ProtectionReport(token_style="brackets"),
    )
    assert _has(result, "inconsistent_terminology")
    assert _has(result, "untranslated_term")
    assert result.checks["terminology"] is False


def test_glossary_accepts_dicts_and_tuples(checker):
    entries = [{"source": "Mana", "target": "مانا"}, ("Inventory", "کوله‌پشتی")]
    result = checker.check(
        "Mana and Inventory.", "مانا و کوله‌پشتی.", style="natural", glossary=entries
    )
    assert result.checks["terminology"] is True
    assert result.status == "acceptable"


def test_glossary_term_only_checked_when_source_contains_it(checker):
    entries = [GlossaryEntry(source="Quest", target="مأموریت")]
    result = checker.check("Hello world.", "سلام دنیا.", style="natural", glossary=entries)
    assert result.checks["terminology"] is True
    assert not _has(result, "inconsistent_terminology")


# ---------------------------------------------------------------------------
# Repeated words
# ---------------------------------------------------------------------------
def test_repeated_words_warn(checker):
    result = checker.check("Hello world.", "سلام سلام دنیا.", style="natural")
    assert _has(result, "repeated_words")
    assert result.checks["repeated_words"] is False
    assert "سلام" in next(i for i in result.issues if i.code == "repeated_words").message


def test_clean_text_has_no_repeated_words(checker):
    result = checker.check("Hello world.", "سلام دنیا.", style="natural")
    assert result.checks["repeated_words"] is True


# ---------------------------------------------------------------------------
# Register: overly formal expressions
# ---------------------------------------------------------------------------
def test_overly_formal_for_conversational_is_flagged(checker):
    result = checker.check(
        "I can't do this.",
        "من قادر به انجام این کار نیستم.",
        style="conversational",
    )
    assert _has(result, "overly_formal")
    assert result.checks["style_match"] is False
    assert result.status in {"needs_review", "not_acceptable"}
    issue = next(i for i in result.issues if i.code == "overly_formal")
    assert "قادر به" in issue.message


def test_colloquial_translation_passes_conversational_style(checker):
    result = checker.check(
        "I can't do this.",
        f"من نمی{ZW}تونم این کار رو انجام بدم.",
        style="conversational",
    )
    assert result.checks["style_match"] is True
    assert result.status == "acceptable"


def test_formal_style_accepts_formal_translation(checker):
    result = checker.check(
        "I can't do this.",
        "من قادر به انجام این کار نیستم.",
        style="formal",
    )
    assert result.checks["style_match"] is True
    assert result.status == "acceptable"


def test_natural_style_flags_only_strong_formal_phrasing(checker):
    strong = checker.check(
        "I can't do this.",
        "من قادر به انجام این کار نیستم.",
        style="natural",
    )
    assert _has(strong, "overly_formal")
    assert strong.checks["style_match"] is False
    # A mild formal connector alone does not trip the natural-style check.
    mild = checker.check(
        "Due to the conditions, we will decide.",
        "با توجه به شرایط، تصمیم خواهیم گرفت.",
        style="natural",
    )
    assert mild.checks["style_match"] is True


def test_never_approves_just_because_colloquial_is_high(checker):
    # Highly colloquial output that drops a sentence must still be rejected.
    result = checker.check(
        "Hello world. How are you? Goodbye.", "سلام! چطوری؟", style="conversational"
    )
    assert result.checks["missing_sentences"] is False
    assert result.status != "acceptable"
    assert _has(result, "missing_sentences")


# ---------------------------------------------------------------------------
# Awkward normalization
# ---------------------------------------------------------------------------
def test_arabic_characters_are_flagged(checker):
    result = checker.check("Hello.", "سلام عليكم.", style="natural")
    assert _has(result, "awkward_normalization")
    assert result.checks["normalization"] is False


def test_missing_zwnj_is_flagged(checker):
    result = checker.check("Hello.", "من می توانم این کار را انجام دهم.", style="natural")
    assert _has(result, "awkward_normalization")
    assert any("ZWNJ" in i.message for i in result.issues)


def test_space_around_zwnj_is_flagged(checker):
    result = checker.check("Hello.", f"من می{ZW} توانم.", style="natural")
    assert _has(result, "awkward_normalization")


def test_repeated_spaces_are_flagged(checker):
    result = checker.check("Hello.", "سلام  دنیا.", style="natural")
    assert _has(result, "awkward_normalization")


def test_latin_punctuation_in_persian_is_flagged(checker):
    result = checker.check("Hello, world.", "سلام,دنیا.", style="natural")
    assert _has(result, "awkward_normalization")


def test_well_normalized_text_passes(checker):
    result = checker.check(
        "I can do it.",
        f"من می{ZW}توانم این کار را انجام دهم.",
        style="neutral",
    )
    assert result.checks["normalization"] is True


# ---------------------------------------------------------------------------
# Suspicious structure
# ---------------------------------------------------------------------------
def test_control_characters_are_critical(checker):
    result = checker.check("Hello.", "سلام\x00 دنیا.", style="natural")
    assert _has(result, "control_characters")
    issue = next(i for i in result.issues if i.code == "control_characters")
    assert issue.severity == "critical"
    assert result.checks["suspicious_structure"] is False


def test_literal_escape_sequences_warn(checker):
    result = checker.check("Hello.\nWorld.", "سلام.\\nدنیا.", style="natural")
    assert _has(result, "literal_escapes")


def test_markdown_structure_loss_is_flagged(checker):
    result = checker.check(
        "## Title\n\nUse **bold** text.",
        "عنوان\n\nاز متن پررنگ استفاده کنید.",
        style="natural",
    )
    assert _has(result, "markdown_structure")
    assert result.checks["suspicious_structure"] is False


def test_markdown_preserved_passes(checker):
    result = checker.check(
        "## Title\n\nUse **bold** text.",
        "## عنوان\n\nاز **متن پررنگ** استفاده کنید.",
        style="natural",
    )
    assert result.checks["suspicious_structure"] is True


def test_dangling_connector_warns(checker):
    result = checker.check("Hello world.", "سلام دنیا و", style="natural")
    assert _has(result, "dangling_clause")


def test_duplicate_lines_warn(checker):
    result = checker.check(
        "First line.\nSecond line.",
        "خط اول.\nخط اول.\nخط دوم.",
        style="natural",
    )
    assert _has(result, "duplicate_lines")


def test_extra_blank_lines_warn(checker):
    result = checker.check("Hello.\nWorld.", "سلام.\n\n\nدنیا.", style="natural")
    assert _has(result, "extra_blank_lines")


# ---------------------------------------------------------------------------
# Thresholds, critical cap, status mapping
# ---------------------------------------------------------------------------
def test_critical_issue_caps_score_below_accept_threshold(checker):
    result = checker.check(
        "Press {player_name} now.",
        "الان فشار بده.",
        style="natural",
        threshold_accept=80.0,
    )
    assert any(i.severity == "critical" for i in result.issues)
    assert result.score < 80.0
    assert result.status != "acceptable"


def test_custom_thresholds_change_status(checker):
    # A single punctuation warning gives score 94.
    mild = checker.check(
        "Hello world.", "سلام دنیا", style="natural", threshold_accept=95.0, threshold_review=90.0
    )
    assert 90.0 <= mild.score < 95.0
    assert mild.status == "needs_review"
    assert mild.threshold_accept == 95.0
    assert mild.threshold_review == 90.0
    strict = checker.check(
        "Hello world.", "سلام دنیا", style="natural", threshold_accept=95.0, threshold_review=98.0
    )
    # review is clamped to accept.
    assert strict.threshold_review <= strict.threshold_accept


def test_review_threshold_gives_not_acceptable_below_it(checker):
    result = checker.check(
        "One. Two. Three. Four.", "یک.", style="natural", threshold_accept=80.0, threshold_review=60.0
    )
    assert result.score < 60.0
    assert result.status == "not_acceptable"


def test_score_is_bounded(checker):
    result = checker.check(
        "One. Two. Three.",
        "[[FEX_0]] " * 10,
        style="conversational",
    )
    assert 0.0 <= result.score <= 100.0


def test_full_pipeline_report_integration(checker):
    entries = [GlossaryEntry(source="Quest", target="مأموریت")]
    protector = TermProtector(glossary=entries)
    source = "Hello {player_name}, start the Quest in New York at 10:30."
    protected = protector.protect(source)
    # Engine keeps tokens intact; produce a plausible Persian translation.
    translated = (
        "سلام "
        f"{protected.items[0].token}، "
        f"{protected.items[1].token} را در {protected.items[2].token} "
        f"ساعت {protected.items[3].token} شروع کن."
    )
    restored, report = protector.restore(protected, translated)
    assert report.ok
    result = checker.check(source, restored, style="conversational", protection=report, glossary=entries)
    assert result.checks["protected_items"] is True
    assert result.checks["placeholders"] is True
    assert result.checks["terminology"] is True
    assert result.status == "acceptable"
    assert restored == "سلام {player_name}، مأموریت را در New York ساعت 10:30 شروع کن."
