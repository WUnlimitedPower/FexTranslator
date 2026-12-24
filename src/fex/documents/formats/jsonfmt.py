"""JSON handler: keys, order and formatting style are preserved."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fex.core.errors import DocumentFormatError
from fex.documents.formats.base import FormatHandler
from fex.documents.formats.refs import make_string_unit, resolve_value
from fex.documents.model import Document
from fex.documents.util import (
    atomic_write_bytes,
    pick_output_encoding,
    read_text,
)


class JsonHandler(FormatHandler):
    format_name = "json"
    extensions = (".json",)
    label = "JSON"

    def load(self, path: Path) -> Document:
        text, encoding, has_bom = read_text(path)
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise DocumentFormatError(f"Invalid JSON in {path}: {exc}") from exc
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding, "has_bom": bool(has_bom)},
        )
        document.template = {
            "kind": "json",
            "data": self._build(parsed, document),
            "indent": _detect_indent(text),
            "ensure_ascii": _detect_ensure_ascii(text),
            "trailing_newline": text.endswith(("\n", "\r")),
            "newline": "\r\n" if "\r\n" in text else "\n",
        }
        document.metadata.update(
            {
                "indent": document.template["indent"],
                "ensure_ascii": document.template["ensure_ascii"],
            }
        )
        return document

    def _build(self, value: Any, document: Document, key: object = None) -> Any:
        if isinstance(value, dict):
            return {k: self._build(v, document, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self._build(v, document, key) for v in value]
        if isinstance(value, str):
            return make_string_unit(document, value, key)
        return value

    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        template = document.template
        data = resolve_value(template["data"], document)
        indent = template.get("indent")
        ensure_ascii = bool(template.get("ensure_ascii"))
        separators = None
        if indent is None and not ensure_ascii:
            separators = (",", ":")
        rendered = json.dumps(
            data,
            ensure_ascii=ensure_ascii,
            indent=indent,
            separators=separators,
            sort_keys=False,
        )
        newline = template.get("newline", "\n")
        if newline != "\n":
            rendered = rendered.replace("\n", newline)
        if template.get("trailing_newline"):
            rendered += newline
        encoding = pick_output_encoding(document.encoding, rendered or " ")
        atomic_write_bytes(output_path, rendered.encode(encoding))


def _detect_indent(text: str) -> int | None:
    if "\n" not in text:
        return None
    match = re.search(r"\n([ \t]+)\S", text)
    if not match:
        return None
    run = match.group(1)
    if "\t" in run:
        return len(run)  # json.dumps only accepts int; one tab -> 1 space indent
    return len(run)


def _detect_ensure_ascii(text: str) -> bool:
    non_ascii = any(ord(ch) > 127 for ch in text)
    unicode_escapes = bool(re.search(r"\\u[0-9a-fA-F]{4}", text))
    return unicode_escapes and not non_ascii
