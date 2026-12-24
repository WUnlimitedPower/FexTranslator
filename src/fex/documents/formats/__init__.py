"""Format handler registry for :mod:`fex.documents`.

Handlers are imported lazily so importing ``fex.documents`` stays cheap and
does not require optional heavy libraries until a matching file is opened.
"""

from __future__ import annotations

from pathlib import Path
from fex.core.errors import DocumentFormatError
from fex.documents.formats.base import FormatHandler

SUPPORTED_FORMATS: tuple[str, ...] = (
    "txt", "md", "epub", "docx", "pdf", "srt", "vtt", "ass",
    "json", "csv", "po", "xml", "yaml",
)


class _ExtensionTuple(tuple):
    """Tuple of dotted extensions that also accepts undotted membership tests."""

    def __contains__(self, item: object) -> bool:  # type: ignore[override]
        if isinstance(item, str):
            key = item.strip().lower()
            if not key.startswith("."):
                key = "." + key
            return super().__contains__(key)
        return super().__contains__(item)


SUPPORTED_EXTENSIONS = _ExtensionTuple(f".{fmt}" for fmt in SUPPORTED_FORMATS)

_ALIASES: dict[str, str] = {
    "markdown": "md",
    "mdown": "md",
    "mkd": "md",
    "yml": "yaml",
    "ssa": "ass",
    "pot": "po",
}

_HANDLER_SPECS: dict[str, tuple[str, str]] = {
    "txt": ("fex.documents.formats.plaintext", "TxtHandler"),
    "md": ("fex.documents.formats.markdown", "MarkdownHandler"),
    "epub": ("fex.documents.formats.epubfmt", "EpubHandler"),
    "docx": ("fex.documents.formats.docxfmt", "DocxHandler"),
    "pdf": ("fex.documents.formats.pdf", "PdfHandler"),
    "srt": ("fex.documents.formats.subtitles", "SrtHandler"),
    "vtt": ("fex.documents.formats.subtitles", "VttHandler"),
    "ass": ("fex.documents.formats.subtitles", "AssHandler"),
    "json": ("fex.documents.formats.jsonfmt", "JsonHandler"),
    "csv": ("fex.documents.formats.csvfmt", "CsvHandler"),
    "po": ("fex.documents.formats.pofmt", "PoHandler"),
    "xml": ("fex.documents.formats.xmlfmt", "XmlHandler"),
    "yaml": ("fex.documents.formats.yamlfmt", "YamlHandler"),
}

FORMAT_LABELS: dict[str, str] = {
    "txt": "Plain text",
    "md": "Markdown",
    "epub": "EPUB",
    "docx": "Word document",
    "pdf": "PDF (text layer)",
    "srt": "SubRip subtitles",
    "vtt": "WebVTT subtitles",
    "ass": "Advanced SubStation Alpha",
    "json": "JSON",
    "csv": "CSV",
    "po": "Gettext PO",
    "xml": "XML",
    "yaml": "YAML",
}


def canonical_format(extension: str | Path) -> str:
    """Return the canonical format name for an extension or path."""
    if isinstance(extension, Path):
        raw = extension.suffix.lower().lstrip(".")
    else:
        raw = str(extension).strip().lower()
        if raw.startswith("."):
            raw = raw[1:]
        if (
            "/" in raw
            or "\\" in raw
            or ("." in raw and raw not in _ALIASES and raw not in _HANDLER_SPECS)
        ):
            raw = Path(raw).suffix.lower().lstrip(".")
    if not raw:
        return ""
    return _ALIASES.get(raw, raw)


def is_supported(path_or_ext: str | Path) -> bool:
    fmt = canonical_format(path_or_ext)
    return fmt in _HANDLER_SPECS


def format_for_path(path: str | Path) -> str:
    return canonical_format(Path(path).suffix)


def get_handler(extension_or_path: str | Path) -> FormatHandler:
    fmt = canonical_format(extension_or_path)
    if fmt not in _HANDLER_SPECS:
        supported = ", ".join(SUPPORTED_FORMATS)
        raise DocumentFormatError(
            f"Unsupported document format {extension_or_path!r}. Supported: {supported}"
        )
    module_name, class_name = _HANDLER_SPECS[fmt]
    import importlib

    module = importlib.import_module(module_name)
    handler_cls = getattr(module, class_name)
    return handler_cls()


def handler_for_format(format_name: str) -> FormatHandler:
    fmt = _ALIASES.get(str(format_name).lower(), str(format_name).lower())
    if fmt not in _HANDLER_SPECS:
        raise DocumentFormatError(f"Unsupported document format: {format_name!r}")
    return get_handler(fmt)


__all__ = [
    "SUPPORTED_FORMATS",
    "SUPPORTED_EXTENSIONS",
    "FORMAT_LABELS",
    "FormatHandler",
    "canonical_format",
    "format_for_path",
    "get_handler",
    "handler_for_format",
    "is_supported",
]
