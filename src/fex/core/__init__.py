"""Shared contracts, paths, errors and settings schema for Fex Translator."""

from __future__ import annotations

from .contracts import (  # noqa: F401
    STYLE_CLASSES,
    STYLE_LABELS,
    STYLE_PRESETS,
    GlossaryEntry,
    ProtectionReport,
    QualityResult,
    StyleResult,
    TranslationOptions,
    TranslationResult,
)
from .errors import (  # noqa: F401
    DocumentError,
    EngineError,
    EngineUnavailableError,
    FexError,
    StorageError,
    TranslationError,
    ValidationError,
)
from .paths import AppPaths  # noqa: F401
