"""Terminology and entity protection for Fex Translator.

``TermProtector`` replaces identifiers, placeholders, formatting, glossary
terms and conservative proper-name candidates with unambiguous tokens before
the English text is sent to the machine translation engine, then verifies the
engine output and restores the exact protected spans.

Token styles:

* ``brackets`` -> ``[[FEX_0]]`` (default)
* ``braces``   -> ``{{FEX_0}}``
* ``angle``    -> ``⟦FEX_0⟧``

Restoration is *best effort*: damaged or renamed tokens are recognised and
repaired where possible, and every anomaly (missing, duplicated, corrupted,
unexpected) is recorded in the returned :class:`ProtectionReport` with
``ok = False`` so the pipeline can retry with an alternate style or fall back
to translating around placeholders.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from fex.core.contracts import GlossaryEntry, ProtectedItem, ProtectionReport
from fex.language.persian import (
    PERSIAN_LETTER_CLASS,
    ZWNJ,
    digits_to_int,
    fix_arabic_letters,
    has_persian,
)
from fex.language.persian.glossary import coerce_glossary, desired_target

# ---------------------------------------------------------------------------
# Token styles
# ---------------------------------------------------------------------------
TOKEN_STYLES: tuple[str, ...] = ("brackets", "braces", "angle")
TOKEN_STYLE_ALIASES: dict[str, str] = {
    "brackets": "brackets",
    "bracket": "brackets",
    "square": "brackets",
    "[[": "brackets",
    "braces": "braces",
    "brace": "braces",
    "curly": "braces",
    "{{": "braces",
    "angle": "angle",
    "angles": "angle",
    "⟦": "angle",
}
_TOKEN_PATTERNS: dict[str, str] = {
    "brackets": "[[FEX_{index}]]",
    "braces": "{{FEX_{index}}}",
    "angle": "⟦FEX_{index}⟧",
}
# Exact (valid) configured-style token for the scanner.
_STYLE_VALID_REGEX: dict[str, str] = {
    "brackets": r"\[\[FEX_(?P<good_num>[0-9]+)\]\]",
    "braces": r"\{\{FEX_(?P<good_num>[0-9]+)\}\}",
    "angle": r"⟦FEX_(?P<good_num>[0-9]+)⟧",
}
# Character used as the closing delimiter of each style (used to detect
# redundant/extra closers that an engine may append, e.g. "[[FEX_0]]]").
_STYLE_CLOSER: dict[str, str] = {"brackets": "]", "braces": "}", "angle": "⟧"}

# Whitespace / zero-width marks that a translation engine may inject inside a
# token.  ``\s`` covers normal spaces and NBSP; the rest covers bidi marks.
_GAP = r"[\s\u200b-\u200f\u202a-\u202e\ufeff]*"
_NUM = r"[0-9\u06F0-\u06F9\u0660-\u0669]+"
_OPEN = r"[\[{⟦]{1,3}"
_CLOSE = r"[\]}⟧]{1,2}"
_TOKEN_SCAN_SOURCE = (
    r"(?P<wrapped>"
    + _OPEN
    + _GAP
    + r"FEX"
    + _GAP
    + r"(?:[_\-]?"
    + _GAP
    + r"(?P<num_a>"
    + _NUM
    + r"))?"
    + _GAP
    + _CLOSE
    + r")"
    r"|(?P<open_num>"
    + _OPEN
    + _GAP
    + r"FEX"
    + _GAP
    + r"[_\-]?"
    + _GAP
    + r"(?P<num_c>"
    + _NUM
    + r"))"
    r"|(?P<bare>(?<![A-Za-z0-9])FEX"
    + _GAP
    + r"[_\-]?"
    + _GAP
    + r"(?P<num_b>"
    + _NUM
    + r")(?![A-Za-z0-9]))"
)
_SCAN_CACHE: dict[str, re.Pattern[str]] = {}


def normalize_token_style(style: str | None) -> str:
    """Return a canonical token style name or raise ``ValueError``."""
    if not style:
        return "brackets"
    key = str(style).strip().lower()
    canonical = TOKEN_STYLE_ALIASES.get(key)
    if canonical is None:
        raise ValueError(
            f"Unsupported token_style {style!r}; expected one of {', '.join(TOKEN_STYLES)}."
        )
    return canonical


def format_token(token_style: str, index: int) -> str:
    """Format a protection token, e.g. ``format_token('brackets', 0)``."""
    style = normalize_token_style(token_style)
    return _TOKEN_PATTERNS[style].replace("{index}", str(int(index)))


def _token_scan_re(style: str) -> re.Pattern[str]:
    cached = _SCAN_CACHE.get(style)
    if cached is None:
        cached = re.compile(
            r"(?P<good>" + _STYLE_VALID_REGEX[style] + r")|" + _TOKEN_SCAN_SOURCE,
            re.IGNORECASE,
        )
        _SCAN_CACHE[style] = cached
    return cached


# ---------------------------------------------------------------------------
# Protected text container
# ---------------------------------------------------------------------------
@dataclass
class ProtectedText:
    """Result of :meth:`TermProtector.protect`.

    ``text`` is the source with protected spans replaced by tokens, ``items``
    lists the protected items in appearance order and ``source`` keeps the
    original text for reference.
    """

    text: str
    items: list[ProtectedItem] = field(default_factory=list)
    token_style: str = "brackets"
    source: str = ""
    # Source offsets of each protected item (parallel to ``items``); used by
    # restore() to tidy engine-inserted spaces around inline markup without
    # changing intentional spacing from the original text.
    source_spans: list[tuple[int, int]] = field(default_factory=list)

    @property
    def tokens(self) -> list[str]:
        return [item.token for item in self.items]

    @property
    def originals(self) -> list[str]:
        return [item.original for item in self.items]

    def by_token(self) -> dict[str, ProtectedItem]:
        return {item.token: item for item in self.items}

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "source": self.source,
            "token_style": self.token_style,
            "items": [item.to_dict() for item in self.items],
        }


# ---------------------------------------------------------------------------
# Span claiming
# ---------------------------------------------------------------------------
class _Claimer:
    """Collects non-overlapping spans in priority order."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.starts: list[int] = []
        self.spans: list[tuple[int, int, str, str, str]] = []

    def overlaps(self, start: int, end: int) -> bool:
        if start >= end:
            return True
        idx = bisect.bisect_right(self.starts, start)
        # Previous span may extend into [start, end).
        if idx > 0 and self.spans[idx - 1][1] > start:
            return True
        # Next span starts inside [start, end).
        if idx < len(self.starts) and self.starts[idx] < end:
            return True
        return False

    def claim(
        self,
        start: int,
        end: int,
        kind: str,
        replacement: str | None = None,
        note: str = "",
    ) -> bool:
        start = max(0, int(start))
        end = min(len(self.text), int(end))
        if start >= end or self.overlaps(start, end):
            return False
        original = self.text[start:end]
        rep = original if replacement is None else replacement
        idx = bisect.bisect_left(self.starts, start)
        self.starts.insert(idx, start)
        self.spans.insert(idx, (start, end, kind, rep, note))
        return True


