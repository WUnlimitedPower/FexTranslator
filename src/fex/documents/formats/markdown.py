"""Markdown handler preserving block/inline structure.

Handled and left untouched:

* YAML/TOML front matter (never translated)
* fenced and indented code blocks, inline code spans
* HTML comments and inline tags, autolinks, bare URLs/e-mails, HTML entities
* link/image destinations and reference labels (link *text* is translated)
* heading hashes, list markers, blockquote markers, task-list checkboxes
* table pipes / alignment rows (cell text is translated)
* thematic breaks, reference-link definitions, footnote markers

Limitations: Markdown is translated line by line; soft-wrapped paragraphs are
therefore translated as separate lines (the same behaviour as the core
segmenter), and indented continuations of list items may be preserved verbatim
when they follow a blank line.
"""

from __future__ import annotations

import re
from pathlib import Path
from fex.core.errors import DocumentError
from fex.documents.formats.base import FormatHandler, PartsBuilder
from fex.documents.model import Document
from fex.documents.textutil import is_human_text
from fex.documents.util import (
    document_encoding_supports,
    read_text,
    split_leading_trailing,
    split_line_ending,
    write_parts,
)

_FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_THEMATIC_RE = re.compile(
    r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$"
)
_REF_DEF_RE = re.compile(r"^ {0,3}\[[^\]]+\]:[ \t]*\S+")
_BLOCKQUOTE_RE = re.compile(r"^( {0,3}>[ \t]?)+")
_LIST_RE = re.compile(r"^(\s{0,3})([-+*]|\d+[.)])([ \t]+)(\[[ xX]\][ \t]+)?")
_HEADING_RE = re.compile(r"^( {0,3}#{1,6}[ \t]+)")
_FOOTNOTE_DEF_RE = re.compile(r"^( {0,3}\[\^[^\]]+\]:[ \t]+)")
_CLOSING_HASHES_RE = re.compile(r"^(.*?)([ \t]+#+[ \t]*)$")
_HTML_RAW_RE = re.compile(r"^\s*<(pre|script|style|textarea)\b", re.I)
_TABLE_SEP_CELL_RE = re.compile(r"^:?-{1,}:?$")


