"""Gettext PO handler preserving comments, flags, references and plurals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fex.core.errors import DocumentError, DocumentFormatError
from fex.documents.formats.base import FormatHandler, add_unit
from fex.documents.model import Document
from fex.documents.textutil import has_latin_letters, is_human_text
from fex.documents.util import read_text


class PoHandler(FormatHandler):
    format_name = "po"
    extensions = (".po", ".pot")
    label = "Gettext PO"

    def load(self, path: Path) -> Document:
        text, detected_encoding, has_bom = read_text(path)
        if not text.strip():
            raise DocumentError(f"PO document is empty: {path}")
        try:
            import polib
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise DocumentError("polib is required to read PO documents.") from exc
        try:
            po = polib.pofile(str(path))
        except Exception as exc:
            raise DocumentFormatError(f"Invalid PO file {path}: {exc}") from exc
        encoding = getattr(po, "encoding", "") or detected_encoding or "utf-8"
        entries = list(po)
        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={
                "encoding": encoding,
                "has_bom": bool(has_bom),
                "entries": len(entries),
                "language": (getattr(po, "metadata", {}) or {}).get("Language", ""),
            },
        )
        originals: dict[tuple[int, str], str] = {}
        fuzzy_seen = False
        for entry_index, entry in enumerate(entries):
            msgid = getattr(entry, "msgid", "") or ""
            if not msgid:
                continue  # header entry
            if getattr(entry, "obsolete", False):
                continue
            if getattr(entry, "fuzzy", False):
                fuzzy_seen = True
                continue
            if getattr(entry, "msgid_plural", ""):
                forms = entry.msgstr_plural
                if not isinstance(forms, dict) or not forms:
                    forms = {0: "", 1: ""}
                    entry.msgstr_plural = forms
                for form in list(forms.keys()):
                    source = msgid if str(form) == "0" else entry.msgid_plural
                    original = forms.get(form, "") or ""
                    originals[(entry_index, form)] = original
                    meta = {"entry": entry_index, "field": "plural", "form": form}
                    if original.strip():
                        # Keep an existing human translation; record it as
                        # skipped so the job can report it without touching it.
                        if source.strip():
                            add_unit(
                                document, source, "po", translatable=False, meta=meta
                            )
                        continue
                    self._add_po_unit(document, source, meta)
                continue
            original = entry.msgstr or ""
            originals[(entry_index, "msgstr")] = original
            meta = {"entry": entry_index, "field": "msgstr"}
            if original.strip():
                # Preserve existing translations (and the file's prior work).
                add_unit(document, msgid, "po", translatable=False, meta=meta)
                continue
            self._add_po_unit(document, msgid, meta)
        if fuzzy_seen:
            document.warnings.append(
                "Fuzzy PO entries were preserved untranslated; review them manually."
            )
        document.template = {
            "kind": "po",
            "po": po,
            "entries": entries,
            "originals": originals,
            "newline": "\r\n" if "\r\n" in text else "\n",
            "wrapwidth": getattr(po, "wrapwidth", 78),
        }
        return document

    def _add_po_unit(self, document: Document, source: str, meta: dict[str, Any]) -> None:
        if not source.strip() or not has_latin_letters(source):
            return
        if not is_human_text(source, None):
            # URLs/identifiers are reported as skipped and left untouched.
            add_unit(document, source, "po", translatable=False, meta=meta)
            return
        add_unit(document, source, "po", translatable=True, meta=meta)

    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        template = document.template
        entries = template["entries"]
        originals = template.get("originals", {})
        for unit in document.units:
            if not unit.translatable:
                continue
            entry_index = int(unit.meta.get("entry", -1))
            if not (0 <= entry_index < len(entries)):
                continue
            entry = entries[entry_index]
            form = unit.meta.get("form", "msgstr")
            original = originals.get(
                (entry_index, form)
                if unit.meta.get("field") == "plural"
                else (entry_index, "msgstr"),
                "",
            )
            if unit.status == "translated":
                text = unit.translated
            elif original:
                text = original
            else:
                text = unit.source
            if unit.meta.get("field") == "plural":
                if not isinstance(entry.msgstr_plural, dict):
                    entry.msgstr_plural = {}
                entry.msgstr_plural[form] = text
            else:
                entry.msgstr = text
        po = template["po"]
        try:
            po.wrapwidth = int(template.get("wrapwidth", 78) or 0)
        except (TypeError, ValueError):
            po.wrapwidth = 78
        po.save(str(output_path), newline=template.get("newline"))
