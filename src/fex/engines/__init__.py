"""Translation engines for Fex Translator.

``LocalTranslateEngine`` is the primary offline engine (official CLI of the
installed LocalTranslate Flatpak app).  ``ArgosEngine`` is an optional fallback
that only activates when ``argostranslate`` and an en→fa package are installed.
``EngineManager`` resolves ``"auto"`` and serialises all engine calls.

Importing this package never imports heavy optional dependencies such as
``argostranslate``, Qt or the pipeline.
"""

from __future__ import annotations

from .argos import ArgosEngine
from .base import (
    PeakRssSampler,
    TranslationEngine,
    clean_error_text,
    current_rss_bytes,
    resolve_options,
)
from .localtranslate import LocalTranslateEngine
from .manager import DEFAULT_ENGINE_ORDER, EngineManager

__all__ = [
    "ArgosEngine",
    "DEFAULT_ENGINE_ORDER",
    "EngineManager",
    "LocalTranslateEngine",
    "PeakRssSampler",
    "TranslationEngine",
    "clean_error_text",
    "current_rss_bytes",
    "resolve_options",
]
