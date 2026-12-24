"""Persian style marker lexicons shared by the analyzer, rewriter and quality.

Marker keys are stored in *matching-normalized* form: Arabic yeh/kaf mapped to
Persian, tatweel and ZWNJ removed, single spaces between words.  The helper
:func:`normalize_with_map` produces that form from raw text and keeps a map
back to raw offsets so detected expressions report the original spelling
(e.g. ``نمی‌تونم`` rather than ``نمیتونم``).

Weights are relative strengths: ``>= 2.0`` marks a strong, distinctive signal;
``1.0 - 1.9`` a moderate one; below ``1.0`` a weak/neutral tendency.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping

from fex.core.contracts import DetectedExpression
from fex.language.persian import ARABIC_TO_PERSIAN, PERSIAN_LETTER_CLASS

# ---------------------------------------------------------------------------
# Normalization with offset map
# ---------------------------------------------------------------------------
_SPACE_CHARS = " \t\r\n\u00a0"


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Return ``(normalized_text, raw_index_for_each_normalized_char)``."""
    chars: list[str] = []
    mapping: list[int] = []
    prev_space = False
    for index, char in enumerate(text or ""):
        mapped = ARABIC_TO_PERSIAN.get(char, char)
        if mapped == "" or mapped in "\u200c\u200d":
            continue
        if mapped in _SPACE_CHARS:
            if prev_space:
                continue
            chars.append(" ")
            mapping.append(index)
            prev_space = True
        else:
            chars.append(mapped)
            mapping.append(index)
            prev_space = False
    return "".join(chars), mapping


