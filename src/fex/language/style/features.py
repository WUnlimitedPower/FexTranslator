"""Feature extraction for the Persian style analyzer.

Features are deliberately simple, deterministic and dependency-free:

* ``m:c:<marker>`` / ``m:f:<marker>`` / ``m:n:<marker>`` - weighted marker
  hits (colloquial / formal / neutral lexicons);
* ``w:<word>`` - Persian word unigrams (lets user-labelled examples teach the
  model vocabulary beyond the built-in lexicons);
* ``e2:<ending>`` - two-letter word endings (verb/person endings);
* ``p:<kind>`` - punctuation / dialogue signals;
* ``len:<bucket>`` and ``bias``.

All text is matched after :func:`normalize_with_map` so ZWNJ spellings and
Arabic yeh/kaf variants do not fragment features.
"""

from __future__ import annotations

import re
from collections import Counter

from fex.language.persian import PERSIAN_WORD_RE, split_sentences
from fex.language.style.markers import (
    COLLOQUIAL_MARKERS,
    FORMAL_MARKERS,
    NEUTRAL_MARKERS,
    count_markers,
    normalize_with_map,
)

_WORD_RE = re.compile(PERSIAN_WORD_RE.pattern)
_DIALOGUE_RE = re.compile(r"[«»\"]|^\s*[-–—]|(?:گفت|پرسید|جواب داد|فریاد زد)\s*[:،]", re.MULTILINE)


def extract_features(text: str | None) -> dict[str, float]:
    """Return a sparse feature dict for *text*."""
    raw = "" if text is None else str(text)
    features: dict[str, float] = {"bias": 1.0}
    if not raw.strip():
        return features
    normalized, _mapping = normalize_with_map(raw)

    for prefix, markers in (
        ("c", COLLOQUIAL_MARKERS),
        ("f", FORMAL_MARKERS),
        ("n", NEUTRAL_MARKERS),
    ):
        for key, count in count_markers(normalized, markers).items():
            weight = float(markers.get(key, 1.0))
            features[f"m:{prefix}:{key}"] = min(3, count) * min(3.0, weight)

    words = _WORD_RE.findall(normalized)
    counts = Counter(words)
    for word, count in counts.items():
        if len(word) < 2:
            continue
        features[f"w:{word}"] = 0.6 if count == 1 else min(1.1, 0.6 + 0.15 * (count - 1))
        if len(word) >= 3:
            features[f"e2:{word[-2:]}"] = features.get(f"e2:{word[-2:]}", 0.0) + 0.15 * min(3, count)

    word_count = len(words)
    if word_count <= 5:
        features["len:short"] = 1.0
    elif word_count <= 12:
        features["len:mid"] = 1.0
    else:
        features["len:long"] = 1.0

    punctuation = {
        "p:exclamation": raw.count("!") + raw.count("!"),
        "p:question": raw.count("؟") + raw.count("?"),
        "p:semicolon": raw.count("؛") + raw.count(";"),
        "p:comma": raw.count("،") + raw.count(","),
        "p:ellipsis": raw.count("…") + raw.count("..."),
        "p:guillemet": raw.count("«") + raw.count("»") + raw.count('"'),
    }
    for name, count in punctuation.items():
        if count:
            features[name] = float(min(count, 4)) * 0.5
    if _DIALOGUE_RE.search(raw):
        features["p:dialogue"] = 1.0
    if split_sentences(raw):
        features["p:sentences"] = float(min(len(split_sentences(raw)), 6)) * 0.25
    return features


__all__ = ["extract_features"]
