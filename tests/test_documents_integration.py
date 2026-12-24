"""Real-engine integration tests (marked ``integration``).

These tests call LocalTranslate through ``EngineManager``.  They are skipped
automatically when the engine is not installed/available.  Run explicitly with
``pytest -m integration tests/test_documents_integration.py`` or include them
in the full suite; deselect with ``-m 'not integration'``.
"""

from __future__ import annotations

import re

import pytest

from fex.documents import translate_document

pytestmark = pytest.mark.integration

_PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")


def _real_service():
    try:
        from fex.engines.manager import EngineManager
    except Exception as exc:  # pragma: no cover - optional environment
        pytest.skip(f"EngineManager is not importable: {exc}")
    manager = EngineManager()
    try:
        status = manager.status()
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"Engine status is unavailable: {exc}")
    if not getattr(status, "available", False):
        pytest.skip("LocalTranslate engine is not available in this environment")

    class EngineManagerService:
        """Minimal service surface consumed by document jobs."""

        def translate(self, text, options=None, save_history=False):
            return manager.translate(text, options)

    return EngineManagerService()


def test_real_engine_translates_txt_document(tmp_path):
    source = tmp_path / "hello.txt"
    source.write_text("Hello world.\n\nGood morning, my friend.\n", encoding="utf-8")
    out = tmp_path / "hello.fa.txt"
    result = translate_document(
        source,
        out,
        _real_service(),
        checkpoint_dir=tmp_path / "jobs",
    )
    assert result.status == "completed"
    assert result.total_units == 2
    assert result.translated_units == 2
    assert result.failed_units == 0
    text = out.read_text(encoding="utf-8")
    assert _PERSIAN_RE.search(text)
    assert "Hello world." not in text
    # Structure (two paragraphs separated by a blank line) is preserved.
    assert len([part for part in text.split("\n\n") if part.strip()]) == 2
    assert result.checkpoint_path is None
