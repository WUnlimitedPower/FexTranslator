"""Pydantic request/response models for the loopback HTTP API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class TranslateRequest(_Model):
    text: str = Field(min_length=1, description="English source text.")
    style: str | None = Field(
        default=None,
        description="Style preset: natural, conversational, strongly_colloquial, neutral, formal, literary.",
    )
    engine: str | None = Field(default=None, description="Engine name. Defaults to the configured engine.")
    threads: int | None = Field(default=None, ge=1, le=256, description="CPU threads override.")
    options: dict[str, Any] | None = Field(
        default=None, description="Extra TranslationOptions fields (style/engine/cpu_threads/...)."
    )
    save_history: bool = True
    use_cache: bool = True


class AnalyzeStyleRequest(_Model):
    text: str = Field(min_length=1, description="Persian text to analyse.")


class RewriteRequest(_Model):
    text: str = Field(min_length=1, description="Persian text to rewrite.")
    style: str = Field(default="natural", description="Style preset.")


class CheckQualityRequest(_Model):
    source: str = Field(default="", description="English source (optional but recommended).")
    translation: str = Field(min_length=1, description="Persian translation to score.")
    style: str = Field(default="natural", description="Expected style preset.")


class GlossaryCreateRequest(_Model):
    source: str = Field(min_length=1)
    target: str = ""
    preserve: bool = False
    case_sensitive: bool = False
    category: str = ""
    notes: str = ""
    enabled: bool = True


class GlossaryUpdateRequest(_Model):
    source: str | None = None
    target: str | None = None
    preserve: bool | None = None
    case_sensitive: bool | None = None
    category: str | None = None
    notes: str | None = None
    enabled: bool | None = None


class GlossaryImportRequest(_Model):
    format: Literal["json", "csv"] = "json"
    data: str = Field(min_length=1, description="JSON/CSV document text (not a filesystem path).")
    replace: bool = False


class StyleExampleRequest(_Model):
    text: str = Field(min_length=1, description="Persian example sentence.")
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


__all__ = [
    "TranslateRequest",
    "AnalyzeStyleRequest",
    "RewriteRequest",
    "CheckQualityRequest",
    "GlossaryCreateRequest",
    "GlossaryUpdateRequest",
    "GlossaryImportRequest",
    "StyleExampleRequest",
    "SettingsUpdateRequest",
    "HealthResponse",
]
