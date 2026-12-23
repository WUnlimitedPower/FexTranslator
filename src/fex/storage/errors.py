"""Storage-layer specific exceptions.

They all derive from :class:`fex.core.errors.StorageError` so callers that only
know the core hierarchy keep working.
"""

from __future__ import annotations

from fex.core.errors import StorageError


class DuplicateEntryError(StorageError):
    """A record with the same unique key already exists."""


class NotFoundError(StorageError):
    """The requested record does not exist."""


__all__ = ["DuplicateEntryError", "NotFoundError"]
