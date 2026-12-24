"""Markdown structure-preservation tests."""

from __future__ import annotations

from types import SimpleNamespace

from fex.documents import load_document, translate_document

SAMPLE = """---
title: Front Matter Title
tags: [alpha, beta]
---

# Heading One

Intro with **bold words** and `inline code` plus [link text](https://example.com/page "A Title").

- First item
- Second item

1. Ordered one
2. Ordered two

> Quoted sentence.

| Column A | Column B |
| --- | --- |
| Cell one | Cell two |

```python
print("do not translate")
```

<!-- a comment -->

Term with [reference link][ref] and an ![alt text](img.png) image.

[ref]: https://example.com/ref "Reference Title"
"""


class FakeService:
    def __init__(self, prefix: str = "ترجمه ") -> None:
        self.prefix = prefix
        self.seen: list[str] = []

    def translate(self, text, options=None, save_history=False):
        self.seen.append(text)
        translated = self.prefix + text
        return SimpleNamespace(translation=translated, text=translated)


class Identity:
    def translate(self, text, options=None, save_history=False):
        return SimpleNamespace(translation=text)


def _write(tmp_path, text: str = SAMPLE):
    path = tmp_path / "sample.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_markdown_identity_roundtrip(tmp_path):
    path = _write(tmp_path)
    out = tmp_path / "id.fa.md"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    assert out.read_text(encoding="utf-8") == SAMPLE


def test_markdown_structure_preserved(tmp_path):
    path = _write(tmp_path)
    out = tmp_path / "sample.fa.md"
    service = FakeService()
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    text = out.read_text(encoding="utf-8")

    # Front matter, code fences, comments and reference definitions untouched.
    assert "title: Front Matter Title\n" in text
    assert "tags: [alpha, beta]\n" in text
    assert '```python\nprint("do not translate")\n```' in text
    assert "<!-- a comment -->" in text
    assert '[ref]: https://example.com/ref "Reference Title"' in text

    # Headings, lists and blockquotes keep their markers and translate text.
    assert "# ترجمه Heading One" in text
    assert "- ترجمه First item" in text
    assert "- ترجمه Second item" in text
    assert "1. ترجمه Ordered one" in text
    assert "> ترجمه Quoted sentence." in text

    # Inline code and link destinations/titles are untouched; labels translate.
    assert "`inline code`" in text
    assert "[ترجمه link text](https://example.com/page \"A Title\")" in text
    assert "[ترجمه reference link][ref]" in text
    assert "![ترجمه alt text](img.png)" in text
    assert "**ترجمه bold words**" in text

    # Tables: alignment row and pipes preserved, cells translated.
    assert "| Column A | Column B |" not in text
    assert "| ترجمه Column A | ترجمه Column B |" in text
    assert "| --- | --- |" in text
    assert "| ترجمه Cell one | ترجمه Cell two |" in text

    # Code never becomes a translation unit.
    assert not any("print(" in s for s in service.seen)
    assert not any("do not translate" in s for s in service.seen)
    assert not any("inline code" in s for s in service.seen)
    assert not any("https://" in s for s in service.seen)


def test_markdown_inline_code_and_links_not_split(tmp_path):
    text = (
        "Use `a|b` and [label](https://x.test/a_(b)) with <https://auto.test> and mail@example.com.\n"
    )
    path = _write(tmp_path, text)
    doc = load_document(path)
    assert [u.source for u in doc.units] == [
        "Use",
        "and",
        "label",
        "with",
        "and",
    ]
    out = tmp_path / "out.md"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rendered = out.read_text(encoding="utf-8")
    assert "`a|b`" in rendered
    assert "[ترجمه label](https://x.test/a_(b))" in rendered
    assert "<https://auto.test>" in rendered
    assert "mail@example.com" in rendered


def test_markdown_table_with_escaped_and_code_pipes(tmp_path):
    text = "| Name | Value |\n| --- | --- |\n| `a|b` | x \\| y |\n"
    path = _write(tmp_path, text)
    doc = load_document(path)
    assert [u.source for u in doc.units] == ["Name", "Value", "x", "y"]
    out = tmp_path / "out.md"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rendered = out.read_text(encoding="utf-8")
    assert "`a|b`" in rendered
    assert "| ترجمه Name | ترجمه Value |" in rendered
    assert "| `a|b` | ترجمه x \\| ترجمه y |" in rendered


def test_markdown_html_inline_tags_preserved(tmp_path):
    text = 'Some <b class="x">bold text</b> and <span>more</span>.\n'
    path = _write(tmp_path, text)
    out = tmp_path / "out.md"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rendered = out.read_text(encoding="utf-8")
    assert '<b class="x">ترجمه bold text</b>' in rendered
    assert "<span>ترجمه more</span>" in rendered


def test_markdown_indented_code_block_is_raw(tmp_path):
    text = "Intro paragraph.\n\n    indented code line\n    second code line\n\nOutro paragraph.\n"
    path = _write(tmp_path, text)
    out = tmp_path / "out.md"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rendered = out.read_text(encoding="utf-8")
    assert "    indented code line\n    second code line\n" in rendered
    assert "ترجمه Intro paragraph." in rendered
    assert "ترجمه Outro paragraph." in rendered


def test_markdown_document_without_text_is_rejected(tmp_path):
    path = _write(tmp_path, "```code only```\n")
    try:
        load_document(path)
    except Exception as exc:  # DocumentError
        assert "no translatable" in str(exc).lower() or "empty" in str(exc).lower()
    else:  # pragma: no cover
        raise AssertionError("code-only Markdown should not load")
