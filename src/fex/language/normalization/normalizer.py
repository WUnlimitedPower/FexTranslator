"""Persian text normalization for Fex Translator.

``normalize_persian`` applies conservative, configurable clean-up to Persian
machine-translation output:

* Arabic ``ي`` / ``ك`` / ``ى`` and tatweel are converted/removed;
* Persian punctuation (``، ؛ ؟``) is used and punctuation spacing is repaired;
* spacing inside parentheses and guillemets is fixed;
* repeated spaces are collapsed;
* common ZWNJ mistakes are fixed (``می توانم`` -> ``می‌توانم``,
  ``نگهبان ها`` -> ``نگهبان‌ها``, ``سپیده ی`` -> ``سپیده‌ی``, ...).

URLs, email addresses, code spans/fences, HTML/markup tags, commands, file
paths, numbers and Latin identifiers are protected first and are never
modified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from typing import Any, Iterable, Mapping, Sequence

from fex.language.persian import (
    ZWNJ,
    fix_arabic_letters,
    has_persian,
    merge_spans,
)

# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------
@dataclass
class NormalizationOptions:
    """Toggles for :func:`normalize_persian`.  Everything is on by default."""

    fix_arabic_chars: bool = True
    remove_tatweel: bool = True
    fix_persian_punctuation: bool = True
    fix_punctuation_spacing: bool = True
    fix_parentheses_quotes_spacing: bool = True
    collapse_spaces: bool = True
    fix_zwnj: bool = True
    fix_common_compounds: bool = True
    normalize_ellipsis: bool = False
    trim_trailing_spaces: bool = True

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "NormalizationOptions":
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        clean = {k: bool(v) for k, v in data.items() if k in known and v is not None}
        return cls(**clean)

    def to_dict(self) -> dict[str, bool]:
        return {f.name: bool(getattr(self, f.name)) for f in fields(self)}


def _coerce_options(options: NormalizationOptions | Mapping[str, Any] | None) -> NormalizationOptions:
    if options is None:
        return NormalizationOptions()
    if isinstance(options, NormalizationOptions):
        return options
    if isinstance(options, Mapping):
        return NormalizationOptions.from_mapping(options)
    raise TypeError("options must be NormalizationOptions, a mapping or None")


# ---------------------------------------------------------------------------
# Protected regions (never modified by normalization)
# ---------------------------------------------------------------------------
_FENCED_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"(?<!`)(`{1,3})(?!`)([^`\n]+?)(?<!`)\1(?!`)")
_FEX_TOKEN_RE = re.compile(r"\[\[FEX_\d+\]\]|\{\{FEX_\d+\}\}|⟦FEX_\d+⟧")
_URL_RE = re.compile(r"(?:(?:https?|ftp|file)://|www\.|mailto:)[^\s<>\"'`]+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_DOMAIN_RE = re.compile(
    r"(?<![\w@.\-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:com|org|net|io|dev|app|ai|co|me|info|biz|edu|gov|ir|uk|de|fr|ru|xyz|online|"
    r"site|tech|local|test|example|internal|lan|tv|fm|gg|so|to|sh|cloud|page|link|"
    r"store|blog|news)(?![\w-])(?::[0-9]{1,5})?(?:/[^\s<>\"'`)\]]*)?",
    re.IGNORECASE,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9:_-]*(?:[^<>\n]*?)?/?>")
_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|\\\\)(?:[^\s\\/:*?\"<>|]+[\\/]?)+")
_UNIX_PATH_RE = re.compile(r"(?<![\w:.~])/(?:[\w.@+\-]+/)+[\w.@+\-]+")
_KNOWN_ABS_PATH_RE = re.compile(
    r"(?<![\w:.~])/(?:tmp|etc|usr|var|home|opt|bin|sbin|dev|proc|sys|root|mnt|media|srv|run)"
    r"(?:/[^\s<>\"'`]+)?"
)
_HOME_REL_PATH_RE = re.compile(r"(?:~|\.{1,2})/(?:[\w.@+\-]+/)*[\w.@+\-]*")
_MULTI_SEG_PATH_RE = re.compile(r"(?<![\w./-])(?:[\w.@+\-]+/){2,}[\w.@+\-]+")
_FILENAME_RE = re.compile(
    r"(?<![\w./-])[\w\-]+(?:\.[\w\-]+)*\.(?:txt|md|py|js|ts|json|yaml|yml|toml|xml|html|"
    r"htm|css|csv|tsv|ini|cfg|conf|log|sh|bash|bat|exe|dll|zip|tar|gz|7z|rar|png|jpg|"
    r"jpeg|gif|svg|webp|pdf|doc|docx|xls|xlsx|ppt|pptx|epub|mp3|mp4|wav|ogg|db|sqlite|"
    r"sql|lock|env|c|h|cpp|hpp|java|class|jar|go|rs|rb|php|swift|kt|lua|r|tex|apk|deb|"
    r"rpm|bin|iso|dat|bak|tmp|ttf|otf|woff|woff2|desktop|service)(?![\w])",
    re.IGNORECASE,
)
_DOTFILE_RE = re.compile(r"(?:^|(?<=[\s(\[\"'`]))\.[A-Za-z][A-Za-z0-9_.\-]*")
_CLI_FLAG_RE = re.compile(r"(?<![\w-])--?[A-Za-z][\w-]*(?:=\S+)?")
_ENV_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])(?:export[ \t]+)?[A-Z][A-Z0-9_]{2,}=[^\s]+")
_TEMPLATE_RE = re.compile(r"\{\{[^{}\n]+\}\}|\{(?:[A-Za-z_][\w.\-]*|[0-9]+)(?:[!:]?[^{}\n]*)?\}")
_PRINTF_RE = re.compile(
    r"%(?:(?:[0-9]+\$)|(?:\([A-Za-z_]\w*\)))?[-+#0]*[0-9]*(?:\.[0-9]+)?[sdifrxXoegc]"
)
_SHELL_VAR_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?:[^}\n]*)\}|\$[A-Za-z_][A-Za-z0-9_]*")
_NUMBER_RE = re.compile(
    r"(?<![\w\u0600-\u06FF])"
    r"(?:[$€£¥]\s?)?"
    r"(?:[0-9\u06F0-\u06F9\u0660-\u0669]{1,3}(?:[,\u066C][0-9\u06F0-\u06F9\u0660-\u0669]{3})+"
    r"|[0-9\u06F0-\u06F9\u0660-\u0669]+)"
    r"(?:[.:/\-][0-9\u06F0-\u06F9\u0660-\u0669]+)*"
    r"(?:[-–—][0-9\u06F0-\u06F9\u0660-\u0669]+)?"
    r"(?:[A-Za-z%]{1,4})?"
    r"(?![\w\u0600-\u06FF])"
)
# Any Latin/digit identifier run: never altered by Persian normalization.
_LATIN_RUN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/:@#%+]*")
_GAME_CODE_RE = re.compile(r"§[0-9a-fk-orA-FK-OR]")
_MINECRAFT_AMP_RE = re.compile(r"(?<![A-Za-z0-9])&[0-9a-fk-or]")
_MD_REF_DEF_RE = re.compile(r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*\S+[ \t]*$", re.MULTILINE)


def _trim_span(text: str, start: int, end: int) -> tuple[int, int]:
    while end > start and text[end - 1] in ".,;:!?\"'»”’":
        end -= 1
    return start, end


def _protected_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []

    def add(regex: re.Pattern[str], trim: bool = False) -> None:
        for match in regex.finditer(text):
            start, end = match.span()
            if trim:
                start, end = _trim_span(text, start, end)
            if end > start:
                spans.append((start, end))

    # Fenced code (line based, handles unclosed fences).
    lines = text.splitlines(keepends=True)
    pos = 0
    fence_start: int | None = None
    fence_marker = ""
    for raw in lines:
        body = raw.rstrip("\r\n")
        match = _FENCED_OPEN_RE.match(body)
        if fence_start is None:
            if match:
                fence_start = pos
                fence_marker = match.group(1)[0]
        else:
            if match and match.group(1)[0] == fence_marker:
                spans.append((fence_start, pos + len(raw)))
                fence_start = None
                fence_marker = ""
        pos += len(raw)
    if fence_start is not None:
        spans.append((fence_start, len(text)))

    add(_INLINE_CODE_RE)
    add(_FEX_TOKEN_RE)
    add(_HTML_COMMENT_RE)
    add(_HTML_TAG_RE)
    add(_URL_RE, trim=True)
    add(_EMAIL_RE)
    add(_DOMAIN_RE, trim=True)
    add(_WIN_PATH_RE)
    add(_UNIX_PATH_RE)
    add(_KNOWN_ABS_PATH_RE)
    add(_HOME_REL_PATH_RE)
    add(_MULTI_SEG_PATH_RE)
    add(_FILENAME_RE)
    add(_DOTFILE_RE)
    add(_MD_REF_DEF_RE)
    add(_ENV_ASSIGN_RE)
    add(_TEMPLATE_RE)
    add(_PRINTF_RE)
    add(_SHELL_VAR_RE)
    add(_CLI_FLAG_RE)
    add(_GAME_CODE_RE)
    add(_MINECRAFT_AMP_RE)
    add(_NUMBER_RE)
    add(_LATIN_RUN_RE)
    return merge_spans(spans)


# ---------------------------------------------------------------------------
# ZWNJ rules
# ---------------------------------------------------------------------------
_L = "\u0621-\u063A\u0641-\u064A\u066E-\u06D3\u06FA-\u06FF"
_ZW = "\u200c"

_COMMON_COMPOUNDS: tuple[tuple[str, str], ...] = (
    ("به عنوان", "به‌عنوان"),
    ("به طور", "به‌طور"),
    ("آن که", "آن‌که"),
    ("این که", "این‌که"),
    ("همان که", "همان‌که"),
    ("هم چنین", "همچنین"),
    ("هم چنان", "همچنان"),
    ("هم اکنون", "هم‌اکنون"),
    ("هم زمان", "هم‌زمان"),
    ("هم کار", "هم‌کار"),
    ("هم کلاسی", "هم‌کلاسی"),
    ("هم کلاس", "هم‌کلاس"),
    ("هم نوع", "هم‌نوع"),
    ("دست کم", "دست‌کم"),
    ("آن طور", "آن‌طور"),
    ("این طور", "این‌طور"),
    ("همین طور", "همین‌طور"),
    ("همان طور", "همان‌طور"),
    ("هیچ کس", "هیچ‌کس"),
    ("هیچ کدام", "هیچ‌کدام"),
    ("هیچ چیز", "هیچ‌چیز"),
    ("هیچ وقت", "هیچ‌وقت"),
    ("هیچ جا", "هیچ‌جا"),
    ("یک دیگر", "یکدیگر"),
    ("هم دیگر", "همدیگر"),
    ("دانش آموزان", "دانش‌آموزان"),
    ("دانش آموز", "دانش‌آموز"),
    ("رنگین کمان", "رنگین‌کمان"),
    ("پیش بینی", "پیش‌بینی"),
    ("خوش شانس", "خوش‌شانس"),
    ("بد شانس", "بدشانس"),
    ("خوش اخلاق", "خوش‌اخلاق"),
    ("بد اخلاق", "بداخلاق"),
    ("خوش رفتار", "خوش‌رفتار"),
    ("تند خو", "تندخو"),
    ("سخت کوش", "سخت‌کوش"),
    ("خوش ذوق", "خوش‌ذوق"),
    ("خوش بین", "خوش‌بین"),
    ("بد بین", "بدبین"),
    ("کم کم", "کم‌کم"),
    ("کم رنگ", "کم‌رنگ"),
    ("پر رنگ", "پررنگ"),
    ("پر انرژی", "پرانرژی"),
    ("هم سن", "هم‌سن"),
    ("هم درد", "هم‌درد"),
    ("هم دل", "هم‌دل"),
    ("هم وطن", "هم‌وطن"),
    ("هم زبان", "هم‌زبان"),
    ("هم خانه", "هم‌خانه"),
    ("هم اتاق", "هم‌اتاق"),
    ("همکار", "همکار"),
)

_PLURAL_EZAFE_RE = re.compile(rf"(?<=[{_L}])([ \t]+)(ها)[ \t]+(ی)(?![{_L}])")
_PLURAL_SUFFIX_RE = re.compile(
    rf"(?<=[{_L}])[ \t]+(هایمان|هایتان|هایشان|هایی|هایم|هایت|هایش|های|هاست|ها)(?![{_L}])"
)
_PLURAL_COPULA_RE = re.compile(rf"(?<=[{_L}\u200c])ها[ \t]+(است|اند|ایم|اید|ام|ای)(?![{_L}])")
_HE_EZAFE_RE = re.compile(rf"(?<=ه)[ \t]+(ای|ی)(?![{_L}])")
_HE_COPULA_RE = re.compile(rf"(?<=ه)[ \t]+(ام|ای|ایم|اید|اند|است)(?![{_L}])")
_COMPARATIVE_RE = re.compile(rf"(?<=[{_L}])[ \t]+(ترین|تر)(?![{_L}])")
_MI_PREFIX_RE = re.compile(rf"(?<![{_L}{_ZW}])(ن?می)[ \t]+(?=[{_L}])")
_BI_PREFIX_RE = re.compile(rf"(?<![{_L}{_ZW}])بی[ \t]+(?!(?:و|یا)(?![{_L}]))(?=[{_L}])")


def _apply_zwnj(text: str, options: NormalizationOptions) -> str:
    s = text
    if options.fix_common_compounds:
        for phrase, replacement in _COMMON_COMPOUNDS:
            # Allow the words to be separated by one or more spaces/tabs.
            parts = phrase.split(" ")
            pattern = r"[ \t]+".join(re.escape(part) for part in parts)
            s = re.sub(pattern, replacement, s)
    # "کتاب ها ی" -> "کتاب‌های" (plural + ezafe) before the general plural rule.
    s = _PLURAL_EZAFE_RE.sub(lambda m: f"{_ZW}های", s)
    s = _PLURAL_SUFFIX_RE.sub(lambda m: f"{_ZW}{m.group(1)}", s)
    s = _PLURAL_COPULA_RE.sub(
        lambda m: "هاست" if m.group(1) == "است" else f"ها{_ZW}{m.group(1)}", s
    )
    s = _HE_EZAFE_RE.sub(lambda m: f"{_ZW}{m.group(1)}", s)
    s = _HE_COPULA_RE.sub(lambda m: f"{_ZW}{m.group(1)}", s)
    s = _COMPARATIVE_RE.sub(lambda m: f"{_ZW}{m.group(1)}", s)
    s = _MI_PREFIX_RE.sub(lambda m: f"{m.group(1)}{_ZW}", s)
    s = _BI_PREFIX_RE.sub(f"بی{_ZW}", s)
    return s


# ---------------------------------------------------------------------------
# Chunk transformations
# ---------------------------------------------------------------------------
def _convert_punctuation(text: str) -> str:
    s = text.replace(",", "،").replace(";", "؛").replace("?", "؟")
    return s


def _fix_punctuation_spacing(text: str) -> str:
    s = text
    # No space before closing punctuation.
    s = re.sub(r"[ \t]+([،؛؟!.:])", r"\1", s)
    # One space after closing punctuation when a word follows directly.
    s = re.sub(r"([،؛؟!:])(?=[^\s،؛؟!.:»)\]}\-–—…])", r"\1 ", s)
    # A period/ellipsis followed directly by a Persian word gets a space.
    s = re.sub(rf"(\.{{3,}}|\.)(?=[{_L}])", r"\1 ", s)
    return s


def _fix_brackets_quotes_spacing(text: str) -> str:
    s = text
    # No space just inside parentheses/brackets/guillemets.
    s = re.sub(r"([(\[«])[ \t]+", r"\1", s)
    s = re.sub(r"[ \t]+([)\]»])", r"\1", s)
    # Space before an opening parenthesis/bracket/guillemet attached to a word.
    s = re.sub(rf"(?<=[{_L}])([(\[«])", r" \1", s)
    # Space after a closing bracket/guillemet followed by a Persian word.
    s = re.sub(rf"([)\]»])(?=[{_L}])", r"\1 ", s)
    # Guillemet contents: trim inner spaces even around Latin/numbers.
    s = re.sub(r"«([^»\n]*)»", lambda m: "«" + m.group(1).strip(" \t") + "»", s)
    # Straight double quotes: only trim inner spaces when the pair contains Persian.
    def _quote(match: re.Match[str]) -> str:
        inner = match.group(1)
        if has_persian(inner):
            return '"' + inner.strip(" \t") + '"'
        return match.group(0)

    s = re.sub(r'"([^"\n]*)"', _quote, s)
    return s


def _collapse_and_trim(
    text: str,
    *,
    protect_leading: bool,
    trim_end: bool,
    options: NormalizationOptions,
) -> str:
    if not text:
        return text
    lines = text.split("\n")
    out: list[str] = []
    last_index = len(lines) - 1
    for index, line in enumerate(lines):
        match = re.match(r"[ \t]*", line)
        lead = match.group(0) if match else ""
        rest = line[len(lead) :]
        if options.collapse_spaces:
            # Line-leading indentation is preserved; only a chunk that starts
            # mid-line (right after a protected token) gets its leading gap
            # collapsed.
            if index == 0 and not protect_leading:
                lead = re.sub(r"[ \t]{2,}", " ", lead)
            rest = re.sub(r"[ \t]{2,}", " ", rest)
        if options.trim_trailing_spaces and (index < last_index or trim_end):
            rest = rest.rstrip(" \t")
            if not rest:
                lead = lead.rstrip(" \t")
        out.append(lead + rest)
    return "\n".join(out)


def _normalize_chunk(
    chunk: str,
    options: NormalizationOptions,
    *,
    protect_leading: bool,
    trim_end: bool = True,
) -> str:
    if not chunk or not has_persian(chunk):
        # Still collapse repeated spaces?  No: never touch pure Latin/number text.
        return chunk
    s = chunk
    if options.remove_tatweel:
        s = s.replace("\u0640", "")
    if options.fix_arabic_chars:
        s = fix_arabic_letters(s)
    # Tidy ZWNJ spacing/copies before adding new ones.
    s = re.sub(r"[ \t]*\u200c[ \t]*", _ZW, s)
    s = re.sub(r"\u200c{2,}", _ZW, s)
    if options.fix_zwnj:
        s = _apply_zwnj(s, options)
    if options.normalize_ellipsis:
        s = re.sub(r"\.{3,}", "…", s)
    if options.fix_persian_punctuation:
        s = _convert_punctuation(s)
    if options.fix_punctuation_spacing:
        s = _fix_punctuation_spacing(s)
    if options.fix_parentheses_quotes_spacing:
        s = _fix_brackets_quotes_spacing(s)
    s = _collapse_and_trim(
        s, protect_leading=protect_leading, trim_end=trim_end, options=options
    )
    return s


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def normalize_persian(
    text: str | None,
    options: NormalizationOptions | Mapping[str, Any] | None = None,
) -> str:
    """Normalize Persian text; see module docstring for the exact rules."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""
    opts = _coerce_options(options)
    if not any(opts.to_dict().values()):
        return text
    spans = _protected_spans(text)
    if not spans:
        return _normalize_chunk(text, opts, protect_leading=True, trim_end=True)
    pieces: list[str] = []
    cursor = 0
    for start, end in spans:
        if start > cursor:
            protect_leading = cursor == 0 or text[cursor - 1] == "\n"
            pieces.append(
                _normalize_chunk(
                    text[cursor:start], opts, protect_leading=protect_leading, trim_end=False
                )
            )
        pieces.append(text[start:end])
        cursor = end
    if cursor < len(text):
        protect_leading = cursor == 0 or text[cursor - 1] == "\n"
        pieces.append(
            _normalize_chunk(text[cursor:], opts, protect_leading=protect_leading, trim_end=True)
        )
    return "".join(pieces)


__all__ = ["NormalizationOptions", "normalize_persian"]
