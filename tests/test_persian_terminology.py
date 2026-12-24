"""Tests for fex.language.terminology (TermProtector and ProtectionReport)."""

from __future__ import annotations

import pytest

from fex.core.contracts import GlossaryEntry
from fex.language.terminology import (
    ProtectedText,
    TermProtector,
    format_token,
    normalize_token_style,
)


def _kinds(protected: ProtectedText) -> list[str]:
    return [item.kind for item in protected.items]


def _originals(protected: ProtectedText) -> list[str]:
    return [item.original for item in protected.items]


# ---------------------------------------------------------------------------
# Token styles
# ---------------------------------------------------------------------------
def test_token_styles_format_and_restore():
    for style, expected in (
        ("brackets", "I met [[FEX_0]]."),
        ("braces", "I met {{FEX_0}}."),
        ("angle", "I met ⟦FEX_0⟧."),
    ):
        protector = TermProtector(token_style=style)
        protected = protector.protect("I met Alice.")
        assert protected.text == expected
        assert protected.token_style == style
        assert protected.items[0].token == format_token(style, 0)
        restored, report = protector.restore(protected, protected.text)
        assert restored == "I met Alice."
        assert report.ok and not report.warnings
        assert protector.validate(protected, protected.text).ok


def test_invalid_token_style_raises():
    with pytest.raises(ValueError):
        TermProtector(token_style="parentheses")
    with pytest.raises(ValueError):
        normalize_token_style("nope")
    assert normalize_token_style("BRACKETS") == "brackets"
    assert normalize_token_style("braces") == "braces"
    assert normalize_token_style(None) == "brackets"


# ---------------------------------------------------------------------------
# Placeholders, formats, variables
# ---------------------------------------------------------------------------
def test_template_placeholders_and_formats():
    protector = TermProtector()
    source = "Hello {player_name}, you have {0} gold, {0:02d} gems and {{var}} plus %s %d %1$s %(name)s."
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "{player_name}" in originals
    assert "{0}" in originals
    assert "{{var}}" in originals
    assert "%s" in originals
    assert "%d" in originals
    assert "%1$s" in originals
    assert "%(name)s" in originals
    assert "[[" in protected.text
    restored, report = protector.restore(protected, protected.text)
    assert restored == source
    assert report.ok


def test_shell_variables_and_env_assignments():
    protector = TermProtector()
    source = "Set FEX_MODE=debug and run with $HOME, ${USER} and $1."
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "$HOME" in originals
    assert "${USER}" in originals
    assert "FEX_MODE=debug" in originals
    # $1 is protected by the number rule (or variable rule) - either way exact.
    assert "$1" in originals
    assert "FEX_MODE=debug" in protected.text or "[[" in protected.text
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


# ---------------------------------------------------------------------------
# Markup, entities, Minecraft codes
# ---------------------------------------------------------------------------
def test_html_xml_and_game_markup():
    protector = TermProtector()
    source = (
        "Press <color=red>Enter</color> to continue. <b>Bold</b> "
        "<a href=\"https://x.com\">link</a> <br/> &amp; 1 < 2."
    )
    protected = protector.protect(source)
    originals = _originals(protected)
    for tag in ("<color=red>", "</color>", "<b>", "</b>", "<a href=\"https://x.com\">", "</a>", "<br/>", "&amp;"):
        assert tag in originals, tag
    assert "Enter" not in originals  # tag content stays translatable
    assert "Bold" not in originals
    restored, report = protector.restore(protected, protected.text)
    assert restored == source
    assert report.ok


def test_minecraft_codes_and_ampersand_prose():
    protector = TermProtector()
    source = "Use &aGreen&r or §bBlue §r. Fish&chips is food, R&D too."
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "&a" in originals and "&r" in originals
    assert "§b" in originals and "§r" in originals
    assert "&c" not in originals  # fish&chips must not be mistaken for a code
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


# ---------------------------------------------------------------------------
# URLs, emails, domains, paths, commands
# ---------------------------------------------------------------------------
def test_urls_emails_and_domains():
    protector = TermProtector()
    source = (
        "Visit https://example.com/path?q=1#frag, www.example.org, "
        "example.com/docs or email support@example.com."
    )
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "https://example.com/path?q=1#frag" in originals
    assert "www.example.org" in originals
    assert "example.com/docs" in originals
    assert "support@example.com" in originals
    # Sentence punctuation is not swallowed.
    assert protected.text.endswith(".")
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


