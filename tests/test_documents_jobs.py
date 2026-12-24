"""Checkpoint, resume, pause, partial export and large-book tests."""

from __future__ import annotations

import json
import stat
import threading
import tracemalloc
from types import SimpleNamespace

import pytest

from fex.core.errors import DocumentError
from fex.documents import job_id_for, translate_document


class CountingService:
    def __init__(self, prefix: str = "ترجمه ", fail_on=None, interrupt_on=None) -> None:
        self.prefix = prefix
        self.fail_on = set(fail_on or [])
        self.interrupt_on = set(interrupt_on or [])
        self.calls: list[str] = []

    def translate(self, text, options=None, save_history=False):
        self.calls.append(text)
        if any(marker in text for marker in self.interrupt_on):
            raise KeyboardInterrupt
        if any(marker in text for marker in self.fail_on):
            raise RuntimeError("engine exploded")
        translated = self.prefix + text
        return SimpleNamespace(translation=translated, text=translated)


def write_lines(path, lines):
    path.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return path


LINES = [
    "First line has text.",
    "Second line has text.",
    "Third line has text.",
    "Fourth line has text.",
    "Fifth line has text.",
]


def checkpoint_for(directory, source):
    return directory / f"{job_id_for(source)}.json"


def test_pause_then_resume_without_retranslating(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES)
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    service = CountingService()

    def should_pause():
        return len(service.calls) >= 2

    events = []
    paused = translate_document(
        source, out, service, should_pause=should_pause,
        checkpoint_dir=jobs, progress=events.append,
    )
    assert paused.status == "paused"
    assert paused.paused is True
    assert paused.translated_units == 2
    assert paused.total_units == 5
    assert paused.pending_units == 3
    assert paused.failed_units == 0
    assert paused.resumed is False
    assert paused.partial_exported is False
    assert not out.exists()
    checkpoint = checkpoint_for(jobs, source)
    assert paused.checkpoint_path == str(checkpoint)
    assert checkpoint.exists()
    assert stat.S_IMODE(checkpoint.stat().st_mode) == 0o600
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["status"] == "paused"
    assert set(payload["translations"]) == {"0", "1"}
    assert payload["total_units"] == 5
    assert payload["translatable_units"] == 5
    assert "units" not in payload
    assert any(e.stage == "paused" and e.payload["paused"] for e in events)

    resumed = translate_document(
        source, out, service, checkpoint_dir=jobs, should_pause=None
    )
    assert resumed.status == "completed"
    assert resumed.job_id == paused.job_id
    assert resumed.resumed is True
    assert resumed.resumed_from == 2
    assert resumed.resume_state["resumed"] is True
    assert resumed.translated_units == 5
    assert len(service.calls) == 5  # restored units were not retranslated
    assert out.exists()
    assert resumed.checkpoint_path is None
    assert not checkpoint.exists()
    assert out.read_text(encoding="utf-8").count("ترجمه ") == 5


def test_pause_event_set_during_translation(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES)
    out = tmp_path / "book.fa.txt"
    event = threading.Event()
    service = CountingService()

    class EventService(CountingService):
        def translate(self, text, options=None, save_history=False):
            result = super().translate(text, options, save_history)
            if len(self.calls) >= 2:
                event.set()
            return result

    svc = EventService()
    paused = translate_document(
        source, out, svc, should_pause=event, checkpoint_dir=tmp_path / "jobs"
    )
    assert paused.status == "paused"
    assert paused.translated_units == 2
    assert not out.exists()
    event.clear()
    resumed_service = CountingService()
    resumed = translate_document(
        source, out, resumed_service, should_pause=event,
        checkpoint_dir=tmp_path / "jobs",
    )
    assert resumed.status == "completed"
    assert resumed.resumed_from == 2
    assert len(resumed_service.calls) == 3


def test_partial_export_on_pause(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES)
    out = tmp_path / "book.fa.txt"
    service = CountingService()

    def should_pause():
        return len(service.calls) >= 2

    paused = translate_document(
        source, out, service, should_pause=should_pause,
        checkpoint_dir=tmp_path / "jobs", allow_partial=True,
    )
    assert paused.status == "paused"
    assert paused.partial_exported is True
    assert paused.output_written is True
    assert paused.checkpoint_path is not None
    lines = out.read_text(encoding="utf-8").strip().split("\n\n")
    assert len(lines) == 5
    assert lines[0].startswith("ترجمه ") and lines[1].startswith("ترجمه ")
    assert lines[2] == LINES[2] and lines[3] == LINES[3] and lines[4] == LINES[4]

    resumed = translate_document(
        source, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    assert resumed.status == "completed"
    assert out.read_text(encoding="utf-8").count("ترجمه ") == 5


def test_partial_export_on_failure_and_resume(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:3])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    failing = CountingService(fail_on={"Second line"})
    result = translate_document(
        source, out, failing, allow_partial=True, checkpoint_dir=jobs
    )
    assert result.status == "partial"
    assert result.partial_exported is True
    assert result.output_written is True
    assert result.failed_units == 1
    assert result.translated_units == 2
    assert result.pending_units == 0
    assert result.checkpoint_path is not None
    assert result.failed_details
    assert "engine exploded" in next(iter(result.failed_details.values()))
    lines = out.read_text(encoding="utf-8").strip().split("\n\n")
    assert lines[0].startswith("ترجمه ")
    assert lines[1] == "Second line has text."
    assert lines[2].startswith("ترجمه ")
    checkpoint = checkpoint_for(jobs, source)
    assert checkpoint.exists()
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert "1" in payload["failed"]

    fixed = CountingService()
    resumed = translate_document(source, out, fixed, checkpoint_dir=jobs)
    assert resumed.status == "completed"
    assert resumed.resumed is True
    assert resumed.resumed_from == 2
    assert fixed.calls == ["Second line has text."]  # only the failed unit retried
    assert out.read_text(encoding="utf-8").count("ترجمه ") == 3
    assert not checkpoint.exists()


