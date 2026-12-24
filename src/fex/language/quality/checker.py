"""Heuristic quality assessment for Fex Translator.

``QualityChecker.check`` measures concrete, checkable signals in a source /
translation pair and produces a :class:`QualityResult` with a 0-100 score,
``acceptable`` / ``needs_review`` / ``not_acceptable`` status, concrete warnings
and suggestions.

It is explicitly **not** a grammar oracle: it cannot judge fluency or
faithfulness in general and it never boosts or approves a translation because
a style classifier says the text is highly colloquial.  The score is derived
only from measurable issues (missing segments, untranslated English, damaged
punctuation/placeholders, lost protected identifiers, terminology mismatches,
repeated words, structural/formatting damage, register mismatches, residual
normalization problems and coverage).  Critical issues always cap the score
below the accept threshold.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

from fex.core.contracts import (
    GlossaryEntry,
    ProtectionReport,
    QualityIssue,
    QualityResult,
    normalize_style,
)
from fex.language.persian import (
    PERSIAN_LETTER_CLASS,
    has_persian,
    nonempty_lines,
    normalize_for_matching,
    split_english_sentences,
    split_sentences,
    truncate,
)
from fex.language.persian.glossary import coerce_glossary, desired_target
from fex.language.style.markers import colloquial_expressions, formal_expressions

METHOD = (
    "local-heuristics-v1: heuristic, measurable checks only - not a grammar oracle; "
    "score is independent of style-classifier percentages"
)

_CHECKS: tuple[str, ...] = (
    "empty_translation",
    "missing_sentences",
    "empty_segments",
    "untranslated_english",
    "punctuation",
    "placeholders",
    "protected_items",
    "terminology",
    "repeated_words",
    "structure_preserved",
    "suspicious_structure",
    "style_match",
    "normalization",
    "coverage",
)

_RESIDUAL_TOKEN_RE = re.compile(
    r"(?:\[\[|\{\{|⟦)\s*FEX\b|FEX\s*[_\-\s]?\s*[0-9\u06F0-\u06F9\u0660-\u0669]+", re.IGNORECASE
)
_URL_RE = re.compile(r"(?:(?:https?|ftp|file)://|www\.|mailto:)[^\s<>\"'`]+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_FENCE_RE = re.compile(r"(?ms)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?^[ \t]{0,3}\1[ \t]*$")
_INLINE_CODE_RE = re.compile(r"(?<!`)(`{1,3})(?!`)([^`\n]+?)(?<!`)\1(?!`)")
_FEX_RE = re.compile(r"\[\[FEX_\d+\]\]|\{\{FEX_\d+\}\}|⟦FEX_\d+⟧")
_TEMPLATE_RE = re.compile(r"\{\{[^{}\n]+\}\}|\{(?:[A-Za-z_][\w.\-]*|[0-9]+)(?:[!:]?[^{}\n]*)?\}")
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9:_-]*(?:[^<>\n]*?)?/?>")
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_WORD_RE = re.compile(r"[\w\u0600-\u06FF\u200c]+")
_PERSIAN_WORD_RE = re.compile(f"[{PERSIAN_LETTER_CLASS}][{PERSIAN_LETTER_CLASS}\u200c]*")
_REPEATED_PERSIAN_RE = re.compile(
    rf"(?<![{PERSIAN_LETTER_CLASS}\u200c])([{PERSIAN_LETTER_CLASS}][{PERSIAN_LETTER_CLASS}\u200c]*)[ \t]+\1(?![{PERSIAN_LETTER_CLASS}\u200c])"
)
_REPEATED_LATIN_RE = re.compile(r"\b([A-Za-z]{2,})[ \t]+\1\b", re.IGNORECASE)
_ARABIC_CHARS_RE = re.compile(r"[\u064A\u0643\u0649]")
_SPACE_AROUND_ZWNJ_RE = re.compile(r"[ \t]\u200c|\u200c[ \t]")
_MISSING_ZWNJ_MI_RE = re.compile(rf"(?<![{PERSIAN_LETTER_CLASS}\u200c])(?:ن?می)[ \t]+(?=[{PERSIAN_LETTER_CLASS}])")
_PLURAL_SPACE_RE = re.compile(rf"(?<=[{PERSIAN_LETTER_CLASS}])[ \t]+ها(?![{PERSIAN_LETTER_CLASS}])")
_EZAFE_HE_RE = re.compile(rf"(?<=ه)[ \t]+ی(?![{PERSIAN_LETTER_CLASS}])")
_LATIN_PUNCT_IN_PERSIAN_RE = re.compile(
    rf"(?<=[{PERSIAN_LETTER_CLASS}])[ \t]*[?,;][ \t]*(?=[{PERSIAN_LETTER_CLASS}])"
)
_LITERAL_ESCAPE_RE = re.compile(r"\\[ntr]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SOURCE_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*")

# Common English words: their presence in a Persian translation is strong
# evidence of untranslated text.  Deliberately excludes uncommon brand names.
_COMMON_ENGLISH = {
    "a", "about", "above", "after", "again", "against", "all", "also", "am",
    "an", "and", "any", "are", "as", "ask", "at", "be", "because", "been",
    "before", "being", "below", "between", "both", "but", "by", "call", "came",
    "can", "come", "could", "day", "did", "do", "does", "done", "down", "each",
    "even", "every", "few", "find", "first", "for", "from", "get", "give", "go",
    "good", "great", "had", "has", "have", "he", "hello", "help", "her", "here",
    "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just",
    "know", "last", "like", "little", "long", "look", "made", "make", "man",
    "many", "may", "me", "might", "more", "most", "much", "must", "my", "name",
    "need", "never", "new", "next", "no", "not", "now", "number", "of", "off",
    "old", "on", "once", "one", "only", "or", "other", "our", "out", "over",
    "own", "people", "please", "put", "right", "said", "same", "say", "see",
    "she", "should", "so", "some", "still", "such", "take", "tell", "test",
    "than", "thank", "thanks", "that", "the", "their", "them", "then", "there",
    "these", "they", "thing", "think", "this", "those", "time", "to", "today",
    "too", "try", "two", "under", "up", "us", "use", "very", "want", "was",
    "way", "we", "well", "were", "what", "when", "where", "which", "while",
    "who", "why", "will", "with", "word", "work", "world", "would", "yes",
    "you", "your", "able", "big", "case", "child", "city", "country", "different",
    "early", "end", "eye", "fact", "family", "far", "feel", "few", "find",
    "friend", "game", "group", "hand", "high", "home", "house", "important",
    "keep", "kind", "large", "later", "leave", "life", "live", "part", "place",
    "play", "point", "problem", "public", "question", "really", "run", "school",
    "seem", "small", "start", "story", "student", "system", "teacher", "thing",
    "water", "week", "young", "actually", "always", "another", "anything",
    "around", "back", "bad", "best", "better", "book", "car", "computer",
    "data", "email", "english", "file", "food", "here", "hi", "internet",
    "language", "message", "movie", "music", "persian", "phone", "translate",
    "translation", "welcome", "wrote", "read",
}


def _plain_text(text: str) -> str:
    """Mask URLs, code, markup and tokens so punctuation/English checks ignore them."""
    value = text or ""
    for pattern in (_FENCE_RE, _INLINE_CODE_RE, _HTML_TAG_RE, _URL_RE, _EMAIL_RE, _FEX_RE, _TEMPLATE_RE):
        value = pattern.sub(" ", value)
    return value


def _contains_literal(text: str, needle: str) -> bool:
    if not needle:
        return False
    if needle.isdigit():
        return bool(re.search(rf"(?<![0-9\u06F0-\u06F9\u0660-\u0669]){re.escape(needle)}(?![0-9\u06F0-\u06F9\u0660-\u0669])", text))
    return needle in text


def _contains_term(text: str, term: str, *, case_sensitive: bool = False) -> bool:
    if not term:
        return False
    flags = 0 if case_sensitive or not term.isascii() else re.IGNORECASE
    pattern = re.compile(rf"(?<![\w\u0600-\u06FF]){re.escape(term)}(?![\w\u0600-\u06FF])", flags)
    if pattern.search(text):
        return True
    return normalize_for_matching(term) in normalize_for_matching(text) if len(term) >= 2 else False


class QualityChecker:
    """Heuristic quality checker; see module docstring."""

    method = METHOD

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _add_issue(
        issues: list[QualityIssue],
        checks: dict[str, bool],
        *,
        code: str,
        severity: str,
        message: str,
        suggestion: str = "",
        detail: str = "",
        penalty: float = 0.0,
        check_key: str | None = None,
    ) -> None:
        issues.append(
            QualityIssue(
                code=code,
                severity=severity,
                message=message,
                suggestion=suggestion,
                detail=detail,
                penalty=float(max(0.0, penalty)),
            )
        )
        if check_key:
            checks[check_key] = False

    # --------------------------------------------------------------- public API
    def check(
        self,
        source: str,
        translation: str,
        *,
        style: str = "natural",
        protection: ProtectionReport | None = None,
        threshold_accept: float = 80.0,
        threshold_review: float = 60.0,
        glossary: Iterable[Any] | None = (),
    ) -> QualityResult:
        src = "" if source is None else str(source)
        tgt = "" if translation is None else str(translation)
        canonical = normalize_style(style)
        entries: list[GlossaryEntry] = coerce_glossary(glossary)
        try:
            accept = float(threshold_accept)
        except (TypeError, ValueError):
            accept = 80.0
        try:
            review = float(threshold_review)
        except (TypeError, ValueError):
            review = 60.0
        accept = min(100.0, max(0.0, accept))
        review = min(accept, max(0.0, review))

        checks: dict[str, bool] = {key: True for key in _CHECKS}
        issues: list[QualityIssue] = []

        # 1. Empty translation -------------------------------------------------
        if not tgt.strip():
            self._add_issue(
                issues,
                checks,
                code="empty_translation",
                severity="critical",
                message="The translation is empty.",
                suggestion="Retry the translation or check the engine output.",
                penalty=100.0,
                check_key="empty_translation",
            )
            return self._finish(
                issues,
                checks,
                src,
                tgt,
                style=canonical,
                accept=accept,
                review=review,
                protection=protection,
                glossary=entries,
            )

        # 2. Protected items / placeholders -----------------------------------
        protected_items: list[Any] = []
        protected_missing: list[str] = []
        if isinstance(protection, ProtectionReport):
            protected_items = list(protection.items)
            protected_missing = list(protection.missing)
            if protection.corrupted or protection.unexpected:
                detail = "; ".join(
                    [f"damaged={protection.corrupted[:5]}" if protection.corrupted else "",
                     f"unexpected={protection.unexpected[:5]}" if protection.unexpected else ""]
                ).strip("; ")
                self._add_issue(
                    issues,
                    checks,
                    code="broken_placeholders",
                    severity="critical",
                    message="Protected placeholders/tokens were damaged or unexpected tokens appeared.",
                    suggestion="Retry with another token style or the split-translation fallback.",
                    detail=detail,
                    penalty=35.0,
                    check_key="placeholders",
                )
            if protection.duplicated:
                self._add_issue(
                    issues,
                    checks,
                    code="duplicated_protected_item",
                    severity="warning",
                    message=f"Protected item(s) appeared more than once: {truncate(', '.join(protection.duplicated), 80)}",
                    suggestion="Check the engine output; repeated placeholders can duplicate content.",
                    penalty=min(16.0, 6.0 * len(protection.duplicated)),
                    check_key="protected_items",
                )
        elif protection is None and src.strip():
            # Without a protection report, only unambiguous identifiers/terms
            # are inspected (conservative names are left to the pipeline's
            # TermProtector report, so transliterated names are not flagged).
            try:
                from fex.language.terminology import TermProtector

                protected_items = list(
                    TermProtector(glossary=entries, protect_names=False).protect(src).items
                )
            except Exception:  # pragma: no cover - defensive
                protected_items = []

        residual = sorted(set(_RESIDUAL_TOKEN_RE.findall(tgt)))
        if residual:
            self._add_issue(
                issues,
                checks,
                code="residual_placeholders",
                severity="critical",
                message="Unrestored placeholder tokens remain in the translation.",
                suggestion="The placeholder restoration stage did not complete; retry the translation.",
                detail=", ".join(residual[:6]),
                penalty=40.0,
                check_key="placeholders",
            )

        flagged_missing: set[str] = set()
        if protected_missing:
            # Any item reported missing by TermProtector is content loss.
            total = len(protected_missing)
            self._add_issue(
                issues,
                checks,
                code="missing_protected_names",
                severity="critical",
                message=f"{total} protected item(s) were reported missing by placeholder restoration: {truncate(', '.join(protected_missing), 80)}",
                suggestion="Retry with an alternate token style; identifiers must never be dropped.",
                detail=", ".join(protected_missing[:10]),
                penalty=min(40.0, 16.0 + 6.0 * total),
                check_key="protected_items",
            )
            checks["placeholders"] = False if total and any(
                item.kind in {"template", "format", "variable", "markup"} for item in protected_items
            ) else checks["placeholders"]
            flagged_missing.update(protected_missing)

        missing_items: list[Any] = []
        for item in protected_items:
            if item.kind in {"markdown"} and len(item.original) <= 2:
                continue  # single marker characters are too generic for substring checks
            if not _contains_literal(tgt, item.original):
                missing_items.append(item)
        critical_kinds = {
            "name", "glossary", "template", "format", "variable", "url", "email",
            "path", "command", "code", "markup", "entity", "minecraft", "number",
            "version",
        }
        newly_missing = [i for i in missing_items if i.original not in flagged_missing]
        if newly_missing:
            crit = [i for i in newly_missing if i.kind in critical_kinds]
            soft = [i for i in newly_missing if i.kind not in critical_kinds]
            if crit:
                names = ", ".join(f"{i.original!r} ({i.kind})" for i in crit[:8])
                self._add_issue(
                    issues,
                    checks,
                    code="missing_protected_names",
                    severity="critical",
                    message=f"Protected identifier(s) are missing from the translation: {names}",
                    suggestion="Retry the segment or use the split-around-placeholder fallback; dates, numbers and names must be preserved.",
                    detail=names,
                    penalty=min(45.0, 15.0 * len(crit)),
                    check_key="protected_items",
                )
                if any(i.kind in {"template", "format", "variable", "markup"} for i in crit):
                    checks["placeholders"] = False
                flagged_missing.update(i.original for i in crit)
            if soft:
                names = ", ".join(f"{i.original!r} ({i.kind})" for i in soft[:8])
                self._add_issue(
                    issues,
                    checks,
                    code="missing_formatting_marker",
                    severity="warning",
                    message=f"Formatting/markdown marker(s) from the source are missing: {names}",
                    suggestion="Preserve inline markdown formatting around translated text.",
                    detail=names,
                    penalty=min(12.0, 4.0 * len(soft)),
                    check_key="protected_items",
                )
                flagged_missing.update(i.original for i in soft)

        # 3. Coverage, segments and missing sentences --------------------------
        src_lines = nonempty_lines(src)
        tgt_lines = nonempty_lines(tgt)
        src_sentences = split_english_sentences(src) if src.strip() else []
        tgt_sentences = split_sentences(tgt)
        if not tgt_sentences and tgt.strip():
            tgt_sentences = [tgt.strip()]

        if src.strip():
            if src_lines and len(tgt_lines) < len(src_lines):
                deficit = len(src_lines) - len(tgt_lines)
                self._add_issue(
                    issues,
                    checks,
                    code="missing_segments",
                    severity="critical",
                    message=(
                        f"The translation has {len(tgt_lines)} non-empty line(s) but the source has "
                        f"{len(src_lines)}; {deficit} segment(s) appear to be missing."
                    ),
                    suggestion="Re-run the translation; every source segment must be represented.",
                    penalty=min(55.0, 22.0 + 8.0 * (deficit - 1)),
                    check_key="empty_segments",
                )
            elif src_lines and len(tgt_lines) > len(src_lines) + 1:
                self._add_issue(
                    issues,
                    checks,
                    code="extra_segments",
                    severity="warning",
                    message=(
                        f"The translation has {len(tgt_lines)} non-empty lines but the source has "
                        f"{len(src_lines)}; line structure may have been altered."
                    ),
                    suggestion="Check that blank lines and line breaks match the source.",
                    penalty=4.0,
                    check_key="structure_preserved",
                )
            if len(src_lines) >= 2 and len(tgt_lines) < len(src_lines):
                checks["structure_preserved"] = False

            if len(src_sentences) >= 2:
                deficit = len(src_sentences) - len(tgt_sentences)
                if deficit > 0:
                    self._add_issue(
                        issues,
                        checks,
                        code="missing_sentences",
                        severity="critical",
                        message=(
                            f"The source has {len(src_sentences)} sentence(s) but the translation has "
                            f"{len(tgt_sentences)}; {deficit} sentence(s) appear to be missing."
                        ),
                        suggestion="Translate each sentence; check that the engine did not drop content.",
                        penalty=min(55.0, 26.0 + 10.0 * (deficit - 1)),
                        check_key="missing_sentences",
                    )
                elif len(tgt_sentences) > max(len(src_sentences) * 2, len(src_sentences) + 4):
                    self._add_issue(
                        issues,
                        checks,
                        code="excess_segments",
                        severity="warning",
                        message=(
                            f"The translation has {len(tgt_sentences)} sentences for {len(src_sentences)} "
                            "source sentences; the structure looks fragmented."
                        ),
                        suggestion="Check punctuation and sentence boundaries in the source.",
                        penalty=5.0,
                        check_key="suspicious_structure",
                    )

            src_words = len(_SOURCE_WORD_RE.findall(src))
            tgt_words = len(_PERSIAN_WORD_RE.findall(tgt)) + len(_LATIN_TOKEN_RE.findall(tgt))
            ratio = tgt_words / src_words if src_words else 1.0
            if src_words >= 5:
                if ratio < 0.30:
                    self._add_issue(
                        issues,
                        checks,
                        code="coverage_low",
                        severity="critical",
                        message=(
                            f"The translation is much shorter than the source "
                            f"({tgt_words} vs {src_words} words, {ratio * 100:.0f}% coverage)."
                        ),
                        suggestion="Content may have been omitted; retry the translation.",
                        penalty=32.0,
                        check_key="coverage",
                    )
                elif ratio < 0.50:
                    self._add_issue(
                        issues,
                        checks,
                        code="coverage_low",
                        severity="warning",
                        message=f"Low coverage: the translation has {ratio * 100:.0f}% of the source word count.",
                        suggestion="Review the translation for omitted material.",
                        penalty=8.0,
                        check_key="coverage",
                    )
                elif ratio > 3.0:
                    self._add_issue(
                        issues,
                        checks,
                        code="coverage_high",
                        severity="warning",
                        message=f"The translation is unusually long ({ratio * 100:.0f}% of the source word count).",
                        suggestion="Review for duplicated or invented content.",
                        penalty=6.0,
                        check_key="coverage",
                    )

        # 4. Untranslated English ---------------------------------------------
        plain = _plain_text(tgt)
        allowed_terms: set[str] = set()
        for item in protected_items:
            for token in _LATIN_TOKEN_RE.findall(str(item.original or "")):
                allowed_terms.add(token.lower())
        for entry in entries:
            for token in _LATIN_TOKEN_RE.findall(desired_target(entry)):
                allowed_terms.add(token.lower())
        if isinstance(protection, ProtectionReport):
            for item in protection.items:
                for token in _LATIN_TOKEN_RE.findall(str(item.original or "")):
                    allowed_terms.add(token.lower())
        source_lower_tokens = {t.lower() for t in _LATIN_TOKEN_RE.findall(src)}
        tokens_with_pos = [(m.group(0), m.start(), m.end()) for m in _LATIN_TOKEN_RE.finditer(plain)]
        active_tokens = [t for t in tokens_with_pos if t[0].lower() not in allowed_terms]
        common_hits: list[str] = []
        latin_token_count = len(active_tokens)
        runs: list[list[str]] = []
        current_run: list[list[Any]] = []
        for token, start, end in active_tokens:
            if current_run:
                gap = plain[current_run[-1][2] : start]
                if re.search(f"[{PERSIAN_LETTER_CLASS}]", gap):
                    runs.append([t[0] for t in current_run])
                    current_run = []
            current_run.append([token, start, end])
            if token.lower() in _COMMON_ENGLISH:
                common_hits.append(token)
        if current_run:
            runs.append([t[0] for t in current_run])
        # Runs made entirely of capitalised source names ("New York Times") are
        # kept identifiers, not untranslated prose.
        prose_runs = [
            run
            for run in runs
            if not all(
                tok[:1].isupper() and tok.lower() in source_lower_tokens for tok in run
            )
        ]
        longest_run = max((len(r) for r in prose_runs), default=0)
        common_lower = [t for t in common_hits]
        untranslated_penalty = 0.0
        if len(common_lower) >= 2 or longest_run >= 3:
            severity = "critical"
            penalty = min(55.0, 35.0 + 5.0 * max(0, len(common_lower) - 2))
            if longest_run >= 4 and len(common_lower) >= 3:
                penalty = max(penalty, 50.0)
            self._add_issue(
                issues,
                checks,
                code="untranslated_english",
                severity=severity,
                message=(
                    "Untranslated English remains in the translation: "
                    f"{truncate(' '.join(common_hits or [t for r in prose_runs for t in r]), 80)!r}"
                ),
                suggestion="Translate the remaining English text; it should not be left in the Persian output.",
                detail=f"tokens={latin_token_count}, common={len(common_lower)}, longest_run={longest_run}",
                penalty=penalty,
                check_key="untranslated_english",
            )
            untranslated_penalty = penalty
        elif len(common_lower) == 1:
            self._add_issue(
                issues,
                checks,
                code="untranslated_english",
                severity="warning",
                message=f"An untranslated English word remains in the translation: {common_lower[0]!r}",
                suggestion="Check whether this word should have been translated.",
                penalty=8.0,
                check_key="untranslated_english",
            )
            untranslated_penalty = 8.0
        else:
            unknown = [
                t
                for t in (tok for tok, _s, _e in active_tokens)
                if t.lower() not in _COMMON_ENGLISH and t.lower() not in source_lower_tokens
            ]
            if unknown:
                self._add_issue(
                    issues,
                    checks,
                    code="untranslated_english",
                    severity="warning",
                    message=f"Unknown Latin text appears in the translation: {truncate(', '.join(unknown[:6]), 80)}",
                    suggestion="Check whether these words are names/terms or untranslated English.",
                    penalty=4.0,
                    check_key="untranslated_english",
                )
                untranslated_penalty = 4.0

        # 5. Punctuation damage ------------------------------------------------
        punct_penalty = 0.0
        src_stripped = src.rstrip()
        tgt_stripped = tgt.rstrip()
        tgt_core = tgt_stripped.rstrip("\"'”’»)]}")
        terminal = ".؟?!…"
        if src_stripped and src_stripped[-1] in ".?!":
            if not tgt_core or tgt_core[-1] not in terminal:
                self._add_issue(
                    issues,
                    checks,
                    code="punctuation_damage",
                    severity="warning",
                    message="The source ends with sentence punctuation but the translation does not.",
                    suggestion="Restore the final sentence punctuation (. / ؟ / !).",
                    penalty=6.0,
                    check_key="punctuation",
                )
                punct_penalty += 6.0
        if tgt_core and tgt_core[-1] in ",;:،؛":
            self._add_issue(
                issues,
                checks,
                code="punctuation_damage",
                severity="warning",
                message=f"The translation ends with a dangling punctuation mark ({tgt_core[-1]!r}).",
                suggestion="Remove or replace the dangling punctuation.",
                penalty=5.0,
                check_key="punctuation",
            )
            punct_penalty += 5.0
        if "?" in src and not re.search(r"[؟?]", plain):
            self._add_issue(
                issues,
                checks,
                code="punctuation_damage",
                severity="warning",
                message="The source contains a question mark but the translation has none.",
                suggestion="Use ؟ for questions in Persian.",
                penalty=5.0,
                check_key="punctuation",
            )
            punct_penalty += 5.0
        if "!" in src and "!" not in plain:
            self._add_issue(
                issues,
                checks,
                code="punctuation_damage",
                severity="warning",
                message="The source contains an exclamation mark but the translation has none.",
                suggestion="Preserve exclamation marks in the Persian output.",
                penalty=4.0,
                check_key="punctuation",
            )
            punct_penalty += 4.0
        src_plain = _plain_text(src)
        for opener, closer, label in (("(", ")", "parentheses"), ("«", "»", "guillemets"), ("[", "]", "brackets")):
            if src_plain.count(opener) == src_plain.count(closer) and plain.count(opener) != plain.count(closer):
                self._add_issue(
                    issues,
                    checks,
                    code="punctuation_damage",
                    severity="warning",
                    message=f"Unbalanced {label} in the translation.",
                    suggestion=f"Balance the {label} so they match the source.",
                    penalty=4.0,
                    check_key="punctuation",
                )
                punct_penalty += 4.0
                break
        if src_plain.count('"') % 2 == 0 and plain.count('"') % 2 == 1:
            self._add_issue(
                issues,
                checks,
                code="punctuation_damage",
                severity="warning",
                message="Unbalanced straight double quotes in the translation.",
                suggestion="Balance the quotation marks or use « ».",
                penalty=3.0,
                check_key="punctuation",
            )
            punct_penalty += 3.0

        # 6. Glossary / terminology consistency --------------------------------
        terminology_hits = 0
        for entry in entries:
            if not _contains_term(src, entry.source, case_sensitive=entry.case_sensitive):
                continue
            terminology_hits += 1
            target = desired_target(entry)
            if target and not _contains_literal(tgt, target) and not _contains_term(
                tgt, target, case_sensitive=False
            ):
                already_flagged = target in flagged_missing
                self._add_issue(
                    issues,
                    checks,
                    code="inconsistent_terminology",
                    severity="warning",
                    message=(
                        f"Glossary term {entry.source!r} should be rendered as {target!r} "
                        "but the expected form was not found."
                    ),
                    suggestion=f"Use the glossary target {target!r} consistently.",
                    # The missing-item issue already penalises this once.
                    penalty=0.0 if already_flagged else 8.0,
                    check_key="terminology",
                )
            if (
                entry.source
                and target
                and normalize_for_matching(entry.source) != normalize_for_matching(target)
                and _contains_term(tgt, entry.source, case_sensitive=entry.case_sensitive)
            ):
                self._add_issue(
                    issues,
                    checks,
                    code="untranslated_term",
                    severity="warning",
                    message=f"Glossary source term {entry.source!r} is still present in the translation; expected {target!r}.",
                    suggestion=f"Replace {entry.source!r} with the glossary target {target!r}.",
                    penalty=6.0,
                    check_key="terminology",
                )

        # 7. Repeated words ----------------------------------------------------
        repeated: list[str] = []
        repeated_penalty = 0.0
        for match in _REPEATED_PERSIAN_RE.finditer(plain):
            repeated.append(match.group(1))
        for match in _REPEATED_LATIN_RE.finditer(plain):
            repeated.append(match.group(0))
        if repeated:
            unique_repeated = list(dict.fromkeys(repeated))[:6]
            repeated_penalty = min(12.0, 4.0 * len(unique_repeated))
            self._add_issue(
                issues,
                checks,
                code="repeated_words",
                severity="warning",
                message=f"Repeated word(s) in the translation: {', '.join(repr(w) for w in unique_repeated)}",
                suggestion="Remove accidentally duplicated words.",
                penalty=repeated_penalty,
                check_key="repeated_words",
            )

        # 8. Register / overly formal expressions ------------------------------
        formal = formal_expressions(tgt)
        colloquial = colloquial_expressions(tgt)
        style_penalty = 0.0
        if canonical in {"conversational", "strongly_colloquial"}:
            threshold = 0.8 if canonical == "strongly_colloquial" else 1.0
            flagged = [e for e in formal if e.weight >= threshold]
            if flagged:
                weight_sum = sum(e.weight for e in flagged)
                style_penalty = min(40.0 if canonical == "strongly_colloquial" else 35.0, (12.0 if canonical == "strongly_colloquial" else 10.0) * weight_sum)
                self._add_issue(
                    issues,
                    checks,
                    code="overly_formal",
                    severity="warning",
                    message=(
                        f"The {canonical} style was requested but formal expression(s) remain: "
                        + ", ".join(f"«{e.text}»" for e in flagged[:6])
                    ),
                    suggestion="Run the conversational/natural rewriter or choose a formal style if this register is intended.",
                    detail=f"formal_weight_sum={weight_sum:.1f}",
                    penalty=style_penalty,
                    check_key="style_match",
                )
            elif not colloquial:
                self._add_issue(
                    issues,
                    checks,
                    code="style_not_colloquial",
                    severity="info",
                    message="No conversational markers were detected for a colloquial style request.",
                    suggestion="Verify the translation matches the requested spoken register.",
                    penalty=0.0,
                )
        elif canonical == "natural":
            strong = [e for e in formal if e.weight >= 2.0]
            if strong:
                weight_sum = sum(e.weight for e in strong)
                style_penalty = min(18.0, 4.0 * weight_sum)
                self._add_issue(
                    issues,
                    checks,
                    code="overly_formal",
                    severity="warning",
                    message=(
                        "The natural style was requested but strongly formal phrasing remains: "
                        + ", ".join(f"«{e.text}»" for e in strong[:6])
                    ),
                    suggestion="Consider the natural rewriter to replace overly formal constructions.",
                    detail=f"formal_weight_sum={weight_sum:.1f}",
                    penalty=style_penalty,
                    check_key="style_match",
                )

        # 9. Awkward normalization ---------------------------------------------
        norm_penalty = 0.0
        norm_details: list[str] = []
        if _ARABIC_CHARS_RE.search(tgt):
            count = len(_ARABIC_CHARS_RE.findall(tgt))
            norm_details.append(f"Arabic yeh/kaf characters ({count})")
        if "\u0640" in tgt:
            norm_details.append("tatweel/kashida")
        if _SPACE_AROUND_ZWNJ_RE.search(tgt):
            norm_details.append("space around ZWNJ")
        if _MISSING_ZWNJ_MI_RE.search(tgt):
            norm_details.append("missing ZWNJ after می/نمی")
        if _PLURAL_SPACE_RE.search(tgt):
            norm_details.append("space before plural ها")
        if _EZAFE_HE_RE.search(tgt):
            norm_details.append("space before ezafe ی after ه")
        if re.search(r"[ \t]{2,}", tgt):
            norm_details.append("repeated spaces")
        if _LATIN_PUNCT_IN_PERSIAN_RE.search(tgt):
            norm_details.append("Latin punctuation in Persian text")
        if norm_details:
            norm_penalty = min(15.0, 4.0 * len(norm_details))
            self._add_issue(
                issues,
                checks,
                code="awkward_normalization",
                severity="warning",
                message="Normalization issues remain: " + ", ".join(norm_details),
                suggestion="Run normalize_persian on the output (Persian punctuation, ZWNJ, spacing).",
                detail="; ".join(norm_details),
                penalty=norm_penalty,
                check_key="normalization",
            )

        # 10. Suspicious structure / formatting --------------------------------
        structure_penalty = 0.0
        if _CONTROL_RE.search(tgt):
            self._add_issue(
                issues,
                checks,
                code="control_characters",
                severity="critical",
                message="The translation contains control characters.",
                suggestion="Retry the translation; control characters must not appear in the output.",
                penalty=40.0,
                check_key="suspicious_structure",
            )
            structure_penalty += 40.0
        if _LITERAL_ESCAPE_RE.search(tgt):
            self._add_issue(
                issues,
                checks,
                code="literal_escapes",
                severity="warning",
                message="Literal escape sequences (e.g. \\n / \\t) appear in the translation.",
                suggestion="Convert literal escapes into real whitespace or remove them.",
                penalty=6.0,
                check_key="suspicious_structure",
            )
            structure_penalty += 6.0
        if plain.rstrip().endswith((" و", " که", "،", "؛")):
            self._add_issue(
                issues,
                checks,
                code="dangling_clause",
                severity="warning",
                message="The translation ends with a dangling connector or punctuation.",
                suggestion="Check for a truncated final sentence.",
                penalty=5.0,
                check_key="suspicious_structure",
            )
            structure_penalty += 5.0
        # Markdown structure preservation (only when the source uses markdown).
        for label, regex in (
            ("headings", re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+")),
            ("code fences", re.compile(r"(?m)^[ \t]{0,3}(?:`{3,}|~{3,})")),
            ("markdown links", re.compile(r"\]\(")),
        ):
            src_count = len(regex.findall(src))
            tgt_count = len(regex.findall(tgt))
            if src_count and tgt_count < src_count:
                self._add_issue(
                    issues,
                    checks,
                    code="markdown_structure",
                    severity="warning",
                    message=f"Markdown structure loss: source has {src_count} {label} but the translation has {tgt_count}.",
                    suggestion="Preserve markdown prefixes, links and code fences exactly.",
                    penalty=6.0,
                    check_key="suspicious_structure",
                )
                structure_penalty += 6.0
                break
        src_nonempty = [line.strip() for line in src.splitlines() if line.strip()]
        tgt_nonempty = [line.strip() for line in tgt.splitlines() if line.strip()]
        duplicate_lines = [
            line for line in set(tgt_nonempty) if len(line) > 4 and tgt_nonempty.count(line) > max(1, src_nonempty.count(line))
        ]
        if duplicate_lines:
            self._add_issue(
                issues,
                checks,
                code="duplicate_lines",
                severity="warning",
                message=f"Duplicate line(s) in the translation: {truncate(' | '.join(duplicate_lines[:3]), 80)}",
                suggestion="Check for repeated output from the engine.",
                penalty=6.0,
                check_key="suspicious_structure",
            )
            structure_penalty += 6.0
        if re.search(r"\n[ \t]*\n[ \t]*\n", tgt) and not re.search(r"\n[ \t]*\n[ \t]*\n", src):
            self._add_issue(
                issues,
                checks,
                code="extra_blank_lines",
                severity="warning",
                message="Extra blank lines were introduced in the translation.",
                suggestion="Preserve the source paragraph structure exactly.",
                penalty=3.0,
                check_key="empty_segments",
            )

        return self._finish(
            issues,
            checks,
            src,
            tgt,
            style=canonical,
            accept=accept,
            review=review,
            protection=protection,
            glossary=entries,
            extra_metrics={
                "source_lines": len(src_lines),
                "target_lines": len(tgt_lines),
                "source_sentences": len(src_sentences),
                "target_sentences": len(tgt_sentences),
                "latin_tokens": latin_token_count,
                "common_english_tokens": len(common_lower),
                "protected_items": len(protected_items),
                "flagged_missing": sorted(flagged_missing),
                "formal_markers": [e.text for e in formal[:10]],
                "colloquial_markers": [e.text for e in colloquial[:10]],
                "glossary_terms_checked": terminology_hits,
            },
        )

    # ---------------------------------------------------------------- finishing
    def _finish(
        self,
        issues: list[QualityIssue],
        checks: dict[str, bool],
        source: str,
        translation: str,
        *,
        style: str,
        accept: float,
        review: float,
        protection: ProtectionReport | None,
        glossary: Sequence[GlossaryEntry],
        extra_metrics: Mapping[str, Any] | None = None,
    ) -> QualityResult:
        penalty_total = sum(issue.penalty for issue in issues)
        score = max(0.0, min(100.0, 100.0 - penalty_total))
        criticals = [issue for issue in issues if issue.severity == "critical"]
        if criticals:
            score = min(score, max(0.0, accept - 1.0))
        score = round(score, 1)
        if score >= accept:
            status = "acceptable"
        elif score >= review:
            status = "needs_review"
        else:
            status = "not_acceptable"
        if criticals and status == "acceptable":
            status = "needs_review"

        warnings_count = sum(1 for issue in issues if issue.severity == "warning")
        label = {
            "acceptable": "Acceptable",
            "needs_review": "Needs review",
            "not_acceptable": "Not acceptable",
        }[status]
        top_messages = [issue.message for issue in criticals[:2]] or [
            issue.message for issue in issues if issue.severity == "warning"
        ][:2]
        summary = (
            f"{label} (score {score:.1f}/100). "
            f"{len(criticals)} critical, {warnings_count} warning(s)."
        )
        if top_messages:
            summary += " " + truncate(" ".join(top_messages), 220)

        metrics: dict[str, Any] = {
            "style": style,
            "source_chars": len(source),
            "target_chars": len(translation),
            "source_words": len(_SOURCE_WORD_RE.findall(source)),
            "target_words": len(_PERSIAN_WORD_RE.findall(translation)) + len(_LATIN_TOKEN_RE.findall(translation)),
            "critical_count": len(criticals),
            "warning_count": warnings_count,
            "total_penalty": round(penalty_total, 1),
            "protector_ok": bool(protection.ok) if isinstance(protection, ProtectionReport) else None,
            "glossary_terms": len(glossary),
        }
        if extra_metrics:
            metrics.update(extra_metrics)
        return QualityResult(
            score=score,
            status=status,
            issues=issues,
            checks=checks,
            threshold_accept=accept,
            threshold_review=review,
            summary=summary,
            method=METHOD,
            metrics=metrics,
        )


__all__ = ["METHOD", "QualityChecker"]
