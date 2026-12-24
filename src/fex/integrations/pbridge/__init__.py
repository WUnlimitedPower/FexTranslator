"""PBridge-backed Telegram reporting integration for Fex Translator.

Importing this package must not perform network I/O or install a SOCKS socket
monkey-patch; only :class:`TelegramService` operations that explicitly spawn the
reporter/connection-test subprocess do any Telegram traffic.
"""

from .service import TelegramService
from .token_store import (
    TokenValidationError,
    is_valid_token,
    mask_token,
    validate_token,
)

__all__ = [
    "TelegramService",
    "TokenValidationError",
    "validate_token",
    "is_valid_token",
    "mask_token",
]
