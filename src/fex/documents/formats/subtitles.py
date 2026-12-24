"""Subtitle handlers for SRT, WebVTT and ASS/SSA.

Timecodes, cue numbers, ASS style fields, override tags (``{\\i1}``),
line-break escapes (``\\N``), WebVTT cue identifiers/settings and NOTE/STYLE
blocks are all preserved verbatim.  Only cue text is turned into units.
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

_TAG_RE = re.compile(r"<[^>\n]*>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);")


def _emit_run(builder: PartsBuilder, text: str) -> None:
    lead, core, trail = split_leading_trailing(text)
    builder.raw(lead)
    if core:
        if is_human_text(core):
            builder.text(core, "subtitle")
        else:
            builder.raw(core)
    builder.raw(trail)


def _scan_tagged(builder: PartsBuilder, text: str, *, ass: bool) -> None:
    n = len(text)
    i = 0
    start = 0

    def flush(end: int) -> None:
        nonlocal start
        if end > start:
            _emit_run(builder, text[start:end])
        start = end

    while i < n:
        ch = text[i]
        if ass and ch == "{":
            end = text.find("}", i + 1)
            if end != -1:
                flush(i)
                builder.raw(text[i : end + 1])
                i = end + 1
                start = i
                continue
        if ass and ch == "\\" and i + 1 < n and text[i + 1] in "Nnh":
            flush(i)
            builder.raw(text[i : i + 2])
            i += 2
            start = i
            continue
        if ch == "<":
            m = _TAG_RE.match(text, i)
            if m:
                flush(i)
                builder.raw(m.group(0))
                i = m.end()
                start = i
                continue
        if ch == "&":
            m = _ENTITY_RE.match(text, i)
            if m:
                flush(i)
                builder.raw(m.group(0))
                i = m.end()
                start = i
                continue
        i += 1
    flush(n)


def _read_lines(path: Path) -> tuple[str, list[str], str]:
    text, encoding, _ = read_text(path)
    if not text.strip():
        raise DocumentError(f"Subtitle file is empty: {path}")
    return text, text.splitlines(keepends=True), encoding


class _SubtitleHandler(FormatHandler):
    # ---------------------------------------------------------------- render
    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        parts = document.template["parts"]
        encoding = (
            document.encoding
            if document_encoding_supports(document.encoding, document)
            else ("utf-8-sig" if document.encoding == "utf-8-sig" else "utf-8")
        )
        write_parts(output_path, document, parts, encoding=encoding)


# --------------------------------------------------------------------------- SRT
class SrtHandler(_SubtitleHandler):
    format_name = "srt"
    extensions = (".srt",)
    label = "SubRip subtitles"

    def load(self, path: Path) -> Document:
        text, lines, encoding = _read_lines(path)
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding},
        )
        builder = PartsBuilder(document)
        n = len(lines)
        i = 0
        cue_count = 0
        while i < n:
            raw = lines[i]
            body, ending = split_line_ending(raw)
            stripped = body.strip()
            if not stripped:
                builder.raw(raw)
                i += 1
                continue
            # Cue number followed by a timing line.
            if stripped.isdigit() and i + 1 < n and "-->" in lines[i + 1]:
                builder.raw(raw)
                builder.raw(lines[i + 1])
                i += 2
                cue_count += 1
                while i < n:
                    b2, e2 = split_line_ending(lines[i])
                    if not b2.strip():
                        break
                    _scan_tagged(builder, b2, ass=False)
                    builder.raw(e2)
                    i += 1
                continue
            # Lenient: timing line without a cue number.
            if "-->" in body:
                builder.raw(raw)
                i += 1
                cue_count += 1
                while i < n:
                    b2, e2 = split_line_ending(lines[i])
                    if not b2.strip():
                        break
                    _scan_tagged(builder, b2, ass=False)
                    builder.raw(e2)
                    i += 1
                continue
            builder.raw(raw)
            i += 1
        if cue_count == 0:
            raise DocumentError(f"Not a valid SRT file (no cues found): {path}")
        document.metadata["cues"] = cue_count
        document.template = {"kind": "srt", "parts": builder.parts}
        return document


# --------------------------------------------------------------------------- VTT
class VttHandler(_SubtitleHandler):
    format_name = "vtt"
    extensions = (".vtt",)
    label = "WebVTT subtitles"

    def load(self, path: Path) -> Document:
        text, lines, encoding = _read_lines(path)
        if not text.lstrip("\ufeff \t\r\n").startswith("WEBVTT"):
            raise DocumentError(f"Not a valid WebVTT file (missing WEBVTT header): {path}")
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding},
        )
        builder = PartsBuilder(document)
        n = len(lines)
        i = 0
        cue_count = 0
        # Header block (WEBVTT + optional metadata) is raw.
        while i < n:
            raw = lines[i]
            body, _ = split_line_ending(raw)
            if i > 0 and not body.strip():
                builder.raw(raw)
                i += 1
                break
            builder.raw(raw)
            i += 1
        while i < n:
            raw = lines[i]
            body, ending = split_line_ending(raw)
            stripped = body.strip()
            if not stripped:
                builder.raw(raw)
                i += 1
                continue
            upper = stripped.upper()
            if upper.startswith("NOTE") or upper.startswith("STYLE") or upper.startswith("REGION"):
                # Comment / style / region block: keep every line verbatim.
                while i < n:
                    builder.raw(lines[i])
                    b2, _ = split_line_ending(lines[i])
                    i += 1
                    if not b2.strip():
                        break
                continue
            # Optional cue identifier (next line is a timing line).
            if "-->" not in body and i + 1 < n and "-->" in lines[i + 1]:
                builder.raw(raw)
                builder.raw(lines[i + 1])
                i += 2
                cue_count += 1
                while i < n:
                    b2, e2 = split_line_ending(lines[i])
                    if not b2.strip():
                        break
                    _scan_tagged(builder, b2, ass=False)
                    builder.raw(e2)
                    i += 1
                continue
            if "-->" in body:
                builder.raw(raw)
                i += 1
                cue_count += 1
                while i < n:
                    b2, e2 = split_line_ending(lines[i])
                    if not b2.strip():
                        break
                    _scan_tagged(builder, b2, ass=False)
                    builder.raw(e2)
                    i += 1
                continue
            # Unknown block line: keep as-is.
            builder.raw(raw)
            i += 1
        if cue_count == 0:
            raise DocumentError(f"Not a valid WebVTT file (no cues found): {path}")
        document.metadata["cues"] = cue_count
        document.template = {"kind": "vtt", "parts": builder.parts}
        return document


# --------------------------------------------------------------------------- ASS
class AssHandler(_SubtitleHandler):
    format_name = "ass"
    extensions = (".ass", ".ssa")
    label = "Advanced SubStation Alpha"

    def load(self, path: Path) -> Document:
        text, lines, encoding = _read_lines(path)
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding},
        )
        builder = PartsBuilder(document)
        section = ""
        event_fields: list[str] = []
        dialogue_count = 0
        for raw in lines:
            body, ending = split_line_ending(raw)
            stripped = body.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                section = stripped.lower()
                builder.raw(raw)
                continue
            if section == "[events]":
                lower = body.lower()
                if lower.startswith("format:"):
                    payload = body.split(":", 1)[1]
                    event_fields = [f.strip().lower() for f in payload.split(",")]
                    builder.raw(raw)
                    continue
                if lower.startswith("dialogue:"):
                    prefix = body[: body.index(":") + 1]
                    payload = body[body.index(":") + 1 :]
                    # Preserve the usual "Dialogue: " spacing.
                    lead = payload[: len(payload) - len(payload.lstrip(" "))]
                    payload = payload.lstrip(" ")
                    field_count = len(event_fields) if event_fields else 10
                    pieces = payload.split(",", field_count - 1)
                    text_idx = field_count - 1
                    builder.raw(prefix + lead)
                    for idx, piece in enumerate(pieces):
                        if idx:
                            builder.raw(",")
                        if idx == text_idx:
                            _scan_tagged(builder, piece, ass=True)
                        else:
                            builder.raw(piece)
                    builder.raw(ending)
                    dialogue_count += 1
                    continue
                # Comment: and other event lines are kept verbatim.
                builder.raw(raw)
                continue
            builder.raw(raw)
        if dialogue_count == 0:
            # Some minimal scripts omit the Format line; still accept Dialogue lines.
            raise DocumentError(f"Not a valid ASS/SSA file (no Dialogue lines found): {path}")
        document.metadata["dialogues"] = dialogue_count
        document.template = {"kind": "ass", "parts": builder.parts}
        return document
