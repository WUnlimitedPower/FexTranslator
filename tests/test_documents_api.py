"""Tests for the public document API and the plain-text handler."""

from __future__ import annotations

import json
import stat
import threading
from types import SimpleNamespace

import pytest

from fex.core.contracts import ProgressEvent, TranslationOptions
from fex.core.errors import DocumentError, DocumentFormatError, ValidationError
from fex.documents import (
    SUPPORTED_EXTENSIONS,
    Document,
    DocumentJobResult,
    DocumentUnit,
    canonical_format,
    job_id_for,
    load_document,
    translate_document,
)
from fex.documents.formats import SUPPORTED_FORMATS


class FakeService:
    def __init__(self, prefix: str = "ترجمه ") -> None:
        self.prefix = prefix
        self.calls: list[tuple[str, object, bool]] = []

    def translate(self, text, options=None, save_history=False):
        self.calls.append((text, options, save_history))
        translated = self.prefix + text
        return SimpleNamespace(translation=translated, text=translated)


def write(path, text: str, encoding: str = "utf-8"):
    path.write_text(text, encoding=encoding)
    return path


def test_supported_extensions_cover_all_formats():
    expected = {"txt", "md", "epub", "docx", "pdf", "srt", "vtt", "ass",
                "json", "csv", "po", "xml", "yaml"}
    assert set(SUPPORTED_FORMATS) == expected
    assert len(SUPPORTED_EXTENSIONS) == len(expected)
    for fmt in expected:
        assert fmt in SUPPORTED_EXTENSIONS
        assert f".{fmt}" in SUPPORTED_EXTENSIONS
    for ext in SUPPORTED_EXTENSIONS:
        assert ext.startswith(".")


def test_canonical_format_aliases_and_paths():
    assert canonical_format("txt") == "txt"
    assert canonical_format(".MD") == "md"
    assert canonical_format("markdown") == "md"
    assert canonical_format(".yml") == "yaml"
    assert canonical_format("ssa") == "ass"
    assert canonical_format("book.epub") == "epub"
    assert canonical_format("/tmp/book.epub") == "epub"
    assert canonical_format("unknown") == "unknown"


def test_load_txt_units_without_translating(tmp_path):
    path = write(tmp_path / "sample.txt", "  First line.  \n\nSecond line.\n")
    doc = load_document(path)
    assert isinstance(doc, Document)
    assert doc.format == "txt"
    assert [u.source for u in doc.units] == ["First line.", "Second line."]
    assert all(isinstance(u, DocumentUnit) for u in doc.units)
    assert all(u.translated == "" for u in doc.units)
    assert doc.units[0].text == "First line."
    assert doc.source_hash and len(doc.source_hash) == 64
    assert doc.to_dict()["unit_count"] == 2
    assert "template" not in doc.to_dict()
    json.dumps(doc.to_dict())  # must be JSON-serialisable


def test_translate_txt_preserves_whitespace_and_newlines(tmp_path):
    source = "  First line.  \n\nSecond line.\n"
    path = write(tmp_path / "sample.txt", source)
    out = tmp_path / "sample.fa.txt"
    service = FakeService()
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    assert isinstance(result, DocumentJobResult)
    assert result.status == "completed"
    assert result.completed
    assert result.total_units == 2
    assert result.translated_units == 2
    assert result.skipped_units == 0
    assert result.failed_units == 0
    assert result.total == 2 and result.translated == 2
    assert result.output_path == str(out)
    assert result.output_written is True and result.partial_exported is False
    assert result.job_id.startswith("doc-")
    assert out.read_text(encoding="utf-8") == (
        "  ترجمه First line.  \n\nترجمه Second line.\n"
    )
    # Completed jobs remove their checkpoint.
    assert result.checkpoint_path is None
    assert list((tmp_path / "jobs").glob("*.json")) == []
    # History is disabled for document units.
    assert service.calls and all(call[2] is False for call in service.calls)
    assert all(isinstance(call[1], TranslationOptions) for call in service.calls)


def test_translate_txt_preserves_crlf_and_bom(tmp_path):
    raw = "\ufeffHello there.\r\n\r\nGoodbye.\r\n".encode("utf-8")
    path = tmp_path / "crlf.txt"
    path.write_bytes(raw)
    out = tmp_path / "crlf.fa.txt"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    data = out.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    assert "\r\n" in text
    assert text == "ترجمه Hello there.\r\n\r\nترجمه Goodbye.\r\n"


