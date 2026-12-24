"""Shared, JSON-friendly contracts used by every Fex Translator module.

Keeping these dataclasses in one place lets the GUI, CLI, HTTP API, storage
layer and pipeline evolve independently.  No module in ``fex.language``,
``fex.engines`` or ``fex.storage`` should need to import the GUI or CLI.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

# ---------------------------------------------------------------------------
# Style presets and labels
# ---------------------------------------------------------------------------
STYLE_PRESETS: tuple[str, ...] = (
    "natural",
    "conversational",
    "strongly_colloquial",
    "neutral",
    "formal",
    "literary",
)
STYLE_LABELS: dict[str, str] = {
    "natural": "Natural Persian",
    "conversational": "Conversational",
    "strongly_colloquial": "Strongly colloquial",
    "neutral": "Neutral",
    "formal": "Formal",
    "literary": "Literary",
}
STYLE_DESCRIPTIONS: dict[str, str] = {
    "natural": "Contemporary, fluent Iranian Persian — the default.",
    "conversational": "Natural spoken dialogue with everyday contractions.",
    "strongly_colloquial": "Warm, street-level Iranian Persian; used sparingly.",
    "neutral": "Clear standard Persian with little stylistic colour.",
    "formal": "Polished, respectful written Persian.",
    "literary": "Elevated bookish Persian for narration and prose.",
}
STYLE_ALIASES: dict[str, str] = {
    "default": "natural",
    "colloquial": "conversational",
    "spoken": "conversational",
    "strong": "strongly_colloquial",
    "slang": "strongly_colloquial",
    "standard": "neutral",
    "bookish": "literary",
    "book": "literary",
}

STYLE_CLASSES: tuple[str, ...] = ("conversational", "neutral", "formal")
STYLE_CLASS_LABELS: dict[str, str] = {
    "conversational": "Conversational",
    "neutral": "Neutral",
    "formal": "Formal / literary",
}

QUALITY_STATUS_LABELS: dict[str, str] = {
    "acceptable": "Acceptable",
    "needs_review": "Needs review",
    "not_acceptable": "Not acceptable",
}


def normalize_style(value: str | None, default: str = "natural") -> str:
    """Return a canonical style preset name."""
    if not value:
        return default
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    key = STYLE_ALIASES.get(key, key)
    return key if key in STYLE_PRESETS else default


def _clean(value: Any) -> Any:
    """Recursively convert dataclasses/tuples to JSON-serialisable values."""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, Mapping):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_clean(v) for v in value]
    return value


class Serializable:
    """Mixin providing ``to_dict`` based on dataclass fields."""

    def to_dict(self) -> dict[str, Any]:
        return {f.name: _clean(getattr(self, f.name)) for f in fields(self)}  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Terminology / protection
# ---------------------------------------------------------------------------
@dataclass
class GlossaryEntry(Serializable):
    source: str
    target: str = ""
    preserve: bool = False
    case_sensitive: bool = False
    category: str = ""
    notes: str = ""
    enabled: bool = True
    id: int | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "GlossaryEntry":
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in data.items() if k in known}
        for key in ("preserve", "case_sensitive", "enabled"):
            if key in clean and not isinstance(clean[key], bool):
                clean[key] = str(clean[key]).strip().lower() in {"1", "true", "yes", "on"}
        if "id" in clean and clean["id"] in ("", None):
            clean["id"] = None
        return cls(**clean)  # type: ignore[arg-type]


@dataclass
class ProtectedItem(Serializable):
    token: str
    original: str
    kind: str
    index: int
    note: str = ""


@dataclass
class ProtectionReport(Serializable):
    items: list[ProtectedItem] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    duplicated: list[str] = field(default_factory=list)
    corrupted: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    repaired: list[str] = field(default_factory=list)
    token_style: str = "brackets"
    warnings: list[str] = field(default_factory=list)
    ok: bool = True

    @property
    def protected_count(self) -> int:
        return len(self.items)

    def originals(self, kind: str | None = None) -> list[str]:
        return [i.original for i in self.items if kind is None or i.kind == kind]


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
@dataclass
class EngineStatus(Serializable):
    name: str = ""
    display_name: str = ""
    available: bool = False
    ready: bool = False
    model_loaded: bool = False
    model_name: str = ""
    model_size_bytes: int = 0
    model_path: str = ""
    backend: str = ""
    version: str = ""
    error: str = ""
    detail: str = ""
    supports_batch: bool = True
    supports_context: bool = False
    kind: str = "neural_mt"
    license: str = ""
    offline: bool = True
    state: str = "unknown"  # unavailable | idle | ready | busy | error


@dataclass
class EngineMemory(Serializable):
    rss_bytes: int = 0
    child_rss_bytes: int = 0
    peak_rss_bytes: int = 0
    model_bytes: int = 0
    detail: str = ""


@dataclass
class EngineInfo(Serializable):
    """Lightweight engine description shown in Settings/About."""

    name: str
    display_name: str
    kind: str = "neural_mt"
    description: str = ""
    license: str = ""
    backend: str = ""
    offline: bool = True
    model_size_bytes: int = 0
    model_path: str = ""
    available: bool = False


# ---------------------------------------------------------------------------
# Style analysis
# ---------------------------------------------------------------------------
@dataclass
class DetectedExpression(Serializable):
    text: str
    category: str = "phrase"
    style: str = "conversational"
    weight: float = 0.0
    count: int = 1


@dataclass
class SentenceStyle(Serializable):
    index: int
    text: str
    label: str
    percentages: dict[str, float]
    confidence: float = 0.0
    influence: float = 0.0


@dataclass
class StyleResult(Serializable):
    percentages: dict[str, float] = field(
        default_factory=lambda: {"conversational": 0.0, "neutral": 0.0, "formal": 0.0}
    )
    dominant: str = "neutral"
    confidence: float = 0.0
    uncertain: bool = True
    mixed: bool = False
    detected_expressions: list[DetectedExpression] = field(default_factory=list)
    sentences: list[SentenceStyle] = field(default_factory=list)
    method: str = "feature-logistic-regression"
    sample_size: int = 0
    notes: list[str] = field(default_factory=list)

    def percentages_sum(self) -> float:
        return round(sum(self.percentages.values()), 6)


# ---------------------------------------------------------------------------
# Rewriting
# ---------------------------------------------------------------------------
@dataclass
class RewriteChange(Serializable):
    rule: str
    before: str
    after: str
    count: int = 1


@dataclass
class RewriteResult(Serializable):
    text: str
    style: str = "natural"
    changes: list[RewriteChange] = field(default_factory=list)
    changed: bool = False
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Quality assessment
# ---------------------------------------------------------------------------
@dataclass
class QualityIssue(Serializable):
    code: str
    severity: str = "warning"  # critical | warning | info
    message: str = ""
    suggestion: str = ""
    detail: str = ""
    penalty: float = 0.0


@dataclass
class QualityResult(Serializable):
    score: float = 100.0
    status: str = "acceptable"
    issues: list[QualityIssue] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)
    threshold_accept: float = 80.0
    threshold_review: float = 60.0
    summary: str = ""
    method: str = "measurable-local-heuristics-v1"
    metrics: dict[str, Any] = field(default_factory=dict)

    def warnings(self) -> list[str]:
        return [i.message for i in self.issues if i.severity in {"critical", "warning"}]


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------
@dataclass
class TranslationOptions(Serializable):
    style: str = "natural"
    engine: str = "auto"
    cpu_threads: int = 2
    batch_size: int = 16
    max_input_length: int = 20000
    segment_max_chars: int = 400
    use_glossary: bool = True
    protect_names: bool = True
    protect_numbers: bool = True
    normalize_persian: bool = True
    rewrite: bool = True
    quality_check: bool = True
    preserve_formatting: bool = True
    context: bool = True
    custom_instruction: str = ""
    accept_threshold: float = 80.0
    review_threshold: float = 60.0
    history: bool = True
    cache: bool = True

    def __post_init__(self) -> None:
        self.style = normalize_style(self.style)
        self.cpu_threads = max(1, int(self.cpu_threads or 1))
        self.batch_size = max(1, int(self.batch_size or 1))
        self.max_input_length = max(1, int(self.max_input_length or 1))
        self.segment_max_chars = max(80, int(self.segment_max_chars or 400))

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "TranslationOptions":
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in data.items() if k in known and v is not None}
        if "style" in clean:
            clean["style"] = normalize_style(str(clean["style"]))
        return cls(**clean)  # type: ignore[arg-type]


@dataclass
class SegmentResult(Serializable):
    index: int
    source: str
    translated: str = ""
    kind: str = "paragraph"
    prefix: str = ""
    suffix: str = ""
    separator: str = ""
    error: str = ""
    protected_count: int = 0
    cache_hit: bool = False


@dataclass
class ProgressEvent(Serializable):
    stage: str = ""
    current: int = 0
    total: int = 0
    message: str = ""
    fraction: float = 0.0
    done: bool = False
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.total > 0:
            self.fraction = max(0.0, min(1.0, self.current / self.total))
        elif self.done:
            self.fraction = 1.0


ProgressCallback = Callable[[ProgressEvent], None]


@dataclass
class TranslationResult(Serializable):
    source: str
    translation: str
    source_language: str = "en"
    target_language: str = "fa"
    style: str = "natural"
    engine: str = ""
    engine_display_name: str = ""
    duration_ms: float = 0.0
    timings_ms: dict[str, float] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    style_analysis: StyleResult | None = None
    quality: QualityResult | None = None
    protection: ProtectionReport = field(default_factory=ProtectionReport)
    segments: list[SegmentResult] = field(default_factory=list)
    cache_hit: bool = False
    rewritten: bool = False
    rewrite_changes: list[RewriteChange] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    history_id: int | None = None

    @property
    def text(self) -> str:
        """Convenience alias for CLI/API callers."""
        return self.translation


# ---------------------------------------------------------------------------
# Dashboard / service protocol
# ---------------------------------------------------------------------------
@dataclass
class ServiceStatus(Serializable):
    app: str = "Fex Translator"
    version: str = ""
    engine: EngineStatus = field(default_factory=EngineStatus)
    engines: list[EngineInfo] = field(default_factory=list)
    model_loaded: bool = False
    model_name: str = ""
    model_size_bytes: int = 0
    history_count: int = 0
    glossary_count: int = 0
    cache: dict[str, Any] = field(default_factory=dict)
    offline: bool = True
    telegram: dict[str, Any] = field(default_factory=dict)
    database: dict[str, Any] = field(default_factory=dict)


class TranslationEngineProtocol(Protocol):
    name: str
    display_name: str

    def initialize(self) -> None: ...
    def is_available(self) -> bool: ...
    def translate(self, text: str, options: TranslationOptions | None = None) -> str: ...
    def translate_batch(
        self, segments: Sequence[str], options: TranslationOptions | None = None
    ) -> list[str]: ...
    def get_status(self) -> EngineStatus: ...
    def get_memory_usage(self) -> EngineMemory: ...
    def unload(self) -> None: ...


class ServiceProtocol(Protocol):
    """The public surface consumed by the GUI, CLI and HTTP API."""

    paths: Any
    settings: Any
    engine_manager: Any
    pipeline: Any

    def translate(
        self,
        text: str,
        *,
        style: str | None = None,
        options: TranslationOptions | Mapping[str, Any] | None = None,
        progress: ProgressCallback | None = None,
        save_history: bool = True,
        use_cache: bool = True,
    ) -> TranslationResult: ...

    def analyze_style(self, text: str) -> StyleResult: ...

    def rewrite(self, text: str, style: str = "natural") -> RewriteResult: ...

    def check_quality(
        self,
        source: str,
        translation: str,
        *,
        style: str = "natural",
        protection: ProtectionReport | None = None,
        options: TranslationOptions | None = None,
    ) -> QualityResult: ...

    def status(self) -> ServiceStatus: ...

    def metrics(self) -> dict[str, Any]: ...

    def shutdown(self) -> None: ...


def as_list(value: Iterable[str] | str | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)