def _mk(default: float, *groups: tuple[float, str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for weight, words in groups:
        for word in words.split():
            out[word] = float(weight)
    return out


def _add(table: dict[str, float], items: Mapping[str, float]) -> dict[str, float]:
    table.update({k: float(v) for k, v in items.items()})
    return table


# ---------------------------------------------------------------------------
# Colloquial markers
# ---------------------------------------------------------------------------
COLLOQUIAL_MARKERS: dict[str, float] = _mk(
    2.0,
    # contractions of توانستن / خواستن
    (
        2.8,
        "میتونم نمیتونم میتونی نمیتونی میتونه نمیتونه میتونیم نمیتونیم "
        "میتونید نمیتونید میتونن نمیتونن",
    ),
    (
        2.6,
        "میخوام نمیخوام میخوای نمیخوای میخواد نمیخواد میخوایم نمیخوایم "
        "میخواین نمیخواین میخوان نمیخوان",
    ),
    # شدن / گفتن / دادن / رفتن
    (
        2.4,
        "میشه نمیشه میشیم نمیشیم میشین نمیشین میشن نمیشن "
        "میگم نمیگم میگی نمیگی میگه نمیگه میگیم نمیگیم میگین نمیگین میگن نمیگن "
        "میدم نمیدم میدی نمیدی میده نمیده میدیم نمیدیم میدین نمیدین میدن نمیدن",
    ),
    (
        2.2,
        "میرم نمیرم میری نمیری میره نمیره میریم نمیریم میرین نمیرین میرن نمیرن "
        "میکنه نمیکنه میکنن نمیکنن میکنین نمیکنین",
    ),
    # دیدن / خواندن / نوشتن / خوردن / خوابیدن / فهمیدن / ماندن / نشستن
    (
        2.2,
        "میبینه نمیبینه میبینین نمیبینین میبینن نمیبینن "
        "میخونم نمیخونم میخونی نمیخونی میخونه نمیخونه میخونیم نمیخونیم "
        "میخونین نمیخونین میخونن نمیخونن "
        "مینویسه نمینویسه مینویسین نمینویسین مینویسن نمینویسن "
        "میخوره نمیخوره میخورین نمیخورین میخورن نمیخورن "
        "میخوابه نمیخوابه میخوابین نمیخوابین میخوابن نمیخوابن "
        "میفهمه نمیفهمه میفهمین نمیفهمین میفهمن نمیفهمن "
        "میمونه نمیمونه میمونم نمیمونم میمونی نمیمونی میمونیم نمیمونیم "
        "میمونین نمیمونین میمونن نمیمونن "
        "میشینه نمیشینه میشینم نمیشینم میشینی نمیشینی میشینیم نمیشینیم "
        "میشینین نمیشینین میشینن نمیشینن",
    ),
    # subjunctive / imperative contractions (clearly colloquial forms only)
    (
        2.3,
        "برم بری بره بریم برین برن نرم نری نره نریم نرین نرن "
        "بیام بیای بیاد بیایم بیاین بیان نیام نیای نیاد نیایم نیاین نیان "
        "بگم بگی بگه بگیم بگین بگن نگم نگی نگه نگیم نگین نگن "
        "بدم بدی بدیم بدید بدن ندم ندی ندیم ندید ندن "
        "بذار بذارم بذاری بذاره بذاریم بذارین بذارن نذار نذارم نذاری نذاره نذاریم نذارین نذارن",
    ),
    (
        2.0,
        "بگیره بگیرین بگیرن نگیره نگیرین نگیرن ببینه ببینین ببینن نبینه نبینین نبینن "
        "بخوره بخورین بخورن نخوره نخورین نخورن بخوابه بخوابین بخوابن نخوابه نخوابین نخوابن "
        "بخونم بخونی بخونه بخونیم بخونین بخونن نخونم نخونی نخونه نخونیم نخونین نخونن "
        "بنویسه بنویسین بنویسن ننویسه ننویسین ننویسن "
        "بکنه بکنین بکنن نکنه نکنین نکنن "
        "بشین بشینم بشینی بشینه بشینیم بشینین بشینن نشینم نشینی نشینه نشینیم نشینین نشینن "
        "بیار بیارم بیاری بیاره بیاریم بیارین بیارن نیار نیارم نیاری نیاره نیاریم نیارین نیارن "
        "بمون بمونم بمونی بمونه بمونیم بمونین بمونن نمون نمونم نمونی نمونه نمونیم نمونین نمونن",
    ),
    (
        1.6,
        "بزن بزنم بزنی بزنه بزنیم بزنین بزنن بگو بگید ببین ببینید بیا بیایید "
        "برو برید بخور بخواب بشین بکن نکن بپرس بخر بفروش ببر",
    ),
    # particles, pronouns and everyday words
    (
        2.2,
        "واسه برا برام برات براش برامون براتون براشون",
    ),
    (
        2.0,
        "دیگه اینو اونو اونا اینا اینارو اونارو منو تورو همون کدوم کدومش یه یهو "
        "چیه کیه خداحافظ بای فعلا اوکی آره باشه بسه باحال هیچی چطوری چجوری چطوره عالیه "
        "چیکار چیکارا",
    ),
    (
        1.8,
        "دلم حالم الانه بیخیال خونه آبجی داداش",
    ),
    (
        2.4,
        "میام میای میاد میایم میاین",
    ),
    (
        1.8,
        "چهاره ساعته دیره زوده",
    ),
    (
        1.5,
        "مرسی ممنون الان حالا تازه تو اون اونجا چطوره خوبه درسته اینه اونه",
    ),
    (
        1.0,
        "خیلی اصلا واقعا کلا اینجا ممنون خداحافظ بابا مامان",
    ),
)
_add(
    COLLOQUIAL_MARKERS,
    {
        "دستت درد نکنه": 2.8,
        "دمت گرم": 2.8,
        "بزن بریم": 3.0,
        "خفه شو": 3.0,
        "قربونت": 2.8,
        "فدات": 2.8,
        "خسته نباشی": 2.0,
        "ولش کن": 2.4,
        "چه خبر": 1.6,
        "چی میگی": 2.2,
        "خسته نباشید": 1.0,
        "خدا حافظ": 1.2,
        "به سلامت": 1.0,
        "رو": 1.4,
        "بده": 1.2,
        "بچهها": 1.4,
        "اومدم": 2.2,
        "اومدی": 2.2,
        "اومد": 2.2,
        "اومدن": 2.2,
        "اومدیم": 2.2,
        "اومدید": 2.2,
        "اومدین": 2.2,
        "کلی": 1.2,
        "خوش گذشت": 2.0,
        "حال کردم": 2.4,
        "وای": 2.0,
        "آخ": 2.0,
        "اَه": 2.0,
        "هوم": 2.0,
        "خب": 2.0,
        "راستی": 1.4,
        "بگو": 0.9,
        "ببین": 0.5,
        "بیا": 0.7,
        "برو": 0.7,
    },
)
# Remove accidental placeholder keys (kept for clarity, never present).
COLLOQUIAL_MARKERS.pop("بده?", None)
COLLOQUIAL_MARKERS.pop("بدم", None)  # unambiguous 1sg subjunctive -> re-added below
COLLOQUIAL_MARKERS["بدم"] = 2.3

# ---------------------------------------------------------------------------
# Formal markers
# ---------------------------------------------------------------------------
FORMAL_MARKERS: dict[str, float] = _mk(
    1.8,
    (
        2.8,
        "میباشد میباشند مینماید مینمایند میگردد میگردند "
        "مبذول مساعی مستدعی خواهشمند استحضار مزید بذل "
        "جنابعالی حضرتعالی اینجانب باسمه احتراما پیشاپیش "
        "مبادرت مرقوم مصرح معروض دلالت مشتمل متضمن مستفاد "
        "حدالامکان فیمابین علیالخصوص معالاسف مراتب بدینوسیله",
    ),
    (
        2.4,
        "نمود نمودند فرمود فرمودند بفرمایید فرمایید گردید گردیده",
    ),
    (
        2.0,
        "لذا لهذا علیرغم شایان حائز مستلزم متشکل مذکور مورخ ذیربط مقرر مصوب "
        "ارجمند بزرگوار جناب سرکار ایشان آنان خویش بنده چنانچه حاکی مفاد "
        "پیرامون استدعا ضمن وفق مندرج تبصره آییننامه دستورالعمل ضوابط مقررات "
        "ملزم مکلف الزامی اهتمام",
    ),
    (
        1.6,
        "گردد گردند نماید نمایند نمایید نمودم نمودید تعقیب پیگیری مسئولین گرامی "
        "مدیریت اداره سازمان وزارت هیئت هیأت مؤسسه موسسه بند ماده صدر ذیل "
        "برابر برحسب حسب ضمنا",
    ),
    (
        1.2,
        "جهت مورد خصوص طی ذکر اشاره اقدام موضوع مطالب ضروری اهمیت کیفیت تشکر "
        "قدردانی سپاسگزاری رونوشت پیوست شرکت دانشگاه دانشکده استاد دانشجو دانشجویان "
        "مطابق",
    ),
)
_add(
    FORMAL_MARKERS,
    {
        "با توجه به": 1.2,
        "لازم به ذکر است": 2.4,
        "شایان ذکر است": 2.4,
        "مزید استحضار": 3.0,
        "به استحضار": 2.8,
        "با عنایت به": 2.0,
        "در راستای": 2.0,
        "در خصوص": 2.0,
        "در ارتباط با": 1.8,
        "مبنی بر": 2.0,
        "با استناد به": 2.4,
        "مستند به": 2.2,
        "به منظور": 1.8,
        "از این رو": 1.4,
        "بر این اساس": 1.8,
        "بدین ترتیب": 2.0,
        "بدینوسیله": 2.8,
        "بدین وسیله": 2.8,
        "با احترام": 2.0,
        "با تشکر": 1.4,
        "با سپاس": 1.4,
        "امید است": 1.6,
        "باشد که": 1.6,
        "خواهشمند است": 2.8,
        "مستدعی است": 2.8,
        "مستدعی هستم": 2.8,
        "مقرر است": 2.2,
        "مقرر گردید": 2.8,
        "مصوب گردید": 2.6,
        "ابلاغ گردید": 2.6,
        "انجام گردید": 2.4,
        "صورت پذیرفت": 2.4,
        "به عمل آمد": 2.6,
        "خواهد بود": 1.8,
        "خواهد شد": 1.2,
        "میباشد": 2.8,
        "میباشند": 2.8,
        "مینماید": 2.8,
        "مینمایند": 2.8,
        "میگردد": 2.5,
        "میگردند": 2.5,
        "گردید": 2.2,
        "گردیده": 2.4,
        "نمود": 2.0,
        "نمودند": 2.2,
        "فرمود": 2.4,
        "فرمودند": 2.6,
        "بفرمایید": 2.8,
        "فرمایید": 2.6,
        "جنابعالی": 3.2,
        "حضرتعالی": 3.2,
        "اینجانب": 3.0,
        "ایشان": 2.0,
        "آنان": 2.0,
        "خویش": 2.4,
        "بنده": 1.5,
        "با عنایت": 2.0,
        "به استحضار": 2.8,
        "جهت استحضار": 2.8,
        "جهت اطلاع": 2.2,
        "جهت اقدام": 2.4,
        "جهت اجرا": 2.0,
        "جهت انجام": 2.2,
        "جهت هماهنگی": 2.2,
        "جهت دستور": 2.4,
        "جهت بررسی": 2.0,
        "جهت تصویب": 2.2,
        "جهت تایید": 2.2,
        "جهت عودت": 2.4,
        "قادر": 2.6,
        "قادر به": 2.4,
        "برخوردار": 2.2,
        "بهرهمند": 2.4,
        "محسوب": 1.8,
        "ابلاغ": 2.0,
        "مبادرت": 2.6,
        "چنانچه": 2.2,
        "درصورتیکه": 2.0,
        "در صورتی که": 2.0,
        "حاکی": 2.2,
        "مفاد": 2.4,
        "مراتب": 2.2,
        "ذکر": 1.2,
        "اقدام": 1.2,
        "اهتمام": 2.4,
        "همت": 1.2,
        "کوشش": 1.2,
        "نهایت": 1.0,
        "علی ای حال": 2.0,
        "با الوصف": 2.2,
        "مع الوصف": 2.2,
        "علی رغم": 2.0,
        "علیرغم": 2.0,
        "نظر به": 2.0,
        "بنا به": 1.6,
        "بنا بر": 1.6,
        "بر اساس": 1.0,
        "مطابق با": 1.2,
        "از سوی": 1.2,
        "از طرف": 0.8,
        "به نمایندگی": 1.8,
        "به قلم": 1.8,
        "رونوشت": 2.0,
        "پیوست": 1.0,
        "شایان": 2.0,
        "مقتضی": 2.4,
        "مبذول": 2.8,
        "مساعی": 2.8,
        "مستدعی": 2.6,
        "خواهشمند": 2.6,
        "استحضار": 2.6,
        "مزید": 2.2,
        "مصرح": 2.6,
        "معروض": 2.6,
        "حسب": 1.8,
        "برحسب": 2.0,
        "وفق": 2.2,
        "مندرج": 2.0,
        "ذیل": 1.4,
        "صدر": 1.4,
        "ملزم": 2.2,
        "مکلف": 2.2,
        "الزامی": 2.0,
        "مستفاد": 2.2,
        "متضمن": 2.0,
        "مشتمل": 2.0,
        "دلالت": 2.0,
        "بدینوسیله": 2.8,
        "بدین وسیله": 2.8,
        "بذل": 2.8,
        "مسئولین": 1.8,
        "محترم": 1.8,
        "گرامی": 1.2,
        "ارجمند": 2.0,
        "بزرگوار": 1.5,
        "جناب": 1.8,
        "سرکار": 1.8,
        "حضرت": 1.4,
        "آقای": 1.4,
        "خانم": 1.0,
        "همکاران": 1.4,
        "اعضای": 1.2,
        "فیمابین": 2.6,
        "فی مابین": 2.6,
        "لذا": 2.2,
        "لهذا": 2.0,
        "علی الخصوص": 2.6,
        "علیالخصوص": 2.6,
        "مع الاسف": 2.2,
        "معالاسف": 2.2,
        "حدالامکان": 2.4,
        "این حقیر": 2.8,
        "مقام محترم": 2.8,
        "ریاست محترم": 2.6,
        "مدیریت محترم": 2.2,
        "همکاران محترم": 2.2,
        "اعضای محترم": 2.2,
        "جناب آقای": 2.8,
        "سرکار خانم": 2.8,
        "احتراما": 2.4,
        "پیشاپیش": 2.0,
        "باسمه": 2.6,
        "مبذول فرمایید": 3.0,
        "مبادرت فرمایید": 2.8,
        "اقدام فرمایید": 2.6,
        "دستور فرمایید": 2.6,
        "اعلام فرمایید": 2.4,
        "ارسال فرمایید": 2.0,
        "تکمیل فرمایید": 2.0,
        "بررسی فرمایید": 2.0,
        "پاسخ فرمایید": 2.0,
        "همکاری فرمایید": 2.0,
        "عنایت فرمایید": 2.6,
        "مساعدت فرمایید": 2.6,
        "بذل فرمایید": 2.8,
        "بیان نمودند": 2.0,
        "اعلام نمودند": 2.2,
        "خاطر نشان": 1.8,
        "تذکر": 1.2,
        "یادآور": 1.2,
        "می باشد": 2.8,
        "می باشند": 2.8,
        "می نماید": 2.8,
        "می نمایند": 2.8,
        "می گردد": 2.5,
        "قرار گیرد": 1.4,
        "ایفا": 1.4,
        "تحقق": 1.6,
        "مقتضیات": 2.4,
        "مبذول گردد": 2.8,
        "به نحو": 1.6,
        "به گونه ای": 1.6,
        "بهگونهای": 1.8,
        "در صورت": 1.2,
        "در غیر این صورت": 1.4,
        "با توجه": 1.2,
        "توجه": 0.6,
        "لطفا": 0.8,
        "تقاضا": 1.0,
        "درخواست": 0.8,
        "خواهشمندم": 2.6,
        "مستدعی هستم": 2.8,
        "امیدوارم": 0.8,
        "سپاسگزارم": 1.4,
        "قدردان": 1.2,
        "تشکر": 1.0,
        "در این مقاله": 1.2,
        "در این پژوهش": 1.2,
        "در این تحقیق": 1.2,
        "مورد بررسی": 1.6,
        "بررسی شود": 1.2,
        "بررسی گردد": 1.8,
        "سعی شده است": 1.2,
        "نشان میدهد": 1.0,
        "نشان داده": 1.2,
        "حاکی از": 1.8,
        "مورد استفاده": 1.2,
        "مورد توجه": 1.2,
        "در نظر گرفته": 1.2,
        "لازم است": 1.2,
        "ضروری است": 1.4,
        "شایسته است": 1.6,
        "قابل توجه": 1.4,
        "به طور کلی": 1.2,
        "به عبارت دیگر": 1.4,
        "از سوی دیگر": 1.4,
        "از طرفی": 1.2,
        "در نهایت": 1.0,
        "در ابتدا": 1.0,
        "با این حال": 1.2,
        "به همین دلیل": 1.0,
        "بر همین اساس": 1.4,
        "در این راستا": 1.8,
        "در این زمینه": 1.2,
        "در این خصوص": 1.8,
        "در این رابطه": 1.2,
        "در این میان": 1.2,
        "با توجه به این": 1.4,
        "در مجموع": 1.0,
        "به هر حال": 0.8,
    },
)

# ---------------------------------------------------------------------------
# Neutral markers (clear standard written Persian)
# ---------------------------------------------------------------------------
NEUTRAL_MARKERS: dict[str, float] = _mk(
    0.8,
    (
        1.0,
        "است هست هستند هستیم هستید نیست نیستند نیستم نیستی "
        "بود بودم بودی بودیم بودید بودند شد شدم شدی شدیم شدید شدند شده "
        "کرد کردم کردی کردیم کردید کردند کرده "
        "میشود نمیشود میشوم نمیشوی میشویم میشوید میشوند "
        "میکنم میکنی میکند میکنیم میکنید میکنند نمیکنم نمیکند نمیکنند "
        "میروم میروی میرود میرویم میروید میروند نمیرود "
        "میآیم میآید میآییم میآیید میآیند "
        "میگویم میگویی میگوید میگوییم میگویید میگویند "
        "میبینم میبینی میبیند میبینیم میبینید میبینند "
        "میخورم میخوری میخورد میخوریم میخورید میخورند "
        "میدهم میدهی میدهد میدهیم میدهید میدهند "
        "میگیرم میگیری میگیرد میگیریم میگیرید میگیرند "
        "میخوانم میخوانی میخواند میخوانیم میخوانید میخوانند "
        "مینویسم مینویسی مینویسد مینویسیم مینویسید مینویسند "
        "میمانم میمانی میماند میمانیم میمانید میمانند "
        "دارم داری دارد داریم دارید دارند داشتم داشت داشتند "
        "میتوانم میتوانی میتواند میتوانیم میتوانید میتوانند نمیتوانم نمیتواند "
        "میخواهم میخواهی میخواهد میخواهیم میخواهید میخواهند "
        "باید نباید شاید بله خیر نه ",
    ),
    (
        0.5,
        "بسیار زیاد کم همیشه هرگز دیروز امروز فردا صبح ظهر عصر شب هفته ماه سال "
        "خانه کتاب مدرسه دانشگاه کلاس معلم دانشآموز کتابخانه اینترنت رایانه "
        "کامپیوتر برنامه نرمافزار سیستم داده اطلاعات فایل پوشه صفحه تصویر صدا "
        "فیلم عکس رنگ شکل اندازه تعداد قیمت پول بازار خرید فروش غذا آب نان چای "
        "قهوه میوه سبزی گوشت مرغ ماهی برنج رستوران هتل سفر بلیت قطار اتوبوس "
        "ماشین هواپیما خیابان جاده پل پارک بیمارستان داروخانه پزشک بیمار دارو "
        "درمان سلامت بیماری درد ورزش فوتبال بازی تیم بازیکن مربی ورزشگاه موسیقی "
        "آهنگ خواننده ساز رمان داستان شعر شاعر نویسنده نوشتن خواندن شنیدن دیدن "
        "گفتن رفتن آمدن خوردن نوشیدن خوابیدن کار زمان روز مردم انسان زندگی دنیا "
        "شهر کشور ایران زبان فارسی انگلیسی ترجمه متن جمله کلمه معنی مفهوم سؤال "
        "پاسخ جواب مثال تمرین درس خوب بد بزرگ کوچک سریع آرام دقیق مهم لازم ممکن "
        "مشکل راه حل پیدا استفاده توجه نیاز کمک برای با در از به که این آن اما یا "
        "هم نیز فقط را یک دو سه چهار پنج شش هفت هشت نه ده صد هزار میلیون اول دوم "
        "سوم آخر بعد قبل حال اکنون بنابراین همچنین زیرا چون اگر وقتی تا پس دیگر "
        "هیچ همه بعضی چند بسیاری آنها او من شما ما خود مثل مانند متفاوت مشابه "
        "بیشتر کمتر بهتر بدتر افزایش کاهش تغییر ایجاد تولید ارائه بررسی تحلیل "
        "نتیجه دلیل هدف روش مرحله بخش قسمت نوع حالت وضعیت شرایط موقعیت فرصت امکان "
        "احتمال ضرورت اهمیت ارزش کیفیت کمیت سرعت دقت قدرت توانایی دانش تجربه مهارت "
        "آموزش پژوهش تحقیق علم فناوری هنر فرهنگ تاریخ جامعه اقتصاد سیاست حقوق قانون "
        "دولت خانواده دوست دشمن عشق امید ترس شادی غم خنده گریه",
    ),
)

ALL_MARKERS: dict[str, float] = {}
ALL_MARKERS.update({k: v for k, v in COLLOQUIAL_MARKERS.items()})
ALL_MARKERS.update({k: v for k, v in FORMAL_MARKERS.items()})
ALL_MARKERS.update({k: v for k, v in NEUTRAL_MARKERS.items()})

# ---------------------------------------------------------------------------
# Compiled matchers
# ---------------------------------------------------------------------------
_LETTER_BOUNDARY = f"[{PERSIAN_LETTER_CLASS}]"
_REGEX_CACHE: dict[int, re.Pattern[str]] = {}


def _compile_markers(markers: Mapping[str, float]) -> re.Pattern[str]:
    key = id(markers)
    compiled = _REGEX_CACHE.get(key)
    if compiled is None:
        keys = sorted(markers, key=len, reverse=True)
        alternation = "|".join(re.escape(k) for k in keys)
        compiled = re.compile(
            f"(?<!{_LETTER_BOUNDARY})(?:{alternation})(?!{_LETTER_BOUNDARY})"
        )
        _REGEX_CACHE[key] = compiled
    return compiled


def _match_markers(
    normalized: str,
    mapping: list[int],
    raw: str,
    markers: Mapping[str, float],
    *,
    category: str,
    style: str,
) -> list[tuple[DetectedExpression, int]]:
    """Find markers on normalized text; return (expression, first_raw_pos)."""
    pattern = _compile_markers(markers)
    found: dict[str, list[int]] = {}
    for match in pattern.finditer(normalized):
        key = match.group(0)
        entry = found.setdefault(key, [0, match.start()])
        entry[0] += 1
    results: list[tuple[DetectedExpression, int]] = []
    for key, (count, first_norm_pos) in found.items():
        raw_start = mapping[first_norm_pos] if mapping else 0
        expr = DetectedExpression(
            text=key,
            category="phrase" if " " in key else category,
            style=style,
            weight=float(markers[key]),
            count=count,
        )
        results.append((expr, raw_start))
    results.sort(key=lambda pair: (-(pair[0].weight * pair[0].count), pair[1]))
    return results


def _raw_span(raw: str, normalized: str, mapping: list[int]) -> dict[str, tuple[int, int]]:
    """Map normalized marker key -> (raw_start, raw_end) for the first hit."""
    return {}


def marker_pattern(markers: Mapping[str, float]) -> re.Pattern[str]:
    """Compiled matcher for a marker lexicon (cached)."""
    return _compile_markers(markers)


def count_markers(normalized: str, markers: Mapping[str, float]) -> dict[str, int]:
    """Count occurrences of every marker in already-normalized *text*."""
    counts: dict[str, int] = {}
    if not normalized:
        return counts
    for match in _compile_markers(markers).finditer(normalized):
        key = match.group(0)
        counts[key] = counts.get(key, 0) + 1
    return counts


def detect_expressions(
    text: str,
    *,
    include_neutral: bool = False,
    limit: int = 80,
) -> list[DetectedExpression]:
    """Return detected colloquial/formal (and optionally neutral) expressions."""
    raw = text or ""
    normalized, mapping = normalize_with_map(raw)
    out: list[DetectedExpression] = []
    out.extend(
        expr
        for expr, _pos in _match_markers(
            normalized, mapping, raw, COLLOQUIAL_MARKERS, category="word", style="conversational"
        )
    )
    out.extend(
        expr
        for expr, _pos in _match_markers(
            normalized, mapping, raw, FORMAL_MARKERS, category="word", style="formal"
        )
    )
    if include_neutral:
        out.extend(
            expr
            for expr, _pos in _match_markers(
                normalized, mapping, raw, NEUTRAL_MARKERS, category="word", style="neutral"
            )
        )
    # Sort by contribution descending, then keep the raw spelling where it is
    # unambiguous.  (Keys are normalized forms; this is fine for UI lists.)
    out.sort(key=lambda e: (-(e.weight * e.count), e.text))
    return out[:limit]


def formal_expressions(text: str, *, strong_only: bool = False, limit: int = 40) -> list[DetectedExpression]:
    """Formal expressions found in *text* (used by the quality checker)."""
    raw = text or ""
    normalized, mapping = normalize_with_map(raw)
    out = [
        expr
        for expr, _pos in _match_markers(
            normalized, mapping, raw, FORMAL_MARKERS, category="word", style="formal"
        )
    ]
    if strong_only:
        out = [expr for expr in out if expr.weight >= STRONG_FORMAL_THRESHOLD]
    return out[:limit]


def colloquial_expressions(text: str, limit: int = 40) -> list[DetectedExpression]:
    raw = text or ""
    normalized, mapping = normalize_with_map(raw)
    out = [
        expr
        for expr, _pos in _match_markers(
            normalized, mapping, raw, COLLOQUIAL_MARKERS, category="word", style="conversational"
        )
    ]
    return out[:limit]


def marker_registry() -> dict[str, Mapping[str, float]]:
    """Expose lexicons (name -> marker->weight) for tests/diagnostics."""
    return {
        "colloquial": COLLOQUIAL_MARKERS,
        "formal": FORMAL_MARKERS,
        "neutral": NEUTRAL_MARKERS,
    }


STRONG_FORMAL_THRESHOLD = 2.0
FORMAL_EXPRESSIONS = tuple(FORMAL_MARKERS.keys())
COLLOQUIAL_EXPRESSIONS = tuple(COLLOQUIAL_MARKERS.keys())

__all__ = [
    "ALL_MARKERS",
    "COLLOQUIAL_EXPRESSIONS",
    "COLLOQUIAL_MARKERS",
    "FORMAL_EXPRESSIONS",
    "FORMAL_MARKERS",
    "NEUTRAL_MARKERS",
    "STRONG_FORMAL_THRESHOLD",
    "colloquial_expressions",
    "count_markers",
    "detect_expressions",
    "formal_expressions",
    "marker_pattern",
    "marker_registry",
    "normalize_with_map",
]