class MarkdownHandler(FormatHandler):
    format_name = "md"
    extensions = (".md", ".markdown", ".mdown", ".mkd")
    label = "Markdown"

    # ------------------------------------------------------------------ load
    def load(self, path: Path) -> Document:
        text, encoding, has_bom = read_text(path)
        if not text.strip():
            raise DocumentError(f"Markdown document is empty: {path}")
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding, "has_bom": bool(has_bom)},
        )
        builder = PartsBuilder(document)
        lines = text.splitlines(keepends=True)
        i = 0
        n = len(lines)

        # Leading front matter is kept verbatim.
        if n and lines[0].strip() in ("---", "+++"):
            marker = lines[0].strip()
            closing = ("---", "...") if marker == "---" else ("+++",)
            end = None
            for k in range(1, n):
                if lines[k].strip() in closing:
                    end = k
                    break
            if end is not None:
                for k in range(0, end + 1):
                    builder.raw(lines[k])
                i = end + 1

        while i < n:
            raw = lines[i]
            body, ending = split_line_ending(raw)
            stripped = body.strip()

            # Fenced code blocks.
            fence = _FENCE_RE.match(body)
            if fence:
                marker_char = fence.group(2)[0]
                marker_len = len(fence.group(2))
                close_re = re.compile(
                    r"^ {0,3}" + re.escape(marker_char) + r"{" + str(marker_len) + r",}[ \t]*$"
                )
                builder.raw(raw)
                i += 1
                while i < n:
                    builder.raw(lines[i])
                    candidate = split_line_ending(lines[i])[0]
                    i += 1
                    if close_re.match(candidate):
                        break
                continue

            # Indented code blocks (only when starting after a blank line).
            if (body.startswith("    ") or body.startswith("\t")) and (
                i == 0 or not lines[i - 1].strip()
            ):
                while i < n:
                    b = split_line_ending(lines[i])[0]
                    if b.strip() and not (b.startswith("    ") or b.startswith("\t")):
                        break
                    builder.raw(lines[i])
                    i += 1
                continue

            # Raw HTML blocks for pre/script/style/textarea and comments.
            if body.lstrip().startswith("<!--"):
                while i < n:
                    builder.raw(lines[i])
                    chunk = lines[i]
                    i += 1
                    if "-->" in chunk:
                        break
                continue
            html_raw = _HTML_RAW_RE.match(body)
            if html_raw:
                tag = html_raw.group(1).lower()
                closing = f"</{tag}"
                while i < n:
                    builder.raw(lines[i])
                    chunk = lines[i]
                    i += 1
                    if closing in chunk.lower():
                        break
                continue

            if not body.strip():
                builder.raw(raw)
                i += 1
                continue

            # Thematic breaks and reference-link definitions.
            if _THEMATIC_RE.match(body) or _REF_DEF_RE.match(body):
                builder.raw(raw)
                i += 1
                continue

            # Tables: header row followed by a separator row.
            if "|" in body and i + 1 < n and _is_table_separator(
                split_line_ending(lines[i + 1])[0]
            ):
                self._table_row(builder, body)
                builder.raw(ending)
                builder.raw(lines[i + 1])
                i += 2
                while i < n:
                    b2, e2 = split_line_ending(lines[i])
                    if not b2.strip() or "|" not in b2:
                        break
                    self._table_row(builder, b2)
                    builder.raw(e2)
                    i += 1
                continue

            # Gather block prefixes (blockquote, list marker, heading, footnote).
            prefix = ""
            rest = body
            is_heading = False
            while True:
                m = _BLOCKQUOTE_RE.match(rest)
                if m and m.group(0):
                    prefix += m.group(0)
                    rest = rest[len(m.group(0)) :]
                    continue
                m = _HEADING_RE.match(rest)
                if m:
                    prefix += m.group(0)
                    rest = rest[len(m.group(0)) :]
                    is_heading = True
                    continue
                m = _LIST_RE.match(rest)
                if m:
                    prefix += m.group(0)
                    rest = rest[len(m.group(0)) :]
                    continue
                m = _FOOTNOTE_DEF_RE.match(rest)
                if m:
                    prefix += m.group(0)
                    rest = rest[len(m.group(0)) :]
                    continue
                break

            closing_hashes = ""
            if is_heading:
                m = _CLOSING_HASHES_RE.match(rest)
                if m and m.group(1).strip():
                    rest = m.group(1)
                    closing_hashes = m.group(2)

            builder.raw(prefix)
            scan_inline(builder, rest)
            builder.raw(closing_hashes)
            builder.raw(ending)
            i += 1

        if not document.units:
            raise DocumentError(f"Markdown document has no translatable text: {path}")
        document.template = {"kind": "md", "parts": builder.parts}
        return document

    # ---------------------------------------------------------------- render
    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        parts = document.template["parts"]
        encoding = (
            document.encoding
            if document_encoding_supports(document.encoding, document)
            else ("utf-8-sig" if document.encoding == "utf-8-sig" else "utf-8")
        )
        write_parts(output_path, document, parts, encoding=encoding)

    # ----------------------------------------------------------------- table
    def _table_row(self, builder: PartsBuilder, body: str) -> None:
        for kind, text in _split_table_tokens(body):
            if kind == "pipe":
                builder.raw(text)
                continue
            lead, core, trail = split_leading_trailing(text)
            builder.raw(lead)
            if core:
                scan_inline(builder, core)
            builder.raw(trail)


# --------------------------------------------------------------------------- tables
def _split_table_tokens(line: str) -> list[tuple[str, str]]:
    """Split a table row into ('cell', text) / ('pipe', '|') tokens.

    Escaped pipes and pipes inside inline-code spans stay inside the cell.
    """
    tokens: list[tuple[str, str]] = []
    buf: list[str] = []
    i = 0
    n = len(line)
    in_code = False
    code_delim = 0
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            buf.append(line[i : i + 2])
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            run = j - i
            if not in_code:
                in_code = True
                code_delim = run
            elif run == code_delim:
                in_code = False
                code_delim = 0
            buf.append(line[i:j])
            i = j
            continue
        if ch == "|" and not in_code:
            tokens.append(("cell", "".join(buf)))
            tokens.append(("pipe", "|"))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tokens.append(("cell", "".join(buf)))
    return tokens


def _is_table_separator(body: str) -> bool:
    if "|" not in body:
        return False
    cells = [text.strip() for kind, text in _split_table_tokens(body) if kind == "cell"]
    cells = [c for c in cells if c]
    if not cells:
        return False
    return all(_TABLE_SEP_CELL_RE.match(c) for c in cells)


# --------------------------------------------------------------------------- inline
def _emit_text_run(builder: PartsBuilder, text: str) -> None:
    lead, core, trail = split_leading_trailing(text)
    builder.raw(lead)
    if core:
        if is_human_text(core):
            builder.text(core, "text")
        else:
            builder.raw(core)
    builder.raw(trail)


