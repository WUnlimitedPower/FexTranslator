"""EPUB handler preserving spine, TOC, metadata, CSS and inline tags.

Only visible text in spine HTML documents is turned into units.  Navigation
documents (EPUB3 nav / EPUB2 NCX), the OPF metadata, stylesheets, scripts,
images and fonts are left untouched, so reading order, TOC targets/labels,
book metadata and visual styling survive translation.
"""

from __future__ import annotations

import re
from pathlib import Path

from fex.core.errors import DocumentError, DocumentFormatError
from fex.documents.formats.base import FormatHandler
from fex.documents.formats.refs import UnitRef, make_string_unit
from fex.documents.model import Document

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None  # type: ignore[assignment]

_SKIP_TAGS = {
    "head", "script", "style", "code", "pre", "svg", "math", "url", "uri",
}
_TRANSLATABLE_ATTRIBUTES = {
    "alt", "title", "summary", "description", "label", "tooltip",
    "placeholder", "caption", "subtitle", "aria-label", "aria-description",
}
_SENTINEL_RE = re.compile("\ue000FEX(\\d+)\ue001")
_SENTINEL_CHAR = "\ue000"


def _local_name(name: object) -> str:
    if not isinstance(name, str):
        return ""
    return name.rsplit("}", 1)[-1].lower()


def _sentinel(index: int) -> str:
    return f"\ue000FEX{index}\ue001"


class EpubHandler(FormatHandler):
    format_name = "epub"
    extensions = (".epub",)
    label = "EPUB"

    def load(self, path: Path) -> Document:
        if etree is None:  # pragma: no cover
            raise DocumentError("lxml is required to read EPUB documents.")
        try:
            import ebooklib
            from ebooklib import epub
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise DocumentError("ebooklib is required to read EPUB documents.") from exc
        try:
            book = epub.read_epub(str(path))
        except Exception as exc:
            raise DocumentFormatError(f"Invalid or unreadable EPUB {path}: {exc}") from exc

        document = Document(
            path=str(path),
            format=self.format_name,
            encoding="utf-8",
            metadata=self._metadata(book),
        )
        entries: list[dict] = []
        for item in book.get_items():
            try:
                item_type = item.get_type()
                name = (item.get_name() or "").lower()
            except Exception:
                continue
            if item_type != ebooklib.ITEM_DOCUMENT:
                continue
            try:
                if item_type == ebooklib.ITEM_NAVIGATION:
                    continue
                if isinstance(item, (epub.EpubNav, epub.EpubNcx)):
                    continue
            except Exception:
                pass
            stem = Path(name).stem.lower()
            if name.endswith(".ncx") or stem in {"nav", "toc"}:
                # Navigation documents carry the TOC labels; keep them verbatim
                # so TOC targets and labels stay consistent with the OPF/NCX.
                continue
            content = item.get_content()
            if not content:
                continue
            if isinstance(content, str):
                content = content.encode("utf-8")
            had_declaration = content.lstrip().startswith(b"<?xml")
            parser = etree.XMLParser(
                recover=True,
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                remove_comments=False,
                remove_pis=False,
                strip_cdata=True,
                huge_tree=True,
            )
            try:
                root = etree.fromstring(content, parser)
            except (etree.XMLSyntaxError, ValueError) as exc:
                document.warnings.append(f"Skipped unreadable EPUB item {name}: {exc}")
                continue
            if root is None:
                document.warnings.append(f"Skipped empty EPUB item {name}")
                continue
            self._collect(root, document)
            entries.append(
                {
                    "item": item,
                    "tree": root,
                    "had_declaration": had_declaration,
                    "name": name,
                }
            )
        if not entries:
            raise DocumentFormatError(f"EPUB has no readable HTML documents: {path}")
        document.template = {
            "kind": "epub",
            "book": book,
            "entries": entries,
            "ebooklib": ebooklib,
            "epub": epub,
        }
        return document

    def _metadata(self, book: object) -> dict:
        def first(kind: str, name: str) -> str:
            try:
                values = book.get_metadata(kind, name) or []
            except Exception:
                return ""
            if not values:
                return ""
            value = values[0]
            if isinstance(value, (tuple, list)):
                return str(value[0]) if value else ""
            return str(value)

        return {
            "title": first("DC", "title"),
            "creator": first("DC", "creator"),
            "language": first("DC", "language"),
            "identifier": first("DC", "identifier"),
            "spine_count": len(getattr(book, "spine", []) or []),
            "toc_count": len(getattr(book, "toc", []) or []),
            "item_count": len(list(book.get_items())),
        }

    # -------------------------------------------------------------- collect
    def _collect(self, element: object, document: Document) -> None:
        if not isinstance(element.tag, str):
            return
        local = _local_name(element.tag)
        if local in _SKIP_TAGS:
            return
        for name, value in list(element.attrib.items()):
            attr_local = _local_name(name)
            if attr_local not in _TRANSLATABLE_ATTRIBUTES:
                continue
            ref = make_string_unit(document, value, attr_local, kind="attribute")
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
                    ref = make_string_unit(document, child.tail, None, kind="tail")
                    if isinstance(ref, UnitRef):
                        child.tail = _sentinel(ref.index)

    # --------------------------------------------------------------- render
    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        template = document.template
        for entry in template["entries"]:
            tree = entry["tree"]
            self._resolve(tree, document)
            try:
                data = etree.tostring(
                    tree,
                    encoding="utf-8",
                    xml_declaration=bool(entry.get("had_declaration")),
                    method="xml",
                    pretty_print=False,
                )
            except Exception as exc:
                raise DocumentError(
                    f"Could not serialise EPUB item {entry.get('name', '')}: {exc}"
                ) from exc
            entry["item"].set_content(data)
        try:
            template["epub"].write_epub(str(output_path), template["book"])
        except Exception as exc:
            raise DocumentError(f"Could not write EPUB {output_path}: {exc}") from exc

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
