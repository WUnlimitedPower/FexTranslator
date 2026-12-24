"""Terminology & entity protection (see :mod:`fex.language.terminology.protector`)."""

from fex.language.terminology.protector import (
    TOKEN_STYLES,
    ProtectedText,
    TermProtector,
    format_token,
    normalize_token_style,
)

__all__ = [
    "ProtectedText",
    "TOKEN_STYLES",
    "TermProtector",
    "format_token",
    "normalize_token_style",
]