def test_paths_filenames_and_dotfiles():
    protector = TermProtector()
    source = (
        "Open ./data/input.csv, /home/alice/config.json, /tmp/out.txt, "
        "C:\\Users\\Alice\\file.txt, ~/.config/fex/app.conf or README.md and .env."
    )
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "./data/input.csv" in originals
    assert "/home/alice/config.json" in originals
    assert "/tmp/out.txt" in originals
    assert "C:\\Users\\Alice\\file.txt" in originals
    assert "~/.config/fex/app.conf" in originals
    assert "README.md" in originals
    assert ".env" in originals
    assert protected.text.endswith(".")  # trailing period after /tmp/out.txt. not swallowed
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


def test_commands_and_cli_flags():
    protector = TermProtector()
    source = (
        "Run fex translate --style natural --json.\n"
        "/give @p diamond 1\n"
        "$ pip install requests\n"
        "Use /help or --verbose."
    )
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "fex translate --style natural --json" in originals
    assert "/give @p diamond 1" in originals  # standalone command line
    assert "$ pip install requests" in originals  # standalone prompt line
    assert "--verbose" in originals
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


# ---------------------------------------------------------------------------
# Code spans and Markdown
# ---------------------------------------------------------------------------
def test_inline_and_fenced_code():
    protector = TermProtector()
    source = "Run `pip install requests` and then\n```python\nprint('hi')\n```\nDone."
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "`pip install requests`" in originals
    assert any(o.startswith("```python") and o.endswith("```\n") for o in originals)
    assert "Done." in protected.text
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


def test_markdown_links_and_emphasis_keep_translatable_text():
    protector = TermProtector()
    source = "Check [Settings](https://example.com/settings) and **bold text** now."
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "[" in originals
    assert "](https://example.com/settings)" in originals
    assert originals.count("**") == 2
    # Link label and emphasis content remain outside tokens.
    assert "Settings" in protected.text
    assert "bold text" in protected.text
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


def test_markdown_prefixes_and_reference_links():
    protector = TermProtector()
    source = "## Title\n- item one\n1. item two\n> quote\n\nSee [docs][ref].\n\n[ref]: https://example.com"
    protected = protector.protect(source)
    originals = _originals(protected)
    assert "## " in originals
    assert "- " in originals
    assert "1. " in originals
    assert "> " in originals
    assert any("https://example.com" in o for o in originals)
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------
def test_numbers_and_versions():
    protector = TermProtector()
    source = "It costs $1,250.50 for 2 items at 3:45 PM; v1.2.3 was 100% fine in 10-20 ms."
    protected = protector.protect(source)
    originals = _originals(protected)
    for value in ("$1,250.50", "2", "3:45", "v1.2.3", "100%", "10-20"):
        assert value in originals, (value, originals)
    restored, _ = protector.restore(protected, protected.text)
    assert restored == source


def test_numbers_toggle():
    source = "There are 42 apples and 3.14 pies on 7 tables."
    with_numbers = TermProtector(protect_numbers=True).protect(source)
    without_numbers = TermProtector(protect_numbers=False).protect(source)
    assert any(item.kind == "number" for item in with_numbers.items)
    assert not any(item.kind == "number" for item in without_numbers.items)
    assert without_numbers.text == source


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------
def test_glossary_terms_restore_to_targets():
    entries = [
        GlossaryEntry(source="Quest", target="مأموریت"),
        GlossaryEntry(source="NPC", target="NPC"),
        GlossaryEntry(source="Save Game", target="ذخیره بازی"),
    ]
    protector = TermProtector(glossary=entries)
    source = "Start the Quest, talk to the NPC and choose Save Game."
    protected = protector.protect(source)
    assert "Quest" not in protected.text
    assert "NPC" not in protected.text
    assert "Save Game" not in protected.text
    glossary_items = [i for i in protected.items if i.kind == "glossary"]
    assert [i.original for i in glossary_items] == ["مأموریت", "NPC", "ذخیره بازی"]
    assert "Quest" in glossary_items[0].note
    restored, report = protector.restore(protected, protected.text)
    assert restored == "Start the مأموریت, talk to the NPC and choose ذخیره بازی."
    assert report.ok


