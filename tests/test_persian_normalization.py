"""Tests for fex.language.normalization."""

from __future__ import annotations

import pytest

from fex.language.normalization import NormalizationOptions, normalize_persian
from fex.language.persian import ZWNJ

ZW = ZWNJ


# ---------------------------------------------------------------------------
# Arabic characters / tatweel
# ---------------------------------------------------------------------------
def test_arabic_yeh_kaf_and_tatweel():
    assert normalize_persian("سلام عليكم و كتاب") == "سلام علیکم و کتاب"
    assert normalize_persian("ســـلام") == "سلام"
    assert normalize_persian("مى") == "می"
    # Arabic letters inside protected Latin/code/URL regions are untouched.
    assert normalize_persian("`كتاب`") == "`كتاب`"


def test_arabic_toggle():
    opts = NormalizationOptions(fix_arabic_chars=False, remove_tatweel=False)
    assert normalize_persian("كتاب عليكم", opts) == "كتاب عليكم"
    assert normalize_persian("ســلام", opts) == "ســلام"


# ---------------------------------------------------------------------------
# Punctuation
# ---------------------------------------------------------------------------
def test_persian_punctuation_conversion_and_spacing():
    assert normalize_persian("سلام , چطوری ?") == "سلام، چطوری؟"
    assert normalize_persian("سلام،چطوری") == "سلام، چطوری"
    assert normalize_persian("سلام.چطوری") == "سلام. چطوری"
    assert normalize_persian("سلام!!چطوری؟") == "سلام!! چطوری؟"
    assert normalize_persian("خوب...چطوری") == "خوب... چطوری"
    assert normalize_persian("خوب... چطوری") == "خوب... چطوری"
    # Already-correct Persian punctuation is untouched.
    correct = "سلام، حال شما چطور است؟ خوبم؛ ممنون."
    assert normalize_persian(correct) == correct


def test_persian_punctuation_toggle():
    opts = NormalizationOptions(fix_persian_punctuation=False, fix_punctuation_spacing=False)
    assert normalize_persian("سلام , چطوری ?", opts) == "سلام , چطوری ?"


def test_ellipsis_is_optional_and_off_by_default():
    assert normalize_persian("خوب...") == "خوب..."
    assert normalize_persian("خوب...", NormalizationOptions(normalize_ellipsis=True)) == "خوب…"


# ---------------------------------------------------------------------------
# Parentheses and quotes
# ---------------------------------------------------------------------------
def test_parentheses_and_quotes_spacing():
    assert normalize_persian("( سلام )") == "(سلام)"
    assert normalize_persian("« سلام »") == "«سلام»"
    assert normalize_persian("متن(توضیح)ادامه") == "متن (توضیح) ادامه"
    assert normalize_persian("گفت«سلام»کرد") == "گفت «سلام» کرد"
    assert normalize_persian('" سلام "') == '"سلام"'
    # Quoted Latin text is left untouched.
    assert normalize_persian('سلام "Hello World"') == 'سلام "Hello World"'
    # Existing correct spacing is preserved.
    assert normalize_persian("متن (توضیح) ادامه") == "متن (توضیح) ادامه"


def test_parentheses_quotes_toggle():
    opts = NormalizationOptions(fix_parentheses_quotes_spacing=False)
    assert normalize_persian("( سلام )", opts) == "( سلام )"


# ---------------------------------------------------------------------------
# Repeated spaces & structure
# ---------------------------------------------------------------------------
def test_repeated_spaces_collapsed_but_indentation_preserved():
    assert normalize_persian("سلام   چطوری") == "سلام چطوری"
    assert normalize_persian("  سلام   دنیا") == "  سلام دنیا"
    assert normalize_persian("سلام  \n\n  دنیا  ") == "سلام\n\n  دنیا"
    assert normalize_persian("سلام\t\tدنیا") == "سلام دنیا"


def test_repeated_spaces_toggle():
    opts = NormalizationOptions(collapse_spaces=False)
    assert normalize_persian("سلام   چطوری", opts) == "سلام   چطوری"


def test_newlines_and_blank_lines_preserved():
    text = "خط اول\n\nخط دوم\nخط سوم"
    assert normalize_persian(text) == text


def test_empty_and_none():
    assert normalize_persian("") == ""
    assert normalize_persian(None) == ""
    assert normalize_persian("   ") == "   "  # pure whitespace is not Persian text


