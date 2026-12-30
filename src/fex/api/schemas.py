"""Pydantic request/response models for the loopback HTTP API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Hard limits enforced by the local API.  The pipeline has its own configurable
# ``max_input_length``; these are the API's safety rails so one local client
# cannot exhaust memory or occupy the engine indefinitely.
MAX_TEXT_CHARS = 20_000
MAX_BATCH_ITEMS = 20
MAX_BATCH_TOTAL_CHARS = 50_000
MAX_REQUEST_BYTES = 262_144  # 256 KiB JSON body
MAX_GLOSSARY_ITEMS = 500

StyleName = Literal[
    "natural",
    "conversational",
    "strongly_colloquial",
    "neutral",
    "formal",
    "literary",
]
LanguageCode = Literal["en", "fa"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GlossaryTermRequest(_Model):
    """A per-request glossary override; not persisted to the glossary table."""

    source: str = Field(min_length=1, max_length=200, description="Source term to protect or replace.")
    target: str = Field(default="", max_length=500, description="Persian replacement. Empty means protect the source as-is.")
    preserve: bool = Field(default=False, description="Keep the source term unchanged instead of substituting target.")
    case_sensitive: bool = Field(default=False, description="Match the source term case-sensitively.")
    category: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=500)
    enabled: bool = True


class _TranslationRequest(_Model):
    """Fields shared by ``/translate`` and ``/translate/batch``."""

    style: StyleName | None = Field(
        default=None,
        description=(
            "Style preset. Defaults to the configured style: natural, conversational, "
            "strongly_colloquial, neutral, formal, literary."
        ),
    )
    source_language: LanguageCode | None = Field(
        default=None,
        description="Source language. Only English ('en') is supported by the installed engine.",
    )
    target_language: LanguageCode | None = Field(
        default=None,
        description="Target language. Only Persian ('fa') is supported by the installed engine.",
    )
    engine: str | None = Field(
        default=None,
        description="Engine name: auto, localtranslate, or argos (optional). An explicitly requested engine must be available; no silent fallback.",
    )
    threads: int | None = Field(default=None, ge=1, le=256, description="CPU threads override (1–256).")
    options: dict[str, Any] | None = Field(
        default=None,
        description="Extra TranslationOptions fields (batch_size, context, custom_instruction, ...). Unknown keys are rejected.",
    )
    glossary: list[GlossaryTermRequest] | None = Field(
        default=None,
        max_length=MAX_GLOSSARY_ITEMS,
        description=(
            "Per-request glossary entries. When omitted, the saved glossary is used; "
            "an explicit empty list disables glossary use for this request."
        ),
    )
    context: bool | None = Field(
        default=None,
        description=(
            "Pass the segment-context preference to the pipeline. The bundled LocalTranslate "
            "adapter reports supports_context=false, so this currently has no effect on output."
        ),
    )
    save_history: bool = Field(default=True, description="Save each translation to history (respects retention).")
    use_cache: bool = Field(default=True, description="Use the in-memory translation cache.")


class TranslateRequest(_TranslationRequest):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS, description="English source text.")


class BatchTranslateRequest(_TranslationRequest):
    texts: list[Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]] = Field(
        min_length=1,
        max_length=MAX_BATCH_ITEMS,
        description=(
            f"Independent source texts (1–{MAX_BATCH_ITEMS} items, each at most "
            f"{MAX_TEXT_CHARS:,} characters). Total length is capped at {MAX_BATCH_TOTAL_CHARS:,} characters."
        ),
    )

    @model_validator(mode="after")
    def _check_total_length(self) -> "BatchTranslateRequest":
        total = sum(len(text) for text in self.texts)
        if total > MAX_BATCH_TOTAL_CHARS:
            raise ValueError(
                f"Batch total length is {total:,} characters; the maximum is {MAX_BATCH_TOTAL_CHARS:,}."
            )
        return self


class AnalyzeStyleRequest(_Model):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS, description="Persian text to analyse.")


class RewriteRequest(_Model):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS, description="Persian text to rewrite.")
    style: StyleName = Field(default="natural", description="Style preset.")


class CheckQualityRequest(_Model):
    source: str = Field(default="", max_length=MAX_TEXT_CHARS, description="English source (optional but recommended).")
    translation: str = Field(min_length=1, max_length=MAX_TEXT_CHARS, description="Persian translation to score.")
    style: StyleName = Field(default="natural", description="Expected style preset.")


class GlossaryCreateRequest(_Model):
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(default="", max_length=500)
    preserve: bool = False
    case_sensitive: bool = False
    category: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=500)
    enabled: bool = True


class GlossaryUpdateRequest(_Model):
    source: str | None = Field(default=None, min_length=1, max_length=200)
    target: str | None = Field(default=None, max_length=500)
    preserve: bool | None = None
    case_sensitive: bool | None = None
    category: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class GlossaryImportRequest(_Model):
    format: Literal["json", "csv"] = "json"
    data: str = Field(min_length=1, max_length=200_000, description="JSON/CSV document text (not a filesystem path).")
    replace: bool = False


class StyleExampleRequest(_Model):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS, description="Persian example sentence.")
    label: Literal["colloquial", "neutral", "formal"] = "neutral"


class SettingsUpdateRequest(_Model):
    settings: dict[str, Any] | None = None
    # Also accepted: arbitrary dotted keys directly at the top level.  The
    # route reads the raw body so the ``settings`` wrapper is optional.


class HealthResponse(_Model):
    status: str = "ok"
    app: str = "Fex Translator"
    version: str = ""
    engine_available: bool | None = None
    engine_state: str = ""
    offline: bool = True


class BatchTranslateResponse(_Model):
    results: list[dict[str, Any]] = Field(description="One serialized TranslationResult per input text, in order.")
    count: int = Field(description="Number of translated texts.")
    source_language: str = "en"
    target_language: str = "fa"
    style: str = "natural"
    duration_ms: float = 0.0


__all__ = [
    "MAX_TEXT_CHARS",
    "MAX_BATCH_ITEMS",
    "MAX_BATCH_TOTAL_CHARS",
    "MAX_REQUEST_BYTES",
    "MAX_GLOSSARY_ITEMS",
    "StyleName",
    "LanguageCode",
    "GlossaryTermRequest",
    "TranslateRequest",
    "BatchTranslateRequest",
    "AnalyzeStyleRequest",
    "RewriteRequest",
    "CheckQualityRequest",
    "GlossaryCreateRequest",
    "GlossaryUpdateRequest",
    "GlossaryImportRequest",
    "StyleExampleRequest",
    "SettingsUpdateRequest",
    "HealthResponse",
    "BatchTranslateResponse",
]
