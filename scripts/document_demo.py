#!/usr/bin/env python3
"""Translate a document with Fex Translator from the command line.

This is a thin demo wrapper around :mod:`fex.documents`.  It uses the real
:class:`fex.app.service.FexService` (engine + pipeline + glossary + style), so
it is the practical companion for ``docs/DOCUMENTS.md``.

Examples
--------
    .venv/bin/python scripts/document_demo.py book.epub book.fa.epub

    .venv/bin/python scripts/document_demo.py subtitles.srt subtitles.fa.srt \\
        --style conversational --allow-partial

    .venv/bin/python scripts/document_demo.py --list-formats
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fex.core.contracts import STYLE_PRESETS, normalize_style  # noqa: E402
from fex.core.errors import FexError  # noqa: E402
from fex.documents import (  # noqa: E402
    FORMAT_LABELS,
    SUPPORTED_FORMATS,
    canonical_format,
    translate_document,
)


def _default_output(input_path: Path) -> Path:
    return input_path.with_name(f"{input_path.stem}.fa{input_path.suffix}")


def _progress_printer():
    last: dict[str, object] = {"stage": "", "bucket": -1}

    def callback(event) -> None:
        percent = int(round(event.fraction * 100))
        bucket = percent // 10
        important = event.stage in {"load", "export", "paused", "done", "error", "interrupted"}
        if important or event.stage != last["stage"] or bucket != last["bucket"]:
            print(
                f"[{event.stage}] {event.current}/{event.total} "
                f"({percent}%) {event.message}",
                file=sys.stderr,
                flush=True,
            )
            last["stage"] = event.stage
            last["bucket"] = bucket

    return callback


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Translate TXT/Markdown/EPUB/DOCX/PDF/SRT/VTT/ASS/JSON/CSV/PO/XML/YAML with Fex Translator.",
    )
    parser.add_argument("input", nargs="?", help="input document path")
    parser.add_argument(
        "output",
        nargs="?",
        help="output path (default: <name>.fa<ext> next to the input; must use the same format)",
    )
    parser.add_argument(
        "--style",
        default="natural",
        choices=list(STYLE_PRESETS),
        help="Persian style preset (default: natural)",
    )
    parser.add_argument("--engine", default="", help="engine name (default: auto / settings)")
    parser.add_argument(
        "--checkpoint-dir",
        default="",
        help="job directory (default: <data>/jobs, usually ~/.local/share/fex-translator/jobs)",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="ignore an existing checkpoint and start over",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="export a best-effort document when paused or when some units fail",
    )
    parser.add_argument("--quiet", action="store_true", help="do not print progress")
    parser.add_argument(
        "--list-formats", action="store_true", help="list supported formats and exit"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_formats:
        for fmt in SUPPORTED_FORMATS:
            print(f"{fmt:5s}  {FORMAT_LABELS.get(fmt, '')}")
        return 0
    if not args.input:
        parser.error("an input document is required (or use --list-formats)")
    input_path = Path(args.input).expanduser()
    output_path = (
        Path(args.output).expanduser() if args.output else _default_output(input_path)
    )
    if canonical_format(input_path.suffix) not in SUPPORTED_FORMATS:
        print(
            f"Unsupported input format {input_path.suffix!r}. "
            f"Supported: {', '.join(SUPPORTED_FORMATS)}",
            file=sys.stderr,
        )
        return 2

    try:
        from fex.app.service import FexService
    except Exception as exc:  # pragma: no cover - depends on full app install
        print(
            "FexService is not available in this checkout. "
            f"Check the application installation ({type(exc).__name__}: {exc}).",
            file=sys.stderr,
        )
        return 2

    service = None
    try:
        service = FexService()
        status = service.engine_status()
        if status is not None and getattr(status, "available", False) is False:
            print(
                "The configured translation engine is not available. "
                "Install LocalTranslate or check Settings.",
                file=sys.stderr,
            )
            return 3
        options = {"engine": args.engine} if args.engine else None
        result = translate_document(
            input_path,
            output_path,
            service,
            style=normalize_style(args.style),
            options=options,
            progress=None if args.quiet else _progress_printer(),
            resume=not args.no_resume,
            checkpoint_dir=args.checkpoint_dir or None,
            allow_partial=args.allow_partial,
        )
    except KeyboardInterrupt:
        print(
            "\nInterrupted. The job checkpoint was kept; rerun the same command to resume.",
            file=sys.stderr,
        )
        return 130
    except FexError as exc:
        print(f"Document translation failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if service is not None:
            try:
                service.shutdown()
            except Exception:
                pass

    print(
        f"{result.status}: {result.translated_units}/{result.translatable_units} unit(s) translated"
        f" ({result.skipped_units} skipped, {result.failed_units} failed),"
        f" job {result.job_id} -> {result.output_path}"
    )
    if result.status == "paused":
        print("Paused: rerun the same command to resume.", file=sys.stderr)
        return 4
    if result.status == "partial":
        print("Partial output written; rerun to finish the remaining units.", file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
