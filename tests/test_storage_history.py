from __future__ import annotations

import pytest

from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.storage import open_storage
from fex.storage.history import HistoryRepository


@pytest.fixture()
def storage(tmp_path):
    store = open_storage(AppPaths.for_root(tmp_path))
    yield store
    store.close()


def _add_many(storage, count: int, start: int = 0, **fields) -> None:
    for index in range(start, start + count):
        storage.history.add(
            source_text=f"Source {index}",
            translation=f"ترجمه {index}",
            **fields,
        )


def test_open_storage_facade_and_defaults(storage):
    assert storage.db.schema_version == 1
    assert storage.db.schema_version() == 1
    assert storage.settings.retention == 10
    assert storage.glossary.count() > 0
    assert storage.glossary.seeded() is True
    assert storage.history.count() == 0
    assert storage.stats.summary()["translations"] == 0
    names = set(storage.db.table_names())
    assert {
        "settings",
        "history",
        "glossary",
        "style_examples",
        "corrections",
        "usage_stats",
        "activity",
        "schema_version",
    }.issubset(names)
    assert storage.db.integrity_check() == "ok"


def test_default_retention_is_exactly_ten(storage):
    _add_many(storage, 15)
    assert storage.history.count() == 10
    records = storage.history.list()
    assert len(records) == 10
    # Newest first, and the five oldest records were trimmed.
    assert [record.source for record in records] == [
        f"Source {index}" for index in range(14, 4, -1)
    ]


def test_retention_options_enforced_immediately(storage):
    _add_many(storage, 30)
    assert storage.history.count() == 10

    storage.settings.set("history.retention", 25)
    assert storage.history.count() == 10
    _add_many(storage, 20, start=30)
    assert storage.history.count() == 25

    storage.settings.set("history.retention", -1)
    _add_many(storage, 10, start=50)
    assert storage.history.count() == 35

    storage.settings.set("history.retention", 100)
    _add_many(storage, 80, start=60)
    assert storage.history.count() == 100

    storage.settings.set("history.retention", 50)
    assert storage.history.count() == 50  # immediate trim on settings change

    storage.settings.set("history.retention", 10)
    assert storage.history.count() == 10

    storage.settings.set("history.retention", 0)
    assert storage.history.count() == 0
    assert storage.history.add(source_text="disabled", translation="x") is None
    assert storage.history.count() == 0
    assert storage.history.enabled is False

    storage.settings.set("history.retention", 10)
    assert storage.history.add(source_text="enabled", translation="y") is not None
    assert storage.history.count() == 1


def test_invalid_retention_falls_back_to_default(storage):
    storage.settings.set("history.retention", 7)
    assert storage.settings.retention == 10
    assert storage.settings.history_enabled is True


def test_add_fields_roundtrip(storage):
    history_id = storage.history.add(
        source_text="Hello world",
        translation="سلام دنیا",
        style="formal",
        engine="localtranslate",
        quality_score=87.5,
        quality_status="acceptable",
        duration_ms=123.4,
        word_count=2,
        char_count=11,
        segment_count=1,
        rewritten=True,
        meta={"source": "unit-test"},
    )
    assert history_id is not None
    row = storage.history.get(history_id)
    assert row is not None
    assert row["source"] == "Hello world"
    assert row["translation"] == "سلام دنیا"
    assert row.source == "Hello world"
    assert row["style"] == "formal"
    assert row["engine"] == "localtranslate"
    assert row["quality_score"] == 87.5
    assert row["quality_status"] == "acceptable"
    assert row["duration_ms"] == 123.4
    assert row["word_count"] == 2
    assert row["char_count"] == 11
    assert row["segment_count"] == 1
    assert row["rewritten"] is True
    assert row["meta"] == {"source": "unit-test"}

    # Optional explicit timestamps are supported (used by demo/import code).
    created = storage.history.add(
        source_text="Timed",
        translation="زمان‌دار",
        created_at="2024-05-01T10:00:00.000000Z",
        created_ts=1714557600.0,
    )
    timed = storage.history.get(created)
    assert timed["created_at"] == "2024-05-01T10:00:00.000000Z"
    assert timed["created_ts"] == 1714557600.0


def test_search_delete_clear(storage):
    first_id = storage.history.add(
        source_text="Alpha", translation="آلفا", engine="localtranslate"
    )
    storage.history.add(source_text="Beta", translation="بتا", engine="argos")
    assert storage.history.count() == 2

    assert [row.source for row in storage.history.list(search="Alpha")] == ["Alpha"]
    assert [row.source for row in storage.history.list(search="argos")] == ["Beta"]
    assert storage.history.list(limit=1, offset=1)[0].source == "Alpha"

    assert storage.history.delete(first_id) is True
    assert storage.history.delete(first_id) is False
    assert storage.history.count() == 1
    assert storage.history.clear() == 1
    assert storage.history.count() == 0


def test_enforce_retention_direct(storage):
    storage.settings.set("history.retention", -1)
    _add_many(storage, 12)
    assert storage.history.count() == 12
    assert storage.history.enforce_retention(10) == 2
    assert storage.history.count() == 10
    assert storage.history.enforce_retention(0) == 10
    assert storage.history.count() == 0
    # Unsupported values fall back to the documented default of 10.
    _add_many(storage, 12)
    assert storage.history.enforce_retention(7) == 2
    assert storage.history.count() == 10
    with pytest.raises(ValidationError):
        storage.history.enforce_retention("not-an-int")
    assert storage.history.trim(0) == 10
    assert storage.history.count() == 0


def test_import_records_respects_retention(storage):
    storage.settings.set("history.retention", 10)
    records = [
        {
            "source": f"Imported {index}",
            "translation": f"واردشده {index}",
            "created_ts": 1000.0 + index,
            "created_at": f"2024-01-01T00:00:{index:02d}.000000Z",
        }
        for index in range(12)
    ]
    report = storage.history.import_records(records)
    assert report["imported"] == 12
    assert report["trimmed"] == 2
    assert storage.history.count() == 10

    storage.history.import_records(
        [{"source": "Replacement", "translation": "جایگزین"}], replace=True
    )
    assert storage.history.count() == 1
    assert storage.history.list()[0].source == "Replacement"


def test_history_repository_constructor_conventions(tmp_path):
    paths = AppPaths.for_root(tmp_path / "repo")
    first = open_storage(paths)
    try:
        # (db, settings) - the fallback convention used by FexService.
        repo = HistoryRepository(first.db, first.settings)
        assert repo.retention() == 10
        # (paths, db) - the SettingsManager internal convention.
        repo2 = HistoryRepository(paths, first.db)
        assert repo2.count() == first.history.count()
    finally:
        first.close()


def test_stats_survive_disabled_and_cleared_history(storage):
    storage.settings.set("history.retention", 0)
    assert storage.history.add(source_text="not stored", translation="x") is None
    storage.stats.record_translation(
        words=3,
        chars=15,
        segments=1,
        duration_ms=40.0,
        style="natural",
        engine="localtranslate",
        quality_status="acceptable",
    )
    storage.stats.record_translation(
        words=2,
        chars=10,
        segments=1,
        duration_ms=60.0,
        style="formal",
        engine="argos",
        quality_status="needs_review",
    )
    summary = storage.stats.summary()
    assert summary["translations"] == 2
    assert summary["words"] == 5
    assert summary["chars"] == 25
    assert summary["history_independent"] is True
    assert storage.history.count() == 0
    # Clearing history never resets stats.
    storage.history.clear()
    assert storage.stats.summary()["translations"] == 2