def test_identity_roundtrip_txt(tmp_path):
    class Identity:
        def translate(self, text, options=None, save_history=False):
            return text

    source = "Line one.\n\n  Indented line  \nNo final newline"
    path = write(tmp_path / "id.txt", source)
    out = tmp_path / "id.fa.txt"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    assert out.read_text(encoding="utf-8") == source


def test_style_and_options_are_forwarded(tmp_path):
    path = write(tmp_path / "a.txt", "Hello world.\n")
    service = FakeService()
    translate_document(
        path,
        tmp_path / "a.fa.txt",
        service,
        style="formal",
        options={"engine": "argos", "batch_size": 2},
        checkpoint_dir=tmp_path / "jobs",
    )
    options = service.calls[0][1]
    assert options.style == "formal"
    assert options.engine == "argos"
    assert options.batch_size == 2

    service2 = FakeService()
    translate_document(
        path,
        tmp_path / "b.fa.txt",
        service2,
        style="conversational",
        options=TranslationOptions(engine="localtranslate"),
        checkpoint_dir=tmp_path / "jobs",
    )
    assert service2.calls[0][1].style == "conversational"

    service3 = FakeService()
    translate_document(
        path,
        tmp_path / "c.fa.txt",
        service3,
        options={"style": "literary"},
        checkpoint_dir=tmp_path / "jobs",
    )
    assert service3.calls[0][1].style == "literary"


def test_callable_service_and_translate_fn(tmp_path):
    path = write(tmp_path / "a.txt", "Hello world.\n")

    def fn(text, options=None, save_history=False):
        return {"translation": f"FN {text}"}

    out1 = tmp_path / "a.fa.txt"
    r1 = translate_document(path, out1, fn, checkpoint_dir=tmp_path / "jobs")
    assert r1.status == "completed"
    assert out1.read_text(encoding="utf-8") == "FN Hello world.\n"

    out2 = tmp_path / "b.fa.txt"
    r2 = translate_document(
        path, out2, None, translate_fn=lambda text: f"L {text}",
        checkpoint_dir=tmp_path / "jobs",
    )
    assert r2.status == "completed"
    assert out2.read_text(encoding="utf-8") == "L Hello world.\n"


def test_service_returning_plain_string(tmp_path):
    path = write(tmp_path / "a.txt", "Hello.\n")
    out = tmp_path / "a.fa.txt"
    translate_document(
        path, out, lambda text: text.upper(), checkpoint_dir=tmp_path / "jobs"
    )
    assert out.read_text(encoding="utf-8") == "HELLO.\n"


def test_progress_events(tmp_path):
    path = write(tmp_path / "a.txt", "One.\n\nTwo.\n")
    events: list[ProgressEvent] = []
    result = translate_document(
        path,
        tmp_path / "a.fa.txt",
        FakeService(),
        progress=events.append,
        checkpoint_dir=tmp_path / "jobs",
    )
    assert result.status == "completed"
    assert events
    assert all(isinstance(e, ProgressEvent) for e in events)
    stages = [e.stage for e in events]
    assert stages[0] == "load"
    assert "translate" in stages
    assert stages[-1] == "done"
    assert events[-1].done is True
    assert all(e.total == 2 for e in events)
    assert all("job_id" in e.payload for e in events)
    assert events[-1].payload["job_id"] == result.job_id
    assert events[-1].fraction == 1.0


def test_progress_object_with_emit(tmp_path):
    path = write(tmp_path / "a.txt", "Hello.\n")
    seen = []

    class ProgressSink:
        def emit(self, event):
            seen.append(event)

    translate_document(
        path, tmp_path / "a.fa.txt", FakeService(), progress=ProgressSink(),
        checkpoint_dir=tmp_path / "jobs",
    )
    assert seen and seen[-1].stage == "done"


