"""Rule-based Persian style rewriting for Fex Translator.

``PersianRewriter`` converts Persian text between registers using fast,
deterministic, offline rules.  It never adds or removes meaning, masks
protected terms / URLs / code / placeholders / numbers, and records every
change as a :class:`RewriteChange`.

Presets (canonical names from :mod:`fex.core.contracts`):

* ``natural`` - contemporary fluent Persian; converts overly formal phrasing
  and contracts the most common verbs (``من قادر به انجام این کار نیستم.`` ->
  ``من نمی‌تونم این کار رو انجام بدم.``);
* ``conversational`` - spoken dialogue with everyday contractions;
* ``strongly_colloquial`` - warmer, street-level forms (``واسه``, ``اونا``, ...);
* ``neutral`` - clear standard written Persian (colloquial forms normalised);
* ``formal`` / ``literary`` - respectful written Persian (colloquial forms
  upgraded; intentional formality is preserved).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from fex.core.contracts import RewriteChange, RewriteResult, normalize_style
from fex.language.persian import PERSIAN_LETTER_CLASS as _L, ZWNJ as _ZW, merge_spans

# ---------------------------------------------------------------------------
# Masking protected regions
# ---------------------------------------------------------------------------
_SENTINEL_RE = re.compile(r"\ue000(\d+)\ue001")
_MASK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\[\[FEX_\d+\]\]|\{\{FEX_\d+\}\}|⟦FEX_\d+⟧"),
    re.compile(r"(?ms)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?^[ \t]{0,3}\1[ \t]*$"),
    re.compile(r"(?<!`)(`{1,3})(?!`)([^`\n]+?)(?<!`)\1(?!`)"),
    re.compile(r"(?:(?:https?|ftp|file)://|www\.|mailto:)[^\s<>\"'`]+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    re.compile(r"\{\{[^{}\n]+\}\}|\{(?:[A-Za-z_][\w.\-]*|[0-9]+)(?:[!:]?[^{}\n]*)?\}"),
    re.compile(r"%(?:(?:[0-9]+\$)|(?:\([A-Za-z_]\w*\)))?[-+#0]*[0-9]*(?:\.[0-9]+)?[sdifrxXoegc]"),
    re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?:[^}\n]*)\}|\$[A-Za-z_][A-Za-z0-9_]*"),
)


def _mask(text: str, protected_terms: Sequence[str]) -> tuple[str, list[str]]:
    spans: list[tuple[int, int]] = []
    for pattern in _MASK_PATTERNS:
        for match in pattern.finditer(text):
            spans.append(match.span())
    for term in protected_terms:
        if not term:
            continue
        flags = re.IGNORECASE if term.isascii() else 0
        try:
            pattern = re.compile(
                r"(?<![\w\u0600-\u06FF])" + re.escape(term) + r"(?![\w\u0600-\u06FF])",
                flags,
            )
        except re.error:
            continue
        for match in pattern.finditer(text):
            spans.append(match.span())
    merged = merge_spans(spans)
    if not merged:
        return text, []
    originals: list[str] = []
    out: list[str] = []
    cursor = 0
    for index, (start, end) in enumerate(merged):
        if start > cursor:
            out.append(text[cursor:start])
        originals.append(text[start:end])
        out.append(f"\ue000{index}\ue001")
        cursor = end
    if cursor < len(text):
        out.append(text[cursor:])
    return "".join(out), originals


def _unmask(text: str, originals: Sequence[str]) -> str:
    if not originals or "\ue000" not in text:
        return text
    return _SENTINEL_RE.sub(lambda match: originals[int(match.group(1))], text)


# ---------------------------------------------------------------------------
# Rule containers
# ---------------------------------------------------------------------------
@dataclass
class _Rule:
    name: str
    pattern: re.Pattern[str]
    repl: Any = None  # str template or callable(match) -> str
    tier: int = 1
    always: bool = False
    # Reverse-mode targets (used when ``rewriter.rewrite(..., style=formal/neutral)``)
    standard: Any = None
    formal: Any = None




def _rx(pattern: str, *, ignore_case: bool = False) -> re.Pattern[str]:
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile(pattern, flags)


def _word_pattern(form: str) -> str:
    return f"(?<![{_L}])(?:{form})(?![{_L}])"


# ---------------------------------------------------------------------------
# Forward tables
# ---------------------------------------------------------------------------
# Present stems: (name, tier, attached_without_zwnj, {formal_tail: colloquial_tail})
_PRESENT_TABLES: list[tuple[str, int, bool, dict[str, str]]] = [
    ("توانستن", 1, False, {"توانم": "تونم", "توانی": "تونی", "تواند": "تونه", "توانیم": "تونیم", "توانید": "تونین", "توانند": "تونن"}),
    ("خواستن", 1, False, {"خواهم": "خوام", "خواهی": "خوای", "خواهد": "خواد", "خواهیم": "خوایم", "خواهید": "خواین", "خواهند": "خوان"}),
    ("شدن", 1, False, {"شوم": "شم", "شوی": "شی", "شود": "شه", "شویم": "شیم", "شوید": "شید", "شوند": "شن"}),
    ("کردن", 1, False, {"کند": "کنه", "کنند": "کنن", "کنید": "کنین"}),
    ("دادن", 1, False, {"دهم": "دم", "دهی": "دی", "دهد": "ده", "دهیم": "دیم", "دهید": "دین", "دهند": "دن"}),
    ("گرفتن", 1, False, {"گیرد": "گیره", "گیرید": "گیرین", "گیرند": "گیرن"}),
    ("گفتن", 1, False, {"گویم": "گم", "گویی": "گی", "گوید": "گه", "گوییم": "گیم", "گویید": "گین", "گویند": "گن"}),
    ("رفتن", 1, False, {"روم": "رم", "روی": "ری", "رود": "ره", "رویم": "ریم", "روید": "رید", "روند": "رن"}),
    ("آمدن", 1, True, {"آیم": "ام", "آیی": "ای", "آید": "اد", "آییم": "ایم", "آیید": "این", "آیند": "ان"}),
    ("آوردن", 1, True, {"آورم": "ارم", "آوری": "اری", "آورد": "اره", "آوریم": "اریم", "آورید": "ارین", "آورند": "ارن"}),
    ("دیدن", 1, False, {"بیند": "بینه", "بینید": "بینین", "بینند": "بینن"}),
    ("خواندن", 1, False, {"خوانم": "خونم", "خوانی": "خونی", "خواند": "خونه", "خوانیم": "خونیم", "خوانید": "خونین", "خوانند": "خونن"}),
    ("نوشتن", 1, False, {"نویسد": "نویسه", "نویسید": "نویسین", "نویسند": "نویسن"}),
    ("خوردن", 1, False, {"خورد": "خوره", "خورید": "خورین", "خورند": "خورن"}),
    ("خوابیدن", 1, False, {"خوابد": "خوابه", "خوابید": "خوابین", "خوابند": "خوابن"}),
    ("فهمیدن", 1, False, {"فهمد": "فهمه", "فهمید": "فهمین", "فهمند": "فهمن"}),
    ("نشستن", 1, False, {"نشیند": "نشینه", "نشینید": "نشینین", "نشینند": "نشینن"}),
    ("ماندن", 1, False, {"مانم": "مونم", "مانی": "مونی", "ماند": "مونه", "مانیم": "مونیم", "مانید": "مونین", "مانند": "مونن"}),
    ("ایستادن", 1, False, {"ایستد": "ایسته", "ایستید": "ایستین", "ایستند": "ایستن"}),
    ("دانستن", 1, False, {"دانم": "دونم", "دانی": "دونی", "داند": "دونه", "دانیم": "دونیم", "دانید": "دونین", "دانند": "دونن"}),
    ("گذاشتن", 2, False, {"گذارم": "ذارم", "گذاری": "ذاری", "گذارد": "ذاره", "گذاریم": "ذاریم", "گذارید": "ذارین", "گذارند": "ذارن"}),
]

# Subjunctive/imperative forms: (name, tier, {formal: colloquial}, reverse_overrides)
_SUBJ_TABLES: list[tuple[str, int, dict[str, str], dict[str, tuple[str, str]]]] = [
    (
        "دادن",
        1,
        {
            "بدهم": "بدم", "بدهی": "بدی", "بدهد": "بده", "بدهیم": "بدیم", "بدهید": "بدید", "بدهند": "بدن",
            "دهم": "بدم", "دهی": "بدی", "دهد": "بده", "دهیم": "بدیم", "دهید": "بدید", "دهند": "بدن",
        },
        {"بدم": ("بدهم", "دهم"), "بدی": ("بدهی", "دهی"), "بدیم": ("بدهیم", "دهیم"), "بدید": ("بدهید", "دهید"), "بدن": ("بدهند", "دهند")},
    ),
    ("کردن", 1, {"بکند": "بکنه", "بکنید": "بکنین", "بکنند": "بکنن", "نکند": "نکنه", "نکنید": "نکنین", "نکنند": "نکنن"}, {}),
    ("گفتن", 1, {"بگویم": "بگم", "بگویی": "بگی", "بگوید": "بگه", "بگوییم": "بگیم", "بگویید": "بگین", "بگویند": "بگن", "نگویم": "نگم", "نگویی": "نگی", "نگوید": "نگه", "نگوییم": "نگیم", "نگویید": "نگین", "نگویند": "نگن"}, {}),
    ("رفتن", 1, {"بروم": "برم", "بروی": "بری", "برود": "بره", "برویم": "بریم", "بروید": "برید", "بروند": "برن", "نروم": "نرم", "نروی": "نری", "نرود": "نره", "نرویم": "نریم", "نروید": "نرید", "نروند": "نرن"}, {}),
    ("آمدن", 1, {"بیایم": "بیام", "بیایی": "بیای", "بیاید": "بیاد", "بیاییم": "بیایم", "بیایید": "بیاین", "بیایند": "بیان", "نیایم": "نیام", "نیایی": "نیای", "نیاید": "نیاد", "نیاییم": "نیایم", "نیایید": "نیاین", "نیایند": "نیان"}, {}),
    ("آوردن", 1, {"بیاورم": "بیارم", "بیاوری": "بیاری", "بیاورد": "بیاره", "بیاوریم": "بیاریم", "بیاورید": "بیارین", "بیاورند": "بیارن", "بیاور": "بیار", "نیاورم": "نیارم", "نیاوری": "نیاری", "نیاورد": "نیاره", "نیاوریم": "نیاریم", "نیاورید": "نیارین", "نیاورند": "نیارن", "نیاور": "نیار"}, {}),
    ("دیدن", 1, {"ببیند": "ببینه", "ببینید": "ببینین", "ببینند": "ببینن", "نبیند": "نبینه", "نبینید": "نبینین", "نبینند": "نبینن"}, {}),
    ("گرفتن", 1, {"بگیرد": "بگیره", "بگیرید": "بگیرین", "بگیرند": "بگیرن", "نگیرد": "نگیره", "نگیرید": "نگیرین", "نگیرند": "نگیرن"}, {}),
    ("خواندن", 1, {"بخوانم": "بخونم", "بخوانی": "بخونی", "بخواند": "بخونه", "بخوانیم": "بخونیم", "بخوانید": "بخونین", "بخوانند": "بخونن", "بخوان": "بخون", "نخوانم": "نخونم", "نخوانی": "نخونی", "نخواند": "نخونه", "نخوانیم": "نخونیم", "نخوانید": "نخونین", "نخوانند": "نخونن", "نخوان": "نخون"}, {}),
    ("نوشتن", 1, {"بنویسد": "بنویسه", "بنویسید": "بنویسین", "بنویسند": "بنویسن", "ننویسد": "ننویسه", "ننویسید": "ننویسین", "ننویسند": "ننویسن"}, {}),
    ("خوردن", 1, {"بخورد": "بخوره", "بخورید": "بخورین", "بخورند": "بخورن", "نخورد": "نخوره", "نخورید": "نخورین", "نخورند": "نخورن"}, {}),
    ("خوابیدن", 1, {"بخوابد": "بخوابه", "بخوابید": "بخوابین", "بخوابند": "بخوابن", "نخوابد": "نخوابه", "نخوابید": "نخوابین", "نخوابند": "نخوابن"}, {}),
    ("نشستن", 1, {"بنشینم": "بشینم", "بنشینی": "بشینی", "بنشیند": "بشینه", "بنشینیم": "بشینیم", "بنشینید": "بشینین", "بنشینند": "بشینن", "بنشین": "بشین", "ننشینم": "نشینم", "ننشینی": "نشینی", "ننشیند": "نشینه", "ننشینیم": "نشینیم", "ننشینید": "نشینین", "ننشینند": "نشینن", "ننشین": "نشین"}, {}),
    ("ماندن", 1, {"بمانم": "بمونم", "بمانی": "بمونی", "بماند": "بمونه", "بمانیم": "بمونیم", "بمانید": "بمونین", "بمانند": "بمونن", "بمان": "بمون", "نمانم": "نمونم", "نمانی": "نمونی", "نماند": "نمونه", "نمانیم": "نمونیم", "نمانید": "نمونین", "نمانند": "نمونن", "نمان": "نمون"}, {}),
    ("دانستن", 1, {"بدانم": "بدونم", "بدانی": "بدونی", "بداند": "بدونه", "بدانیم": "بدونیم", "بدانید": "بدونین", "بدانند": "بدونن", "ندانم": "ندونم", "ندانی": "ندونی", "نداند": "ندونه", "ندانیم": "ندونیم", "ندانید": "ندونین", "ندانند": "ندونن"}, {}),
    ("گذاشتن", 2, {"بگذارم": "بذارم", "بگذاری": "بذاری", "بگذارد": "بذاره", "بگذاریم": "بذاریم", "بگذارید": "بذارین", "بگذارند": "بذارن", "بگذار": "بذار", "نگذارم": "نذارم", "نگذاری": "نذاری", "نگذارد": "نذاره", "نگذاریم": "نذاریم", "نگذارید": "نذارین", "نگذارند": "نذارن", "نگذار": "نذار"}, {}),
    ("بودن", 2, {"باشد": "باشه", "باشند": "باشن", "باشید": "باشین"}, {}),
    ("داشتن", 2, {"دارد": "داره", "دارند": "دارن", "دارید": "دارین"}, {}),
]


def _person_neg(tail: str) -> tuple[str, str]:
    """Map a نیستX tail to (negated colloquial copula/verb, انجام verb)."""
    return {
        "نیستم": ("نمی‌تونم", "بدم"),
        "نیستی": ("نمی‌تونی", "بدی"),
        "نیستیم": ("نمی‌تونیم", "بدیم"),
        "نیستید": ("نمی‌تونید", "بدید"),
        "نیستند": ("نمی‌تونن", "بدن"),
        "نیست": ("نمی‌تونه", "بده"),
    }[tail]


_NOT_ABLE_TAILS = "نیستیم|نیستید|نیستند|نیستم|نیستی|نیست"


def _repl_unable(match: re.Match[str]) -> str:
    neg, verb = _person_neg(match.group(2))
    thing = match.group(1).strip()
    return f"{neg} {thing} رو انجام {verb}"


def _repl_unable_general(match: re.Match[str]) -> str:
    neg, _verb = _person_neg(match.group(2))
    return f"{neg} {match.group(1).strip()}"


def _repl_unable_short(match: re.Match[str]) -> str:
    return _person_neg(match.group(1))[0]


def _repl_no_ability(match: re.Match[str]) -> str:
    mapping = {
        "ندارم": ("نمی‌تونم", "بدم"),
        "نداری": ("نمی‌تونی", "بدی"),
        "ندارد": ("نمی‌تونه", "بده"),
        "نداریم": ("نمی‌تونیم", "بدیم"),
        "ندارید": ("نمی‌تونید", "بدید"),
        "ندارند": ("نمی‌تونن", "بدن"),
    }
    neg, verb = mapping[match.group(2)]
    return f"{neg} {match.group(1).strip()} رو انجام {verb}"


def _repl_copula(match: re.Match[str]) -> str:
    word = match.group(1)
    if word.endswith("ه"):
        return f"{word}{_ZW}ست"
    if word.endswith(("ا", "و")):
        return f"{word}ست"
    return f"{word}ه"


def _repl_ra_to_ro(match: re.Match[str]) -> str:
    return "رو"


def _repl_maybe(match: re.Match[str]) -> str:
    """Forward mapping for نماییدن forms (with or without می)."""
    prefix = match.group("mi") or ""
    mapping = {
        "نمایم": ("کنم", "کنم"),
        "نمایی": ("کنی", "کنی"),
        "نماید": ("کند", "کنه"),
        "نماییم": ("کنیم", "کنیم"),
        "نمایید": ("کنید", "کنین"),
        "نمایند": ("کنند", "کنن"),
    }
    if prefix:
        _, colloq = mapping[match.group("tail")]
        return "می" + _ZW + colloq
    bare, _ = mapping[match.group("tail")]
    return bare


_FORMAL_REQUESTS = {"خواهشمند است": "لطفاً", "مستدعی است": "لطفاً", "مستدعی هستم": "لطفاً", "خواهشمندم": "لطفاً"}


def _build_forward_rules() -> list[_Rule]:
    rules: list[_Rule] = []

    def add(name: str, pattern: str, repl: Any, tier: int = 1, flags: int = 0) -> None:
        rules.append(_Rule(name=name, pattern=re.compile(pattern, flags), repl=repl, tier=tier))

    # -- formal "unable" constructions (the documented example) ------------
    add(
        "formal_unable_to",
        rf"(?<![{_L}])قادر به انجام ([^.؟!?\n]+?) ({_NOT_ABLE_TAILS})(?![{_L}])",
        _repl_unable,
    )
    add(
        "formal_unable_general",
        rf"(?<![{_L}])قادر به ([^.؟!?\n]+?) ({_NOT_ABLE_TAILS})(?![{_L}])",
        _repl_unable_general,
    )
    add(
        "formal_not_able_short",
        rf"(?<![{_L}])قادر ({_NOT_ABLE_TAILS})(?![{_L}])",
        _repl_unable_short,
    )
    add(
        "formal_no_ability",
        rf"(?<![{_L}])توانایی انجام ([^.؟!?\n]+?) را (ندارم|نداری|ندارد|نداریم|ندارید|ندارند)(?![{_L}])",
        _repl_no_ability,
    )

    # -- intent / politeness / formal verbs --------------------------------
    for source, target in (
        ("قصد دارم", "می‌خوام"),
        ("قصد داری", "می‌خوای"),
        ("قصد دارد", "می‌خواد"),
        ("قصد داریم", "می‌خوایم"),
        ("قصد دارید", "می‌خواین"),
        ("قصد دارند", "می‌خوان"),
    ):
        add("formal_intend", _word_pattern(re.escape(source)), target)
    for phrase, target in _FORMAL_REQUESTS.items():
        add("formal_request", _word_pattern(re.escape(phrase)), target)
    add("formal_bayad", r"(?<![{0}])می[\u200c ]?بایست(?![{0}])|(?<![{0}])بایستی(?![{0}])".format(_L), "باید")
    add("formal_mibashad", rf"می[\u200c ]?باشد(?![{_L}])", "است")
    add("formal_mibashand", rf"می[\u200c ]?باشند(?![{_L}])", "هستند")
    add(
        "formal_maybe",
        rf"(?<![{_L}])(?P<mi>می[\u200c ]?)?(?P<tail>نمایم|نمایی|نماید|نماییم|نمایید|نمایند)(?![{_L}])",
        _repl_maybe,
    )
    # passive/formal verb light verbs
    add("formal_migardad", rf"می[\u200c ]?گردد(?![{_L}])", "می‌شود")
    add("formal_migardand", rf"می[\u200c ]?گردند(?![{_L}])", "می‌شوند")
    add("formal_gardide_ast", rf"([{_L}]+) گردیده است(?![{_L}])", r"\1 شده است")
    add("formal_gardid", rf"([{_L}]+) گردید(?![{_L}])", r"\1 شد")
    add("formal_gardad", rf"([{_L}]+) گردد(?![{_L}])", r"\1 شود")
    add("formal_gardand", rf"([{_L}]+) گردند(?![{_L}])", r"\1 شوند")
    add("formal_amal_amad", rf"به عمل آمد(?![{_L}])", "انجام شد")
    add("formal_surat_paziroft", rf"صورت پذیرفت(?![{_L}])", "انجام شد")
    add("formal_surat_pazirad", rf"صورت پذیرد(?![{_L}])", "انجام شود")
    add("formal_mogarrar_shod", rf"مقرر گردید(?![{_L}])", "تصمیم گرفته شد")
    add("formal_mogarrar_shod2", rf"مقرر شد(?![{_L}])", "تصمیم گرفته شد")
    add("formal_mosavvab_shod", rf"مصوب گردید(?![{_L}])", "تصویب شد")
    add("formal_eblagh_shod", rf"ابلاغ گردید(?![{_L}])", "ابلاغ شد")

    # -- connectors / lexical naturalisation --------------------------------
    for source, target in (
        ("لذا", "بنابراین"),
        ("علی‌رغم", "با وجود"),
        ("علی رغم", "با وجود"),
        ("با عنایت به", "با توجه به"),
        ("به منظور", "برای"),
        ("در راستای", "برای"),
        ("در خصوص", "درباره"),
        ("در مورد", "درباره"),
        ("در ارتباط با", "درباره"),
        ("مذکور", "یادشده"),
        ("مزبور", "یادشده"),
        ("مرقوم", "یادشده"),
        ("ذی‌ربط", "مرتبط"),
        ("ذیربط", "مرتبط"),
        ("چنانچه", "اگر"),
        ("درصورتی‌که", "اگر"),
        ("در صورتی که", "اگر"),
        ("جنابعالی", "شما"),
        ("حضرتعالی", "شما"),
        ("اینجانب", "من"),
        ("ایشان", "او"),
        ("آنان", "آن‌ها"),
        ("خویش", "خود"),
        ("بنده", "من"),
        ("بدین‌وسیله", "با این پیام"),
        ("بدین وسیله", "با این پیام"),
        ("بدین‌ترتیب", "به این ترتیب"),
        ("بدین ترتیب", "به این ترتیب"),
        ("علی‌ای‌حال", "با این حال"),
        ("باالوصف", "با این حال"),
        ("مع‌الوصف", "با این حال"),
        ("از این رو", "بنابراین"),
        ("بر این اساس", "بر همین اساس"),
        ("به استحضار می‌رساند", "به اطلاع می‌رساند"),
        ("اقدام مقتضی", "اقدام لازم"),
        ("لازم به ذکر است", "باید گفت"),
        ("شایان ذکر است", "گفتنی است"),
        ("در حال حاضر", "الان"),
        ("اکنون", "الان"),
        ("بسیار", "خیلی"),
    ):
        add("formal_lexical", _word_pattern(re.escape(source).replace(r"\ ", r"\s+")), target)
    add(
        "formal_jehat",
        rf"(?<![{_L}])جهت(?=\s+(?:انجام|اطلاع|استفاده|هماهنگی|دریافت|ارسال|پاسخ|شرکت|حضور|بررسی|رفع|تأمین|تامین|اجرا|پیگیری|تهیه|تکمیل|ثبت|پرداخت|ویرایش|مشاهده|دانلود|آپلود|نصب|راه‌اندازی|بهره‌برداری|صدور|درج|ابلاغ|اعلام|تحویل|نگهداری|مطالعه|تصویب|تایید|تأیید))",
        "برای",
    )

    # -- pronouns / object marker -------------------------------------------
    add("pronoun_ou", rf"(?<![{_L}])او(?![{_L}])", "اون")
    add("pronoun_anha", rf"آن[\u200c ]?ها(?![{_L}])", "اون‌ها")
    add("ra_to_ro", rf"(?<![{_L}])را(?![{_L}])", _repl_ra_to_ro)

    # -- present verbs: می‌توانم -> می‌تونم, ... -----------------------------
    for name, tier, attached, table in _PRESENT_TABLES:
        tails = "|".join(sorted((re.escape(t) for t in table), key=len, reverse=True))
        pattern = re.compile(
            rf"(?P<prefix>ن?می)[\u200c ]?(?P<tail>{tails})(?![{_L}])"
        )

        def make_repl(tbl: dict[str, str] = table, no_zwnj: bool = attached):
            def repl(match: re.Match[str]) -> str:
                prefix = match.group("prefix")
                return prefix + ("" if no_zwnj else _ZW) + tbl[match.group("tail")]

            return repl

        rules.append(
            _Rule(name=f"verb_present_{name}", pattern=pattern, repl=make_repl(), tier=tier)
        )

    # -- subjunctive / imperative verbs -------------------------------------
    for name, tier, table, _overrides in _SUBJ_TABLES:
        forms = "|".join(sorted((re.escape(f) for f in table), key=len, reverse=True))
        pattern = re.compile(rf"(?<![{_L}])(?P<form>{forms})(?![{_L}])")

        def make_subj_repl(tbl: dict[str, str] = table):
            def repl(match: re.Match[str]) -> str:
                return tbl[match.group("form")]

            return repl

        rules.append(_Rule(name=f"verb_subjunctive_{name}", pattern=pattern, repl=make_subj_repl(), tier=tier))

    # -- copula contraction: "خوب است" -> "خوبه" ----------------------------
    add("copula_contraction", rf"([{_L}]+) است(?![{_L}])", _repl_copula)

    # -- conversational tier 2 & strongly colloquial tier 3 ----------------
    for source, target, tier in (
        ("دیگر", "دیگه", 2),
        ("برای", "واسه", 2),
        ("این رو", "اینو", 2),
        ("اون رو", "اونو", 2),
        ("من رو", "منو", 2),
        ("تو رو", "تورو", 2),
        ("اون‌ها", "اونا", 2),
        ("این‌ها", "اینا", 2),
        ("بله", "آره", 2),
        ("آری", "آره", 2),
        ("خیر", "نه", 2),
        ("چگونه", "چطور", 2),
        ("متشکرم", "مرسی", 2),
        ("چه", "چی", 2),
        ("هیچ چیزی", "هیچی", 2),
        ("هیچ چیز", "هیچی", 2),
        ("می‌توان", "می‌شه", 2),
        ("می‌شود", "می‌شه", 2),
        ("خداحافظ", "بای", 3),
    ):
        add("conversational_lexical", _word_pattern(re.escape(source).replace(r"\ ", r"\s+")), target, tier=tier)

    return rules


def _build_reverse_rules() -> list[_Rule]:
    """Rules that upgrade colloquial text to standard/formal written Persian."""
    rules: list[_Rule] = []
    # Present verbs: colloquial "می‌تونم" -> "می‌توانم".
    for name, _tier, _attached, table in _PRESENT_TABLES:
        colloq_to_formal = {v: k for k, v in table.items()}
        tails = "|".join(sorted((re.escape(t) for t in colloq_to_formal), key=len, reverse=True))
        pattern = re.compile(rf"(?P<prefix>ن?می)[\u200c ]?(?P<tail>{tails})(?![{_L}])")

        def make_present_repl(tbl: dict[str, str] = colloq_to_formal):
            def repl(match: re.Match[str]) -> str:
                return match.group("prefix") + _ZW + tbl[match.group("tail")]

            return repl

        present_repl = make_present_repl()
        rules.append(
            _Rule(
                name=f"upgrade_present_{name}",
                pattern=pattern,
                repl=present_repl,
                standard=present_repl,
                formal=present_repl,
            )
        )
    # Subjunctive/imperative verbs.
    for name, _tier, table, overrides in _SUBJ_TABLES:
        colloq_to_std: dict[str, str] = {}
        colloq_to_formal: dict[str, str] = {}
        for formal, colloq in table.items():
            if formal == colloq or colloq in colloq_to_std or colloq == "بده":
                continue
            std, form = overrides.get(colloq, (formal, formal))
            colloq_to_std[colloq] = std
            colloq_to_formal[colloq] = form
        if not colloq_to_std:
            continue
        forms = "|".join(sorted((re.escape(f) for f in colloq_to_std), key=len, reverse=True))
        pattern = re.compile(rf"(?<![{_L}])(?P<form>{forms})(?![{_L}])")

        def make_subj(rules_map: dict[str, str]):
            def repl(match: re.Match[str]) -> str:
                return rules_map[match.group("form")]

            return repl

        rules.append(
            _Rule(
                name=f"upgrade_subjunctive_{name}",
                pattern=pattern,
                standard=make_subj(colloq_to_std),
                formal=make_subj(colloq_to_formal),
            )
        )
    # "بده" is imperative or 3sg depending on context.
    def _bede(match: re.Match[str], *, formal: bool = False) -> str:
        before = match.string[max(0, match.start() - 48) : match.start()]
        prev_match = re.findall(rf"[{_L}]+", before)
        prev = prev_match[-1] if prev_match else ""
        third_person = prev in {"او", "وی", "اون", "آنها", "اونها", "آنان", "کسی", "هرکس", "هرکسی"} or any(
            token in before for token in ("باید", "نباید", "شاید", "تا ")
        )
        if third_person:
            return "دهد" if formal else "بدهد"
        return "دهید" if formal else "بدهید"

    rules.append(
        _Rule(
            name="upgrade_bede",
            pattern=re.compile(rf"(?<![{_L}])بده(?![{_L}])"),
            standard=lambda m: _bede(m, formal=False),
            formal=lambda m: _bede(m, formal=True),
        )
    )

    def _ro_to_ra(match: re.Match[str], *, formal: bool = False) -> str:
        before = match.string[max(0, match.start() - 48) : match.start()]
        prev_words = re.findall(rf"[{_L}]+", before)
        prev = prev_words[-1] if prev_words else ""
        # "رو" as imperative "go!" or in "رو به / از رو / در رو" is not the
        # colloquial object marker.
        if not prev or prev in {"به", "از", "در", "با", "بر", "تا", "و", "یا", "که"}:
            return "رو"
        return "را"

    rules.append(
        _Rule(
            name="upgrade_ro",
            pattern=re.compile(rf"(?<![{_L}])رو(?![{_L}])"),
            standard=lambda m: _ro_to_ra(m, formal=False),
            formal=lambda m: _ro_to_ra(m, formal=True),
        )
    )

    for source, std, form in (
        ("اون", "او", "او"),
        ("اون‌ها", "آن‌ها", "آن‌ها"),
        ("اونها", "آن‌ها", "آن‌ها"),
        ("اونا", "آن‌ها", "آن‌ها"),
        ("اینا", "این‌ها", "این‌ها"),
        ("این‌ها", "این‌ها", "این‌ها"),
        ("اینو", "این را", "این را"),
        ("اونو", "آن را", "آن را"),
        ("منو", "مرا", "مرا"),
        ("تورو", "تو را", "تو را"),
        ("واسه", "برای", "برای"),
        ("برا", "برای", "برای"),
        ("برام", "برایم", "برایم"),
        ("برات", "برایت", "برایت"),
        ("براش", "برایش", "برایش"),
        ("برامون", "برایمان", "برایمان"),
        ("براتون", "برایانتان", "برایانتان"),
        ("براشون", "برایشان", "برایشان"),
        ("دیگه", "دیگر", "دیگر"),
        ("یه", "یک", "یک"),
        ("الان", "الان", "اکنون"),
        ("حالا", "حالا", "اکنون"),
        ("خیلی", "خیلی", "بسیار"),
        ("همون", "همان", "همان"),
        ("کدوم", "کدام", "کدام"),
        ("کدومش", "کدام‌یک", "کدام‌یک"),
        ("چیه", "چیست", "چیست"),
        ("کیه", "کیست", "کیست"),
        ("چطوره", "چطور است", "چطور است"),
        ("خوبه", "خوب است", "خوب است"),
        ("درسته", "درست است", "درست است"),
        ("اینه", "این است", "این است"),
        ("اونه", "آن است", "آن است"),
        ("بسه", "کافی است", "کافی است"),
        ("باشه", "باشد", "باشد"),
        ("اوکی", "باشد", "باشد"),
        ("آره", "بله", "بله"),
        ("مرسی", "متشکرم", "متشکرم"),
        ("ممنون", "ممنون", "متشکرم"),
        ("بای", "خداحافظ", "خداحافظ"),
        ("چطوری", "چگونه‌ای", "چگونه‌ای"),
        ("چجوری", "چگونه", "چگونه"),
        ("چیکار", "چه کار", "چه کار"),
        ("چیکارا", "چه کارها", "چه کارها"),
        ("هیچی", "هیچ چیز", "هیچ چیز"),
        ("چی", "چه", "چه"),
        ("هستن", "هستند", "هستند"),
        ("هستین", "هستید", "هستید"),
        ("نیستن", "نیستند", "نیستند"),
        ("نیستین", "نیستید", "نیستید"),
        ("داره", "دارد", "دارد"),
        ("دارن", "دارند", "دارند"),
        ("دارین", "دارید", "دارید"),
        ("باشن", "باشند", "باشند"),
        ("باشین", "باشید", "باشید"),
        ("خونه", "خانه", "خانه"),
        ("خونه‌ها", "خانه‌ها", "خانه‌ها"),
        ("آبجی", "خواهر", "خواهر"),
        ("داداش", "برادر", "برادر"),
        ("اومدم", "آمدم", "آمدم"),
        ("اومدی", "آمدی", "آمدی"),
        ("اومد", "آمد", "آمد"),
        ("اومدن", "آمدند", "آمدند"),
        ("اومدیم", "آمدیم", "آمدیم"),
        ("اومدید", "آمدید", "آمدید"),
        ("اومدین", "آمدید", "آمدید"),
        ("نیومدم", "نیامدم", "نیامدم"),
        ("نیومدی", "نیامدی", "نیامدی"),
        ("نیومد", "نیامد", "نیامد"),
        ("نیومدن", "نیامدند", "نیامدند"),
        ("نیومدیم", "نیامدیم", "نیامدیم"),
        ("نیومدید", "نیامدید", "نیامدید"),
        ("نیومدین", "نیامدید", "نیامدید"),
        ("خوندم", "خواندم", "خواندم"),
        ("خوندی", "خواندی", "خواندی"),
        ("خوند", "خواند", "خواند"),
        ("خوندیم", "خواندیم", "خواندیم"),
        ("خوندید", "خواندید", "خواندید"),
        ("خوندن", "خواندن", "خواندن"),
    ):
        source_pattern = re.escape(source).replace(r"\ ", r"\s+")
        add = _Rule(
            name=f"upgrade_word_{source}",
            pattern=re.compile(rf"(?<![{_L}\u200c]){source_pattern}(?![{_L}\u200c])"),
            standard=std,
            formal=form,
        )
        rules.append(add)

    # Colloquial pronoun suffixes: کتابمون -> کتابمان.
    suffix_map = {"مون": "مان", "تون": "تان", "شون": "شان"}
    suffix_exclusions = {
        "کمون", "نمون", "چمون", "همون", "قانون", "مضمون", "مأمون", "مامون",
        "متون", "ستون", "بتون", "افسون", "پرتون", "ضمون",
    }

    def _suffix_repl(match: re.Match[str]) -> str:
        word = match.group(0)
        if word in suffix_exclusions:
            return word
        return match.group(1) + suffix_map[match.group(2)]

    rules.append(
        _Rule(
            name="upgrade_suffix_pronoun",
            pattern=re.compile(rf"([{_L}]{{2,}})(مون|تون|شون)(?![{_L}])"),
            standard=_suffix_repl,
            formal=_suffix_repl,
        )
    )
    return rules


_FORWARD_RULES = _build_forward_rules()
_REVERSE_RULES = _build_reverse_rules()

# Backwards-compatible names for the rule lists.
_FORMAL_REVERSE_RULES = _REVERSE_RULES

# ---------------------------------------------------------------------------
# Sentence chunks + dialogue detection
# ---------------------------------------------------------------------------
_CHUNK_RE = re.compile(r"[^.!?؟…\n]+(?:[.!?؟…]+[»\"')\]]*)?[ \t]*|[.!?؟…]+[ \t]*|\n+")
_DIALOGUE_RE = re.compile(
    r"[«»\"“”]|^\s*[-–—]|(?:گفت|گفتا|پرسید|جواب داد|فریاد زد|زمزمه کرد)\s*[:،]"
)


def _split_chunks(text: str) -> list[str]:
    chunks = _CHUNK_RE.findall(text)
    if not chunks or "".join(chunks) != text:
        return [text]
    return chunks


def _is_dialogue(chunk: str) -> bool:
    return bool(_DIALOGUE_RE.search(chunk))


def _apply_rules(
    text: str,
    rules: Sequence[_Rule],
    *,
    max_tier: int | None,
    mode: str | None,
    changes: dict[tuple[str, str, str], int],
) -> str:
    """Apply *rules* to *text*; *mode* is None (forward), 'standard' or 'formal'."""
    for rule in rules:
        if mode is None:
            if not rule.always and rule.tier > (max_tier if max_tier is not None else 99):
                continue
        target: Any = None
        if mode is not None:
            target = rule.standard if mode == "standard" else rule.formal
            if target is None:
                continue

        def callback(match: re.Match[str], r: _Rule = rule, tgt: Any = target) -> str:
            if mode is None:
                if callable(r.repl):
                    out = r.repl(match)
                else:
                    out = match.expand(r.repl)
            else:
                out = tgt(match) if callable(tgt) else match.expand(tgt)
            if out != match.group(0):
                key = (r.name, match.group(0), out)
                changes[key] = changes.get(key, 0) + 1
            return out

        text = rule.pattern.sub(callback, text)
    return text


# ---------------------------------------------------------------------------
# PersianRewriter
# ---------------------------------------------------------------------------
class PersianRewriter:
    """Rule-based, deterministic, offline Persian style rewriter."""

    BASE_TIERS: dict[str, int] = {
        "natural": 1,
        "conversational": 2,
        "strongly_colloquial": 3,
    }

    def __init__(self, custom_phrases: Any = None) -> None:
        self.custom_phrases: list[tuple[str, str]] = self._coerce_custom(custom_phrases)

    @staticmethod
    def _coerce_custom(custom_phrases: Any) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if not custom_phrases:
            return out
        if isinstance(custom_phrases, Mapping):
            items: Iterable[Any] = custom_phrases.items()
        else:
            items = custom_phrases
        for item in items:
            try:
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    source, target = str(item[0]), str(item[1])
                else:
                    source, target = str(item), str(item)
            except Exception:
                continue
            if source:
                out.append((source, target))
        # Longest first so compound phrases win over their parts.
        out.sort(key=lambda pair: len(pair[0]), reverse=True)
        return out

    def _custom_rules(self) -> list[_Rule]:
        rules: list[_Rule] = []
        for index, (source, target) in enumerate(self.custom_phrases):
            flags = re.IGNORECASE if source.isascii() else 0
            pattern = re.compile(
                r"(?<![\w\u0600-\u06FF])" + re.escape(source) + r"(?![\w\u0600-\u06FF])",
                flags,
            )
            rules.append(
                _Rule(
                    name=f"custom_phrase_{index}",
                    pattern=pattern,
                    repl=lambda _m, t=target: t,
                    standard=lambda _m, t=target: t,
                    formal=lambda _m, t=target: t,
                    always=True,
                )
            )
        return rules

    # --------------------------------------------------------------- public API
    def rewrite(
        self,
        text: str | None,
        style: str = "natural",
        protected_terms: Sequence[str] | None = None,
    ) -> RewriteResult:
        """Rewrite *text* towards *style*; returns a :class:`RewriteResult`."""
        raw = "" if text is None else str(text)
        canonical = normalize_style(style)
        warnings: list[str] = []
        if not raw.strip():
            return RewriteResult(text=raw, style=canonical, changes=[], changed=False, warnings=warnings)

        terms = [str(t) for t in (protected_terms or []) if str(t)]
        masked, originals = _mask(raw, terms)
        custom_rules = self._custom_rules()
        changes: dict[tuple[str, str, str], int] = {}

        if canonical in self.BASE_TIERS:
            base_tier = self.BASE_TIERS[canonical]
            chunks = _split_chunks(masked)
            rebuilt: list[str] = []
            for chunk in chunks:
                if not chunk.strip():
                    rebuilt.append(chunk)
                    continue
                tier = base_tier
                if canonical == "natural" and _is_dialogue(chunk):
                    tier = max(tier, 2)
                piece = _apply_rules(
                    chunk, custom_rules, max_tier=tier, mode=None, changes=changes
                )
                piece = _apply_rules(
                    piece, _FORWARD_RULES, max_tier=tier, mode=None, changes=changes
                )
                rebuilt.append(piece)
            result_text = "".join(rebuilt)
        else:
            mode = "standard" if canonical == "neutral" else "formal"
            chunks = _split_chunks(masked)
            rebuilt = []
            for chunk in chunks:
                if not chunk.strip():
                    rebuilt.append(chunk)
                    continue
                piece = _apply_rules(
                    chunk, custom_rules, max_tier=None, mode=mode, changes=changes
                )
                piece = _apply_rules(
                    piece, _REVERSE_RULES, max_tier=None, mode=mode, changes=changes
                )
                rebuilt.append(piece)
            result_text = "".join(rebuilt)

        result_text = _unmask(result_text, originals)
        rewrite_changes: list[RewriteChange] = []
        for (rule_name, before, after), count in changes.items():
            rewrite_changes.append(
                RewriteChange(
                    rule=rule_name,
                    before=_unmask(before, originals),
                    after=_unmask(after, originals),
                    count=count,
                )
            )
        return RewriteResult(
            text=result_text,
            style=canonical,
            changes=rewrite_changes,
            changed=bool(rewrite_changes) or result_text != raw,
            warnings=warnings,
        )


__all__ = ["PersianRewriter"]
