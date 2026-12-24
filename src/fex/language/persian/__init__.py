"""Shared Persian text utilities used by every ``fex.language`` module.

These helpers are intentionally dependency-free (standard library only) so
normalization, terminology protection, style analysis and quality assessment
can all agree on one notion of "Persian letter", sentence boundaries and basic
character clean-up without importing each other.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Iterator, Sequence

# ---------------------------------------------------------------------------
# Character classes
# ---------------------------------------------------------------------------
ZWNJ = "\u200c"  # zero-width non-joiner (نیم‌فاصله)
ZWJ = "\u200d"
TATWEEL = "\u0640"

# Arabic block letters (Persian uses a subset plus four extra letters).
PERSIAN_LETTER_CLASS = (
    "\u0621-\u063A"  # hamza .. ghain
    "\u0641-\u064A"  # feh .. yeh
    "\u066E-\u06D3"  # extended Arabic/Persian letters
    "\u06FA-\u06FF"  # more Persian letters
    "\u0750-\u077F"
    "\u08A0-\u08FF"
)
PERSIAN_DIGITS = "\u06F0-\u06F9"  # ۰-۹
ARABIC_DIGITS = "\u0660-\u0669"  # ٠-٩
DIGIT_CLASS = f"0-9{PERSIAN_DIGITS}{ARABIC_DIGITS}"

PERSIAN_LETTER_RE = re.compile(f"[{PERSIAN_LETTER_CLASS}]")
PERSIAN_WORD_RE = re.compile(f"[{PERSIAN_LETTER_CLASS}][{PERSIAN_LETTER_CLASS}\u200c]*")
# Word characters including ZWNJ; used for "is this a boundary" checks.
PERSIAN_BOUNDARY = f"[{PERSIAN_LETTER_CLASS}0-9A-Za-z_\u200c]"

LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*")
SENTENCE_END_CHARS = ".!?؟…"
# Characters that may legitimately follow a sentence-final punctuation mark.
CLOSING_CHARS = "\"'”’»)]}"

# Mapping of Arabic variants to their Persian equivalents, applied by
# normalization and by comparison helpers.
ARABIC_TO_PERSIAN = {
    "\u064A": "\u06CC",  # ي -> ی
    "\u0649": "\u06CC",  # ى -> ی
    "\u06D2": "\u06CC",  # ے -> ی
    "\u0643": "\u06A9",  # ك -> ک
    "\u06C1": "\u0647",  # ہ -> ه
    "\u06BE": "\u0647",  # ھ -> ه
    "\u0640": "",  # tatweel is removed, not mapped
    # Arabic presentation forms for yeh/kaf (rare, but cheap to fix).
    "\uFEF1": "\u06CC",
    "\uFEF2": "\u06CC",
    "\uFEF3": "\u06CC",
    "\uFEF4": "\u06CC",
    "\uFEDF": "\u06CC",
    "\uFEE0": "\u06CC",
    "\uFEEF": "\u06CC",
    "\uFEF0": "\u06CC",
    "\uFED9": "\u06A9",
    "\uFEDA": "\u06A9",
    "\uFEDB": "\u06A9",
    "\uFEDC": "\u06A9",
}
_ARABIC_TO_PERSIAN_TABLE = str.maketrans(ARABIC_TO_PERSIAN)

# Arabic diacritics / harakat.
DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED]")


def has_persian(text: str | None) -> bool:
    """Return True when *text* contains at least one Persian/Arabic letter."""
    return bool(text) and bool(PERSIAN_LETTER_RE.search(str(text)))


def has_latin_letters(text: str | None) -> bool:
    return bool(text) and bool(re.search(r"[A-Za-z]", str(text)))


def fix_arabic_letters(text: str) -> str:
    """Map Arabic yeh/kaf variants to Persian and drop tatweel."""
    if not text:
        return text or ""
    return text.translate(_ARABIC_TO_PERSIAN_TABLE)


def remove_tatweel(text: str) -> str:
    return (text or "").replace(TATWEEL, "")


def remove_diacritics(text: str) -> str:
    return DIACRITICS_RE.sub("", text or "")


def normalize_for_matching(text: str | None) -> str:
    """Light normalization used when comparing strings for presence/equality.

    - Arabic yeh/kaf -> Persian, tatweel removed
    - ZWNJ / ZWJ removed
    - Persian/Arabic punctuation folded to spaces (keeps letters/digits)
    - whitespace collapsed to single spaces and stripped
    """
    if not text:
        return ""
    value = fix_arabic_letters(str(text))
    value = value.replace(ZWNJ, "").replace(ZWJ, "")
    value = re.sub(r"[،؛؟!.,:;\"'«»“”„()\[\]{}<>|/\\_\-–—…]+", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip().lower()


def collapse_whitespace(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text or "").strip()


# ---------------------------------------------------------------------------
# Persian digit helpers
# ---------------------------------------------------------------------------
_DIGIT_TRANS = {ord(ch): str(i) for i, ch in enumerate("۰۱۲۳۴۵۶۷۸۹")}
_DIGIT_TRANS.update({ord(ch): str(i) for i, ch in enumerate("٠١٢٣٤٥٦٧٨٩")})


def to_ascii_digits(text: str) -> str:
    """Convert Persian/Arabic-Indic digits to ASCII digits (for parsing)."""
    return (text or "").translate(_DIGIT_TRANS)


def digits_to_int(text: str, default: int | None = None) -> int | None:
    try:
        return int(to_ascii_digits(str(text).strip()))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Sentence splitting
# ---------------------------------------------------------------------------
def _split_line_sentences(line: str, end_chars: str, *, decimal_dot: bool = True) -> list[str]:
    """Split one line at sentence-final punctuation, keeping the punctuation."""
    line = line.strip()
    if not line:
        return []
    out: list[str] = []
    n = len(line)
    start = 0
    i = 0
    while i < n:
        ch = line[i]
        if ch in end_chars:
            if (
                decimal_dot
                and ch == "."
                and i > 0
                and i + 1 < n
                and line[i - 1].isdigit()
                and line[i + 1].isdigit()
            ):
                i += 1
                continue
            end = i + 1
            while end < n and line[end] in end_chars:
                end += 1
            while end < n and line[end] in CLOSING_CHARS:
                end += 1
            if end < n and not line[end].isspace():
                i += 1
                continue
            seg = line[start:end].strip()
            if seg:
                out.append(seg)
            start = end
            while start < n and line[start].isspace():
                start += 1
            i = start
            continue
        i += 1
    rest = line[start:].strip()
    if rest:
        out.append(rest)
    return out


def split_sentences(text: str | None) -> list[str]:
    """Split Persian (or mixed) text into sentences, preserving punctuation.

    Newlines are treated as hard sentence boundaries.  Decimal points are not
    treated as sentence ends.  Empty lines are skipped.
    """
    if not text:
        return []
    sentences: list[str] = []
    for line in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        sentences.extend(_split_line_sentences(line, SENTENCE_END_CHARS))
    return sentences


_EN_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "e.g",
    "i.e", "no", "nos", "vol", "fig", "figs", "ch", "chap", "inc", "ltd",
    "co", "corp", "mt", "ft", "approx", "dept", "est", "min", "max", "u.s",
    "u.k", "ph.d", "a.m", "p.m",
}


def _is_english_abbreviation(line: str, dot_pos: int) -> bool:
    start = dot_pos
    while start > 0 and (line[start - 1].isalnum() or line[start - 1] in ".'"):
        start -= 1
    word = line[start:dot_pos].strip(".'").lower()
    if word in _EN_ABBREVIATIONS:
        return True
    # Initials like "J. R. R. Tolkien".
    if len(word) == 1 and word.isalpha():
        return True
    return False


def split_english_sentences(text: str | None) -> list[str]:
    """Approximate English sentence splitter used for quality coverage checks.

    Keeps punctuation, respects common abbreviations and decimal numbers and
    treats newlines as boundaries.  It does not need to be perfect: the
    quality checker only uses it to compare sentence counts.
    """
    if not text:
        return []
    sentences: list[str] = []
    for raw_line in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        n = len(line)
        start = 0
        i = 0
        while i < n:
            ch = line[i]
            if ch in ".!?":
                if ch == ".":
                    if i > 0 and i + 1 < n and line[i - 1].isdigit() and line[i + 1].isdigit():
                        i += 1
                        continue
                    if _is_english_abbreviation(line, i):
                        i += 1
                        continue
                end = i + 1
                while end < n and line[end] in ".!?":
                    end += 1
                while end < n and line[end] in CLOSING_CHARS:
                    end += 1
                if end < n and not line[end].isspace():
                    i += 1
                    continue
                seg = line[start:end].strip()
                if seg:
                    sentences.append(seg)
                start = end
                while start < n and line[start].isspace():
                    start += 1
                i = start
                continue
            i += 1
        rest = line[start:].strip()
        if rest:
            sentences.append(rest)
    return sentences


def nonempty_lines(text: str | None) -> list[str]:
    if not text:
        return []
    return [line for line in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]


def word_tokens(text: str | None) -> list[str]:
    """Persian word tokens (ZWNJ kept inside a token)."""
    if not text:
        return []
    return PERSIAN_WORD_RE.findall(str(text))


def latin_tokens(text: str | None) -> list[str]:
    if not text:
        return []
    return LATIN_WORD_RE.findall(str(text))


# ---------------------------------------------------------------------------
# Span helpers (used by terminology and normalization)
# ---------------------------------------------------------------------------
Span = tuple[int, int]


def merge_spans(spans: Iterable[Span]) -> list[Span]:
    """Sort and merge overlapping/adjacent spans."""
    ordered = sorted((int(s), int(e)) for s, e in spans if e > s)
    if not ordered:
        return []
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def complement_spans(text_length: int, spans: Sequence[Span]) -> list[Span]:
    """Return the gaps not covered by *spans* (spans must not overlap)."""
    out: list[Span] = []
    cursor = 0
    for start, end in merge_spans(spans):
        if start > cursor:
            out.append((cursor, min(start, text_length)))
        cursor = max(cursor, end)
        if cursor >= text_length:
            break
    if cursor < text_length:
        out.append((cursor, text_length))
    return [(s, e) for s, e in out if e > s]


def mask_text_spans(text: str, spans: Sequence[Span], mask_char: str = "\uE000") -> tuple[str, list[tuple[int, int, int]]]:
    """Replace each non-overlapping span with ``mask_char * len``.

    Returns ``(masked_text, [(masked_start, masked_end, original_start), ...])``.
    ``masked_text`` has exactly the same length as *text*, so character offsets
    stay valid; this is handy when rules should not touch protected regions.
    """
    if not spans:
        return text, []
    ordered = merge_spans(spans)
    chars = list(text)
    mapping: list[tuple[int, int, int]] = []
    for start, end in ordered:
        mapping.append((start, end, start))
        for i in range(start, end):
            chars[i] = mask_char
    return "".join(chars), mapping


# ---------------------------------------------------------------------------
# Small formatting helpers
# ---------------------------------------------------------------------------
def truncate(text: str, limit: int = 80) -> str:
    value = (text or "").replace("\n", " ").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def normalize_unicode_form(text: str) -> str:
    """Apply NFC so visually identical Arabic/Persian text compares equal."""
    return unicodedata.normalize("NFC", text or "")


__all__ = [
    "ARABIC_TO_PERSIAN",
    "CLOSING_CHARS",
    "DIACRITICS_RE",
    "DIGIT_CLASS",
    "LATIN_WORD_RE",
    "PERSIAN_BOUNDARY",
    "PERSIAN_DIGITS",
    "PERSIAN_LETTER_CLASS",
    "PERSIAN_LETTER_RE",
    "PERSIAN_WORD_RE",
    "SENTENCE_END_CHARS",
    "TATWEEL",
    "ZWJ",
    "ZWNJ",
    "collapse_whitespace",
    "complement_spans",
    "digits_to_int",
    "fix_arabic_letters",
    "has_latin_letters",
    "has_persian",
    "latin_tokens",
    "mask_text_spans",
    "merge_spans",
    "nonempty_lines",
    "normalize_for_matching",
    "normalize_unicode_form",
    "remove_diacritics",
    "remove_tatweel",
    "split_english_sentences",
    "split_sentences",
    "to_ascii_digits",
    "truncate",
    "word_tokens",
]