def test_error_cases(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_document(tmp_path / "missing.txt")

    unsupported = write(tmp_path / "a.xyz", "hello")
    with pytest.raises(DocumentFormatError):
        load_document(unsupported)

    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    with pytest.raises(DocumentError):
        load_document(empty)

    whitespace = write(tmp_path / "blank.txt", "   \n\n")
    with pytest.raises(DocumentError):
        load_document(whitespace)

    invalid_json = write(tmp_path / "bad.json", "{not valid")
    with pytest.raises(DocumentFormatError):
        load_document(invalid_json)

    no_units = write(tmp_path / "empty.json", "{}")
    doc = load_document(no_units)
    assert doc.units == []
    with pytest.raises(DocumentError):
        translate_document(
            no_units, tmp_path / "empty.fa.json", FakeService(),
            checkpoint_dir=tmp_path / "jobs",
        )

    ids_only = write(tmp_path / "ids.json", '{"id": "12345", "count": 3}')
    with pytest.raises(DocumentError):
        translate_document(
            ids_only, tmp_path / "ids.fa.json", FakeService(),
            checkpoint_dir=tmp_path / "jobs",
        )


def test_requires_service_or_translate_fn(tmp_path):
    path = write(tmp_path / "a.txt", "Hello.\n")
    with pytest.raises(ValidationError):
        translate_document(path, tmp_path / "a.fa.txt", None)


def test_output_extension_must_match(tmp_path):
    path = write(tmp_path / "a.txt", "Hello.\n")
    with pytest.raises(DocumentFormatError):
        translate_document(
            path, tmp_path / "a.fa.json", FakeService(),
            checkpoint_dir=tmp_path / "jobs",
        )
    # No suffix is allowed and uses the input format.
    out = tmp_path / "a-translated"
    result = translate_document(
        path, out, FakeService(), checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    assert out.read_text(encoding="utf-8") == "ترجمه Hello.\n"


def test_in_place_translation_and_stable_job_id(tmp_path):
    path = write(tmp_path / "a.txt", "Hello.\n")
    r1 = translate_document(
        path, tmp_path / "one.fa.txt", FakeService(),
        checkpoint_dir=tmp_path / "jobs",
    )
    r2 = translate_document(
        path, tmp_path / "two.fa.txt", FakeService(),
        checkpoint_dir=tmp_path / "jobs",
    )
    assert r1.job_id == r2.job_id == job_id_for(path)

    in_place = write(tmp_path / "inplace.txt", "Replace me.\n")
    r3 = translate_document(
        in_place, in_place, FakeService(), checkpoint_dir=tmp_path / "jobs"
    )
    assert r3.status == "completed"
    assert in_place.read_text(encoding="utf-8") == "ترجمه Replace me.\n"


def test_pause_event_keeps_checkpoint_with_private_mode(tmp_path):
    path = write(tmp_path / "a.txt", "One.\n\nTwo.\n\nThree.\n")
    event = threading.Event()
    event.set()
    result = translate_document(
        path,
        tmp_path / "a.fa.txt",
        FakeService(),
        should_pause=event,
        checkpoint_dir=tmp_path / "jobs",
    )
    assert result.status == "paused"
    assert result.paused is True
    assert result.output_written is False
    assert result.partial_exported is False
    assert not (tmp_path / "a.fa.txt").exists()
    assert result.checkpoint_path is not None
    checkpoint = tmp_path / "jobs" / f"{result.job_id}.json"
    assert checkpoint.exists()
    assert stat.S_IMODE(checkpoint.stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "jobs").stat().st_mode) == 0o700
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["job_id"] == result.job_id
    assert payload["status"] == "paused"
    assert payload["translations"] == {}
    assert "source" not in payload and "units" not in payload

    event.clear()
    resumed = translate_document(
        path,
        tmp_path / "a.fa.txt",
        FakeService(),
        should_pause=event,
        checkpoint_dir=tmp_path / "jobs",
    )
    assert resumed.status == "completed"
    assert resumed.translated_units == 3
    assert not checkpoint.exists()


def test_result_aliases_and_json_serialisation(tmp_path):
    path = write(tmp_path / "a.txt", "Hello.\n")
    result = translate_document(
        path, tmp_path / "a.fa.txt", FakeService(),
        checkpoint_dir=tmp_path / "jobs",
    )
    data = result.to_dict()
    json.dumps(data)
    assert data["total"] == data["total_units"]
    assert data["translated"] == data["translated_units"]
    assert data["failed"] == result.failed == 0
    assert data["completed"] is True
