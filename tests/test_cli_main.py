from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from fex.cli import main as cli_entry
from fex.cli.main import main
from fex.core.contracts import (
    EngineStatus,
    QualityIssue,
    QualityResult,
    RewriteResult,
    ServiceStatus,
    StyleResult,
    TranslationResult,
)
from fex.core.errors import EngineUnavailableError, ValidationError
from fex.core.paths import AppPaths
from fex.storage import open_storage
from fex.version import APP_VERSION

SECRET_TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefgh"


class FakeTelegram:
    def __init__(self) -> None:
        self.configured_token: str | None = None
        self.test_result: dict = {"ok": True}
        self.queued: list[tuple[str, str]] = []
        self.started = 0
        self.stopped = 0

    def status(self) -> dict:
        return {
            "configured": self.configured_token is not None,
            "running": False,
            "token": SECRET_TOKEN,
            "token_path": "/secret/telegram_token",
        }

    def configure_token(self, token: str) -> dict:
        self.configured_token = token
        return {"ok": True, "configured": True, "token": token, "token_path": "/secret/path"}

    def test_connection(self) -> dict:
        return dict(self.test_result)

    def queue_notification(self, message: str, category: str = "test") -> dict:
        self.queued.append((message, category))
        return {"queued": True}

    def start_reporter(self) -> bool:
        self.started += 1
        return True

    def stop_reporter(self) -> bool:
        self.stopped += 1
        return True


class FakeService:
    """A real storage layer plus deterministic language/engine stubs."""

    def __init__(self, root: Path, *, available: bool = True) -> None:
        self.paths = AppPaths.for_root(root)
        self.storage = open_storage(self.paths)
        self.db = self.storage.db
        self.settings = self.storage.settings
        self.history = self.storage.history
        self.glossary = self.storage.glossary
        self.style_examples = self.storage.style_examples
        self.stats = self.storage.stats
        self.corrections = self.storage.corrections
        self.telegram = FakeTelegram()
        self.available = available
        self.raise_unavailable = False
        self.calls: list[dict] = []
        self.quality_calls: list[dict] = []

    def translate(self, text, *, style=None, options=None, progress=None, save_history=True, use_cache=True):
        self.calls.append(
            {
                "text": text,
                "style": style,
                "options": options,
                "save_history": save_history,
                "use_cache": use_cache,
            }
        )
        if not str(text).strip():
            raise ValidationError("Text is empty.")
        if not self.available or self.raise_unavailable:
            raise EngineUnavailableError("The fake engine is unavailable.")
        opts = dict(options or {})
        resolved_style = style or opts.get("style") or "natural"
        engine = opts.get("engine") or "fake"
        words = len(str(text).split())
        result = TranslationResult(
            source=text,
            translation=f"ترجمه: {text}",
            style=resolved_style,
            engine=engine,
            duration_ms=12.5,
            counts={
                "source_words": words,
                "source_chars": len(str(text)),
                "segments": 1,
            },
            quality=QualityResult(score=91.0, status="acceptable"),
        )
        if save_history and opts.get("history", True) and self.settings.retention != 0:
            result.history_id = self.history.add(
                source_text=text,
                translation=result.translation,
                style=resolved_style,
                engine=engine,
                quality_score=91.0,
                quality_status="acceptable",
                duration_ms=result.duration_ms,
                word_count=words,
                char_count=len(str(text)),
            )
        self.stats.record_translation(
            words=words,
            chars=len(str(text)),
            segments=1,
            duration_ms=result.duration_ms,
            style=resolved_style,
            engine=engine,
            quality_status="acceptable",
        )
        return result

    def analyze_style(self, text: str) -> StyleResult:
        if not str(text).strip():
            raise ValidationError("Paste some Persian text to analyse.")
        return StyleResult(
            percentages={"conversational": 61.0, "neutral": 29.0, "formal": 10.0},
            dominant="conversational",
            confidence=0.82,
            sample_size=len(str(text).split()),
            detected_expressions=[],
        )

    def rewrite(self, text: str, style: str = "natural") -> RewriteResult:
        if not str(text).strip():
            raise ValidationError("Paste some Persian text to rewrite.")
        return RewriteResult(text=f"{text} [rewritten]", style=style, changed=True)

    def check_quality(self, source, translation, *, style="natural", protection=None, options=None) -> QualityResult:
        self.quality_calls.append({"source": source, "translation": translation, "style": style})
        if not str(translation).strip():
            raise ValidationError("Paste a Persian translation to check.")
        return QualityResult(
            score=91.0,
            status="acceptable",
            issues=[QualityIssue(code="demo", severity="info", message="Demo issue")],
            summary="Looks fine.",
        )

    def status(self) -> ServiceStatus:
        engine = EngineStatus(
            name="fake",
            display_name="Fake Engine",
            available=self.available,
            state="ready" if self.available else "unavailable",
            model_name="fake-model",
        )
        return ServiceStatus(
            version=APP_VERSION,
            engine=engine,
            history_count=self.history.count(),
            glossary_count=self.glossary.count(),
            database={
                "path": str(self.db.path),
                "schema_version": self.db.schema_version(),
                "size_bytes": self.db.size_bytes(),
            },
            telegram=self.telegram.status(),
        )

    def metrics(self) -> dict:
        return {
            "app": "Fex Translator",
            "engine": {"display_name": "Fake Engine", "available": self.available},
            "cache": {"entries": 0, "hits": 0, "misses": 0},
            "stats": self.stats.summary(),
            "recent_activity": self.stats.recent(5),
            "process": {"pid": 1, "rss_mb": 10.0},
            "token_usage": {"supported": False, "value": None, "label": "N/A"},
        }

    def add_style_example(self, text: str, label: str) -> dict:
        row = self.style_examples.add(text, label)
        return {"example": row, "retrained": True, "evaluation": {"accuracy": 0.9}}

    def retrain_style(self) -> dict:
        return {"retrained": True, "examples": self.style_examples.count()}

    def evaluate_style(self) -> dict:
        return {"accuracy": 0.9, "examples": self.style_examples.count()}

    def apply_history_retention(self) -> int:
        return self.history.enforce_retention()

    def update_settings(self, changes: dict) -> dict:
        return self.settings.update(changes)

    def clear_application_data(self, *, keep_settings: bool = False) -> dict:
        database = self.db.clear_all(keep_settings=keep_settings)
        if not keep_settings:
            self.settings.reset()
            self.settings.ensure_persisted()
        return {"database": database}

    def shutdown(self) -> None:
        self.db.close()


