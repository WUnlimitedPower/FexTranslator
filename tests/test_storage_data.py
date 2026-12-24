from __future__ import annotations

import json

import pytest

from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.storage import open_storage
from fex.storage.errors import NotFoundError


@pytest.fixture()
def storage(tmp_path):
    store = open_storage(AppPaths.for_root(tmp_path))
    yield store
    store.close()


# ---------------------------------------------------------------- style examples


def test_style_examples_labels_and_crud(storage):
    example = storage.style_examples.add("من نمی‌دونم", "colloquial")
    assert example["label"] == "colloquial"
    assert example.text == "من نمی‌دونم"
    assert example.id is not None

    # Exact duplicates are idempotent and keep the same row.
    again = storage.style_examples.add("من نمی‌دونم", "colloquial")
    assert again.id == example.id
    assert storage.style_examples.count() == 1

    # The analyzer's internal name is accepted as an alias.
    alias = storage.style_examples.add("من نمی‌دانم", "conversational")
    assert alias.label == "colloquial"

    storage.style_examples.add("من نمی‌دانم", "neutral")
    storage.style_examples.add("من نمی‌دانم.", "formal")
    assert storage.style_examples.count() == 4
    assert storage.style_examples.count(label="neutral") == 1
    assert [row.label for row in storage.style_examples.list(label="formal")] == ["formal"]
    assert len(storage.style_examples.examples_for_training()) == 4

    with pytest.raises(ValidationError):
        storage.style_examples.add("x", "slang")
    with pytest.raises(ValidationError):
        storage.style_examples.add("   ", "neutral")

    assert storage.style_examples.delete(example.id) is True
    assert storage.style_examples.delete(example.id) is False
    assert storage.style_examples.clear(label="formal") == 1
    assert storage.style_examples.count(label="formal") == 0
    assert storage.style_examples.clear() == 2
    assert storage.style_examples.count() == 0


# ------------------------------------------------------------------- corrections


def test_corrections_crud_search_and_clear(storage):
    with pytest.raises(ValidationError):
        storage.corrections.add("", "", "x")
    with pytest.raises(ValidationError):
        storage.corrections.add("source", "", "")

    record = storage.corrections.add(
        "The quick brown fox",
        "روباه قهوه‌ای سریع",
        "روباه قهوه‌ای تندرو",
        style="natural",
        notes="better adjective",
    )
    assert record.id is not None
    assert record.machine == "روباه قهوه‌ای سریع"
    assert record.corrected == "روباه قهوه‌ای تندرو"
    assert record.style == "natural"
    assert storage.corrections.count() == 1
    assert storage.corrections.get(record.id) == record

    second = storage.corrections.add("Second", "دوم", "دومین", style="formal")
    assert storage.corrections.count() == 2
    assert [row.id for row in storage.corrections.list(style="formal")] == [second.id]
    assert [row.id for row in storage.corrections.list(search="tnd")] == []
    assert [row.id for row in storage.corrections.list(search="تندرو")] == [record.id]
    assert [row.id for row in storage.corrections.search("تندرو")] == [record.id]

    updated = storage.corrections.update(record.id, corrected="روباه قهوه‌ای چابک", notes="v2")
    assert updated.corrected == "روباه قهوه‌ای چابک"
    assert updated.notes == "v2"
    assert updated.machine == "روباه قهوه‌ای سریع"

    with pytest.raises(ValidationError):
        storage.corrections.update(record.id, corrected="")
    with pytest.raises(NotFoundError):
        storage.corrections.require(99999)

    assert storage.corrections.delete(record.id) is True
    assert storage.corrections.delete(record.id) is False
    assert storage.corrections.clear() == 1
    assert storage.corrections.count() == 0


# ------------------------------------------------------------------------- stats


def test_stats_record_summary_and_recent(storage):
    storage.stats.record_translation(
        words=4,
        chars=20,
        segments=2,
        duration_ms=50.0,
        target_words=3,
        target_chars=18,
        style="natural",
        engine="localtranslate",
        quality_status="acceptable",
        history_id=12,
    )
    storage.stats.record_translation(
        words=2,
        chars=10,
        segments=1,
        duration_ms=30.0,
        target_words=2,
        target_chars=11,
        style="formal",
        engine="argos",
        quality_status="needs_review",
    )
    summary = storage.stats.summary()
    assert summary["translations"] == 2
    assert summary["words"] == 6
    assert summary["chars"] == 30
    assert summary["segments"] == 3
    assert summary["duration_ms"] == 80.0
    assert summary["avg_duration_ms"] == 40.0
    assert summary["target_words"] == 5
    assert summary["target_chars"] == 29
    assert summary["styles"] == {"natural": 1, "formal": 1}
    assert summary["engines"] == {"localtranslate": 1, "argos": 1}
    assert summary["quality"]["acceptable"] == 1
    assert summary["quality"]["needs_review"] == 1
    assert summary["activity_count"] == 2
    assert summary["last_activity"]["kind"] == "translation"
    assert summary["history_independent"] is True

    recent = storage.stats.recent(limit=1)
    assert len(recent) == 1
    assert recent[0]["kind"] == "translation"
    assert recent[0].kind == "translation"
    # Recent activity is intentionally content-free: source/translation text
    # and even those keys are absent, only aggregate counters are recorded.
    rows = storage.stats.recent(10)
    blob = json.dumps(rows, ensure_ascii=False)
    assert "source" not in blob
    for row in rows:
        detail = json.loads(row["detail"])
        assert "source" not in detail
        assert "translation" not in detail

    counter_count = len(storage.stats.counters())
    report = storage.stats.reset()
    assert report["counters"] == counter_count
    assert report["activity"] == 2
    assert storage.stats.summary()["translations"] == 0
    assert storage.stats.recent(10) == []


def test_stats_do_not_depend_on_history(storage):
    storage.settings.set("history.retention", 0)
    assert storage.history.add(source_text="x", translation="y") is None
    storage.stats.record_translation(words=1, chars=1, segments=1, duration_ms=1)
    assert storage.history.count() == 0
    assert storage.stats.summary()["translations"] == 1
    storage.stats.record_translation(words=1, chars=1, segments=1, duration_ms=1)
    storage.history.clear()
    assert storage.stats.summary()["translations"] == 2


def test_record_alias(storage):
    record = storage.stats.record(words=2, chars=7, segments=1, duration_ms=3.0)
    assert record["words"] == 2
    assert storage.stats.summary()["translations"] == 1
    assert storage.stats.summary()["words"] == 2


def test_record_activity_is_content_free_and_resettable(storage):
    record = storage.stats.record_activity(
        "maintenance", "Ran doctor", detail={"ok": True}, meta={"source": "cli"}
    )
    assert record["kind"] == "maintenance"
    assert record["message"] == "Ran doctor"
    assert record["meta"] == {"source": "cli"}
    assert storage.stats.count_activity() == 1
    assert storage.stats.recent(5)[0]["id"] == record["id"]
    storage.stats.reset()
    assert storage.stats.count_activity() == 0
