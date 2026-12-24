"""Persian style analysis, rewriting and marker lexicons."""

from fex.language.style.analyzer import (
    CLASSES,
    METHOD,
    StyleAnalyzer,
    coerce_examples,
    percentages_from_probabilities,
)
from fex.language.style.rewriter import PersianRewriter
from fex.language.style.markers import (
    ALL_MARKERS,
    COLLOQUIAL_MARKERS,
    FORMAL_MARKERS,
    NEUTRAL_MARKERS,
    STRONG_FORMAL_THRESHOLD,
    colloquial_expressions,
    detect_expressions,
    formal_expressions,
    marker_registry,
    normalize_with_map,
)

__all__ = [
    "ALL_MARKERS",
    "CLASSES",
    "COLLOQUIAL_MARKERS",
    "FORMAL_MARKERS",
    "METHOD",
    "NEUTRAL_MARKERS",
    "STRONG_FORMAL_THRESHOLD",
    "PersianRewriter",
    "StyleAnalyzer",
    "coerce_examples",
    "colloquial_expressions",
    "detect_expressions",
    "formal_expressions",
    "marker_registry",
    "normalize_with_map",
    "percentages_from_probabilities",
]
