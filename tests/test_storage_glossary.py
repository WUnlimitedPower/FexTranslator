from __future__ import annotations

import json
from pathlib import Path

import pytest

from fex.core.contracts import GlossaryEntry
from fex.core.errors import ValidationError
from fex.core.paths import AppPaths
from fex.storage import open_storage
from fex.storage.errors import DuplicateEntryError, NotFoundError
from fex.storage.glossary import DEFAULT_GLOSSARY, GlossaryRecord


@pytest.fixture()
def storage(tmp_path):
    store = open_storage(AppPaths.for_root(tmp_path))
    yield store
    store.close()


def test_defaults_seed_once_per_fresh_database(tmp_path):
    paths = AppPaths.for_root(tmp_path)
    store = open_storage(paths)
    count = store.glossary.count()
    assert count == len(DEFAULT_GLOSSARY)
    assert store.glossary.seeded() is True
    assert store.glossary.seed_defaults() == 0
    assert store.glossary.count() == count

    # Clearing the table by hand does not re-seed while the marker exists.
    store.glossary.clear()
    assert store.glossary.seed_defaults() == 0
    assert store.glossary.count() == 0
    store.close()

    reopened = open_storage(paths)
    assert reopened.glossary.count() == 0
    assert reopened.glossary.seeded() is True
    reopened.close()

    # A full data clear removes app_meta, so defaults are re-created once.
    cleared = open_storage(paths)
    cleared.db.clear_all()
    assert cleared.glossary.seeded() is False
    assert cleared.glossary.seed_defaults() == len(DEFAULT_GLOSSARY)
    assert cleared.glossary.count() == len(DEFAULT_GLOSSARY)
    cleared.close()


def test_glossary_crud_and_fields(storage):
    entry = storage.glossary.add(
        "API",
        "ای‌پی‌آی",
        preserve=True,
        case_sensitive=True,
        category="tech",
        notes="Keep the acronym exact.",
    )
    assert isinstance(entry, GlossaryRecord)
    assert isinstance(entry, GlossaryEntry)
    assert entry.id is not None
    assert entry["source"] == "API"
    assert entry.get("target") == "ای‌پی‌آی"
    assert entry.preserve is True
    assert entry.case_sensitive is True
    assert entry.category == "tech"
    assert entry.notes == "Keep the acronym exact."
    assert entry.enabled is True
    assert entry.to_dict()["source"] == "API"

    assert storage.glossary.get(entry.id) == entry
    assert storage.glossary.get(source="API") == entry
    assert storage.glossary.get(source="missing") is None
    assert storage.glossary.get() is None

    with pytest.raises(DuplicateEntryError):
        storage.glossary.add("API", "other")
    with pytest.raises(ValidationError):
        storage.glossary.add("   ", "x")

    updated = storage.glossary.update(
        entry.id, target="ای پی آی", notes="updated", category="acronym"
    )
    assert updated.target == "ای پی آی"
    assert updated.notes == "updated"
    assert updated.category == "acronym"
    assert updated.preserve is True

    with pytest.raises(NotFoundError):
        storage.glossary.update(99999, target="x")
    with pytest.raises(DuplicateEntryError):
        other = storage.glossary.add("Other", "دیگر")
        storage.glossary.update(other.id, source="API")

    assert storage.glossary.delete(entry.id) is True
    assert storage.glossary.delete(entry.id) is False
    assert storage.glossary.get(entry.id) is None


def test_add_accepts_mapping_and_entry_objects(storage):
    entry = GlossaryEntry(
        source="Mana",
        target="مانا",
        preserve=False,
        case_sensitive=True,
        category="game",
        notes="resource",
    )
    created = storage.glossary.add(entry)
    assert created.source == "Mana"
    assert created.target == "مانا"
    assert created.case_sensitive is True
    assert created.category == "game"

    created2 = storage.glossary.add({"source": "Quest", "target": "مأموریت"})
    assert created2.source == "Quest"
    assert created2.target == "مأموریت"
    assert created2.enabled is True


def test_list_search_filter_and_count(storage):
    storage.glossary.clear()
    storage.glossary.add("Gamma", "گاما", category="letters", notes="note-three")
    storage.glossary.add("Alpha", "آلفا", category="letters", notes="first")
    beta = storage.glossary.add("Beta", "بتا", category="greek")
    storage.glossary.add("Delta", "دلتا", category="letters", enabled=False)

    assert [row.source for row in storage.glossary.list()] == [
        "Alpha",
        "Beta",
        "Delta",
        "Gamma",
    ]
    assert [row.source for row in storage.glossary.list(category="letters")] == [
        "Alpha",
        "Delta",
        "Gamma",
    ]
    assert [row.source for row in storage.glossary.list(enabled_only=True)] == [
        "Alpha",
        "Beta",
        "Gamma",
    ]
    assert [row.source for row in storage.glossary.search("بتا")] == ["Beta"]
    assert [row.source for row in storage.glossary.search("note-")] == ["Gamma"]
    assert [row.source for row in storage.glossary.search("letter")] == [
        "Alpha",
        "Delta",
        "Gamma",
    ]
    assert storage.glossary.count() == 4
    assert storage.glossary.count(enabled_only=True) == 3
    assert storage.glossary.count(category="letters") == 3
    assert storage.glossary.count(category="letters", enabled_only=True) == 2
    assert storage.glossary.enabled_entries() and all(
        row.enabled for row in storage.glossary.enabled_entries()
    )
    assert beta.enabled is True