def test_failure_without_partial_raises_but_keeps_checkpoint(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:3])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    failing = CountingService(fail_on={"Second line"})
    with pytest.raises(DocumentError) as excinfo:
        translate_document(source, out, failing, checkpoint_dir=jobs)
    assert not out.exists()
    checkpoint = checkpoint_for(jobs, source)
    assert checkpoint.exists()
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["status"] == "incomplete"
    assert "1" in payload["failed"]
    assert getattr(excinfo.value, "job_id", "") == checkpoint.stem

    resumed = translate_document(
        source, out, CountingService(), checkpoint_dir=jobs
    )
    assert resumed.status == "completed"
    assert resumed.resumed_from == 2
    assert out.exists()


def test_keyboard_interrupt_saves_interrupted_checkpoint(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:3])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    service = CountingService(interrupt_on={"Second line"})
    with pytest.raises(KeyboardInterrupt):
        translate_document(source, out, service, checkpoint_dir=jobs)
    checkpoint = checkpoint_for(jobs, source)
    assert checkpoint.exists()
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["status"] == "interrupted"
    assert set(payload["translations"]) == {"0"}
    assert not out.exists()

    resumed = translate_document(
        source, out, CountingService(), checkpoint_dir=jobs
    )
    assert resumed.status == "completed"
    assert resumed.resumed is True
    assert resumed.resumed_from == 1
    assert out.read_text(encoding="utf-8").count("ترجمه ") == 3


def test_changed_input_discards_checkpoint(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:3])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    service = CountingService()

    def should_pause():
        return len(service.calls) >= 1

    paused = translate_document(
        source, out, service, should_pause=should_pause, checkpoint_dir=jobs
    )
    assert paused.status == "paused"
    # Modify the source; same path/job id but a different content hash.
    write_lines(source, ["Changed first line.", "Changed second line."])
    fresh = CountingService()
    result = translate_document(source, out, fresh, checkpoint_dir=jobs)
    assert result.status == "completed"
    assert result.resumed is False
    assert result.resume_state["input_changed"] is True
    assert result.translated_units == 2
    assert len(fresh.calls) == 2
    text = out.read_text(encoding="utf-8")
    assert "Changed first line." in text and "Changed second line." in text
    assert "First line has text." not in text


def test_style_change_discards_checkpoint(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:2])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    service = CountingService()

    def should_pause():
        return len(service.calls) >= 1

    paused = translate_document(
        source, out, service, style="natural", should_pause=should_pause,
        checkpoint_dir=jobs,
    )
    assert paused.status == "paused"
    fresh = CountingService()
    result = translate_document(
        source, out, fresh, style="formal", checkpoint_dir=jobs
    )
    assert result.status == "completed"
    assert result.resumed is False
    assert len(fresh.calls) == 2


def test_corrupt_checkpoint_is_ignored(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:2])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    checkpoint = checkpoint_for(jobs, source)
    jobs.mkdir(parents=True)
    checkpoint.write_text("{not valid json", encoding="utf-8")
    service = CountingService()
    result = translate_document(source, out, service, checkpoint_dir=jobs)
    assert result.status == "completed"
    assert any("unreadable" in warning.lower() for warning in result.warnings)
    assert len(service.calls) == 2
    assert not checkpoint.exists()


def test_resume_false_starts_fresh(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:3])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    service = CountingService()

    def should_pause():
        return len(service.calls) >= 1

    paused = translate_document(
        source, out, service, should_pause=should_pause, checkpoint_dir=jobs
    )
    assert paused.status == "paused"
    fresh = CountingService()
    result = translate_document(
        source, out, fresh, resume=False, checkpoint_dir=jobs
    )
    assert result.status == "completed"
    assert result.resumed is False
    assert len(fresh.calls) == 3
    assert out.exists()


def test_same_job_id_used_for_checkpoint_path(tmp_path):
    source = write_lines(tmp_path / "book.txt", LINES[:2])
    out = tmp_path / "book.fa.txt"
    jobs = tmp_path / "jobs"
    service = CountingService()

    def should_pause():
        return len(service.calls) >= 1

    paused = translate_document(
        source, out, service, should_pause=should_pause, checkpoint_dir=jobs
    )
    checkpoint = checkpoint_for(jobs, source)
    assert paused.job_id == job_id_for(source) == checkpoint.stem
    assert paused.checkpoint_path == str(checkpoint)


def test_large_synthetic_txt_is_memory_safe(tmp_path):
    count = 2000
    source = tmp_path / "large.txt"
    with open(source, "w", encoding="utf-8") as handle:
        for index in range(count):
            handle.write(f"Paragraph {index} has some English text to translate.\n")
            if index < count - 1:
                handle.write("\n")
    out = tmp_path / "large.fa.txt"
    jobs = tmp_path / "jobs"

    class EchoService:
        def translate(self, text, options=None, save_history=False):
            return SimpleNamespace(translation="ترجمه " + text)

    tracemalloc.start()
    try:
        result = translate_document(
            source, out, EchoService(), checkpoint_dir=jobs
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.status == "completed"
    assert result.total_units == count
    assert result.translated_units == count
    assert out.exists() and out.stat().st_size > 0
    assert out.read_text(encoding="utf-8").count("ترجمه ") == count
    assert peak < 64 * 1024 * 1024  # far below a second full copy of the book
    # The completed job leaves no full translation copy in the jobs directory.
    assert list(jobs.glob("*.json")) == []
