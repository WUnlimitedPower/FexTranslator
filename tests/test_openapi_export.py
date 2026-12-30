"""The committed OpenAPI document must match the real FastAPI app."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from fex.api.server import create_app
from fex.core.paths import AppPaths

ROOT = Path(__file__).resolve().parent.parent


def test_committed_openapi_matches_application() -> None:
    with tempfile.TemporaryDirectory(prefix="fex-openapi-test-") as tmp:
        spec = create_app(paths=AppPaths.for_root(Path(tmp))).openapi()
    committed = json.loads((ROOT / "docs" / "openapi.json").read_text("utf-8"))
    assert committed == spec
    assert committed["info"]["title"] == "Fex Translator API"
    assert "/translate" in committed["paths"]
    assert "/translate/batch" in committed["paths"]
    assert committed["servers"][0]["url"].startswith("http://127.0.0.1:")
    batch = committed["components"]["schemas"]["BatchTranslateRequest"]
    assert batch["properties"]["texts"]["maxItems"] == 20
    assert batch["properties"]["texts"]["minItems"] == 1
    single = committed["components"]["schemas"]["TranslateRequest"]
    assert single["properties"]["text"]["maxLength"] == 20_000


def test_openapi_declares_limits_and_partial_translation_fields() -> None:
    with tempfile.TemporaryDirectory(prefix="fex-openapi-test-") as tmp:
        spec = create_app(paths=AppPaths.for_root(Path(tmp))).openapi()
    params = spec["components"]["schemas"]["BatchTranslateRequest"]["properties"]

    def enum_of(prop: dict) -> list[str]:
        for branch in prop.get("anyOf", [prop]):
            if "enum" in branch:
                return branch["enum"]
        raise AssertionError(f"no enum in {prop}")

    assert enum_of(params["source_language"]) == ["en", "fa"]
    assert enum_of(params["target_language"]) == ["en", "fa"]
    assert enum_of(params["style"]) == [
        "natural",
        "conversational",
        "strongly_colloquial",
        "neutral",
        "formal",
        "literary",
    ]
    assert "glossary" in params
    assert "context" in params
