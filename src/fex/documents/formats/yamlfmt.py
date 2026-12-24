"""YAML handler: keys and mapping order are preserved.

PyYAML's safe loader/dumper is used (no arbitrary object construction).  YAML
comments, anchors and exact quote/flow style are not preserved; structure,
keys, order and scalar values are.  This limitation is documented.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fex.core.errors import DocumentError, DocumentFormatError
from fex.documents.formats.base import FormatHandler
from fex.documents.formats.refs import make_string_unit, resolve_value
from fex.documents.model import Document
from fex.documents.util import atomic_write_bytes, pick_output_encoding, read_text


class YamlHandler(FormatHandler):
    format_name = "yaml"
    extensions = (".yaml", ".yml")
    label = "YAML"

    def load(self, path: Path) -> Document:
        text, encoding, has_bom = read_text(path)
        if not text.strip():
            raise DocumentError(f"YAML document is empty: {path}")
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise DocumentError("PyYAML is required to read YAML documents.") from exc
        try:
            docs = list(yaml.safe_load_all(text))
        except Exception as exc:
            raise DocumentFormatError(f"Invalid YAML in {path}: {exc}") from exc
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={"encoding": encoding, "has_bom": bool(has_bom)},
        )
        explicit_start = text.lstrip().startswith("---")
        built = [self._build(doc, document) for doc in docs]
        trailing_newline = text.endswith(("\n", "\r"))
        newline = "\r\n" if "\r\n" in text else "\n"
        document.template = {
            "kind": "yaml",
            "documents": built,
            "single": len(built) == 1,
            "explicit_start": explicit_start,
            "trailing_newline": trailing_newline,
            "newline": newline,
        }
        document.metadata.update(
            {"documents": len(built), "explicit_start": explicit_start}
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
        import yaml

        template = document.template
        docs = [resolve_value(doc, document) for doc in template["documents"]]
        common = {
            "sort_keys": False,
            "allow_unicode": True,
            "default_flow_style": False,
        }
        if template.get("single"):
            rendered = yaml.safe_dump(
                docs[0] if docs else None,
                explicit_start=bool(template.get("explicit_start")),
                **common,
            )
        else:
            rendered = yaml.safe_dump_all(
                docs, explicit_start=True, **common
            )
        newline = template.get("newline", "\n")
        if newline != "\n":
            rendered = rendered.replace("\n", newline)
        if not template.get("trailing_newline", True):
            if rendered.endswith(newline):
                rendered = rendered[: -len(newline)]
        encoding = pick_output_encoding(document.encoding, rendered or " ")
        atomic_write_bytes(output_path, rendered.encode(encoding))