def test_export_json_and_csv_roundtrip(storage, tmp_path):
    storage.glossary.clear()
    storage.glossary.add(
        "Hello, world",
        "سلام، دنیا",
        preserve=True,
        case_sensitive=True,
        category="greeting",
        notes="with, comma",
    )
    storage.glossary.add("Bye", "خداحافظ")

    json_path = tmp_path / "glossary.json"
    exported = storage.glossary.export_json(json_path)
    assert json_path.is_file()
    assert len(exported) == 2
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed == exported
    assert {row["source"] for row in parsed} == {"Bye", "Hello, world"}
    assert all("id" not in row for row in parsed)

    csv_path = tmp_path / "glossary.csv"
    csv_text = storage.glossary.export_csv(csv_path)
    assert csv_path.is_file()
    assert csv_text.splitlines()[0] == (
        "source,target,preserve,case_sensitive,category,notes,enabled"
    )
    assert "Hello, world" in csv_text  # quoted because of the comma
    assert "true" in csv_text and "false" in csv_text

    # JSON roundtrip: existing source terms are updated, not duplicated.
    storage.glossary.add("Stale", "کهنه")
    report = storage.glossary.import_json(json_path)
    assert report["imported"] == 2
    assert report["created"] == 0
    assert report["updated"] == 2
    assert storage.glossary.get(source="Hello, world").preserve is True

    storage.glossary.add("Only local", "محلی")
    report = storage.glossary.import_csv(csv_path, replace=True)
    assert report["imported"] == 2
    assert report["removed"] >= 3
    assert {row.source for row in storage.glossary.list()} == {
        "Hello, world",
        "Bye",
    }
    hello = storage.glossary.get(source="Hello, world")
    assert hello is not None
    assert hello.preserve is True
    assert hello.case_sensitive is True
    assert hello.category == "greeting"
    assert hello.notes == "with, comma"


def test_import_accepts_backup_document_and_empty_marker(storage):
    storage.glossary.clear()
    payload = {"format": "fex-backup", "glossary": [{"source": "One", "target": "یک"}]}
    report = storage.glossary.import_json(json.dumps(payload))
    assert report["created"] == 1
    assert storage.glossary.get(source="One").target == "یک"

    report = storage.glossary.import_json('[{"source": "Two", "target": "دو"}]', replace=True)
    assert report["removed"] == 1
    assert {row.source for row in storage.glossary.list()} == {"Two"}


def test_export_and_import_file_convenience(storage, tmp_path):
    storage.glossary.clear()
    storage.glossary.add("Convenience", "راحتی")
    json_path = storage.glossary.export(tmp_path / "g.json", format="json")
    assert isinstance(json_path, Path)
    assert json_path.is_file()
    csv_path = storage.glossary.export(tmp_path / "g.csv", format="csv")
    assert isinstance(csv_path, Path)
    assert csv_path.read_text(encoding="utf-8").startswith("source,target,")

    storage.glossary.clear()
    report = storage.glossary.import_file(json_path)
    assert report["created"] == 1
    assert storage.glossary.get(source="Convenience") is not None

    storage.glossary.clear()
    report = storage.glossary.import_file(csv_path)
    assert report["created"] == 1
    assert storage.glossary.get(source="Convenience") is not None
    with pytest.raises(ValidationError):
        storage.glossary.import_file(tmp_path / "missing.csv")


def test_import_invalid_payloads_raise(storage):
    with pytest.raises(ValidationError):
        storage.glossary.import_json("")
    with pytest.raises(ValidationError):
        storage.glossary.import_json("{not json")
    with pytest.raises(ValidationError):
        storage.glossary.import_json('{"glossary": "not-a-list"}')
    with pytest.raises(ValidationError):
        storage.glossary.import_csv("")


def test_csv_aliases_and_invalid_rows(storage):
    storage.glossary.clear()
    csv_text = (
        "english,persian,case,note\n"
        "Save,ذخیره,true,ui term\n"
        ",بدون‌منبع,false,skipped\n"
    )
    report = storage.glossary.import_csv(csv_text)
    assert report["created"] == 1
    assert report["skipped"] == 1
    entry = storage.glossary.get(source="Save")
    assert entry.target == "ذخیره"
    assert entry.case_sensitive is True
    assert entry.notes == "ui term"
