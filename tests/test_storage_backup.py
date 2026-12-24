from __future__ import annotations

import json
import os
import stat

import pytest

from fex.core.errors import StorageError, ValidationError
from fex.core.paths import AppPaths
from fex.storage import open_storage
from fex.storage.backup import (
    BACKUP_FORMAT,
    backup_database,
    clear_data,
    export_backup,
    export_to_file,
    import_backup,
    read_backup_file,
    restore_database,
    write_backup_file,
)


@pytest.fixture()
def storage(tmp_path):
    store = open_storage(AppPaths.for_root(tmp_path))
    yield store
    store.close()


def _populate(storage) -> None:
    storage.settings.set("appearance.theme", "dark")
    storage.glossary.add("Roundtrip", "رفت‌وبرگشت", category="test", preserve=True)
    storage.history.add(
        source_text="Hello",
        translation="سلام",
        style="natural",
        engine="localtranslate",
    )
    storage.history.add(
        source_text="World",
        translation="دنیا",
        style="formal",
        engine="argos",
    )
    storage.style_examples.add("من خوبم", "colloquial")
    storage.corrections.add("Hello", "سلام", "درود")
    storage.stats.record_translation(words=1, chars=5, segments=1, duration_ms=10)


def test_export_backup_contains_expected_sections(storage):
    _populate(storage)
    payload = export_backup(
        storage,
        include_history=True,
        include_style_examples=True,
        include_corrections=True,
    )
    assert payload["format"] == BACKUP_FORMAT
    assert payload["version"] == 1
    assert payload["app"] == "Fex Translator"
    assert payload["settings"]["appearance"]["theme"] == "dark"
    assert any(row["source"] == "Roundtrip" for row in payload["glossary"])
    assert len(payload["history"]) == 2
    assert len(payload["style_examples"]) == 1
    assert len(payload["corrections"]) == 1
    assert payload["counts"]["history"] == 2
    # No secret material is part of the portable backup.
    blob = json.dumps(payload, ensure_ascii=False)
    assert "token" not in blob

    minimal = export_backup(storage)
    assert "history" not in minimal
    assert "style_examples" not in minimal
    assert "corrections" not in minimal


def test_json_backup_roundtrip(storage, tmp_path):
    _populate(storage)
    payload = export_backup(
        storage,
        include_history=True,
        include_style_examples=True,
        include_corrections=True,
    )
    path = tmp_path / "exports" / "fex-backup.json"
    written = write_backup_file(path, payload)
    assert written == path
    assert path.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert read_backup_file(path)["format"] == BACKUP_FORMAT

    # Wipe user data but keep settings, then restore everything.
    clear_data(storage, keep_settings=True)
    assert storage.history.count() == 0
    assert storage.glossary.count() == 0
    assert storage.style_examples.count() == 0
    assert storage.corrections.count() == 0
    assert storage.glossary.seeded() is False

    report = import_backup(
        storage,
        path,
        import_settings=True,
        import_glossary=True,
        import_history=True,
        replace_glossary=True,
        replace_history=True,
    )
    assert report["settings"] == {"imported": True}
    assert report["glossary"]["imported"] >= 1
    assert report["history"]["imported"] == 2
    assert storage.settings.get("appearance.theme") == "dark"
    assert storage.glossary.get(source="Roundtrip") is not None
    assert storage.history.count() == 2
    assert storage.style_examples.count() == 1
    assert storage.corrections.count() == 1


def test_import_backup_selective_sections(storage, tmp_path):
    _populate(storage)
    path = export_to_file(storage, tmp_path / "backup.json", include_history=True)
    storage.settings.set("appearance.theme", "light")
    storage.glossary.clear()

    report = import_backup(
        storage,
        path,
        import_settings=False,
        import_glossary=True,
        import_history=False,
        replace_glossary=True,
    )
    assert report["settings"] == {}
    assert report["history"] == {}
    assert storage.settings.get("appearance.theme") == "light"  # untouched
    assert storage.glossary.get(source="Roundtrip") is not None
    assert storage.history.count() == 2  # untouched

    # An explicit "nothing to import" document is rejected.
    empty = write_backup_file(tmp_path / "empty.json", {"format": BACKUP_FORMAT})
    with pytest.raises(ValidationError):
        import_backup(storage, empty)
    bad = write_backup_file(
        tmp_path / "bad.json", {"format": "some-other-tool", "settings": {}}
    )
    with pytest.raises(ValidationError):
        import_backup(storage, bad)


