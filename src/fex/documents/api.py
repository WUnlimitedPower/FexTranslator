"""Public document API — stable surface for GUI, CLI and API callers.

Example::

    from fex.documents import load_document, translate_document

    doc = load_document("book.epub")
    result = translate_document(
        "book.epub", "book.fa.epub", service,
        style="natural", progress=print_progress,
    )
    print(result.job_id, result.translated_units, "/", result.total_units)
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from fex.core.contracts import TranslationOptions, normalize_style
from fex.core.errors import (
    DocumentError,
    DocumentFormatError,
    ValidationError,
)
from fex.documents.checkpoint import job_id_for
from fex.documents.formats import (
    SUPPORTED_EXTENSIONS,
    SUPPORTED_FORMATS,
    canonical_format,
    get_handler,
)
from fex.documents.jobs import run_document_job
from fex.documents.model import Document, DocumentJobResult, DocumentUnit
from fex.documents.util import file_sha256

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "SUPPORTED_FORMATS",
    "Document",
    "DocumentUnit",
    "DocumentJobResult",
    "load_document",
    "translate_document",
    "job_id_for",
]


def load_document(path: str | Path) -> Document:
    """Parse ``path`` into a :class:`Document` without translating anything.

    The file type is chosen from its extension.  Unsupported extensions raise
    :class:`DocumentFormatError`; missing files raise ``FileNotFoundError``;
    empty or malformed documents raise :class:`DocumentError`/
    :class:`DocumentFormatError`.  The returned document keeps its format
    template so it can be re-rendered after translation.
    """
    file_path = Path(path).expanduser()
    if not file_path.exists():
        raise FileNotFoundError(str(file_path))
    if file_path.is_dir():
        raise DocumentError(f"Document path is a directory: {file_path}")
    if not file_path.is_file():
        raise DocumentError(f"Document path is not a regular file: {file_path}")
    try:
        size = file_path.stat().st_size
    except OSError as exc:
        raise DocumentError(f"Could not stat document {file_path}: {exc}") from exc
    if size <= 0:
        raise DocumentError(f"Document is empty: {file_path}")

    handler = get_handler(file_path.suffix)
    try:
        document = handler.load(file_path)
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentFormatError(
            f"Could not read {file_path.name} as {handler.format_name}: {exc}"
        ) from exc

    try:
        document.path = str(file_path.resolve())
    except OSError:
        document.path = str(file_path)
    document.format = handler.format_name
    document.source_hash = file_sha256(file_path)
    return document


def translate_document(
    input_path: str | Path,
    output_path: str | Path,
    service: Any = None,
    *,
    style: str = "natural",
    options: TranslationOptions | Mapping[str, Any] | None = None,
    progress: Any = None,
    should_pause: Any = None,
    resume: bool = True,
    checkpoint_dir: str | Path | None = None,
    allow_partial: bool = False,
    translate_fn: Any = None,
) -> DocumentJobResult:
    """Translate a whole document while preserving its structure.

    ``service`` is normally a :class:`fex.app.service.FexService` (or any
    object with ``.translate(text, options=..., save_history=False)``).  A
    plain callable may be passed in its place, or via ``translate_fn``; tests
    use this to inject deterministic translations.  ``options`` may be a
    :class:`TranslationOptions` or a mapping; ``style`` is normalised.

    Long documents are processed unit by unit in batches.  Checkpoints are
    written atomically (mode 0600) under ``checkpoint_dir`` or
    ``<data>/jobs/``; they contain only translated strings, never a second copy
    of the source.  A completed job removes its checkpoint; paused, failed or
    partial jobs keep it for ``resume=True``.
    """
    input_file = Path(input_path).expanduser()
    output_file = Path(output_path).expanduser()
    if service is None and translate_fn is None:
        raise ValidationError(
            "translate_document requires a service with .translate() or translate_fn."
        )
    if output_file.exists() and output_file.is_dir():
        raise DocumentError(f"Output path is a directory: {output_file}")

    document = load_document(input_file)
    _validate_output_format(document, output_file)

    style_value = normalize_style(style)
    resolved_options = _coerce_options(options, style_value)
    effective_service = translate_fn if translate_fn is not None else service
    return run_document_job(
        document=document,
        handler=get_handler(document.format),
        service=effective_service,
        input_path=input_file,
        output_path=output_file,
        style=style_value,
        options=resolved_options,
        options_source=options,
        progress=progress,
        should_pause=should_pause,
        resume=resume,
        checkpoint_dir=checkpoint_dir,
        allow_partial=allow_partial,
    )


# --------------------------------------------------------------------------- helpers
def _validate_output_format(document: Document, output_path: Path) -> None:
    suffix = output_path.suffix.lower().lstrip(".")
    if not suffix:
        return
    try:
        output_format = canonical_format(suffix)
    except Exception as exc:  # pragma: no cover - canonical_format is permissive
        raise DocumentFormatError(str(exc)) from exc
    if output_format != document.format:
        raise DocumentFormatError(
            f"Output extension '.{suffix}' ({output_format or 'unknown'}) "
            f"does not match input format '.{document.format}'. "
            "Use a matching extension or omit the extension on the output path."
        )


def _coerce_options(
    options: TranslationOptions | Mapping[str, Any] | None, style: str
) -> TranslationOptions:
    if options is None:
        return TranslationOptions(style=style)
    if isinstance(options, TranslationOptions):
        # An options object that already carries a non-default style wins over
        # the signature's default ("natural"); an explicit non-default ``style``
        # argument still overrides it.
        if style == "natural" and options.style != "natural":
            return replace(options, style=normalize_style(options.style))
        return replace(options, style=style)
    if isinstance(options, Mapping):
        mapping = dict(options)
        if "style" not in mapping or mapping.get("style") is None:
            mapping["style"] = style
        try:
            return TranslationOptions.from_mapping(mapping)
        except Exception as exc:
            raise ValidationError(f"Invalid document translation options: {exc}") from exc
    raise ValidationError(
        "options must be a TranslationOptions instance, a mapping, or None."
    )