def test_glossary_case_sensitivity_and_word_boundaries():
    entries = [
        GlossaryEntry(source="Art", target="هنر"),
        GlossaryEntry(source="party", target="مهمانی"),
        GlossaryEntry(source="NPC", target="NPC", case_sensitive=True),
        GlossaryEntry(source="Disabled", target="غیرفعال", enabled=False),
    ]
    protector = TermProtector(glossary=entries)
    protected = protector.protect("The Art of the party starts. Party on! npc and NPC. Disabled.")
    originals = [i.original for i in protected.items if i.kind == "glossary"]
    # "Art" matches the standalone word, not inside "party"/"Party".
    assert originals.count("هنر") == 1
    assert originals.count("مهمانی") == 2
    # Case-sensitive NPC matches only the upper-case occurrence.
    assert originals.count("NPC") == 1
    assert "Disabled" not in originals


def test_glossary_empty_target_preserves_source():
    protector = TermProtector(glossary=[GlossaryEntry(source="Fex", target="", preserve=True)])
    protected = protector.protect("Fex Translator is local.")
    restored, report = protector.restore(protected, protected.text)
    assert restored == "Fex Translator is local."
    assert report.ok


def test_glossary_accepts_mappings_and_tuples():
    protector = TermProtector(
        glossary=[
            {"source": "Mana", "target": "مانا"},
            ("Inventory", "کوله‌پشتی"),
            "Achievement",
        ]
    )
    protected = protector.protect("Mana, Inventory and Achievement.")
    assert "Mana" not in protected.text
    assert "Inventory" not in protected.text
    restored, _ = protector.restore(protected, protected.text)
    assert restored == "مانا, کوله‌پشتی and Achievement."


# ---------------------------------------------------------------------------
# Proper names
# ---------------------------------------------------------------------------
def test_names_mid_sentence_and_multiword():
    protector = TermProtector()
    protected = protector.protect("I met Alice in New York yesterday.")
    assert _originals(protected) == ["Alice", "New York"]


def test_single_capitalised_sentence_start_is_skipped():
    protector = TermProtector()
    protected = protector.protect("Alice went home. Bob stayed there.")
    assert protected.items == []
    assert protected.text == "Alice went home. Bob stayed there."


def test_multiword_name_at_sentence_start_is_protected():
    protector = TermProtector()
    protected = protector.protect("New York is big. John Smith went home.")
    assert _originals(protected) == ["New York", "John Smith"]


def test_ordinary_capitalised_words_are_not_protected():
    protector = TermProtector()
    source = "The weather is nice today. The ancient sword is old. Hello World is a greeting."
    protected = protector.protect(source)
    assert protected.items == []
    assert protected.text == source


def test_connector_phrases_and_organisation_titles():
    protector = TermProtector()
    source = "Talk to John in the Order of the Silver Dawn."
    protected = protector.protect(source)
    assert _originals(protected) == ["John", "Order of the Silver Dawn"]

    for phrase in (
        "The House of the Rising Sun",
        "The Council of Elders",
        "Acme Company",
        "Team Rocket",
        "The East India Company",
        "Lincoln High School",
        "World War II",
    ):
        pr = protector.protect(phrase)
        assert any(item.kind == "name" for item in pr.items), phrase

    # A lone title word preceded by an article is not a name.
    assert protector.protect("She joined the Order.").items == []
    assert protector.protect("the ancient sword").items == []


def test_possessives_and_mixed_case_brands():
    protector = TermProtector()
    protected = protector.protect("I saw Alice's car and an iPhone near GitHub.")
    originals = _originals(protected)
    assert "Alice's" in originals
    assert "iPhone" in originals
    assert "GitHub" in originals


def test_protect_names_toggle():
    protector = TermProtector(protect_names=False)
    protected = protector.protect("I met Alice in New York on 3 May.")
    assert not any(item.kind == "name" for item in protected.items)
    assert "Alice" in protected.text
    assert "New York" in protected.text
    # Numbers are still protected independently.
    assert any(item.kind == "number" for item in protected.items)


def test_protect_names_true_still_skips_sentence_start():
    source = "John went to New York. He met Alice."
    protected = TermProtector(protect_names=True).protect(source)
    originals = _originals(protected)
    assert "John" not in originals
    assert "New York" in originals
    assert "Alice" in originals


