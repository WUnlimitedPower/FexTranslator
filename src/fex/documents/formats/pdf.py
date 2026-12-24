"""PDF import (text layer) and reflowed RTL PDF export.

Import uses pypdf and reads the *extractable text layer* only.  Scanned /
image-only PDFs are rejected with a clear error.  Export builds a fresh,
reflowed RTL document with reportlab + Vazirmatn + arabic-reshaper +
python-bidi, keeping source page order with page breaks between non-empty
pages.  Original fonts, images, columns and coordinates are not reproduced:
this is a text reflow, not a layout-preserving overlay.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fex.core.errors import DocumentError, DocumentFormatError
from fex.core.paths import resource_dir
from fex.documents.formats.base import FormatHandler, add_unit
from fex.documents.model import Document
from fex.documents.textutil import has_latin_letters, is_human_text
from fex.pipeline.segmenter import split_sentences_with_seps

_PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")
_MAX_UNIT_CHARS = 1800


class PdfHandler(FormatHandler):
    format_name = "pdf"
    extensions = (".pdf",)
    label = "PDF (text layer)"

    # ------------------------------------------------------------------ load
    def load(self, path: Path) -> Document:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise DocumentError("pypdf is required to read PDF documents.") from exc
        try:
            reader = PdfReader(str(path))
        except Exception as exc:
            raise DocumentFormatError(f"Invalid or unreadable PDF {path}: {exc}") from exc
        if getattr(reader, "is_encrypted", False):
            try:
                decrypted = reader.decrypt("")
            except Exception:
                decrypted = 0
            if not decrypted:
                raise DocumentFormatError(
                    f"PDF is encrypted and cannot be read without a password: {path}"
                )
        try:
            pages = list(reader.pages)
        except Exception as exc:
            raise DocumentFormatError(f"PDF has no readable pages: {exc}") from exc
        if not pages:
            raise DocumentError(f"PDF has no pages: {path}")

        document = Document(
            path=str(path),
            format=self.format_name,
            encoding="utf-8",
            metadata={"pages": len(pages), "source": "extractable-text-layer"},
        )
        built_pages: list[dict[str, Any]] = []
        pages_with_text = 0
        for page_index, page in enumerate(pages):
            try:
                text = page.extract_text() or ""
            except Exception as exc:
                text = ""
                document.warnings.append(
                    f"Could not extract text from PDF page {page_index + 1}: {exc}"
                )
            text = text.replace("\x00", "")
            blocks = _page_blocks(text)
            page_blocks: list[list[int]] = []
            for block in blocks:
                unit_indexes: list[int] = []
                for sentence in _split_for_units(block):
                    if not sentence.strip() or not has_latin_letters(sentence):
                        continue
                    unit = add_unit(
                        document,
                        sentence,
                        "pdf",
                        translatable=is_human_text(sentence, None),
                        meta={"page": page_index + 1},
                    )
                    unit_indexes.append(unit.index)
                if unit_indexes:
                    page_blocks.append(unit_indexes)
            if page_blocks:
                pages_with_text += 1
            built_pages.append({"index": page_index + 1, "blocks": page_blocks})

        if not document.units:
            raise DocumentError(
                "PDF has no extractable text layer; scanned/image-only PDFs are not supported."
            )
        document.metadata["pages_with_text"] = pages_with_text
        document.template = {
            "kind": "pdf",
            "pages": built_pages,
            "unit_count": len(document.units),
        }
        return document

    # --------------------------------------------------------------- render
    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        try:
            from reportlab.lib.enums import TA_RIGHT
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer
            from xml.sax.saxutils import escape
        except ImportError as exc:  # pragma: no cover - dependencies are declared
            raise DocumentError("reportlab is required to export PDF documents.") from exc
        try:
            from arabic_reshaper import reshape
            from bidi.algorithm import get_display
        except ImportError as exc:  # pragma: no cover
            raise DocumentError(
                "arabic-reshaper and python-bidi are required to export RTL PDFs."
            ) from exc

        font_path = _font_path()
        if font_path is None:
            raise DocumentError(
                "Vazirmatn font was not found in resources/fonts; cannot export Persian PDF."
            )
        font_name = "FexVazirmatn"
        if font_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
        style = ParagraphStyle(
            name="FexRTL",
            fontName=font_name,
            fontSize=11,
            leading=18,
            alignment=TA_RIGHT,
            spaceAfter=6,
        )
        template = document.template

        def shape(text: str) -> str:
            try:
                reshaped = reshape(text)
            except Exception:
                reshaped = text
            base_dir = "R" if _PERSIAN_RE.search(reshaped) else "L"
            try:
                return str(get_display(reshaped, base_dir=base_dir))
            except TypeError:  # older python-bidi without base_dir
                return str(get_display(reshaped))

        page_texts: list[list[str]] = []
        for page in template["pages"]:
            paragraphs: list[str] = []
            for block in page["blocks"]:
                parts = [
                    document.units[index].text.strip()
                    for index in block
                    if 0 <= index < len(document.units)
                ]
                paragraph = " ".join(part for part in parts if part)
                if paragraph:
                    paragraphs.append(paragraph)
            page_texts.append(paragraphs)

        story: list[Any] = []
        non_empty_pages = [paragraphs for paragraphs in page_texts if paragraphs]
        for page_number, paragraphs in enumerate(non_empty_pages):
            for paragraph in paragraphs:
                story.append(Paragraph(escape(shape(paragraph)), style))
            if page_number < len(non_empty_pages) - 1:
                story.append(PageBreak())
        if not story:
            story = [Spacer(1, 12)]
        output_path = Path(output_path)
        try:
            pdf = SimpleDocTemplate(
                str(output_path),
                pagesize=A4,
                leftMargin=50,
                rightMargin=50,
                topMargin=50,
                bottomMargin=50,
                title="Fex Translator",
                author="Fex Translator",
            )
            pdf.build(story)
        except Exception as exc:
            raise DocumentError(f"Could not write PDF {output_path}: {exc}") from exc


def _font_path() -> Path | None:
    candidates = [
        resource_dir() / "fonts" / "Vazirmatn-Regular.ttf",
        Path(__file__).resolve().parents[4] / "resources" / "fonts" / "Vazirmatn-Regular.ttf",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _page_blocks(text: str) -> list[str]:
    if not text.strip():
        return []
    # Blank lines separate paragraphs.  Without blank lines a page is one block.
    raw_blocks = re.split(r"\n[ \t]*\n+", text.replace("\r\n", "\n").replace("\r", "\n"))
    blocks: list[str] = []
    for block in raw_blocks:
        lines = [line.strip() for line in block.split("\n")]
        joined = " ".join(line for line in lines if line)
        joined = re.sub(r"[ \t]+", " ", joined).strip()
        if joined:
            blocks.append(joined)
    return blocks


def _split_for_units(block: str) -> list[str]:
    if len(block) <= _MAX_UNIT_CHARS:
        return [block]
    out: list[str] = []
    for sentence, _ in split_sentences_with_seps(block):
        if not sentence:
            continue
        if len(sentence) <= _MAX_UNIT_CHARS:
            out.append(sentence)
            continue
        remaining = sentence
        while len(remaining) > _MAX_UNIT_CHARS:
            window = remaining[:_MAX_UNIT_CHARS]
            cut = window.rfind(" ")
            if cut <= 0:
                cut = _MAX_UNIT_CHARS
            out.append(remaining[:cut].strip())
            remaining = remaining[cut:].strip()
        if remaining:
            out.append(remaining)
    return out or [block]
