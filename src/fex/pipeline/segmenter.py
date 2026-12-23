"""Structure-preserving text segmentation and reassembly.

The translator must never silently flatten line breaks, blank lines, dialogue
turns or Markdown-ish line prefixes.  This module turns a text into ordered
:class:`Unit` objects and reassembles translated units in exactly the same
order.  Engine calls receive single-line segments; long lines are split into
sentences (or hard-split at whitespace as a last resort).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from fex.core.contracts import SegmentResult

_ABBREVIATIONS = {
    "mr", "mrs", "ms", "miss", "dr", "prof", "sr", "jr", "st", "vs", "etc",
    "eg", "ie", "e.g", "i.e", "no", "nos", "vol", "fig", "figs", "ch", "chap",
    "inc", "ltd", "co", "corp", "mt", "ft", "approx", "dept", "est", "min",
    "max", "sgt", "capt", "col", "gen", "lt", "rev", "hon", "pres", "gov",
    "sen", "rep", "messrs", "mmes", "ave", "blvd", "rd", "sq", "a.m", "p.m",
    "u.s", "u.k", "e.g.", "i.e.", "ph.d", "b.a", "m.a", "d.c",
}
_CLOSERS = "\"'”’»)]}"
_OPENERS = "\"'“‘«([{"
_END_CHARS = ".?!…"


@dataclass
class Unit:
    """One translatable or structural unit with exact surrounding whitespace."""

    index: int
    source: str = ""
    kind: str = "line"  # line | sentence | blank
    prefix: str = ""
    suffix: str = ""
    separator: str = ""
    line: int = 0
    result_index: int = -1
    extra: dict = field(default_factory=dict)

    @property
    def translatable(self) -> bool:
        return self.kind not in {"blank", "code", "raw"} and bool(self.source.strip())

    def to_segment_result(self) -> SegmentResult:
        return SegmentResult(
            index=self.index,
            source=self.source,
            translated="",
            kind=self.kind,
            prefix=self.prefix,
            suffix=self.suffix,
            separator=self.separator,
        )


def _prev_word(text: str, pos: int) -> str:
    start = pos
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] in ".'’"):
        start -= 1
    return text[start:pos].strip(".'’").lower()


def _is_abbreviation(text: str, pos: int) -> bool:
    word = _prev_word(text, pos)
    if not word:
        return False
    if word in _ABBREVIATIONS:
        return True
    # Initials such as "J. R. R. Tolkien" and numbered abbreviations.
    if len(word) == 1 and word.isalpha():
        return True
    if re.fullmatch(r"[a-z]\.[a-z]\.?", word):
        return True
    return False


def _looks_like_end(text: str, i: int) -> tuple[int, int]:
    """Return (end_of_punctuation, end_of_closers) if a sentence ends at i."""
    n = len(text)
    if text[i] not in _END_CHARS:
        return (-1, -1)
    # Decimal numbers / version strings: 3.14, v1.2
    if text[i] == "." and i > 0 and i + 1 < n and text[i - 1].isdigit() and text[i + 1].isdigit():
        return (-1, -1)
    if text[i] == "." and _is_abbreviation(text, i):
        return (-1, -1)
    # Ellipsis is one end marker.
    end = i + 1
    while end < n and text[end] in _END_CHARS:
        end += 1
    # Consume closing quotes/brackets directly attached to the punctuation.
    close_end = end
    while close_end < n and text[close_end] in _CLOSERS:
        close_end += 1
    if close_end < n and not text[close_end].isspace():
        return (-1, -1)
    # A single "." between lowercase words is usually an abbreviation/initial.
    if text[i] == "." and end == i + 1 and close_end < n:
        prev = _prev_word(text, i)
        nxt = text[close_end:].lstrip()
        if prev and len(prev) <= 3 and nxt[:1].islower():
            return (-1, -1)
    return end, close_end


def split_sentences_with_seps(text: str) -> list[tuple[str, str]]:
    """Split a line into sentence chunks while keeping trailing whitespace.

    Returns ``[(sentence_without_trailing_space, whitespace_after), ...]``.
    """
    if not text:
        return []
    parts: list[tuple[str, str]] = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        if text[i] in _END_CHARS:
            end, close_end = _looks_like_end(text, i)
            if end != -1:
                j = close_end
                while j < n and text[j] in " \t":
                    j += 1
                sentence = text[start:close_end].strip()
                sep = text[close_end:j]
                if sentence:
                    parts.append((sentence, sep))
                start = j
                i = j
                continue
        i += 1
    rest = text[start:].strip()
    if rest:
        parts.append((rest, ""))
    if not parts:
        return [(text.strip(), "")]
    return parts


def split_sentences(text: str) -> list[str]:
    return [s for s, _ in split_sentences_with_seps(text)]


def _hard_split(text: str, max_chars: int) -> list[tuple[str, str]]:
    """Split an overlong sentence at whitespace/comma boundaries."""
    out: list[tuple[str, str]] = []
    remaining = text.strip()
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        cut = -1
        for sep in (", ", "; ", ": ", " — ", " - "):
            pos = window.rfind(sep)
            if pos > max_chars // 3:
                cut = pos + len(sep)
                break
        if cut == -1:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = max_chars
        chunk = remaining[:cut].strip()
        rest = remaining[cut:]
        # Keep the whitespace that separated the pieces.
        ws = ""
        if cut < len(remaining) and remaining[cut - 1 : cut].isspace():
            ws = " "
        if chunk:
            out.append((chunk, ws))
        remaining = rest.strip()
    if remaining:
        out.append((remaining, ""))
    return out


_MD_PREFIX_RE = re.compile(
    r"^(?P<prefix>"
    r"#{1,6}[ \t]+"
    r"|(?:[-*+][ \t]+(?:\[[ xX]\][ \t]+)?)"
    r"|(?:\d+[.)][ \t]+)"
    r"|(?:>[ \t]?)+"
    r")"
)
_THEMATIC_BREAK_RE = re.compile(r"^(?:[-*_][ \t]*){3,}$")


def _md_prefix(core: str) -> tuple[str, str]:
    m = _MD_PREFIX_RE.match(core)
    if not m:
        return "", core
    prefix = m.group("prefix")
    return prefix, core[len(prefix) :]


def segment_text(
    text: str,
    *,
    max_chars: int = 400,
    sentence_segmentation: bool = True,
    preserve_markdown: bool = True,
) -> list[Unit]:
    """Create units preserving every newline and blank line exactly."""
    if not isinstance(text, str):
        text = str(text)
    max_chars = max(80, int(max_chars or 400))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = text.splitlines(keepends=True)
    if not raw_lines and text:
        raw_lines = [text]
    units: list[Unit] = []
    in_fence = False
    fence_marker = ""
    for line_number, raw in enumerate(raw_lines):
        if raw.endswith("\r\n"):
            body, ending = raw[:-2], "\r\n"
        elif raw.endswith("\n"):
            body, ending = raw[:-1], "\n"
        else:
            body, ending = raw, ""
        stripped = body.lstrip()
        # Fenced code blocks are structural: preserve verbatim, never translate.
        fence = ""
        if stripped.startswith("```"):
            fence = "```"
        elif stripped.startswith("~~~"):
            fence = "~~~"
        if in_fence:
            units.append(
                Unit(
                    index=len(units),
                    source="",
                    kind="code",
                    prefix=body,
                    separator=ending,
                    line=line_number,
                )
            )
            if fence and fence == fence_marker:
                in_fence = False
                fence_marker = ""
            continue
        if fence:
            in_fence = True
            fence_marker = fence
            units.append(
                Unit(
                    index=len(units),
                    source="",
                    kind="code",
                    prefix=body,
                    separator=ending,
                    line=line_number,
                )
            )
            continue
        if not body.strip():
            units.append(
                Unit(
                    index=len(units),
                    source="",
                    kind="blank",
                    prefix=body,
                    suffix="",
                    separator=ending,
                    line=line_number,
                )
            )
            continue
        leading_len = len(body) - len(body.lstrip())
        trailing_len = len(body) - len(body.rstrip())
        leading = body[:leading_len]
        trailing = body[len(body) - trailing_len :] if trailing_len else ""
        core = body[leading_len : len(body) - trailing_len if trailing_len else len(body)]
        md_prefix = ""
        if preserve_markdown:
            if _THEMATIC_BREAK_RE.match(core):
                units.append(
                    Unit(
                        index=len(units),
                        source="",
                        kind="raw",
                        prefix=body,
                        separator=ending,
                        line=line_number,
                    )
                )
                continue
            md_prefix, core = _md_prefix(core)
        if not core.strip():
            units.append(
                Unit(
                    index=len(units),
                    source="",
                    kind="raw",
                    prefix=body,
                    separator=ending,
                    line=line_number,
                )
            )
            continue
        if not sentence_segmentation or len(core) <= max_chars:
            units.append(
                Unit(
                    index=len(units),
                    source=core,
                    kind="line",
                    prefix=leading + md_prefix,
                    suffix=trailing,
                    separator=ending,
                    line=line_number,
                )
            )
            continue
        sentences: list[tuple[str, str]] = []
        for sentence, sep in split_sentences_with_seps(core):
            if len(sentence) > max_chars:
                pieces = _hard_split(sentence, max_chars)
                for k, (piece, psep) in enumerate(pieces):
                    sentences.append((piece, psep if k < len(pieces) - 1 else sep))
            else:
                sentences.append((sentence, sep))
        if not sentences:
            sentences = [(core, "")]
        for k, (sentence, sep_after) in enumerate(sentences):
            is_first = k == 0
            is_last = k == len(sentences) - 1
            units.append(
                Unit(
                    index=len(units),
                    source=sentence,
                    kind="sentence",
                    prefix=(leading + md_prefix) if is_first else "",
                    suffix=trailing if is_last else "",
                    separator=(ending if is_last else sep_after),
                    line=line_number,
                )
            )
    # Assign result indices only to translatable units.
    r = 0
    for unit in units:
        if unit.translatable:
            unit.result_index = r
            r += 1
    return units


def assemble_units(units: list[Unit], translated: dict[int, str]) -> str:
    """Reassemble translated units with original whitespace/newlines."""
    out: list[str] = []
    for unit in units:
        if not unit.translatable:
            out.append(unit.prefix + unit.separator)
            continue
        text = translated.get(unit.index, unit.source)
        out.append(unit.prefix + text + unit.suffix + unit.separator)
    return "".join(out)


def result_segments(units: list[Unit], translated: dict[int, str]) -> list[SegmentResult]:
    results: list[SegmentResult] = []
    for unit in units:
        if not unit.translatable:
            continue
        seg = unit.to_segment_result()
        seg.translated = translated.get(unit.index, "")
        results.append(seg)
    return results
