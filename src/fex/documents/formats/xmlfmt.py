"""XML handler preserving element order, tags, attributes and namespaces.

Only element text/tail and a whitelist of human-facing attributes are turned
into units.  Object keys (tag names), IDs, URLs and code-like values are never
translated.  ``<code>``, ``<pre>``, ``<script>``, ``<style>``, ``<svg>`` and
``<math>`` subtrees are left byte-for-byte untouched.

External entities and DTD network access are disabled.  XML comments, CDATA
boundaries and exact insignificant whitespace inside tags are normalised by
lxml; comments and processing instructions are preserved.
"""

from __future__ import annotations

import re
from pathlib import Path

from fex.core.errors import DocumentFormatError
from fex.documents.formats.base import FormatHandler
from fex.documents.formats.refs import UnitRef, make_string_unit
from fex.documents.model import Document
from fex.documents.util import atomic_write_bytes, document_encoding_supports

try:  # lxml is a declared dependency; keep a clear error if it is missing.
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None  # type: ignore[assignment]

_SKIP_TAGS = {
    "code", "pre", "script", "style", "svg", "math", "url", "uri",
    "id", "guid", "uuid", "sku", "isbn",
}
_TRANSLATABLE_ATTRIBUTES = {
    "title", "alt", "summary", "description", "label", "tooltip",
    "placeholder", "caption", "subtitle", "heading", "text", "message",
    "aria-label", "aria-description", "prompt", "hint", "help",
}
_SENTINEL_RE = re.compile("\ue000FEX(\\d+)\ue001")
_SENTINEL_CHAR = "\ue000"
_DECL_ENCODING_RE = re.compile(rb"""encoding\s*=\s*["']([^"']+)["']""", re.I)


def _local_name(name: object) -> str:
    if not isinstance(name, str):
        return ""
    return name.rsplit("}", 1)[-1].lower()


def _sentinel(index: int) -> str:
    return f"\ue000FEX{index}\ue001"


class XmlHandler(FormatHandler):
    format_name = "xml"
    extensions = (".xml",)
    label = "XML"

    def load(self, path: Path) -> Document:
        if etree is None:  # pragma: no cover
            raise DocumentFormatError("lxml is required to read XML documents.")
        raw = Path(path).read_bytes()
        parser = etree.XMLParser(
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
            remove_comments=False,
            remove_pis=False,
            strip_cdata=True,
            recover=False,
            huge_tree=True,
        )
        try:
            tree = etree.parse(str(path), parser)
        except (etree.XMLSyntaxError, OSError, ValueError) as exc:
            raise DocumentFormatError(f"Invalid XML in {path}: {exc}") from exc
        root = tree.getroot()
        if root is None:
            raise DocumentFormatError(f"XML document has no root element: {path}")
        had_declaration = raw.lstrip().startswith(b"<?xml")
        declared_encoding = None
        match = _DECL_ENCODING_RE.search(raw[:512])
        if match:
            try:
                declared_encoding = match.group(1).decode("ascii")
            except UnicodeDecodeError:
                declared_encoding = None
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=declared_encoding or "utf-8",
            metadata={
                "root": _local_name(root.tag),
                "declaration": had_declaration,
                "encoding": declared_encoding or "",
            },
        )
        self._collect(root, document)
        document.template = {
            "kind": "xml",
            "tree": tree,
            "had_declaration": had_declaration,
            "declared_encoding": declared_encoding,
            "doctype": getattr(tree.docinfo, "doctype", "") or None,
            "trailing_newline": raw.endswith((b"\n", b"\r")),
            "newline": b"\r\n" if b"\r\n" in raw else b"\n",
        }
        return document

    # -------------------------------------------------------------- collect
    def _collect(self, element: object, document: Document) -> None:
        if not isinstance(element.tag, str):  # comments / PIs
            return
        local = _local_name(element.tag)
        if local in _SKIP_TAGS:
            return
        for name, value in list(element.attrib.items()):
            attr_local = _local_name(name)
            if attr_local not in _TRANSLATABLE_ATTRIBUTES:
                continue
            ref = make_string_unit(
                document, value, attr_local, kind="attribute"
            )
            if isinstance(ref, UnitRef):
                element.set(name, _sentinel(ref.index))
        if element.text and element.text.strip():
            ref = make_string_unit(document, element.text, local, kind="text")
            if isinstance(ref, UnitRef):
                element.text = _sentinel(ref.index)
        for child in list(element):
            if isinstance(child.tag, str):
                self._collect(child, document)
                if child.tail and child.tail.strip():
                    ref = make_string_unit(
                        document, child.tail, None, kind="tail"
                    )
                    if isinstance(ref, UnitRef):
                        child.tail = _sentinel(ref.index)

    # --------------------------------------------------------------- render
    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        if etree is None:  # pragma: no cover
            raise DocumentFormatError("lxml is required to write XML documents.")
        template = document.template
        tree = template["tree"]
        self._resolve(tree.getroot(), document)
        encoding = template.get("declared_encoding") or "UTF-8"
        if not document_encoding_supports(encoding, document):
            encoding = "UTF-8"
        data = etree.tostring(
            tree,
            xml_declaration=bool(template.get("had_declaration")),
            encoding=encoding,
            doctype=template.get("doctype") or None,
            pretty_print=False,
        )
        if template.get("trailing_newline") and not data.endswith(b"\n"):
            data += template.get("newline", b"\n")
        atomic_write_bytes(output_path, data)

    def _resolve(self, element: object, document: Document) -> None:
        if not isinstance(element.tag, str):
            return
        if _local_name(element.tag) in _SKIP_TAGS:
            return
        for name, value in list(element.attrib.items()):
            if _SENTINEL_CHAR in value:
                element.set(name, self._resolve_text(value, document))
        if element.text and _SENTINEL_CHAR in element.text:
            element.text = self._resolve_text(element.text, document)
        for child in list(element):
            if isinstance(child.tag, str):
                self._resolve(child, document)
                if child.tail and _SENTINEL_CHAR in child.tail:
                    child.tail = self._resolve_text(child.tail, document)

    @staticmethod
    def _resolve_text(text: str, document: Document) -> str:
        def replace(match: re.Match[str]) -> str:
            index = int(match.group(1))
            if 0 <= index < len(document.units):
                return document.units[index].text
            return ""

        return _SENTINEL_RE.sub(replace, text)
