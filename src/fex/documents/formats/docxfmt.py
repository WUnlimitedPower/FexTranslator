"""DOCX handler preserving paragraphs, headings, tables, images and styles.

Text is translated at paragraph granularity.  The translation is written into
the paragraph's first text-bearing run and the remaining *text* runs are
emptied; runs containing drawings are left in place.  Consequently paragraph
styles, headings, numbering, tables and inline images survive, but per-run
bold/italic/colour differences inside a translated paragraph are not
preserved.  Paragraphs containing hyperlinks are kept verbatim so links are
never broken (documented limitation).
"""

from __future__ import annotations

from pathlib import Path

from fex.core.errors import DocumentError, DocumentFormatError
from fex.documents.formats.base import FormatHandler, add_unit
from fex.documents.model import Document
from fex.documents.textutil import has_latin_letters, is_human_text


class DocxHandler(FormatHandler):
    format_name = "docx"
    extensions = (".docx",)
    label = "Word document"

    def load(self, path: Path) -> Document:
        try:
            from docx import Document as DocxDocument
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise DocumentError("python-docx is required to read DOCX documents.") from exc
        try:
            doc = DocxDocument(str(path))
        except Exception as exc:
            raise DocumentFormatError(f"Invalid or unreadable DOCX {path}: {exc}") from exc

        document = Document(
            path=str(path),
            format=self.format_name,
            encoding="utf-8",
            metadata={
                "paragraphs": len(doc.paragraphs),
                "tables": len(doc.tables),
                "sections": len(doc.sections),
                "inline_shapes": len(doc.inline_shapes),
            },
        )
        targets: list[object] = []
        seen: set = set()
        skipped_links = 0

        def add_paragraph(paragraph: object, part: str) -> None:
            nonlocal skipped_links
            element = getattr(paragraph, "_p", paragraph)
            try:
                if element in seen:
                    return
                seen.add(element)
            except TypeError:
                pass
            text = paragraph.text
            if not text.strip() or not has_latin_letters(text):
                return
            try:
                has_link = bool(paragraph._p.xpath("./w:hyperlink"))
            except Exception:
                has_link = False
            if has_link:
                skipped_links += 1
                return
            if not is_human_text(text, None):
                return
            style_name = ""
            try:
                style_name = (paragraph.style.name or "").lower()
            except Exception:
                style_name = ""
            kind = "heading" if "heading" in style_name or "title" in style_name else "paragraph"
            unit = add_unit(document, text, kind, meta={"part": part})
            targets.append(paragraph)
            assert unit.index == len(targets) - 1

        for paragraph in doc.paragraphs:
            add_paragraph(paragraph, "body")

        def walk_tables(tables: object, part: str = "table") -> None:
            for table in tables:
                try:
                    rows = list(table.rows)
                except Exception:
                    continue
                for row in rows:
                    try:
                        cells = list(row.cells)
                    except Exception:
                        continue
                    for cell in cells:
                        for paragraph in cell.paragraphs:
                            add_paragraph(paragraph, part)
                        walk_tables(cell.tables, part)

        walk_tables(doc.tables)

        for section in doc.sections:
            for part_name, reference_tag in (
                ("header", "w:headerReference"),
                ("footer", "w:footerReference"),
            ):
                # Accessing .header/.footer creates an empty part when none
                # existed; only touch containers that are actually present.
                try:
                    if not section._sectPr.xpath(f".//{reference_tag}"):
                        continue
                except Exception:
                    continue
                try:
                    container = getattr(section, part_name)
                    for paragraph in container.paragraphs:
                        add_paragraph(paragraph, part_name)
                except Exception:
                    continue

        if skipped_links:
            document.warnings.append(
                f"{skipped_links} paragraph(s) containing hyperlinks were preserved untranslated."
            )
        document.template = {
            "kind": "docx",
            "document": doc,
            "targets": targets,
        }
        return document

    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        template = document.template
        targets = template["targets"]
        for unit in document.units:
            if unit.status != "translated":
                # Leave untranslated paragraphs byte-for-byte untouched.
                continue
            if not (0 <= unit.index < len(targets)):
                continue
            paragraph = targets[unit.index]
            translation = unit.translated
            text_runs = []
            for run in paragraph.runs:
                try:
                    if not run.text:
                        continue
                    has_drawing = bool(
                        run._r.xpath(".//w:drawing | .//w:pict | .//w:object")
                    )
                except Exception:
                    has_drawing = False
                if has_drawing:
                    continue
                text_runs.append(run)
            if text_runs:
                text_runs[0].text = translation
                for run in text_runs[1:]:
                    run.text = ""
            else:
                # Should be rare (e.g. text stored in an unsupported container).
                paragraph.add_run(translation)
        try:
            template["document"].save(str(output_path))
        except Exception as exc:
            raise DocumentError(f"Could not write DOCX {output_path}: {exc}") from exc