# ---------------------------------------------------------------------------
# Regex libraries
# ---------------------------------------------------------------------------
_FENCED_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"(?<!`)(`{1,3})(?!`)([^`\n]+?)(?<!`)\1(?!`)")
_MD_LINK_RE = re.compile(
    r"(?P<img>!?)\[(?P<label>[^\[\]\n]*)\]\((?P<url>[^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)"
)
_MD_REF_LINK_RE = re.compile(r"(?P<img>!?)\[(?P<label>[^\[\]\n]+)\]\[(?P<ref>[^\[\]\n]*)\]")
_MD_REF_DEF_RE = re.compile(r"^[ \t]{0,3}\[(?P<id>[^\]\n]+)\]:[ \t]*(?P<url>\S+)[ \t]*$", re.MULTILINE)
_AUTOLINK_RE = re.compile(r"<(?:https?://|ftp://|mailto:)[^<>\s]+>", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_CDATA_RE = re.compile(r"<!\[CDATA\[.*?\]\]>", re.DOTALL)
_DOCTYPE_RE = re.compile(r"<![A-Za-z][^>]*>")
_PI_RE = re.compile(r"<\?.*?\?>", re.DOTALL)
_HTML_TAG_RE = re.compile(
    r"</?[A-Za-z][A-Za-z0-9:_-]*(?:\s+[^<>\n]*?)?/?>",
)
# Game/UI markup with attached attributes, e.g. <color=red>, <size=5>.
_GAME_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9:_-]*(?:=[^<>\n]*?)?/?>")
_HTML_ENTITY_RE = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]{1,31}|#[0-9]+|#x[0-9A-Fa-f]+);")
_URL_RE = re.compile(
    r"(?:(?:https?|ftp|file)://|www\.|mailto:)[^\s<>\"'`]+",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_DOMAIN_TLDS = (
    "com|org|net|io|dev|app|ai|co|me|info|biz|edu|gov|ir|uk|de|fr|ru|xyz|online|"
    "site|tech|local|test|example|internal|lan|tv|fm|gg|so|to|sh|cloud|page|link|"
    "store|blog|news"
)
_DOMAIN_RE = re.compile(
    r"(?<![\w@.\-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:" + _DOMAIN_TLDS + r")(?![\w-])"
    r"(?::[0-9]{1,5})?"
    r"(?:/[^\s<>\"'`)\]]*)?",
    re.IGNORECASE,
)
_MD_PREFIX_RE = re.compile(
    r"^[ \t]{0,3}(?:#{1,6}[ \t]+|>[ \t]?|(?:[-*+]|[0-9]+[.)])[ \t]+)",
    re.MULTILINE,
)
_MD_THEMATIC_RE = re.compile(r"^[ \t]{0,3}(?:[-*_][ \t]*){3,}$", re.MULTILINE)
# Paired emphasis markers; only the opening/closing marker characters are
# protected so the inner prose is still translated.
_MD_EMPHASIS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<!\*)\*\*(?=\S)([^\n]+?)(?<=\S)\*\*(?!\*)"),
    re.compile(r"(?<![\w_])__(?=\S)([^\n]+?)(?<=\S)__(?![\w_])"),
    re.compile(r"~~(?=\S)([^\n]+?)(?<=\S)~~"),
    re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])"),
    re.compile(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])"),
)
_TEMPLATE_DOUBLE_RE = re.compile(r"\{\{[^{}\n]+\}\}")
_TEMPLATE_SINGLE_RE = re.compile(
    r"\{(?:[A-Za-z_][\w.\-]*(?:[!:]?[^{}\n]*)?|[0-9]+(?:[!:]?[^{}\n]*)?)\}"
)
_PRINTF_RE = re.compile(
    r"%(?:(?:[0-9]+\$)|(?:\([A-Za-z_]\w*\)))?[-+#0]*[0-9]*(?:\.[0-9]+)?[sdifrxXoegc]"
)
_SHELL_VAR_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?:[^}\n]*)\}|\$[A-Za-z_][A-Za-z0-9_]*")
_ENV_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])(?:export[ \t]+)?[A-Z][A-Z0-9_]{2,}=[^\s]+")
_MINECRAFT_SECTION_RE = re.compile(r"§[0-9a-fk-orA-FK-OR]")
_MINECRAFT_AMP_RE = re.compile(r"(?<![A-Za-z0-9])&[0-9a-fk-or]")
_MINECRAFT_AMP_ALL_RE = re.compile(r"&[0-9a-fk-or]")
_MINECRAFT_AMP_ANCHORED_RE = re.compile(r"(?<![A-Za-z0-9])&[0-9a-fk-or](?![A-Za-z0-9])")
_SELECTOR_RE = re.compile(r"@[pares](?:\[[^\]\n]*\])?")
_GAME_COMMANDS = (
    "give|tp|teleport|gamemode|say|tell|msg|kill|summon|setblock|fill|execute|effect|"
    "enchant|xp|experience|clear|scoreboard|team|title|playsound|particle|locate|"
    "spawnpoint|time|weather|difficulty|gamerule|ban|pardon|kick|op|deop|whitelist|"
    "save-all|save-on|save-off|stop|reload|help|list|me|trigger|function|data|attribute|"
    "item|recipe|advancement|bossbar|loot|place|ride|schedule|spectate|spreadplayers|"
    "stopsound|tag|worldborder|seed|setworldspawn|forceload|publish|debug|jfr|perf|"
    "tellraw|clear|money|kit|warp|home|tpa|tpahere|spawn|pay|rank|perms?|ban-ip|"
    "pardon-ip|defaultgamemode|setidletimeout|transfer|return|random|damage|tick|"
    "teleport|summon"
)
_STANDALONE_COMMAND_LINE_RE = re.compile(
    r"^[ \t]*(?:\$[ \t]+[^\n]+|/(?:" + _GAME_COMMANDS + r")(?![A-Za-z0-9_/])[^\n]*)$",
    re.MULTILINE,
)
_SLASH_COMMAND_RE = re.compile(
    r"(?<![\w/])/(?:" + _GAME_COMMANDS + r")(?![A-Za-z0-9_/])\b"
    r"(?:[ \t]+(?:@[pares](?:\[[^\]\n]*\])?|~[-\d.]*|[0-9]+|[a-z_]+:[a-z_]+|\"[^\"]*\"))*",
)
_KNOWN_COMMANDS = (
    "fex|git|pip|pip3|python|python3|pytest|npm|pnpm|yarn|flatpak|docker|apt|apt-get|"
    "systemctl|journalctl|uvicorn|make|cmake|cargo|go|node|bash|sh|curl|wget|tar|chmod|"
    "mkdir|rm|cp|mv|cat|grep|sed|awk|find|ssh|scp|rsync|ffmpeg|wine|dpkg|snap|podman|"
    "kubectl|helm|sqlite3|psql|mysql|redis-cli|jq|yq|nano|vim|code|gcc|g\\+\\+|javac|java|"
    "rustc|python3\\.1[0-9]|flatpak-builder|fex-gui|fex-api"
)
_COMMAND_ARGS = (
    r"(?:--?[A-Za-z][\w-]*(?:=\S+)?(?:[ \t]+(?!(?:and|or|then|but|to|the|a|an|in|on|for|with|is|are|if|when|while|from|by|of)\b)[A-Za-z0-9_.:/@+\-]+)?"
    r"|(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+"
    r"|[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}"
    r"|[A-Z0-9_]+=[^\s]+"
    r"|(?:run|install|uninstall|commit|push|pull|clone|add|status|diff|log|checkout|"
    r"branch|merge|rebase|translate|analyze-style|rewrite|check-quality|serve|doctor|"
    r"history|glossary|settings|export|import|test|tests|build|start|stop|restart|"
    r"enable|disable|list|show|info|version|help|update|upgrade|remove|create|delete|"
    r"init|apply|exec|ps|logs|compose|up|down|shell|env|venv|bench|style|metrics|"
    r"telegram|documents|search|clean|freeze|wheel|sdist|publish|config|set|get|reset|"
    r"backup|restore|install|remove|autoremove|purge|update|upgrade|list|run|restart)"
    r")"
)
_KNOWN_COMMAND_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])(?:sudo[ \t]+)?(?:" + _KNOWN_COMMANDS + r")\b"
    r"(?:[ \t]+" + _COMMAND_ARGS + r")+",
)
_CLI_FLAG_RE = re.compile(r"(?<![\w-])--?[A-Za-z][\w-]*(?:=\S+)?")
_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|\\\\)(?:[^\s\\/:*?\"<>|]+[\\/]?)+")
_UNIX_ABS_PATH_RE = re.compile(r"(?<![\w:.~])/(?:[\w.@+\-]+/)+[\w.@+\-]+")
_KNOWN_ABS_PATH_RE = re.compile(
    r"(?<![\w:.~])/(?:tmp|etc|usr|var|home|opt|bin|sbin|dev|proc|sys|root|mnt|media|srv|run)"
    r"(?:/[^\s<>\"'`]+)?"
)
_HOME_REL_PATH_RE = re.compile(r"(?:~|\.{1,2})/(?:[\w.@+\-]+/)*[\w.@+\-]*")
_MULTI_SEG_PATH_RE = re.compile(r"(?<![\w./-])(?:[\w.@+\-]+/){2,}[\w.@+\-]+")
_EXT_PATH_RE = re.compile(
    r"(?<![\w./-])(?:[\w.@+\-]+/)+[\w.@+\-]+\.[A-Za-z0-9]{1,8}(?![\w])"
)
_ACRONYM_PATH_RE = re.compile(r"(?<![\w./-])(?:[A-Z]{2,}/)+[A-Z]{2,}(?![\w])")
_FILE_EXTENSIONS = (
    "txt|md|markdown|rst|py|pyi|js|mjs|cjs|jsx|ts|tsx|json|jsonl|yaml|yml|toml|xml|"
    "html|htm|xhtml|css|scss|sass|less|csv|tsv|ini|cfg|conf|log|sh|bash|zsh|fish|bat|"
    "cmd|ps1|exe|dll|so|zip|tar|gz|bz2|xz|7z|rar|png|jpg|jpeg|gif|svg|webp|ico|bmp|"
    "pdf|doc|docx|xls|xlsx|ppt|pptx|odt|ods|epub|mobi|mp3|mp4|mkv|avi|mov|webm|wav|"
    "ogg|flac|db|sqlite|sqlite3|sql|lock|env|editorconfig|gitignore|cfg|c|h|cc|cpp|"
    "hpp|java|class|jar|go|rs|rb|php|swift|kt|lua|r|tex|bib|apk|deb|rpm|bin|iso|dat|"
    "bak|tmp|ttf|otf|woff|woff2|desktop|service|proto|graphql|prisma|vue|svelte"
)
_FILENAME_RE = re.compile(
    r"(?<![\w./-])[\w\-]+(?:\.[\w\-]+)*\.(?:" + _FILE_EXTENSIONS + r")(?![\w])",
    re.IGNORECASE,
)
_DOTFILE_RE = re.compile(r"(?:^|(?<=[\s(\[\"'`]))\.[A-Za-z][A-Za-z0-9_.\-]*")
_VERSION_RE = re.compile(r"(?<![\w.])v?[0-9]+(?:\.[0-9]+){2,}(?:[-+][A-Za-z0-9.]+)?(?![\w.])")
_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{3,8}(?![\w])")
_HEX_RE = re.compile(r"(?<![\w])0[xX][0-9A-Fa-f]+(?![\w])")
_NUMBER_RE = re.compile(
    r"(?<![\w\u0600-\u06FF])"
    r"(?:[$€£¥]\s?)?"
    r"(?:[0-9\u06F0-\u06F9\u0660-\u0669]{1,3}(?:[,\u066C][0-9\u06F0-\u06F9\u0660-\u0669]{3})+"
    r"|[0-9\u06F0-\u06F9\u0660-\u0669]+)"
    r"(?:[.:/\-][0-9\u06F0-\u06F9\u0660-\u0669]+)*"
    r"(?:[-–—][0-9\u06F0-\u06F9\u0660-\u0669]+)"
    r"?(?:[A-Za-z%]{1,4})?"
    r"(?![\w\u0600-\u06FF])"
)
_MIXED_CASE_BRAND_RE = re.compile(
    r"(?<![\w])(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)(?![\w])"
)
_NAME_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*")
_NEXT_NUMBER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)*")

