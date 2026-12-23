from __future__ import annotations

from fex.pipeline.cache import TranslationCache, effective_batch_size
from fex.pipeline.segmenter import (
    assemble_units,
    result_segments,
    segment_text,
    split_sentences,
)


def roundtrip(text: str, **kwargs) -> str:
    units = segment_text(text, **kwargs)
    translated = {u.index: u.source for u in units if u.translatable}
    return assemble_units(units, translated)


def test_roundtrip_preserves_structure():
    samples = [
        "Hello world.",
        "Hello world.\n",
        "Line one.\n\nLine two.\n",
        "  Indented line  \n\n\nEnd.",
        "Dialogue:\n\n- Hello there!\n- General Kenobi.\n",
        "No final newline",
    ]
    for sample in samples:
        assert roundtrip(sample) == sample


def test_blank_lines_are_not_segments():
    units = segment_text("One.\n\nTwo.\n")
    assert [u.kind for u in units] == ["line", "blank", "line"]
    results = result_segments(units, {u.index: u.source for u in units if u.translatable})
    assert len(results) == 2


def test_long_line_splits_into_sentences():
    text = "This is the first sentence. This is the second sentence. And this is the third one."
    units = segment_text(text, max_chars=40)
    assert all(u.kind == "sentence" for u in units)
    assert len(units) >= 3
    assert roundtrip(text, max_chars=40) == text


def test_abbreviations_not_split():
    sentences = split_sentences("Mr. Smith went to Washington. Dr. Jones stayed home. Is that O.K.? Yes.")
    assert sentences[0].startswith("Mr. Smith")
    assert any("Dr. Jones" in s for s in sentences)
    assert any("O.K." in s for s in sentences)


def test_decimals_not_split():
    sentences = split_sentences("The value is 3.14 today. It was 2.71 yesterday.")
    assert len(sentences) == 2
    assert "3.14" in sentences[0]


def test_markdown_code_fence_is_preserved_verbatim():
    text = "Intro.\n\n```python\nprint('hello world')\nx = 1\n```\n\nOutro.\n"
    units = segment_text(text)
    code_units = [u for u in units if u.kind == "code"]
    assert len(code_units) == 4
    assert all(not u.translatable for u in code_units)
    assert roundtrip(text) == text


def test_markdown_prefixes_are_preserved():
    text = "## A Heading\n\n- First item\n- Second item\n\n1. Ordered\n\n> A quote\n"
    units = segment_text(text)
    translatable = [u for u in units if u.translatable]
    assert translatable[0].prefix == "## "
    assert translatable[0].source == "A Heading"
    assert translatable[1].prefix == "- "
    assert translatable[3].prefix == "1. "
    assert translatable[4].prefix == "> "
    assert roundtrip(text) == text


def test_thematic_break_is_raw():
    units = segment_text("Before.\n\n---\n\nAfter.\n")
    assert any(u.kind == "raw" and not u.translatable for u in units)


def test_cache_lru_and_stats():
    cache = TranslationCache(max_entries=2)
    k1 = cache.make_key("one", engine="e")
    k2 = cache.make_key("two", engine="e")
    k3 = cache.make_key("three", engine="e")
    cache.put(k1, "A")
    cache.put(k2, "B")
    assert cache.get(k1) == "A"
    cache.put(k3, "C")
    assert cache.get(k2) is None  # LRU eviction
    assert cache.get(k1) == "A"
    stats = cache.stats_dict()
    assert stats["entries"] == 2
    assert stats["hits"] == 2
    assert stats["misses"] == 1
    assert "hit_rate" in stats


def test_batch_size_is_sane():
    size, low = effective_batch_size(4, ram_warning_mb=600)
    assert 1 <= size <= 4
    assert isinstance(low, bool)