def _find_closing_bracket(text: str, start: int) -> int | None:
    depth = 1
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _parse_link(text: str, open_idx: int) -> tuple[int, int, int] | None:
    """Parse ``[label](dest)`` or ``[label][ref]`` starting at ``open_idx``.

    Returns ``(label_start, label_end, after)`` where ``text[label_end:after]``
    is the closing ``](...)`` or ``][ref]`` text.
    """
    label_end = _find_closing_bracket(text, open_idx + 1)
    if label_end is None:
        return None
    j = label_end + 1
    if j < len(text) and text[j] == "(":
        depth = 1
        k = j + 1
        while k < len(text):
            ch = text[k]
            if ch == "\\":
                k += 2
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return open_idx + 1, label_end, k + 1
            k += 1
        return None
    if j < len(text) and text[j] == "[":
        end = text.find("]", j + 1)
        if end != -1:
            return open_idx + 1, label_end, end + 1
    return None


_TAG_RE = re.compile(r"<[^>\n]+>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);")
_URL_AT_RE = re.compile(r"(?:https?://|www\.)[^\s<>()]+", re.I)
_EMAIL_AT_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_FOOTNOTE_REF_RE = re.compile(r"\[\^[^\]]+\]")


def scan_inline(builder: PartsBuilder, text: str) -> None:
    """Tokenise one Markdown line/table cell into raw syntax + text units."""
    n = len(text)
    i = 0
    buf_start = 0

    def flush(end: int) -> None:
        nonlocal buf_start
        if end > buf_start:
            _emit_text_run(builder, text[buf_start:end])
        buf_start = end

    while i < n:
        ch = text[i]

        # Inline code span.
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            run = j - i
            k = j
            found = -1
            while k < n:
                if text[k] == "`":
                    m = k
                    while m < n and text[m] == "`":
                        m += 1
                    if m - k == run:
                        found = m
                        break
                    k = m
                else:
                    k += 1
            if found != -1:
                flush(i)
                builder.raw(text[i:found])
                i = found
                buf_start = i
                continue
            i = j
            continue

        # Backslash escape.
        if ch == "\\" and i + 1 < n:
            flush(i)
            builder.raw(text[i : i + 2])
            i += 2
            buf_start = i
            continue

        # HTML comment / tag / autolink.
        if text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            if end != -1:
                flush(i)
                builder.raw(text[i : end + 3])
                i = end + 3
                buf_start = i
                continue
        if ch == "<":
            m = _TAG_RE.match(text, i)
            if m:
                flush(i)
                builder.raw(m.group(0))
                i = m.end()
                buf_start = i
                continue

        # HTML entity.
        if ch == "&":
            m = _ENTITY_RE.match(text, i)
            if m:
                flush(i)
                builder.raw(m.group(0))
                i = m.end()
                buf_start = i
                continue

        # Footnote reference.
        if ch == "[":
            m = _FOOTNOTE_REF_RE.match(text, i)
            if m:
                flush(i)
                builder.raw(m.group(0))
                i = m.end()
                buf_start = i
                continue

        # Image.
        if ch == "!" and i + 1 < n and text[i + 1] == "[":
            parsed = _parse_link(text, i + 1)
            if parsed:
                label_start, label_end, after = parsed
                flush(i)
                builder.raw("![")
                scan_inline(builder, text[label_start:label_end])
                builder.raw(text[label_end:after])
                i = after
                buf_start = i
                continue

        # Link.
        if ch == "[":
            parsed = _parse_link(text, i)
            if parsed:
                label_start, label_end, after = parsed
                flush(i)
                builder.raw("[")
                scan_inline(builder, text[label_start:label_end])
                builder.raw(text[label_end:after])
                i = after
                buf_start = i
                continue

        # Emphasis / strong / strikethrough delimiters.
        if ch in "*_~":
            j = i
            while j < n and text[j] == ch:
                j += 1
            run = j - i
            intraword_underscore = (
                ch == "_" and i > 0 and text[i - 1].isalnum() and j < n and text[j].isalnum()
            )
            if run <= 3 and not intraword_underscore:
                flush(i)
                builder.raw(text[i:j])
                i = j
                buf_start = i
                continue
            i = j
            continue

        # Bare URL.
        if (
            text.startswith("http://", i)
            or text.startswith("https://", i)
            or text.startswith("www.", i)
        ):
            m = _URL_AT_RE.match(text, i)
            if m:
                token = m.group(0).rstrip(".,;:!?")
                flush(i)
                builder.raw(token)
                i += len(token)
                buf_start = i
                continue

        # Bare e-mail address.
        if ch.isalnum() or ch in "._%+-":
            boundary = i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "._%+-")
            if boundary:
                m = _EMAIL_AT_RE.match(text, i)
                if m:
                    flush(i)
                    builder.raw(m.group(0))
                    i = m.end()
                    buf_start = i
                    continue

        i += 1

    flush(n)