# Words that are never protected as single proper names: function words,
# greetings, days/months, languages and common heading nouns.  Kept
# conservative so that capitalised common words still get translated.
_NON_NAME_WORDS = {
    # pronouns / determiners / quantifiers
    "i", "me", "my", "mine", "myself", "you", "your", "yours", "yourself",
    "he", "him", "his", "himself", "she", "her", "hers", "herself", "it", "its",
    "itself", "we", "us", "our", "ours", "ourselves", "they", "them", "their",
    "theirs", "themselves", "this", "that", "these", "those", "who", "whom",
    "whose", "which", "what", "whatever", "whoever", "someone", "somebody",
    "anyone", "anybody", "everyone", "everybody", "nobody", "nothing",
    "something", "anything", "everything", "the", "a", "an", "some", "any",
    "each", "every", "no", "none", "all", "both", "either", "neither", "many",
    "much", "few", "several", "other", "others", "another", "such", "own",
    # conjunctions / prepositions / adverbs
    "and", "or", "but", "nor", "so", "yet", "for", "because", "although",
    "though", "while", "whereas", "if", "unless", "until", "since", "after",
    "before", "when", "whenever", "where", "wherever", "whether", "than", "then",
    "also", "too", "very", "just", "only", "even", "still", "already", "not",
    "yes", "no", "ok", "okay", "please", "however", "therefore", "thus", "hence",
    "moreover", "furthermore", "otherwise", "instead", "besides", "meanwhile",
    "finally", "first", "second", "third", "next", "last", "once", "twice",
    "in", "on", "at", "by", "with", "from", "into", "onto", "over", "under",
    "about", "above", "below", "between", "among", "through", "during", "without",
    "within", "against", "toward", "towards", "upon", "around", "behind", "beside",
    "across", "along", "off", "out", "up", "down", "near", "past", "per", "via",
    "to", "of", "as", "like", "unlike", "despite", "except", "including",
    # auxiliaries (deliberately excluding "will" and "may", which are names too)
    "am", "is", "are", "was", "were", "be", "been", "being", "have", "has",
    "had", "having", "do", "does", "did", "done", "can", "could", "should",
    "would", "must", "might", "shall", "am", "pm",
    # greetings / polite words
    "hello", "hi", "hey", "welcome", "dear", "thanks", "thank", "sorry", "good",
    "bad", "great", "nice", "happy", "merry", "morning", "afternoon", "evening",
    "night", "bye", "goodbye", "farewell", "congratulations", "cheers",
    # days / months / seasons / holidays
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "spring", "summer", "autumn",
    "fall", "winter", "christmas", "easter", "halloween", "thanksgiving",
    "nowruz", "birthday", "year", "month", "week", "day", "hour", "minute",
    "second", "today", "tomorrow", "yesterday", "time", "morning", "noon",
    "midnight", "century", "decade", "moment", "date",
    # numbers
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty",
    "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion",
    # languages / nationalities (these should be translated)
    "english", "persian", "farsi", "arabic", "french", "german", "spanish",
    "italian", "chinese", "japanese", "korean", "russian", "turkish", "hindi",
    "portuguese", "dutch", "greek", "hebrew", "polish", "swedish", "norwegian",
    "irian", "iranian", "american", "british", "canadian", "australian", "indian",
    "european", "asian", "african", "latin",
    # titles / headings / document structure
    "mr", "mrs", "ms", "miss", "dr", "doctor", "prof", "professor", "sir", "madam",
    "chapter", "part", "book", "section", "page", "figure", "fig", "table",
    "example", "exercise", "question", "answer", "note", "warning", "tip",
    "step", "level", "stage", "phase", "unit", "lesson", "appendix",
    "introduction", "conclusion", "summary", "contents", "index", "act", "scene",
    "episode", "verse", "line", "case", "item", "option", "setting", "settings",
    "button", "menu", "file", "folder", "window", "dialog", "screen", "tab",
    "list", "title", "author", "publisher", "version", "release", "update",
    "addon", "mod", "world", "war", "player", "user", "admin", "administrator",
    "god", "uncle", "aunt",
    "mom", "mother", "dad", "father", "brother", "sister", "son", "daughter",
    "friend", "friends", "enemy", "boss", "hero", "villain", "narrator",
    "reader", "viewer", "customer", "client", "server",
    "school", "class", "teacher", "student", "police", "officer",
    "doctor", "nurse", "president", "minister", "director", "manager", "captain",
    "general", "colonel", "major", "sergeant", "detective", "sheriff",
}
# Previous-word blockers for *single* capitalised mid-sentence candidates.
_PREV_SKIP_WORDS = {
    "the", "a", "an", "this", "that", "these", "those", "my", "your", "his",
    "her", "its", "our", "their", "some", "any", "each", "every", "no", "one",
    "two", "three", "many", "few", "several", "all", "both", "another", "other",
    "happy", "good", "great", "nice", "merry", "dear", "sorry", "welcome",
    "please", "thank", "thanks", "hello", "hi", "hey", "very", "too", "so",
    "quite", "really", "just", "only", "even", "still", "also",
}
_NAME_CONNECTORS = {
    "of", "the", "and", "for", "de", "la", "van", "von", "del", "da", "di",
    "bin", "al", "el", "y", "e", "le", "du", "des", "dos", "das", "ter", "ten",
    "der", "den", "zu", "zur", "af", "av", "ibn", "bint",
}
# Organisation / place / title words that count as part of a multi-word name
# phrase ("Order of the Silver Dawn", "Lincoln High School", "World War II")
# but are not protected as isolated capitalised words.
_NAME_TITLE_WORDS = {
    "order", "house", "clan", "guild", "kingdom", "empire", "legion", "temple",
    "council", "brotherhood", "sisterhood", "company", "team", "group", "society",
    "academy", "institute", "university", "college", "school", "class", "church",
    "cathedral", "mosque", "ministry", "department", "agency", "bureau",
    "committee", "board", "association", "union", "league", "party", "army",
    "navy", "force", "guard", "watch", "corps", "division", "regiment",
    "battalion", "squadron", "fleet", "crew", "gang", "circle", "club",
    "network", "project", "program", "programme", "operation", "mission",
    "campaign", "chronicle", "saga", "legend", "tale", "series", "trilogy",
    "republic", "federation", "alliance", "state", "city", "town", "village",
    "river", "mountain", "sea", "ocean", "forest", "island", "valley", "desert",
    "station", "base", "fort", "castle", "palace", "hotel", "street", "avenue",
    "road", "park", "bridge", "tower", "world", "war", "realm", "dimension",
    "shrine", "temple", "sanctuary", "citadel", "keep", "manor", "estate",
    "vault", "archive", "library", "museum", "hospital", "clinic", "bank",
    "exchange", "market", "shop", "store", "inn", "tavern", "hall", "court",
    "tribunal", "senate", "parliament", "congress", "assembly", "conclave",
    "syndicate", "cartel", "mafia", "tribe", "nation", "province", "county",
    "district", "region", "zone", "sector", "block", "quarter", "isle", "bay",
    "harbor", "harbour", "port", "dock", "mine", "quarry", "factory", "mill",
    "farm", "ranch", "lodge", "camp", "outpost", "citadel", "arena", "stadium",
    "theater", "theatre", "opera", "gallery", "studio", "workshop", "lab",
    "laboratory", "observatory", "monastery", "abbey", "chapel", "shrine",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _trim_url(text: str, start: int, end: int) -> tuple[int, int]:
    """Trim sentence punctuation and unbalanced closing brackets from a URL."""
    while end > start and text[end - 1] in ".,;:!?\"'»”’":
        end -= 1
    while end > start and text[end - 1] in ")]}":
        ch = text[end - 1]
        opener = {")": "(", "]": "[", "}": "{"}[ch]
        segment = text[start:end]
        if segment.count(opener) < segment.count(ch):
            end -= 1
        else:
            break
    return start, end


def _fenced_code_spans(text: str) -> list[tuple[int, int]]:
    """Return spans of fenced code blocks (``` or ~~~), including unclosed ones."""
    spans: list[tuple[int, int]] = []
    lines = text.splitlines(keepends=True)
    pos = 0
    open_start: int | None = None
    marker = ""
    for raw in lines:
        body = raw.rstrip("\r\n")
        match = _FENCED_OPEN_RE.match(body)
        if open_start is None:
            if match:
                open_start = pos
                marker = match.group(1)[0]
        else:
            if match and match.group(1)[0] == marker:
                spans.append((open_start, pos + len(raw)))
                open_start = None
                marker = ""
        pos += len(raw)
    if open_start is not None:
        spans.append((open_start, len(text)))
    return spans


_TIDY_INLINE_KINDS = {"markup", "markdown", "code", "entity", "minecraft"}
_TIDY_LEFT_PUNCT = "([{«“\"'‘`"
_TIDY_RIGHT_PUNCT = ".,;:!?،؛؟…»”’)]}"


def _tidy_restored_spacing(text: str, protected: ProtectedText) -> str:
    """Remove engine-inserted spaces where the source had none.

    Machine translation engines often pad tokens with spaces
    (``<color=red> تنظیمات </color>``).  When the original source had no
    whitespace between a protected span and its neighbour, that whitespace is
    engine noise and is removed after restoration.  Intentional spaces from the
    source are preserved.

    The rule is deliberately narrow:

    * inline markup / markdown / code tokens may be tightened against any
      adjacent text (the source had the tag attached to its content);
    * other protected items (names, numbers, placeholders, URLs, ...) are
      tightened only against attached punctuation, so
      ``"سلام {player_name} و ..."`` never loses the space before a word while
      ``"Alice , then"`` becomes ``"Alice, then"``.

    Only spaces/tabs are touched; newlines never are.
    """
    source = getattr(protected, "source", "") or ""
    source_spans = list(getattr(protected, "source_spans", []) or [])
    items = list(getattr(protected, "items", []) or [])
    if not text or not source or len(source_spans) != len(items):
        return text
    out: list[str] = []
    pos = 0
    for item, (s_start, s_end) in zip(items, source_spans):
        needle = item.original
        if not needle or s_end > len(source):
            continue
        found = text.find(needle, pos)
        if found < 0:
            continue
        soft = item.kind in _TIDY_INLINE_KINDS
        left_tight = s_start > 0 and source[s_start - 1] not in " \t\r\n"
        right_tight = s_end < len(source) and source[s_end] not in " \t\r\n"
        before = text[pos:found]
        if left_tight and not soft:
            kept = before.rstrip(" \t")
            prev_char = kept[-1] if kept else ""
            # Only drop the gap when it sits after an opening bracket/quote.
            if prev_char not in _TIDY_LEFT_PUNCT:
                kept = before
            out.append(text[pos : pos + len(kept)])
        elif left_tight:
            out.append(before.rstrip(" \t"))
        else:
            out.append(before)
        out.append(needle)
        pos = found + len(needle)
        if right_tight and not soft:
            k = pos
            while k < len(text) and text[k] in " \t":
                k += 1
            next_char = text[k] if k < len(text) else ""
            # Only drop the gap when the next visible character is attached
            # punctuation, not a word.
            if next_char and next_char in _TIDY_RIGHT_PUNCT:
                pos = k
        elif right_tight:
            k = pos
            while k < len(text) and text[k] in " \t":
                k += 1
            pos = k
    out.append(text[pos:])
    return "".join(out)


def _is_sentence_start(text: str, pos: int) -> bool:
    """True when *pos* begins a sentence or line (ignoring opening quotes)."""
    i = pos - 1
    while i >= 0 and text[i] in " \t\"'“”‘’«»([{":
        i -= 1
    if i < 0:
        return True
    if text[i] in "\n\r.!?…؟":
        return True
    # Dialogue dash at the beginning of a line: "- Hello ..."
    j = i
    while j >= 0 and text[j] in " \t":
        j -= 1
    if text[j] in "-–—" and (j == 0 or text[j - 1] in "\n\r"):
        return True
    return False


def _trim_path_end(text: str, start: int, end: int) -> tuple[int, int]:
    """Trim sentence punctuation / unbalanced closing brackets from a path."""
    while end > start and text[end - 1] in ".,;:!?\"'»”’":
        end -= 1
    while end > start and text[end - 1] in ")]}":
        ch = text[end - 1]
        opener = {")": "(", "]": "[", "}": "{"}[ch]
        segment = text[start:end]
        if segment.count(opener) < segment.count(ch):
            end -= 1
        else:
            break
    return start, end


def _after_opening_tag(text: str, pos: int) -> bool:
    """True when *pos* directly follows an opening HTML/markup tag."""
    i = pos - 1
    while i >= 0 and text[i] in " \t":
        i -= 1
    if i < 0 or text[i] != ">":
        return False
    j = text.rfind("<", 0, i)
    if j < 0:
        return False
    return not text.startswith("</", j)


def _is_all_caps(word: str) -> bool:
    letters = [c for c in word if c.isalpha()]
    return len(letters) >= 2 and all(c.isupper() for c in letters)


def _name_base(word: str) -> str:
    """Lower-case the head of a name token, stripping possessive ``'s``."""
    base = word.replace("’", "'")
    if base.lower().endswith("'s"):
        base = base[:-2]
    return base.lower()


def _name_like(word: str) -> bool:
    if not word or not word[0].isupper():
        return False
    base = _name_base(word)
    if not base or base in _NON_NAME_WORDS:
        return False
    if len(base) < 2 and not _is_all_caps(word):
        return False
    return True


# ---------------------------------------------------------------------------
# TermProtector
# ---------------------------------------------------------------------------
class TermProtector:
    """Protect identifiers, glossary terms and names before machine translation."""

    def __init__(
        self,
        glossary: Iterable[Any] | None = None,
        protect_names: bool = True,
        protect_numbers: bool = True,
        token_style: str = "brackets",
        *,
        protect_markdown: bool = True,
        protect_commands: bool = True,
        protect_paths: bool = True,
        protect_code: bool = True,
        protect_urls: bool = True,
        protect_emails: bool = True,
        protect_glossary: bool = True,
        name_min_words: int = 2,
    ) -> None:
        self.glossary: list[GlossaryEntry] = coerce_glossary(glossary)
        self.protect_names = bool(protect_names)
        self.protect_numbers = bool(protect_numbers)
        self.token_style = normalize_token_style(token_style)
        self.protect_markdown = bool(protect_markdown)
        self.protect_commands = bool(protect_commands)
        self.protect_paths = bool(protect_paths)
        self.protect_code = bool(protect_code)
        self.protect_urls = bool(protect_urls)
        self.protect_emails = bool(protect_emails)
        self.protect_glossary = bool(protect_glossary)
        self.name_min_words = max(1, int(name_min_words or 2))

    # ----------------------------------------------------------- category claimers
    def _claim_code(self, claimer: _Claimer) -> None:
        text = claimer.text
        if self.protect_code:
            for start, end in _fenced_code_spans(text):
                claimer.claim(start, end, "code", note="fenced code block")
            for match in _INLINE_CODE_RE.finditer(text):
                claimer.claim(match.start(), match.end(), "code", note="inline code")

    def _claim_markdown_links(self, claimer: _Claimer) -> None:
        text = claimer.text
        # Reference definitions: "[id]: url" - never translatable.
        for match in _MD_REF_DEF_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "markdown", note="link reference definition")
        # Inline links/images: protect only "[" / "![" and "](url)" so the
        # label text can still be translated.
        for match in _MD_LINK_RE.finditer(text):
            img = match.group("img")
            label = match.group("label")
            label_start = match.start("label")
            label_end = match.end("label")
            suffix_start = label_end
            suffix_end = match.end()
            if not label:
                claimer.claim(match.start(), match.end(), "markdown", note="empty markdown link")
                continue
            claimer.claim(match.start(), match.start() + len(img) + 1, "markdown", note="markdown link bracket")
            claimer.claim(suffix_start, suffix_end, "markdown", note="markdown link target")
        # Reference links: protect "[label]" brackets and "][ref]".
        for match in _MD_REF_LINK_RE.finditer(text):
            img = match.group("img")
            label_end = match.end("label")
            if match.start("label") == match.end("label"):
                continue
            claimer.claim(match.start(), match.start() + len(img) + 1, "markdown", note="markdown reference bracket")
            claimer.claim(label_end, match.end(), "markdown", note="markdown reference target")
        # Autolinks <https://...>.
        for match in _AUTOLINK_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "url", note="autolink")

    def _claim_markup(self, claimer: _Claimer) -> None:
        text = claimer.text
        for pattern, note in (
            (_HTML_COMMENT_RE, "html comment"),
            (_CDATA_RE, "cdata"),
            (_DOCTYPE_RE, "doctype"),
            (_PI_RE, "processing instruction"),
            (_HTML_TAG_RE, "html/xml tag"),
            (_GAME_TAG_RE, "game/ui markup tag"),
        ):
            for match in pattern.finditer(text):
                claimer.claim(match.start(), match.end(), "markup", note=note)
        for match in _HTML_ENTITY_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "entity", note="html entity")

    def _claim_urls(self, claimer: _Claimer) -> None:
        text = claimer.text
        if self.protect_emails:
            for match in _EMAIL_RE.finditer(text):
                claimer.claim(match.start(), match.end(), "email", note="email address")
        if self.protect_urls:
            for match in _URL_RE.finditer(text):
                start, end = _trim_url(text, match.start(), match.end())
                if end > start:
                    claimer.claim(start, end, "url", note="url")
            for match in _DOMAIN_RE.finditer(text):
                start, end = _trim_url(text, match.start(), match.end())
                if end > start:
                    claimer.claim(start, end, "url", note="domain")

    def _claim_markdown(self, claimer: _Claimer) -> None:
        if not self.protect_markdown:
            return
        text = claimer.text
        # Emphasis markers: only protect the delimiter characters themselves.
        for pattern in _MD_EMPHASIS_PATTERNS:
            for match in pattern.finditer(text):
                inner_start, inner_end = match.span(1)
                open_end = inner_start
                close_start = inner_end
                if open_end > match.start():
                    claimer.claim(match.start(), open_end, "markdown", note="markdown emphasis marker")
                if match.end() > close_start:
                    claimer.claim(close_start, match.end(), "markdown", note="markdown emphasis marker")
        for match in _MD_THEMATIC_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "markdown", note="thematic break")
        for match in _MD_PREFIX_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "markdown", note="markdown line prefix")

    def _claim_placeholders(self, claimer: _Claimer) -> None:
        text = claimer.text
        # printf specifiers first: "%1$s" must not be split by the shell
        # variable rule ("$s").
        for match in _PRINTF_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "format", note="printf format specifier")
        # Shell variables next so "${USER}" is not claimed as a "{USER}"
        # template placeholder inside a shell expression.
        for match in _SHELL_VAR_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "variable", note="shell variable")
        for match in _ENV_ASSIGN_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "variable", note="environment assignment")
        for match in _TEMPLATE_DOUBLE_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "template", note="template placeholder")
        for match in _TEMPLATE_SINGLE_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "template", note="template placeholder")

    def _claim_game_and_commands(self, claimer: _Claimer) -> None:
        text = claimer.text
        for match in _MINECRAFT_SECTION_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "minecraft", note="Minecraft formatting code")
        # "&a" codes: only treat ampersand codes as Minecraft formatting when
        # the text actually contains a boundary-anchored signal, otherwise
        # "fish&chips" style prose would be misread.  Once a signal is found,
        # also protect codes attached directly to words (e.g. "&aGreen&r").
        amp_matches = list(_MINECRAFT_AMP_RE.finditer(text))
        if amp_matches:
            # A boundary-anchored code proves the text uses Minecraft codes,
            # so also protect codes attached directly to words ("&aGreen&r").
            # Attached codes are only taken when not followed by a lowercase
            # word continuation, so "Fish&chips" is left alone even when other
            # Minecraft codes appear in the same text.
            for match in _MINECRAFT_AMP_ALL_RE.finditer(text):
                after = text[match.end() : match.end() + 1]
                if after.isascii() and after.islower():
                    continue
                claimer.claim(
                    match.start(), match.end(), "minecraft", note="Minecraft formatting code"
                )
        if not self.protect_commands:
            return
        for match in _STANDALONE_COMMAND_LINE_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "command", note="command line")
        for match in _SLASH_COMMAND_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "command", note="slash command")
        for match in _SELECTOR_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "command", note="target selector")
        for match in _KNOWN_COMMAND_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "command", note="command")
        for match in _CLI_FLAG_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "command", note="cli flag")

    def _claim_paths(self, claimer: _Claimer) -> None:
        if not self.protect_paths:
            return
        text = claimer.text
        patterns: tuple[tuple[re.Pattern[str], str], ...] = (
            (_WIN_PATH_RE, "windows path"),
            (_UNIX_ABS_PATH_RE, "absolute path"),
            (_KNOWN_ABS_PATH_RE, "absolute path"),
            (_HOME_REL_PATH_RE, "relative path"),
            (_MULTI_SEG_PATH_RE, "relative path"),
            (_EXT_PATH_RE, "file path"),
            (_ACRONYM_PATH_RE, "path"),
            (_FILENAME_RE, "filename"),
            (_DOTFILE_RE, "dotfile"),
        )
        for pattern, note in patterns:
            for match in pattern.finditer(text):
                start, end = match.span()
                while start < end and text[start].isspace():
                    start += 1
                start, end = _trim_path_end(text, start, end)
                claimer.claim(start, end, "path", note=note)

    def _claim_brand_casing(self, claimer: _Claimer) -> None:
        if not self.protect_names:
            return
        for match in _MIXED_CASE_BRAND_RE.finditer(claimer.text):
            claimer.claim(match.start(), match.end(), "name", note="mixed-case brand/name")

    def _claim_versions_numbers(self, claimer: _Claimer) -> None:
        text = claimer.text
        for match in _VERSION_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "version", note="version")
        for match in _HEX_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "number", note="hexadecimal literal")
        for match in _COLOR_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "number", note="hex colour")
        if not self.protect_numbers:
            return
        for match in _NUMBER_RE.finditer(text):
            claimer.claim(match.start(), match.end(), "number", note="number")

    def _claim_glossary(self, claimer: _Claimer) -> None:
        if not self.protect_glossary or not self.glossary:
            return
        entries = sorted(self.glossary, key=lambda e: len(e.source), reverse=True)
        boundary_before = f"(?<![{PERSIAN_LETTER_CLASS}0-9A-Za-z_])"
        boundary_after = f"(?![{PERSIAN_LETTER_CLASS}0-9A-Za-z_])"
        for entry in entries:
            flags = 0 if entry.case_sensitive else re.IGNORECASE
            source = entry.source
            if not source.strip():
                continue
            # If the term starts/ends with a word character, enforce word
            # boundaries so "Art" never matches inside "Party".
            before = boundary_before if re.match(r"[A-Za-z0-9_\u0600-\u06FF]", source[0]) else ""
            after = boundary_after if re.match(r"[A-Za-z0-9_\u0600-\u06FF]", source[-1]) else ""
            try:
                pattern = re.compile(before + re.escape(source) + after, flags)
            except re.error:  # pragma: no cover - defensive
                continue
            replacement = desired_target(entry)
            note = f"glossary source: {source}"
            for match in pattern.finditer(claimer.text):
                claimer.claim(match.start(), match.end(), "glossary", replacement, note)

    def _claim_names(self, claimer: _Claimer) -> None:
        if not self.protect_names:
            return
        text = claimer.text
        word_matches = list(_NAME_WORD_RE.finditer(text))
        if not word_matches:
            return
        words = [(m.start(), m.end(), m.group(0)) for m in word_matches]

        def word_overlaps(start: int, end: int) -> bool:
            return claimer.overlaps(start, end)

        i = 0
        total = len(words)
        while i < total:
            w_start, w_end, word = words[i]
            if word_overlaps(w_start, w_end) or not word[0].isupper():
                i += 1
                continue
            # Build a capitalised sequence starting at word i.
            seq: list[tuple[int, int, str, str]] = [(w_start, w_end, word, "word")]
            j = i + 1
            while j < total:
                n_start, n_end, n_word = words[j]
                if word_overlaps(n_start, n_end):
                    break
                gap = text[seq[-1][1] : n_start]
                if not re.fullmatch(r"[ \t]+", gap):
                    break
                if n_word[0].isupper():
                    seq.append((n_start, n_end, n_word, "word"))
                    j += 1
                    continue
                lower = n_word.lower()
                if lower in _NAME_CONNECTORS:
                    # Consume a chain of connectors ("of the") only when it is
                    # followed by another capitalised word ("Lord of the Rings").
                    k = j
                    chain: list[tuple[int, int, str, str]] = []
                    prev_end = seq[-1][1]
                    while k < total:
                        c_start, c_end, c_word = words[k]
                        if word_overlaps(c_start, c_end):
                            break
                        if c_word.lower() not in _NAME_CONNECTORS:
                            break
                        if not re.fullmatch(r"[ \t]+", text[prev_end:c_start]):
                            break
                        chain.append((c_start, c_end, c_word, "connector"))
                        prev_end = c_end
                        k += 1
                    if k < total and chain:
                        p_start, p_end, p_word = words[k]
                        if (
                            p_word[0].isupper()
                            and not word_overlaps(p_start, p_end)
                            and re.fullmatch(r"[ \t]+", text[chain[-1][1] : p_start])
                        ):
                            seq.extend(chain)
                            seq.append((p_start, p_end, p_word, "word"))
                            j = k + 1
                            continue
                    break
                # A numeric token right after a capitalised word ("Windows 11").
                num = _NEXT_NUMBER_RE.match(text, n_start)
                if num is not None and num.start() == n_start:
                    num_end = num.end()
                    if not claimer.overlaps(n_start, num_end):
                        seq.append((n_start, num_end, num.group(0), "number"))
                        j += 1
                        # Continue only if another capitalised word follows directly.
                        if j < total:
                            q_start, q_end, q_word = words[j]
                            if (
                                q_word[0].isupper()
                                and re.fullmatch(r"[ \t]+", text[num_end:q_start])
                                and not word_overlaps(q_start, q_end)
                            ):
                                seq.append((q_start, q_end, q_word, "word"))
                                j += 1
                                continue
                        break
                break

            strong = [
                (s, e, w) for s, e, w, t in seq if t == "word" and _name_like(w)
            ]
            title_strong = [
                (s, e, w)
                for s, e, w, t in seq
                if t == "word" and w.lower() in _NAME_TITLE_WORDS
            ]
            effective: list[tuple[int, int, str]] = list(strong)
            for candidate in title_strong:
                if not any(candidate[0] == existing[0] for existing in effective):
                    effective.append(candidate)
            effective.sort(key=lambda entry: entry[0])
            has_number = any(t == "number" for _, _, _, t in seq)
            seq_start = seq[0][0]
            seq_end = seq[-1][1]

            claimed = False
            if len(effective) >= 2 or (len(strong) >= 1 and has_number):
                # Trim leading/trailing non-name words (e.g. "The").
                first_start = effective[0][0]
                last_end = effective[-1][1]
                if has_number:
                    for s, e, _w, t in seq:
                        if t == "number":
                            last_end = max(last_end, e)
                if not word_overlaps(first_start, last_end) and claimer.claim(
                    first_start, last_end, "name", note="proper name"
                ):
                    claimed = True
            elif len(strong) == 1:
                s, e, candidate = strong[0]
                base = _name_base(candidate)
                at_sentence_start = _is_sentence_start(text, s)
                prev_ok = True
                # Find the immediately preceding word token.
                for p_start, p_end, p_word in reversed(words):
                    if p_end <= s:
                        between = text[p_end:s]
                        if re.fullmatch(r"[ \t]+", between) and p_word.lower() in _PREV_SKIP_WORDS:
                            prev_ok = False
                        break
                if (
                    not at_sentence_start
                    and prev_ok
                    and not _after_opening_tag(text, s)
                    and len(base) >= 2
                    and claimer.claim(s, e, "name", note="proper name")
                ):
                    claimed = True
            if claimed:
                # Skip the words we just consumed.
                while i < total and words[i][0] <= seq_end:
                    i += 1
            else:
                i += 1

    # --------------------------------------------------------------- public API
    def protect(self, text: str) -> ProtectedText:
        """Replace protected spans in *text* with tokens."""
        if text is None:
            text = ""
        if not isinstance(text, str):
            text = str(text)
        claimer = _Claimer(text)
        self._claim_code(claimer)
        self._claim_markdown_links(claimer)
        self._claim_markup(claimer)
        self._claim_urls(claimer)
        self._claim_markdown(claimer)
        self._claim_placeholders(claimer)
        self._claim_game_and_commands(claimer)
        self._claim_paths(claimer)
        self._claim_glossary(claimer)
        self._claim_brand_casing(claimer)
        self._claim_names(claimer)
        self._claim_versions_numbers(claimer)

        spans = claimer.spans
        items: list[ProtectedItem] = []
        by_span: dict[int, ProtectedItem] = {}
        for index, (start, end, kind, replacement, note) in enumerate(spans):
            token = format_token(self.token_style, index)
            item = ProtectedItem(
                token=token,
                original=replacement,
                kind=kind,
                index=index,
                note=note,
            )
            items.append(item)
            by_span[start] = item

        if not spans:
            return ProtectedText(
                text=text, items=[], token_style=self.token_style, source=text, source_spans=[]
            )

        out: list[str] = []
        cursor = 0
        for start, end, _kind, _rep, _note in spans:
            if start > cursor:
                out.append(text[cursor:start])
            out.append(by_span[start].token)
            cursor = end
        if cursor < len(text):
            out.append(text[cursor:])
        return ProtectedText(
            text="".join(out),
            items=items,
            token_style=self.token_style,
            source=text,
            source_spans=[(start, end) for start, end, _k, _r, _n in spans],
        )

    # ------------------------------------------------------------ restore/verify
    def _scan(
        self,
        protected: ProtectedText,
        translated: str,
        *,
        tidy_spacing: bool = True,
    ) -> tuple[str, ProtectionReport]:
        translated = "" if translated is None else str(translated)
        items = list(getattr(protected, "items", []) or [])
        style = normalize_token_style(getattr(protected, "token_style", self.token_style))
        report = ProtectionReport(
            items=[
                ProtectedItem(
                    token=item.token,
                    original=item.original,
                    kind=item.kind,
                    index=item.index,
                    note=item.note,
                )
                for item in items
            ],
            token_style=style,
        )
        by_index = {int(item.index): item for item in items}
        scan_re = _token_scan_re(style)
        occurrences: dict[int, int] = {}
        corrupted_seen: list[str] = []
        repaired_seen: list[str] = []
        unexpected_seen: list[str] = []
        warnings: list[str] = []

        def note_unique(target: list[str], value: str) -> None:
            if value not in target:
                target.append(value)

        output: list[str] = []
        cursor = 0
        closer = _STYLE_CLOSER[style]
        for match in scan_re.finditer(translated):
            m_start, m_end = match.span()
            if m_start > cursor:
                output.append(translated[cursor:m_start])
            good_num = match.group("good_num") if "good_num" in match.groupdict() else None
            if good_num is not None:
                index = digits_to_int(good_num)
                item = by_index.get(index) if index is not None else None
                # An engine may append redundant closing delimiters directly
                # after an otherwise valid token ("[[FEX_0]]]"): consume and
                # flag them so ok=False and the pipeline can retry/fall back.
                extra_end = m_end
                while extra_end < len(translated) and translated[extra_end] == closer:
                    extra_end += 1
                if item is not None:
                    occurrences[index] = occurrences.get(index, 0) + 1
                    if extra_end > m_end:
                        full = translated[m_start:extra_end]
                        note_unique(corrupted_seen, full)
                        note_unique(repaired_seen, item.token)
                        warnings.append(
                            f"Token {item.token} was followed by {extra_end - m_end} extra "
                            f"closing delimiter(s) ({full!r}); repaired to {item.original!r}."
                        )
                    output.append(item.original)
                    cursor = extra_end
                else:
                    unexpected_text = translated[m_start:extra_end]
                    note_unique(unexpected_seen, unexpected_text)
                    output.append(unexpected_text)
                    warnings.append(
                        f"Unexpected token {match.group(0)!r} (no protected item with that index) was left unchanged."
                    )
                    cursor = extra_end
                continue

            # A token-like match in a non-configured style or malformed shape.
            num_text = None
            for key in ("num_a", "num_c", "num_b"):
                if match.groupdict().get(key):
                    num_text = match.group(key)
                    break
            index = digits_to_int(num_text) if num_text else None
            matched = match.group(0)
            # If a damaged token still ends with the configured closing
            # delimiter, engine-added extra closers belong to it as well.
            if index is not None and matched.endswith(closer):
                extra_end = m_end
                while extra_end < len(translated) and translated[extra_end] == closer:
                    extra_end += 1
                if extra_end > m_end:
                    matched = translated[m_start:extra_end]
                    m_end = extra_end
            if index is not None and index in by_index:
                item = by_index[index]
                occurrences[index] = occurrences.get(index, 0) + 1
                note_unique(corrupted_seen, matched)
                note_unique(repaired_seen, item.token)
                output.append(item.original)
                warnings.append(
                    f"Damaged token {matched!r} was repaired to {item.original!r}."
                )
            elif index is not None:
                note_unique(unexpected_seen, matched)
                note_unique(corrupted_seen, matched)
                output.append(matched)
                warnings.append(
                    f"Unexpected token-like text {matched!r} (unknown index) was left unchanged."
                )
            else:
                note_unique(corrupted_seen, matched)
                output.append(matched)
                warnings.append(
                    f"Malformed token-like text {matched!r} could not be repaired."
                )
            cursor = m_end
        if cursor < len(translated):
            output.append(translated[cursor:])

        # A leftover bare "FEX_0" the main scanner already handles above.
        for index, item in sorted(by_index.items()):
            count = occurrences.get(index, 0)
            if count == 0:
                report.missing.append(item.original)
                warnings.append(
                    f"Protected text {item.original!r} ({item.token}) is missing from the translation."
                )
            elif count > 1:
                report.duplicated.append(item.original)
                warnings.append(
                    f"Protected text {item.original!r} ({item.token}) appeared {count} times in the translation."
                )

        report.corrupted = corrupted_seen
        report.unexpected = unexpected_seen
        report.repaired = repaired_seen
        report.warnings = warnings
        report.ok = not (
            report.missing or report.duplicated or report.corrupted or report.unexpected
        )
        restored = "".join(output)
        if tidy_spacing:
            restored = _tidy_restored_spacing(restored, protected)
        return restored, report

    def restore(
        self,
        protected: ProtectedText,
        translated: str,
        *,
        tidy_spacing: bool = True,
    ) -> tuple[str, ProtectionReport]:
        """Restore protected spans in *translated*; return ``(text, report)``.

        With ``tidy_spacing=True`` (default) spaces/tabs that the engine
        inserted directly inside protected inline markup or next to protected
        identifiers are removed when the original source had none there.
        """
        return self._scan(protected, translated, tidy_spacing=tidy_spacing)

    def validate(self, protected: ProtectedText, translated: str) -> ProtectionReport:
        """Inspect *translated* for token damage without modifying it."""
        _text, report = self._scan(protected, translated, tidy_spacing=False)
        return report


__all__ = [
    "ProtectedText",
    "TOKEN_STYLES",
    "TermProtector",
    "format_token",
    "normalize_token_style",
]
