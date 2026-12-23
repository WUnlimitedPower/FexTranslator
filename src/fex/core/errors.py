"""Exception hierarchy used across Fex Translator."""

from __future__ import annotations


class FexError(Exception):
    """Base class for all expected Fex errors."""


class ValidationError(FexError):
    """Input is empty, too long, or otherwise invalid."""


class EngineError(FexError):
    """Base class for translation-engine failures."""


class EngineUnavailableError(EngineError):
    """The requested engine or its local model is not available."""


class EngineTimeoutError(EngineError):
    """The engine did not finish within its deadline."""


class TranslationError(FexError):
    """The pipeline could not produce a translation."""


class StorageError(FexError):
    """Local persistence failed."""


class DocumentError(FexError):
    """A document could not be imported or exported."""


class DocumentFormatError(DocumentError):
    """Unsupported or malformed document."""


class JobError(FexError):
    """A long-running document job could not be created or resumed."""


class SecurityError(FexError):
    """A security-sensitive operation failed safely."""
