"""Document translation for Fex Translator.

Public surface::

    from fex.documents import (
        SUPPORTED_EXTENSIONS, load_document, translate_document,
        Document, DocumentUnit, DocumentJobResult,
    )

Supported formats: TXT, Markdown, EPUB, DOCX, PDF (text layer), SRT, VTT,
ASS, JSON, CSV, PO, XML, YAML.  See ``docs/DOCUMENTS.md``.
"""

from __future__ import annotations

from fex.documents.api import (
    SUPPORTED_EXTENSIONS,
    SUPPORTED_FORMATS,
    Document,
    DocumentJobResult,
    DocumentUnit,
    job_id_for,
    load_document,
    translate_document,
)
from fex.documents.formats import FORMAT_LABELS, canonical_format, get_handler

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "SUPPORTED_FORMATS",
    "FORMAT_LABELS",
    "Document",
    "DocumentUnit",
    "DocumentJobResult",
    "load_document",
    "translate_document",
    "canonical_format",
    "get_handler",
    "job_id_for",
]
