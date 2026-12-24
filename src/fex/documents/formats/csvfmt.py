"""CSV handler preserving headers, column order, delimiter and quoting."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from fex.core.errors import DocumentError
from fex.documents.formats.base import FormatHandler
from fex.documents.formats.refs import make_string_unit, resolve_value
from fex.documents.model import Document
from fex.documents.textutil import has_latin_letters, is_skip_key
from fex.documents.util import atomic_write_bytes, pick_output_encoding, read_text

_CANDIDATE_DELIMITERS = ",;\t|"


class CsvHandler(FormatHandler):
    format_name = "csv"
    extensions = (".csv",)
    label = "CSV"

    def load(self, path: Path) -> Document:
        text, encoding, has_bom = read_text(path)
        if not text.strip():
            raise DocumentError(f"CSV document is empty: {path}")
        info = _detect_dialect(text)
        newline = "\r\n" if "\r\n" in text else ("\n" if "\n" in text else "\r")
        trailing_newline = text.endswith(("\n", "\r"))
        reader_kwargs = {
            "delimiter": info["delimiter"],
            "quotechar": info["quotechar"],
            "doublequote": info["doublequote"],
            "escapechar": info["escapechar"],
            "skipinitialspace": info["skipinitialspace"],
            "quoting": info["quoting"],
        }
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), **reader_kwargs))
        except csv.Error as exc:
            raise DocumentError(f"Invalid CSV in {path}: {exc}") from exc
        if not rows:
            raise DocumentError(f"CSV document has no rows: {path}")

        document = Document(
            path=str(path),
            format=self.format_name,
            encoding=encoding,
            metadata={
                "encoding": encoding,
                "has_bom": bool(has_bom),
                "delimiter": info["delimiter"],
                "rows": len(rows),
                "columns": max((len(r) for r in rows), default=0),
            },
        )
        headers = rows[0] if rows else []
        skip_columns = {
            idx
            for idx, header in enumerate(headers)
            if is_skip_key(header)
        }
        built_rows: list[list[Any]] = []
        for row_index, row in enumerate(rows):
            built: list[Any] = []
            for col_index, cell in enumerate(row):
                if (
                    row_index == 0
                    or not isinstance(cell, str)
                    or not cell.strip()
                    or not has_latin_letters(cell)
                ):
                    built.append(cell)
                    continue
                key = headers[col_index] if col_index < len(headers) else None
                override = False if col_index in skip_columns else None
                built.append(
                    make_string_unit(
                        document,
                        cell,
                        key,
                        kind="cell",
                        override=override,
                        meta={"row": row_index, "column": col_index},
                    )
                )
            built_rows.append(built)

        if info["quoting"] == csv.QUOTE_NONE:
            quoting = csv.QUOTE_NONE
        elif _looks_quote_all(text, info["quotechar"]):
            quoting = csv.QUOTE_ALL
        else:
            quoting = csv.QUOTE_MINIMAL
        info["quoting"] = quoting
        document.template = {
            "kind": "csv",
            "rows": built_rows,
            "dialect": info,
            "newline": newline,
            "trailing_newline": trailing_newline,
        }
        return document

    def render(self, document: Document, output_path: Path, *, partial: bool = False) -> None:
        template = document.template
        rows = resolve_value(template["rows"], document)
        info = template["dialect"]
        newline = template["newline"]
        buffer = io.StringIO(newline="")
        writer = csv.writer(
            buffer,
            delimiter=info["delimiter"],
            quotechar=info["quotechar"],
            doublequote=info["doublequote"],
            escapechar=info["escapechar"],
            skipinitialspace=info["skipinitialspace"],
            quoting=info["quoting"],
            lineterminator=newline,
        )
        for row in rows:
            writer.writerow(row)
        rendered = buffer.getvalue()
        if not template.get("trailing_newline", True) and rendered.endswith(newline):
            rendered = rendered[: -len(newline)]
        encoding = pick_output_encoding(document.encoding, rendered or " ")
        atomic_write_bytes(output_path, rendered.encode(encoding))


def _detect_dialect(text: str) -> dict[str, Any]:
    sample = text[:16384]
    delimiter = ","
    quotechar = '"'
    doublequote = True
    escapechar = None
    skipinitialspace = False
    quoting = csv.QUOTE_MINIMAL
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=_CANDIDATE_DELIMITERS)
        delimiter = dialect.delimiter or ","
        quotechar = dialect.quotechar or '"'
        doublequote = bool(getattr(dialect, "doublequote", True))
        escapechar = getattr(dialect, "escapechar", None)
        skipinitialspace = bool(getattr(dialect, "skipinitialspace", False))
        quoting = getattr(dialect, "quoting", csv.QUOTE_MINIMAL)
    except csv.Error:
        delimiter = _guess_delimiter(text)
    if delimiter == " ":
        delimiter = ","
    return {
        "delimiter": delimiter,
        "quotechar": quotechar,
        "doublequote": doublequote,
        "escapechar": escapechar,
        "skipinitialspace": skipinitialspace,
        "quoting": quoting,
    }


def _guess_delimiter(text: str) -> str:
    first_line = ""
    for line in text.splitlines():
        if line.strip():
            first_line = line
            break
    best = ","
    best_count = 0
    for candidate in _CANDIDATE_DELIMITERS:
        count = 0
        in_quotes = False
        for ch in first_line:
            if ch == '"':
                in_quotes = not in_quotes
            elif ch == candidate and not in_quotes:
                count += 1
        if count > best_count:
            best_count = count
            best = candidate
    return best


def _looks_quote_all(text: str, quotechar: str) -> bool:
    if not quotechar:
        return False
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    for line in lines:
        stripped = line.strip()
        if not (stripped.startswith(quotechar) and stripped.endswith(quotechar)):
            return False
        if len(stripped) < 2:
            return False
    return True
