"""Persian language subsystem for Fex Translator.

Public modules (stable integration API):

* :mod:`fex.language.terminology` - ``TermProtector``, ``ProtectedText``
* :mod:`fex.language.normalization` - ``normalize_persian``, ``NormalizationOptions``
* :mod:`fex.language.style` - ``StyleAnalyzer``, ``PersianRewriter``
* :mod:`fex.language.quality` - ``QualityChecker``
* :mod:`fex.language.persian` - shared character/sentence helpers
"""

from fex.language.normalization import NormalizationOptions, normalize_persian
from fex.language.quality import QualityChecker
from fex.language.style import PersianRewriter, StyleAnalyzer
from fex.language.terminology import ProtectedText, TermProtector

__all__ = [
    "NormalizationOptions",
    "PersianRewriter",
    "ProtectedText",
    "QualityChecker",
    "StyleAnalyzer",
    "TermProtector",
    "normalize_persian",
]