# ---------------------------------------------------------------------------
# Restore / validate damage detection
# ---------------------------------------------------------------------------
def _protected_sample():
    protector = TermProtector(glossary=[GlossaryEntry(source="Quest", target="مأموریت")])
    protected = protector.protect("Hello {player_name}, start the Quest in New York.")
    # Expected order: {player_name}, Quest, New York
    assert len(protected.items) == 3
    return protector, protected


def test_restore_reports_missing_items():
    protector, protected = _protected_sample()
    restored, report = protector.restore(protected, "سلام " + protected.items[0].token)
    assert not report.ok
    assert sorted(report.missing) == sorted(["مأموریت", "New York"])
    assert "Quest" in report.warnings[0] or any("مأموریت" in w for w in report.warnings)
    # Best effort: no crash and available identifiers remain.
    assert "{player_name}" in restored


def test_restore_reports_duplicated_items():
    protector, protected = _protected_sample()
    tokens = [item.token for item in protected.items]
    translated = f"سلام {tokens[0]} {tokens[0]} {tokens[1]} {tokens[2]}"
    restored, report = protector.restore(protected, translated)
    assert not report.ok
    assert report.duplicated == ["{player_name}"]
    assert not report.missing
    # Both occurrences are restored rather than dropped.
    assert restored.count("{player_name}") == 2


def test_restore_repairs_wrong_style_and_malformed_tokens():
    protector, protected = _protected_sample()
    items = protected.items
    translated = (
        "سلام [FEX_0] و {{FEX_1}} و ⟦FEX_2⟧"
    )
    restored, report = protector.restore(protected, translated)
    assert not report.ok
    assert report.corrupted  # damaged tokens are recorded
    assert report.repaired == [item.token for item in items]
    assert report.missing == []
    assert restored == "سلام {player_name} و مأموریت و New York"


def test_restore_handles_persian_digits_and_spaces_in_tokens():
    protector, protected = _protected_sample()
    items = protected.items
    translated = f"سلام [[ FEX_۰ ]] و [[FEX_1]] و FEX_2"
    restored, report = protector.restore(protected, translated)
    assert not report.ok
    assert report.missing == []
    assert restored == "سلام {player_name} و مأموریت و New York"


def test_restore_reports_unexpected_and_dropped_tokens():
    protector, protected = _protected_sample()
    translated = f"سلام [[FEX_9]] {protected.items[0].token}"
    restored, report = protector.restore(protected, translated)
    assert not report.ok
    assert report.unexpected == ["[[FEX_9]]"]
    assert "[[FEX_9]]" in restored  # unknown tokens are preserved, not silently dropped
    assert sorted(report.missing) == sorted(["مأموریت", "New York"])


def test_restore_empty_translation_marks_all_missing():
    protector, protected = _protected_sample()
    restored, report = protector.restore(protected, "")
    assert restored == ""
    assert not report.ok
    assert len(report.missing) == 3


def test_no_protected_items_ok():
    protector = TermProtector()
    protected = protector.protect("Nothing to protect here.")
    assert protected.items == []
    restored, report = protector.restore(protected, "چیزی برای محافظت نیست.")
    assert restored == "چیزی برای محافظت نیست."
    assert report.ok


def test_validate_does_not_change_text_and_matches_restore_report():
    protector, protected = _protected_sample()
    translated = "سلام " + " ".join(i.token for i in protected.items)
    report = protector.validate(protected, translated)
    assert report.ok
    assert report.items and len(report.items) == 3
    assert report.token_style == "brackets"
    assert report.originals() == ["{player_name}", "مأموریت", "New York"]


def test_report_roundtrip_serialization():
    protector, protected = _protected_sample()
    report = protector.validate(protected, protected.text)
    data = report.to_dict()
    assert data["ok"] is True
    assert len(data["items"]) == 3
    assert data["token_style"] == "brackets"


# ---------------------------------------------------------------------------
# Post-restore spacing around inline markup
# ---------------------------------------------------------------------------
def test_restore_tidies_engine_spaces_around_inline_markup():
    protector = TermProtector()
    source = "Press <color=red>settings</color> to continue."
    protected = protector.protect(source)
    translated = "برای ادامه " + protected.items[0].token + " تنظیمات " + protected.items[1].token + " را فشار دهید."
    restored, report = protector.restore(protected, translated)
    assert restored == "برای ادامه <color=red>تنظیمات</color> را فشار دهید."
    assert report.ok