# ---------------------------------------------------------------------------
# ZWNJ
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("می توانم", f"می{ZW}توانم"),
        ("نمی شود", f"نمی{ZW}شود"),
        ("نگهبان ها", f"نگهبان{ZW}ها"),
        ("کتاب های من", f"کتاب{ZW}های من"),
        ("کتاب هایی", f"کتاب{ZW}هایی"),
        ("سپیده ی صبح", f"سپیده{ZW}ی صبح"),
        ("خانه ای", f"خانه{ZW}ای"),
        ("رفته ام", f"رفته{ZW}ام"),
        ("رفته ای", f"رفته{ZW}ای"),
        ("شده است", f"شده{ZW}است"),
        ("بزرگ تر", f"بزرگ{ZW}تر"),
        ("بزرگ ترین", f"بزرگ{ZW}ترین"),
        ("بی گناه", f"بی{ZW}گناه"),
        ("بی نهایت", f"بی{ZW}نهایت"),
        ("آن ها", f"آن{ZW}ها"),
        ("این ها", f"این{ZW}ها"),
        ("کتاب ها است", f"کتاب{ZW}هاست"),
        ("به عنوان", f"به{ZW}عنوان"),
        ("هیچ کس", f"هیچ{ZW}کس"),
        ("دانش آموزان", f"دانش{ZW}آموزان"),
        ("می‌ توانم", f"می{ZW}توانم"),
        ("کتاب‌ ها", f"کتاب{ZW}ها"),
        ("می‌‌توانم", f"می{ZW}توانم"),
    ],
)
def test_zwnj_rules(raw, expected):
    assert normalize_persian(raw) == expected


def test_already_correct_zwnj_untouched():
    text = f"می{ZW}توانم این کار را انجام دهم، چون نگهبان{ZW}ها آمدند."
    assert normalize_persian(text) == text


def test_zwnj_toggle():
    opts = NormalizationOptions(fix_zwnj=False)
    assert normalize_persian("می توانم نگهبان ها", opts) == "می توانم نگهبان ها"


def test_zwnj_does_not_join_non_prefix_words():
    # "می" followed by a number is the month, not a verb prefix.
    assert normalize_persian("می ۲۰۲۰") == "می ۲۰۲۰"
    # Pure Latin text is never changed.
    assert normalize_persian("mi canam") == "mi canam"


# ---------------------------------------------------------------------------
# Protected content
# ---------------------------------------------------------------------------
def test_urls_emails_numbers_latin_untouched():
    text = "ببین https://example.com/a  b?x=1 و admin@example.com و 3.14 و 1,000 و config.json"
    assert normalize_persian(text) == text


def test_code_spans_and_fences_untouched():
    text = "`می توانم` و «می توانم»\n```\nمی توانم   کتاب ها\n```\nمی توانم"
    result = normalize_persian(text)
    assert "`می توانم`" in result
    assert "```\nمی توانم   کتاب ها\n```" in result
    assert f"می{ZW}توانم" in result


def test_html_tags_untouched_content_normalized():
    result = normalize_persian("<b>می توانم</b> و <color=red>سلام</color>")
    assert result == f"<b>می{ZW}توانم</b> و <color=red>سلام</color>"


def test_fex_tokens_and_placeholders_untouched():
    text = "سلام [[FEX_0]] و {{FEX_1}} و ⟦FEX_2⟧ و {player_name} و %s"
    assert normalize_persian(text) == text


def test_numbers_and_digits_never_altered():
    text = "سال ۱۴۰۲ و 2024 و 10:30 و ۳.۵"
    assert normalize_persian(text) == text


def test_file_paths_and_flags_untouched():
    text = "فایل /home/alice/my file.txt و --verbose را باز کن"
    # Path stays intact; only Persian words are normalized.
    assert "/home/alice/my" in normalize_persian(text)
    assert "--verbose" in normalize_persian(text)


# ---------------------------------------------------------------------------
# Options API
# ---------------------------------------------------------------------------
def test_options_from_mapping_and_to_dict():
    opts = NormalizationOptions.from_mapping({"fix_zwnj": False, "unknown": True})
    assert opts.fix_zwnj is False
    assert opts.fix_arabic_chars is True
    data = opts.to_dict()
    assert data["fix_zwnj"] is False
    assert set(data) == {
        "fix_arabic_chars",
        "remove_tatweel",
        "fix_persian_punctuation",
        "fix_punctuation_spacing",
        "fix_parentheses_quotes_spacing",
        "collapse_spaces",
        "fix_zwnj",
        "fix_common_compounds",
        "normalize_ellipsis",
        "trim_trailing_spaces",
    }
    assert normalize_persian("می توانم", {"fix_zwnj": False}) == "می توانم"


def test_all_disabled_is_identity():
    opts = NormalizationOptions(**{key: False for key in NormalizationOptions().to_dict()})
    raw = "كتاب   می توانم ( سلام )"
    assert normalize_persian(raw, opts) == raw


def test_non_string_options_rejected():
    with pytest.raises(TypeError):
        normalize_persian("سلام", object())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Idempotence & mixed text
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "سلام عليكم ، چطوری ؟   می توانم نگهبان ها را ببینم ...",
        "متن(توضیح) و « نقل قول » و \" نقل \"",
        "به عنوان مثال، هیچ کس نمی داند.",
        "Hello دنیا! 123 و https://example.com و `کد`",
        "خط اول\n\n  خط دوم   با   فاصله",
    ],
)
def test_normalization_is_idempotent(text):
    once = normalize_persian(text)
    assert normalize_persian(once) == once


def test_mixed_english_persian_text():
    text = "امروز Today هوا good است"
    assert normalize_persian(text) == text