@pytest.fixture()
def service(tmp_path):
    svc = FakeService(tmp_path)
    yield svc
    svc.shutdown()


def run(service, argv, capsys, monkeypatch=None, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = main(list(argv), service=service)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ------------------------------------------------------------------ translate


def test_translate_text_style_json_and_options(service, capsys, monkeypatch):
    code, out, err = run(service, ["translate", "Hello", "world."], capsys, monkeypatch)
    assert code == 0
    assert out.strip() == "ترجمه: Hello world."
    assert err == ""
    assert service.history.count() == 1
    assert service.calls[-1]["style"] is None
    assert service.calls[-1]["options"] is None

    code, out, err = run(
        service,
        [
            "translate",
            "Hello",
            "--style",
            "formal",
            "--engine",
            "argos",
            "--threads",
            "3",
            "--json",
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["translation"] == "ترجمه: Hello"
    assert payload["style"] == "formal"
    assert payload["engine"] == "argos"
    assert service.calls[-1]["options"] == {"engine": "argos", "cpu_threads": 3}
    assert service.calls[-1]["style"] == "formal"


def test_translate_no_history_and_no_cache(service, capsys, monkeypatch):
    code, out, _ = run(
        service,
        ["translate", "--no-history", "--no-cache", "--json", "Hello"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["history_id"] is None
    assert service.history.count() == 0
    assert service.calls[-1]["save_history"] is False
    assert service.calls[-1]["use_cache"] is False
    assert service.calls[-1]["options"] == {"history": False, "cache": False}
    assert service.stats.summary()["translations"] == 1


def test_translate_stdin_input_and_output(service, capsys, monkeypatch, tmp_path):
    code, out, _ = run(service, ["translate"], capsys, monkeypatch, stdin="Hello from stdin")
    assert code == 0
    assert out.strip() == "ترجمه: Hello from stdin"

    source = tmp_path / "input.txt"
    source.write_text("File input", encoding="utf-8")
    target = tmp_path / "out" / "result.txt"
    code, out, _ = run(
        service,
        ["translate", "--input", str(source), "--output", str(target), "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    assert json.loads(out)["translation"] == "ترجمه: File input"
    assert target.read_text(encoding="utf-8") == "ترجمه: File input"

    code, out, _ = run(
        service, ["translate", "--input", "-", "--json"], capsys, monkeypatch, stdin="Piped"
    )
    assert code == 0
    assert json.loads(out)["translation"] == "ترجمه: Piped"


def test_translate_files_default_and_output_directory(service, capsys, monkeypatch, tmp_path):
    first = tmp_path / "one.txt"
    second = tmp_path / "two.txt"
    first.write_text("One", encoding="utf-8")
    second.write_text("Two", encoding="utf-8")

    code, out, _ = run(service, ["translate", str(first)], capsys, monkeypatch)
    assert code == 0
    default_out = tmp_path / "one.fa.txt"
    assert default_out.read_text(encoding="utf-8") == "ترجمه: One"
    assert str(default_out) in out

    out_dir = tmp_path / "translated"
    code, out, _ = run(
        service,
        ["translate", str(first), str(second), "--output", str(out_dir), "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    payload = json.loads(out)
    assert out_dir.is_dir()
    assert isinstance(payload, list)
    assert len(payload) == 2
    assert payload[0]["translation"] == "ترجمه: One"
    assert payload[0]["kind"] == "text"
    assert (out_dir / "one.fa.txt").read_text(encoding="utf-8") == "ترجمه: One"
    assert (out_dir / "two.fa.txt").read_text(encoding="utf-8") == "ترجمه: Two"


def test_non_txt_uses_document_api_when_available(service, capsys, monkeypatch, tmp_path):
    import fex.cli.main as cli_main

    source = tmp_path / "book.md"
    source.write_text("# Chapter\nHello", encoding="utf-8")
    calls: list[dict] = []

    def fake_translate_document(input_path, output_path, service_arg, **kwargs):
        calls.append(
            {
                "input": Path(input_path),
                "output": Path(output_path),
                "service": service_arg,
                "kwargs": kwargs,
            }
        )
        Path(output_path).write_text("ترجمه سند", encoding="utf-8")
        return {"job_id": "job-1", "output_path": str(output_path), "translated": 1, "total": 1}

    monkeypatch.setattr(cli_main, "_document_translator", lambda: fake_translate_document)
    code, out, _ = run(service, ["translate", str(source), "--json"], capsys, monkeypatch)
    assert code == 0
    assert len(calls) == 1
    assert calls[0]["service"] is service
    assert calls[0]["kwargs"]["style"] == "natural"
    assert Path(calls[0]["output"]).name == "book.fa.md"
    payload = json.loads(out)
    assert payload["kind"] == "document"
    assert payload["job_id"] == "job-1"
    assert payload["result"]["job_id"] == "job-1"
    assert (tmp_path / "book.fa.md").read_text(encoding="utf-8") == "ترجمه سند"
    assert service.calls == []


def test_non_txt_falls_back_to_txt_without_documents(service, capsys, monkeypatch, tmp_path):
    import fex.cli.main as cli_main

    source = tmp_path / "notes.md"
    source.write_text("# Notes\nHello", encoding="utf-8")
    monkeypatch.setattr(cli_main, "_document_translator", lambda: None)
    code, out, _ = run(service, ["translate", str(source)], capsys, monkeypatch)
    assert code == 0
    output = tmp_path / "notes.fa.md"
    assert output.is_file()
    assert output.read_text(encoding="utf-8") == "ترجمه: # Notes\nHello"


def test_translate_validation_exit_codes(service, capsys, monkeypatch, tmp_path):
    assert run(service, ["translate", "--threads", "0", "Hello"], capsys, monkeypatch)[0] == 2
    assert run(service, ["translate", "--input", str(tmp_path / "missing.txt")], capsys, monkeypatch)[0] == 2

    existing = tmp_path / "file.txt"
    existing.write_text("x", encoding="utf-8")
    code, _out, err = run(service, ["translate", str(existing), "literal"], capsys, monkeypatch)
    assert code == 2
    assert "mix" in err.lower()

    code, _out, err = run(service, ["translate"], capsys, monkeypatch, stdin="")
    assert code == 2
    assert "empty" in err.lower()

    code, out, err = run(service, ["unknown-command"], capsys, monkeypatch)
    assert code == 2
    assert "invalid choice" in err.lower()

    code, out, _ = run(service, ["--help"], capsys, monkeypatch)
    assert code == 0
    assert "translate" in out and "glossary" in out

    code, out, _ = run(service, ["--version"], capsys, monkeypatch)
    assert code == 0
    assert APP_VERSION in out


# ------------------------------------------------------------- language tools


def test_analyze_style_rewrite_and_check_quality(service, capsys, monkeypatch, tmp_path):
    code, out, _ = run(service, ["analyze-style", "من نمی‌دونم", "--json"], capsys, monkeypatch)
    assert code == 0
    payload = json.loads(out)
    assert payload["dominant"] == "conversational"
    assert sum(payload["percentages"].values()) == 100.0

    source = tmp_path / "persian.txt"
    source.write_text("من قادر به انجام این کار نیستم.", encoding="utf-8")
    code, out, _ = run(service, ["analyze-style", "--input", str(source)], capsys, monkeypatch)
    assert code == 0
    assert "Dominant style:" in out

    assert run(service, ["analyze-style"], capsys, monkeypatch, stdin="")[0] == 2

    code, out, _ = run(
        service, ["rewrite", "من قادر به انجام این کار نیستم.", "--style", "formal"], capsys, monkeypatch
    )
    assert code == 0
    assert "[rewritten]" in out

    code, out, _ = run(
        service, ["rewrite", "متن", "--style", "conversational", "--json"], capsys, monkeypatch
    )
    assert code == 0
    assert json.loads(out)["style"] == "conversational"

    code, out, _ = run(service, ["check-quality", "Hello", "سلام", "--json"], capsys, monkeypatch)
    assert code == 0
    payload = json.loads(out)
    assert payload["score"] == 91.0
    assert payload["status"] == "acceptable"
    assert service.quality_calls[-1]["source"] == "Hello"
    assert service.quality_calls[-1]["translation"] == "سلام"

    # One positional is treated as the translation when stdin is empty.
    code, out, _ = run(service, ["check-quality", "فقط ترجمه"], capsys, monkeypatch)
    assert code == 0
    assert service.quality_calls[-1]["source"] == ""
    assert service.quality_calls[-1]["translation"] == "فقط ترجمه"

    source_file = tmp_path / "en.txt"
    translation_file = tmp_path / "fa.txt"
    source_file.write_text("English source", encoding="utf-8")
    translation_file.write_text("ترجمه فارسی", encoding="utf-8")
    code, _out, _ = run(
        service,
        [
            "check-quality",
            "--source-file",
            str(source_file),
            "--translation-file",
            str(translation_file),
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0
    assert service.quality_calls[-1]["source"] == "English source"

    code, out, _ = run(service, ["check-quality", "Source"], capsys, monkeypatch, stdin="ترجمه")
    assert code == 0
    assert service.quality_calls[-1]["source"] == "Source"


def test_status_metrics_and_secret_sanitization(service, capsys, monkeypatch):
    service.telegram.configured_token = SECRET_TOKEN
    run(service, ["translate", "Hello"], capsys, monkeypatch)
    code, out, _ = run(service, ["status", "--json"], capsys, monkeypatch)
    assert code == 0
    payload = json.loads(out)
    assert payload["engine"]["available"] is True
    assert payload["history_count"] == 1
    assert payload["glossary_count"] >= 1
    assert payload["telegram"]["configured"] is True
    assert "token" not in payload["telegram"]
    assert "token_path" not in payload["telegram"]
    assert SECRET_TOKEN not in out

    code, out, _ = run(service, ["status"], capsys, monkeypatch)
    assert code == 0
    assert "Engine: Fake Engine" in out
    assert "History:" in out
    assert SECRET_TOKEN not in out

    code, out, _ = run(service, ["metrics", "--json"], capsys, monkeypatch)
    assert code == 0
    metrics = json.loads(out)
    assert metrics["stats"]["translations"] == 1
    assert metrics["token_usage"]["value"] is None
    assert "stats" in metrics

    code, out, _ = run(service, ["metrics"], capsys, monkeypatch)
    assert code == 0
    assert "Stats:" in out

    # --json works before the subcommand too.
    code, out, _ = run(service, ["--json", "status"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["engine"]["name"] == "fake"


# ------------------------------------------------------------------- history


def test_history_commands(service, capsys, monkeypatch):
    run(service, ["translate", "Alpha"], capsys, monkeypatch)
    run(service, ["translate", "Beta"], capsys, monkeypatch)
    assert service.history.count() == 2

    code, out, _ = run(service, ["history", "--json"], capsys, monkeypatch)
    assert code == 0
    records = json.loads(out)
    assert [row["source"] for row in records] == ["Beta", "Alpha"]

    code, out, _ = run(service, ["history", "--limit", "1", "--json"], capsys, monkeypatch)
    assert code == 0
    assert len(json.loads(out)) == 1

    code, out, _ = run(service, ["history", "search", "Alpha", "--json"], capsys, monkeypatch)
    assert code == 0
    assert [row["source"] for row in json.loads(out)] == ["Alpha"]

    code, out, _ = run(service, ["history", "count"], capsys, monkeypatch)
    assert code == 0
    assert out.strip() == "2"

    ident = records[0]["id"]
    code, out, _ = run(service, ["history", "delete", str(ident), "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["deleted"] is True
    code, out, _ = run(service, ["history", "delete", str(ident), "--json"], capsys, monkeypatch)
    assert code == 1
    assert json.loads(out)["deleted"] is False

    code, out, _ = run(service, ["history", "apply-retention", "--json"], capsys, monkeypatch)
    assert code == 0
    payload = json.loads(out)
    assert payload["retention"] == 10
    assert payload["count"] == 1

    code, out, _ = run(service, ["history", "clear", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["deleted"] == 1
    assert service.history.count() == 0

    code, out, _ = run(service, ["history", "list"], capsys, monkeypatch)
    assert code == 0
    assert "No history records." in out
    assert run(service, ["history", "bogus"], capsys, monkeypatch)[0] == 2


# ------------------------------------------------------------------- glossary


def test_glossary_crud_and_search_commands(service, capsys, monkeypatch):
    code, out, _ = run(service, ["glossary", "count"], capsys, monkeypatch)
    assert code == 0
    seed_count = int(out.strip())
    assert seed_count >= 10

    code, out, _ = run(
        service,
        [
            "glossary",
            "add",
            "Hello",
            "سلام",
            "--category",
            "test",
            "--preserve",
            "--json",
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0
    entry = json.loads(out)
    ident = entry["id"]
    assert entry["source"] == "Hello"
    assert entry["target"] == "سلام"
    assert entry["preserve"] is True
    assert entry["category"] == "test"
    assert entry["enabled"] is True

    code, _out, _err = run(service, ["glossary", "add", "Hello", "other"], capsys, monkeypatch)
    assert code == 1

    code, out, _ = run(service, ["glossary", "list", "--json"], capsys, monkeypatch)
    assert code == 0
    assert any(row["source"] == "Hello" for row in json.loads(out))

    code, out, _ = run(service, ["glossary", "search", "Hello", "--json"], capsys, monkeypatch)
    assert code == 0
    assert [row["source"] for row in json.loads(out)] == ["Hello"]

    code, out, _ = run(
        service,
        [
            "glossary",
            "update",
            str(ident),
            "--target",
            "درود",
            "--notes",
            "greeting",
            "--no-enabled",
            "--json",
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0
    updated = json.loads(out)
    assert updated["target"] == "درود"
    assert updated["notes"] == "greeting"
    assert updated["enabled"] is False

    code, out, _ = run(service, ["glossary", "delete", str(ident), "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["deleted"] is True
    code, out, _ = run(service, ["glossary", "delete", str(ident), "--json"], capsys, monkeypatch)
    assert code == 1
    assert json.loads(out)["deleted"] is False

    code, out, _ = run(service, ["glossary", "clear", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["deleted"] >= seed_count
    # The "seeded once" marker survives a manual clear, so seeding is a no-op...
    code, out, _ = run(service, ["glossary", "seed", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["added"] == 0
    assert service.glossary.count() == 0
    # ...until a full data clear removes app_meta (as documented).
    service.db.meta_delete("glossary_seeded")
    code, out, _ = run(service, ["glossary", "seed", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["added"] > 0
    assert service.glossary.count() > 0
    code, out, _ = run(service, ["glossary", "seed", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["added"] == 0

    assert run(service, ["glossary", "delete", "not-an-int"], capsys, monkeypatch)[0] == 2
    assert run(service, ["glossary", "unknown"], capsys, monkeypatch)[0] == 2


def test_glossary_export_import_commands(service, capsys, monkeypatch, tmp_path):
    service.glossary.add("Hello", "سلام", category="test", preserve=True, notes="note")
    service.glossary.add("Bye", "خداحافظ")

    code, out, _ = run(service, ["glossary", "export"], capsys, monkeypatch)
    assert code == 0
    exported = json.loads(out)
    assert {row["source"] for row in exported} >= {"Hello", "Bye"}
    assert all("id" not in row for row in exported)

    code, out, _ = run(service, ["glossary", "export", "--format", "csv"], capsys, monkeypatch)
    assert code == 0
    assert out.splitlines()[0] == "source,target,preserve,case_sensitive,category,notes,enabled"
    assert "Hello" in out

    json_path = tmp_path / "glossary.json"
    code, out, _ = run(
        service,
        ["glossary", "export", "--output", str(json_path), "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    report = json.loads(out)
    assert report["format"] == "json"
    assert report["count"] == len(exported)
    assert json_path.is_file()

    # A .csv output extension selects CSV automatically when --format is omitted.
    auto_csv = tmp_path / "auto.csv"
    code, out, _ = run(
        service, ["glossary", "export", "--output", str(auto_csv)], capsys, monkeypatch
    )
    assert code == 0
    assert auto_csv.read_text(encoding="utf-8").startswith("source,target,")

    csv_path = tmp_path / "glossary.csv"
    code, out, _ = run(
        service,
        ["glossary", "export", "--format", "csv", "--output", str(csv_path), "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    assert json.loads(out)["format"] == "csv"
    assert csv_path.is_file()

    service.glossary.clear()
    code, out, _ = run(
        service, ["glossary", "import", str(json_path), "--json"], capsys, monkeypatch
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["format"] == "json"
    assert payload["imported"] >= 2
    assert service.glossary.get(source="Hello") is not None

    service.glossary.clear()
    # No --format: inferred from the .csv suffix.
    code, out, _ = run(
        service, ["glossary", "import", str(csv_path), "--json"], capsys, monkeypatch
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["format"] == "csv"
    assert service.glossary.get(source="Hello") is not None
    assert service.glossary.get(source="Bye") is not None

    assert run(service, ["glossary", "import", str(tmp_path / "missing.json")], capsys, monkeypatch)[0] == 2
    assert run(service, ["glossary", "export", "--format", "xml"], capsys, monkeypatch)[0] == 2


# ---------------------------------------------------------- style training etc


def test_style_training_and_evaluation(service, capsys, monkeypatch):
    code, out, _ = run(
        service,
        ["style-train", "من خوبم", "--label", "neutral", "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["example"]["label"] == "neutral"
    assert payload["retrained"] is True
    assert service.style_examples.count() == 1

    code, out, _ = run(service, ["style-train", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["retrained"] is True

    code, out, _ = run(service, ["style-eval", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["accuracy"] == 0.9

    code, out, _ = run(
        service, ["style-train", "--label", "colloquial"], capsys, monkeypatch, stdin="من نمی‌دونم"
    )
    assert code == 0
    assert service.style_examples.count() == 2


# ------------------------------------------------------------------ telegram


def test_telegram_commands_never_print_secret(service, capsys, monkeypatch):
    code, out, _ = run(service, ["telegram", "status", "--json"], capsys, monkeypatch)
    assert code == 0
    payload = json.loads(out)
    assert payload["configured"] is False
    assert "token" not in payload
    assert SECRET_TOKEN not in out

    monkeypatch.setattr("getpass.getpass", lambda prompt="": SECRET_TOKEN)
    code, out, _ = run(service, ["telegram", "configure", "--json"], capsys, monkeypatch)
    assert code == 0
    assert service.telegram.configured_token == SECRET_TOKEN
    assert SECRET_TOKEN not in out
    assert "token" not in json.loads(out)
    assert json.loads(out)["configured"] is True

    code, out, _ = run(service, ["telegram", "test", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["ok"] is True
    service.telegram.test_result = {"ok": False, "error": "proxy unreachable"}
    code, out, _ = run(service, ["telegram", "test", "--json"], capsys, monkeypatch)
    assert code == 1
    assert json.loads(out)["ok"] is False

    code, out, _ = run(
        service, ["telegram", "queue", "--message", "hello", "--json"], capsys, monkeypatch
    )
    assert code == 0
    assert json.loads(out)["queued"] is True
    assert service.telegram.queued == [("hello", "test")]

    assert run(service, ["telegram", "start"], capsys, monkeypatch)[0] == 0
    assert run(service, ["telegram", "stop"], capsys, monkeypatch)[0] == 0
    assert service.telegram.started == 1 and service.telegram.stopped == 1
    assert run(service, ["telegram", "bogus"], capsys, monkeypatch)[0] == 2
    assert run(service, ["telegram", "queue"], capsys, monkeypatch)[0] == 2

    service.telegram = None
    code, out, _ = run(service, ["telegram", "status", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out) == {"available": False, "configured": False}
    assert run(service, ["telegram", "test"], capsys, monkeypatch)[0] == 1


# ------------------------------------------------------------ export / import


def test_export_import_settings_and_history(service, capsys, monkeypatch, tmp_path):
    service.settings.set("appearance.theme", "dark")
    service.glossary.add("Custom", "سفارشی")
    run(service, ["translate", "Hello"], capsys, monkeypatch)

    backup_path = tmp_path / "backup.json"
    code, out, _ = run(
        service,
        ["export", "--output", str(backup_path), "--include-history", "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    report = json.loads(out)
    assert report["output"] == str(backup_path)
    assert report["settings"] is True
    assert report["history"] is True
    assert backup_path.is_file()

    raw = json.loads(backup_path.read_text(encoding="utf-8"))
    assert raw["format"] == "fex-backup"
    assert raw["settings"]["appearance"]["theme"] == "dark"
    assert len(raw["history"]) == 1

    service.settings.set("appearance.theme", "light")
    service.history.clear()
    service.glossary.clear()
    code, out, _ = run(
        service,
        ["import", str(backup_path), "--history", "--json"],
        capsys,
        monkeypatch,
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["settings"] == {"imported": True}
    assert payload["glossary"]["imported"] >= 1
    assert payload["history"]["imported"] == 1
    assert service.settings.get("appearance.theme") == "dark"
    assert service.glossary.get(source="Custom") is not None
    assert service.history.count() == 1

    # Export without --output prints the JSON document to stdout.
    code, out, _ = run(service, ["export"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["format"] == "fex-backup"

    assert run(service, ["import", str(tmp_path / "missing.json")], capsys, monkeypatch)[0] == 2
    assert (
        run(
            service,
            ["import", str(backup_path), "--no-settings", "--no-glossary"],
            capsys,
            monkeypatch,
        )[0]
        == 2
    )


def test_clear_data_requires_confirmation_and_keeps_settings(service, capsys, monkeypatch):
    service.settings.set("appearance.theme", "dark")
    run(service, ["translate", "Hello"], capsys, monkeypatch)
    service.glossary.add("Custom", "سفارشی")

    assert run(service, ["clear-data"], capsys, monkeypatch)[0] == 2
    assert service.history.count() == 1

    code, out, _ = run(
        service, ["clear-data", "--yes", "--keep-settings", "--json"], capsys, monkeypatch
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["settings_kept"] is True
    assert service.settings.get("appearance.theme") == "dark"
    assert service.history.count() == 0
    assert service.glossary.count() == 0

    run(service, ["translate", "Again"], capsys, monkeypatch)
    code, _out, _ = run(service, ["clear-data", "--yes"], capsys, monkeypatch)
    assert code == 0
    assert service.settings.get("appearance.theme") == "system"
    assert service.history.count() == 0
    assert service.stats.summary()["translations"] == 0


def test_sqlite_backup_and_restore_commands(service, capsys, monkeypatch, tmp_path):
    run(service, ["translate", "One"], capsys, monkeypatch)
    run(service, ["translate", "Two"], capsys, monkeypatch)
    backup_path = tmp_path / "db-backup.db"
    code, out, _ = run(
        service, ["backup", "--output", str(backup_path), "--json"], capsys, monkeypatch
    )
    assert code == 0
    assert json.loads(out)["backup"] == str(backup_path)
    assert backup_path.is_file()

    service.history.clear()
    assert service.history.count() == 0
    assert run(service, ["restore", str(backup_path)], capsys, monkeypatch)[0] == 2
    assert service.history.count() == 0
    code, out, _ = run(service, ["restore", str(backup_path), "--yes", "--json"], capsys, monkeypatch)
    assert code == 0
    assert json.loads(out)["restored"] == str(backup_path)
    assert service.history.count() == 2


# ------------------------------------------------------------- doctor / serve


def test_doctor_reports_checks_and_fails_without_engine(service, capsys, monkeypatch):
    code, out, _ = run(service, ["doctor", "--json"], capsys, monkeypatch)
    assert code == 0
    payload = json.loads(out)
    assert payload["healthy"] is True
    names = {check["name"] for check in payload["checks"]}
    assert {"python", "database", "engine", "settings", "data_dir"}.issubset(names)
    assert all(check["ok"] for check in payload["checks"] if check["required"])

    service.available = False
    code, out, _ = run(service, ["doctor", "--json"], capsys, monkeypatch)
    assert code == 1
    payload = json.loads(out)
    engine = next(check for check in payload["checks"] if check["name"] == "engine")
    assert engine["ok"] is False
    assert payload["healthy"] is False

    code, out, _ = run(service, ["doctor"], capsys, monkeypatch)
    assert code == 1
    assert "FAIL" in out


def test_serve_binds_loopback_only(service, capsys, monkeypatch):
    import uvicorn

    calls: list[dict] = []

    def fake_run(app, **kwargs):
        calls.append({"app": app, **kwargs})

    monkeypatch.setattr(uvicorn, "run", fake_run)
    code, _out, err = run(
        service, ["serve", "--port", "9999", "--no-access-log"], capsys, monkeypatch
    )
    assert code == 0
    assert len(calls) == 1
    assert calls[0]["host"] == "127.0.0.1"
    assert calls[0]["port"] == 9999
    assert calls[0]["access_log"] is False
    assert calls[0]["app"].state.service is service

    code, _out, err = run(service, ["serve", "--host", "0.0.0.0"], capsys, monkeypatch)
    assert code == 2
    assert "loopback" in err.lower()
    assert len(calls) == 1

    code, _out, _err = run(service, ["serve", "--port", "70000"], capsys, monkeypatch)
    assert code == 2
    code, _out, _err = run(service, ["serve", "--port", "0"], capsys, monkeypatch)
    assert code == 2
    assert len(calls) == 1


def test_cli_package_exports_main():
    import importlib

    module = importlib.import_module("fex.cli.main")
    # The package export is a callable module for both import styles.
    assert callable(cli_entry)
    assert cli_entry is module
    assert callable(module.main)