def test_backup_file_validation(tmp_path):
    with pytest.raises(StorageError):
        read_backup_file(tmp_path / "missing.json")
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{not json", encoding="utf-8")
    with pytest.raises(StorageError):
        read_backup_file(invalid)
    array = tmp_path / "array.json"
    array.write_text("[]", encoding="utf-8")
    with pytest.raises(StorageError):
        read_backup_file(array)
    with pytest.raises(ValidationError):
        write_backup_file(tmp_path / "x.json", ["not", "a", "mapping"])  # type: ignore[arg-type]


def test_clear_data_keep_and_full(storage):
    _populate(storage)
    report = clear_data(storage, keep_settings=True)
    assert report["settings_kept"] is True
    assert report["database"]["history"] >= 0
    assert storage.settings.get("appearance.theme") == "dark"
    assert storage.history.count() == 0
    assert storage.glossary.count() == 0
    assert storage.stats.summary()["translations"] == 0
    assert storage.style_examples.count() == 0
    assert storage.corrections.count() == 0
    assert storage.glossary.seeded() is False

    _populate(storage)
    clear_data(storage, keep_settings=False)
    # Settings are reset to defaults and immediately persisted again.
    assert storage.settings.get("appearance.theme") == "system"
    row = storage.db.fetch_one("SELECT value FROM settings WHERE key = 'app'")
    assert row is not None
    assert storage.settings.get("history.retention") == 10
    assert storage.db.meta_get("glossary_seeded") is None


def test_sqlite_backup_and_restore(storage, tmp_path):
    _populate(storage)
    target = tmp_path / "manual-backup.db"
    backup_path = backup_database(storage, target)
    assert backup_path == target
    assert backup_path.is_file()
    assert storage.db.integrity_check() == "ok"

    storage.history.clear()
    storage.glossary.clear()
    storage.settings.set("appearance.theme", "light")
    assert storage.history.count() == 0
    assert storage.glossary.count() == 0

    restore_database(storage, backup_path)
    assert storage.history.count() == 2
    assert storage.glossary.get(source="Roundtrip") is not None
    assert storage.settings.get("appearance.theme") == "dark"
    # A safety copy of the pre-restore database is always kept.
    safety = list((storage.paths.data_dir / "backups").glob("pre-restore-*.db"))
    assert safety

    with pytest.raises(StorageError):
        restore_database(storage, tmp_path / "does-not-exist.db")


def test_storage_facade_backup_helpers(storage, tmp_path):
    _populate(storage)
    payload = storage.export_backup(include_history=True)
    json_path = write_backup_file(tmp_path / "facade.json", payload)
    sqlite_path = storage.backup(tmp_path / "facade.db")
    assert sqlite_path.is_file()

    storage.clear(keep_settings=True)
    assert storage.history.count() == 0
    assert storage.settings.get("appearance.theme") == "dark"

    report = storage.import_backup(json_path, import_history=True)
    assert report["history"]["imported"] == 2
    assert storage.history.count() == 2

    storage.history.clear()
    storage.restore(sqlite_path)
    assert storage.history.count() == 2
    assert storage.settings.get("appearance.theme") == "dark"


def test_database_backup_includes_wal_changes(storage, tmp_path):
    _populate(storage)
    backup_path = storage.db.backup(tmp_path / "wal-backup.db")
    copy = open_storage(AppPaths.for_root(tmp_path / "copy"))
    try:
        restore_database(copy, backup_path)
        assert copy.history.count() == 2
        assert copy.glossary.get(source="Roundtrip") is not None
        assert copy.settings.get("appearance.theme") == "dark"
    finally:
        copy.close()
