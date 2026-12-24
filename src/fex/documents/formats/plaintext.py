"""Plain-text (.txt) handler with exact whitespace/newline preservation."""

from __future__ import annotations

from pathlib import Path

from fex.core.errors import DocumentError
from fex.documents.formats.base import FormatHandler, PartsBuilder
from fex.documents.model import Document
from fex.documents.util import (
    detect_text_encoding,
    document_encoding_supports,
    split_leading_trailing,
    split_line_ending,
    write_parts,
)


class TxtHandler(FormatHandler):
    format_name = "txt"
    extensions = (".txt",)
    label = "Plain text"

    def load(self, path: Path) -> Document:
        encoding, has_bom = detect_text_encoding(path)
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding, "has_bom": bool(has_bom)},
        )
        builder = PartsBuilder(document)
        has_content = False
        # Stream line by line: a long book never needs a second full copy.
        with open(path, "r", encoding=encoding, newline="") as handle:
            for line in handle:
                body, ending = split_line_ending(line)
                if body.strip():
                    has_content = True
                    prefix, core, suffix = split_leading_trailing(body)
                    builder.raw(prefix)
                    builder.text(core, "line")
                    builder.raw(suffix)
                else:
                    builder.raw(body)
                builder.raw(ending)
        if not has_content:
            raise DocumentError(f"Text document is empty: {path}")
        document.template = {"kind": "txt", "parts": builder.parts}
        return document

    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        parts = document.template["parts"]
        # Persian output cannot be encoded in every legacy source encoding.
        encoding = (
            document.encoding
            if document_encoding_supports(document.encoding, document)
            else "utf-8"
        )
        write_parts(output_path, document, parts, encoding=encoding)