def test_restore_preserves_intentional_spaces_from_source():
    protector = TermProtector()
    source = "Press <b> hello </b> now."
    protected = protector.protect(source)
    translated = protected.items[0].token + " سلام " + protected.items[1].token + " الان."
    restored, _ = protector.restore(protected, translated)
    assert restored == "<b> سلام </b> الان."


def test_restore_tidies_markdown_and_punctuation_adjacency():
    protector = TermProtector()
    protected = protector.protect("Use **bold** and [Settings](https://x.com) now.")
    tokens = [item.token for item in protected.items]
    translated = f"از {tokens[0]} پررنگ {tokens[1]} و {tokens[2]} تنظیمات {tokens[3]} استفاده کنید."
    restored, report = protector.restore(protected, translated)
    assert restored == "از **پررنگ** و [تنظیمات](https://x.com) استفاده کنید."
    assert report.ok

    # Space before a comma that follows a protected name is removed.
    name_protector = TermProtector()
    name_protected = name_protector.protect("I met Alice, then left.")
    restored_name, _ = name_protector.restore(
        name_protected, "من " + name_protected.items[0].token + " ، سپس رفتم."
    )
    assert restored_name == "من Alice، سپس رفتم."


def test_restore_tidy_can_be_disabled():
    protector = TermProtector()
    protected = protector.protect("Press <b>settings</b> now.")
    translated = protected.items[0].token + " تنظیمات " + protected.items[1].token + " الان."
    raw, _ = protector.restore(protected, translated, tidy_spacing=False)
    assert raw == "<b> تنظیمات </b> الان."


def test_restore_flags_extra_closing_delimiters_after_valid_token():
    # Real LocalTranslate sometimes emits "[[FEX_0]]]" / "⟦FEX_1⟧⟧".
    for style, token, extra in (
        ("brackets", "[[FEX_0]]", "]"),
        ("braces", "{{FEX_0}}", "}"),
        ("angle", "⟦FEX_0⟧", "⟧"),
    ):
        protector = TermProtector(token_style=style)
        protected = protector.protect("I met Alice today.")
        assert protected.items[0].token == token
        translated = f"برای ادامه {token}{extra} را فشار دهید."
        restored, report = protector.restore(protected, translated)
        assert not report.ok
        assert report.corrupted  # the redundant closer is recorded
        assert report.repaired == [token]
        assert report.missing == [] and report.duplicated == [] and report.unexpected == []
        assert restored == "برای ادامه Alice را فشار دهید."
        assert extra not in restored or "Alice" in restored
        assert any("extra" in w and "closing" in w for w in report.warnings)


def test_restore_strips_multiple_extra_closers_and_leaves_punctuation():
    protector = TermProtector()
    protected = protector.protect("I met Alice today.")
    token = protected.items[0].token
    # Multiple redundant closers are consumed; a real sentence period remains.
    restored, report = protector.restore(protected, f"ادامه بده {token}]]].")
    assert not report.ok
    assert report.corrupted
    assert report.repaired == [token]
    assert restored == "ادامه بده Alice."
    # A plain full stop after the token is legitimate punctuation, never "extra".
    restored_ok, report_ok = protector.restore(protected, f"ادامه بده {token}.")
    assert report_ok.ok
    assert restored_ok == "ادامه بده Alice."


def test_restore_flags_missing_and_mismatched_closers():
    protector = TermProtector()
    protected = protector.protect("I met Alice today.")
    token = protected.items[0].token
    for damaged in ("[[FEX_0]", "[[FEX_0", "{{FEX_0}}", "[[FEX_0}", "FEX_0"):
        restored, report = protector.restore(protected, f"ادامه {damaged} را بده.")
        assert not report.ok, damaged
        assert report.corrupted, damaged
        assert report.repaired == [token], damaged
        assert report.missing == [], damaged
        assert restored == "ادامه Alice را بده.", damaged


def test_restore_extra_closers_on_broken_token_are_consumed():
    protector = TermProtector()
    protected = protector.protect("I met Alice today.")
    token = protected.items[0].token
    restored, report = protector.restore(protected, "ادامه [FEX_0]]] را بده.")
    assert not report.ok
    assert report.corrupted
    assert report.repaired == [token]
    assert report.missing == []
    assert "]]" not in restored
    assert restored == "ادامه Alice را بده."
