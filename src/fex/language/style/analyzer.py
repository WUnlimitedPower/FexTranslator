"""Persian style classification: feature-scoring + logistic regression.

The classifier is a small multinomial logistic-regression model trained on a
built-in seed corpus plus user-labelled examples.  It runs on the CPU with
plain Python (no numpy, no LLM, no network) and is deterministic.

Contract: :class:`fex.core.contracts.StyleResult` with percentages for
``conversational`` / ``neutral`` / ``formal`` that sum to exactly ``100.0``.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable, Mapping, Sequence

from fex.core.contracts import (
    DetectedExpression,
    SentenceStyle,
    StyleResult,
)
from fex.language.persian import has_persian, split_sentences, truncate
from fex.language.style.corpus import SEED_EXAMPLES
from fex.language.style.features import extract_features
from fex.language.style.markers import (
    COLLOQUIAL_MARKERS,
    FORMAL_MARKERS,
    NEUTRAL_MARKERS,
    detect_expressions,
)

CLASSES: tuple[str, ...] = ("conversational", "neutral", "formal")
_CLASS_INDEX = {name: index for index, name in enumerate(CLASSES)}
METHOD = "feature-logistic-regression-v1"

_LABEL_ALIASES: dict[str, str] = {
    "conversational": "conversational",
    "colloquial": "conversational",
    "spoken": "conversational",
    "informal": "conversational",
    "neutral": "neutral",
    "standard": "neutral",
    "formal": "formal",
    "literary": "formal",
    "bookish": "formal",
    "official": "formal",
}


def _canonical_label(label: Any) -> str | None:
    if label is None:
        return None
    return _LABEL_ALIASES.get(str(label).strip().lower())


def coerce_examples(examples: Iterable[Any] | None) -> list[tuple[str, str]]:
    """Normalise user examples to ``(text, canonical_label)`` pairs."""
    out: list[tuple[str, str]] = []
    if not examples:
        return out
    for item in examples:
        text: Any = None
        label: Any = None
        if isinstance(item, Mapping):
            text = item.get("text") or item.get("sentence")
            label = item.get("label") or item.get("style")
        elif isinstance(item, (tuple, list)):
            if len(item) >= 2:
                text, label = item[0], item[1]
        else:
            text = getattr(item, "text", None) or getattr(item, "sentence", None)
            label = getattr(item, "label", None) or getattr(item, "style", None)
        if not text or not str(text).strip():
            continue
        canonical = _canonical_label(label)
        if canonical is None:
            continue
        out.append((str(text), canonical))
    return out


def percentages_from_probabilities(probabilities: Sequence[float]) -> dict[str, float]:
    """Turn probabilities into integer percentages summing to exactly 100.0."""
    values = [max(0.0, float(p)) for p in probabilities[:3]]
    while len(values) < 3:
        values.append(0.0)
    total = sum(values)
    if total <= 0:
        values = [0.0, 1.0, 0.0]
        total = 1.0
    scaled = [v / total * 100.0 for v in values]
    floors = [int(math.floor(x)) for x in scaled]
    remainder = 100 - sum(floors)
    order = sorted(range(3), key=lambda i: (scaled[i] - floors[i]), reverse=True)
    for k in range(max(0, remainder)):
        floors[order[k % 3]] += 1
    return {name: float(floors[i]) for i, name in enumerate(CLASSES)}


class StyleAnalyzer:
    """Classify Persian text as conversational, neutral or formal."""

    def __init__(
        self,
        extra_examples: Iterable[Any] | None = None,
        min_confidence: float | None = None,
        *,
        seed_examples: Sequence[tuple[str, str]] | None = None,
        epochs: int = 90,
        learning_rate: float = 0.7,
        l2: float = 0.002,
        temperature: float = 1.2,
        label_smoothing: float = 0.05,
    ) -> None:
        self.min_confidence = 0.45 if min_confidence is None else float(min_confidence)
        self.min_confidence = min(0.99, max(0.0, self.min_confidence))
        self._seed_examples: list[tuple[str, str]] = coerce_examples(
            seed_examples if seed_examples is not None else SEED_EXAMPLES
        )
        self._user_examples: list[tuple[str, str]] = coerce_examples(extra_examples)
        self.epochs = max(5, int(epochs))
        self.learning_rate = float(learning_rate)
        self.l2 = max(0.0, float(l2))
        self.temperature = max(0.2, float(temperature))
        self.label_smoothing = min(0.4, max(0.0, float(label_smoothing)))
        self._weights: dict[str, list[float]] = {}
        self._train_info: dict[str, Any] = {}
        self._train()

    # ------------------------------------------------------------------ props
    @property
    def classes(self) -> tuple[str, ...]:
        return CLASSES

    @property
    def seed_examples(self) -> list[tuple[str, str]]:
        return list(self._seed_examples)

    @property
    def user_examples(self) -> list[tuple[str, str]]:
        return list(self._user_examples)

    def _all_examples(self) -> list[tuple[str, str]]:
        return list(self._seed_examples) + list(self._user_examples)

    # ---------------------------------------------------------------- training
    def _train(self) -> dict[str, Any]:
        examples = self._all_examples()
        data: list[tuple[list[tuple[str, float]], int]] = []
        for text, label in examples:
            index = _CLASS_INDEX.get(label)
            if index is None:
                continue
            features = extract_features(text)
            data.append((list(features.items()), index))
        # Seed weights for every lexicon marker so markers that never occur in
        # the (small) training corpus still carry their prior signal.
        weights: dict[str, list[float]] = {}
        prior_scale = 0.7
        for key, weight in COLLOQUIAL_MARKERS.items():
            w = prior_scale * float(weight)
            weights[f"m:c:{key}"] = [w, -0.2 * w, -0.15 * w]
        for key, weight in FORMAL_MARKERS.items():
            w = prior_scale * float(weight)
            weights[f"m:f:{key}"] = [-0.15 * w, -0.2 * w, w]
        for key, weight in NEUTRAL_MARKERS.items():
            w = prior_scale * float(weight)
            weights[f"m:n:{key}"] = [-0.15 * w, w, -0.15 * w]
        lr = self.learning_rate
        l2 = self.l2
        epochs = self.epochs
        eps = self.label_smoothing
        for _epoch in range(epochs):
            for features, target in data:
                logits = [0.0, 0.0, 0.0]
                for name, value in features:
                    w = weights.get(name)
                    if w is not None:
                        logits[0] += w[0] * value
                        logits[1] += w[1] * value
                        logits[2] += w[2] * value
                top = max(logits)
                exps = [math.exp(x - top) for x in logits]
                denom = exps[0] + exps[1] + exps[2]
                probs = [e / denom for e in exps]
                for c in range(3):
                    target_c = (1.0 - eps) if c == target else eps / 2.0
                    grad = probs[c] - target_c
                    for name, value in features:
                        w = weights.get(name)
                        if w is None:
                            w = [0.0, 0.0, 0.0]
                            weights[name] = w
                        # Word unigrams are numerous and prone to memorising
                        # the tiny seed corpus; regularise them harder.
                        reg = l2 * (5.0 if name.startswith("w:") else 1.0)
                        w[c] -= lr * (grad * value + reg * w[c])
            # Gentle learning-rate decay keeps the model stable on tiny corpora.
            lr *= 0.995
        self._weights = weights
        self._train_info = {
            "epochs": epochs,
            "learning_rate": self.learning_rate,
            "l2": self.l2,
            "examples": len(data),
            "features": len(weights),
        }
        self._train_info["training_accuracy"] = round(self._training_accuracy(data), 4)
        return dict(self._train_info)

    def _training_accuracy(self, data: Sequence[tuple[list[tuple[str, float]], int]]) -> float:
        if not data:
            return 0.0
        correct = 0
        for features, target in data:
            probs = self._probabilities_from_items(features)
            predicted = max(range(3), key=lambda i: probs[i])
            if predicted == target:
                correct += 1
        return correct / len(data)

    # --------------------------------------------------------------- inference
    def _probabilities_from_items(self, features: Iterable[tuple[str, float]]) -> list[float]:
        logits = [0.0, 0.0, 0.0]
        weights = self._weights
        for name, value in features:
            w = weights.get(name)
            if w is not None:
                logits[0] += w[0] * value
                logits[1] += w[1] * value
                logits[2] += w[2] * value
        logits = [x * self.temperature for x in logits]
        top = max(logits)
        exps = [math.exp(x - top) for x in logits]
        denom = exps[0] + exps[1] + exps[2]
        if denom <= 0:
            return [0.0, 1.0, 0.0]
        return [e / denom for e in exps]

    def _probabilities(self, text: str) -> list[float]:
        return self._probabilities_from_items(extract_features(text).items())

    def _predict(self, text: str) -> str:
        probs = self._probabilities(text)
        return CLASSES[max(range(3), key=lambda i: probs[i])]

    def _empty_result(self, note: str) -> StyleResult:
        return StyleResult(
            percentages={"conversational": 0.0, "neutral": 100.0, "formal": 0.0},
            dominant="neutral",
            confidence=0.0,
            uncertain=True,
            mixed=False,
            detected_expressions=[],
            sentences=[],
            method=METHOD,
            sample_size=0,
            notes=[note],
        )

    # ------------------------------------------------------------------ public
    def analyze(self, text: str | None) -> StyleResult:
        """Analyse *text* and return a :class:`StyleResult`."""
        raw = "" if text is None else str(text)
        if not raw.strip():
            return self._empty_result("Empty text; defaulting to neutral with no confidence.")
        if not has_persian(raw):
            return self._empty_result(
                "No Persian text was found; the style analyzer only classifies Persian."
            )

        probs = self._probabilities(raw)
        percentages = percentages_from_probabilities(probs)
        ordered = sorted(range(3), key=lambda i: probs[i], reverse=True)
        top_index, second_index = ordered[0], ordered[1]
        dominant = CLASSES[top_index]
        top = probs[top_index]
        second = probs[second_index]
        margin = top - second

        expressions: list[DetectedExpression] = detect_expressions(raw)
        sentence_texts = split_sentences(raw) or [raw.strip()]
        total_chars = max(1, len(raw))
        sentences: list[SentenceStyle] = []
        for index, sentence in enumerate(sentence_texts):
            sprobs = self._probabilities(sentence)
            spcts = percentages_from_probabilities(sprobs)
            slabel = CLASSES[max(range(3), key=lambda i: sprobs[i])]
            sconfidence = round(max(sprobs), 4)
            share = len(sentence) / total_chars
            influence = round(min(1.0, share * sprobs[top_index]), 4)
            sentences.append(
                SentenceStyle(
                    index=index,
                    text=sentence,
                    label=slabel,
                    percentages=spcts,
                    confidence=sconfidence,
                    influence=influence,
                )
            )

        # Mixed style also shows up when sentences disagree even if the whole
        # text's pooled features happen to favour one class.
        sentence_chars = sum(len(s.text) for s in sentences) or 1
        dominant_share = (
            sum(len(s.text) for s in sentences if s.label == dominant) / sentence_chars
        )
        mixed_by_sentences = bool(
            len(sentences) >= 2
            and len({s.label for s in sentences}) > 1
            and (1.0 - dominant_share) >= 0.15
        )
        mixed = bool((top < 0.55 and second >= 0.28) or mixed_by_sentences)
        confidence = round(top, 4)
        if mixed:
            # A mixed text should never look confidently single-style.
            confidence = round(min(top, 0.60), 4)
        uncertain = bool(confidence < self.min_confidence or margin < 0.12 or mixed)

        notes: list[str] = []
        if mixed:
            if mixed_by_sentences:
                notes.append(
                    "Sentences disagree in style; the text mixes multiple registers."
                )
            else:
                notes.append("The text mixes multiple styles; the dominant label is a weak lead.")
        if confidence < self.min_confidence:
            notes.append(
                "Low confidence: no strong style markers were found. Add labelled examples to "
                "improve the classifier for your text."
            )
        if not expressions:
            notes.append(
                "No strong colloquial or formal expressions were detected; the label comes from "
                "vocabulary and verb-form statistics."
            )
        if len(sentence_texts) > 1:
            notes.append(f"Analysed {len(sentence_texts)} sentences; per-sentence results are included.")

        return StyleResult(
            percentages=percentages,
            dominant=dominant,
            confidence=confidence,
            uncertain=uncertain,
            mixed=mixed,
            detected_expressions=expressions,
            sentences=sentences,
            method=METHOD,
            sample_size=len(sentence_texts),
            notes=notes,
        )

    def retrain(self, extra_examples: Iterable[Any] | None = None) -> dict[str, Any]:
        """Retrain on the seed corpus plus *extra_examples*; return a report."""
        self._user_examples = coerce_examples(extra_examples)
        info = self._train()
        evaluation = self.evaluate()
        return {
            "retrained": True,
            "examples": len(self._seed_examples) + len(self._user_examples),
            "seed_examples": len(self._seed_examples),
            "user_examples": len(self._user_examples),
            "classes": list(CLASSES),
            "epochs": info["epochs"],
            "training_accuracy": info["training_accuracy"],
            "accuracy": evaluation["accuracy"],
            "evaluation": evaluation,
            "method": METHOD,
        }

    def evaluate(self, examples: Iterable[Any] | None = None) -> dict[str, Any]:
        """Evaluate the current model on *examples* (default: seed + user)."""
        data = coerce_examples(examples) if examples is not None else []
        if not data:
            data = self._all_examples()
        confusion: dict[str, dict[str, int]] = {
            label: {pred: 0 for pred in CLASSES} for label in CLASSES
        }
        errors: list[dict[str, str]] = []
        correct = 0
        for text, label in data:
            predicted = self._predict(text)
            confusion[label][predicted] += 1
            if predicted == label:
                correct += 1
            elif len(errors) < 8:
                errors.append(
                    {
                        "text": truncate(text, 100),
                        "expected": label,
                        "predicted": predicted,
                    }
                )
        total = len(data)
        per_class: dict[str, dict[str, float]] = {}
        for label in CLASSES:
            tp = confusion[label][label]
            fp = sum(confusion[other][label] for other in CLASSES if other != label)
            fn = sum(confusion[label][other] for other in CLASSES if other != label)
            precision = tp / (tp + fp) if (tp + fp) else 0.0
            recall = tp / (tp + fn) if (tp + fn) else 0.0
            f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
            per_class[label] = {
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "support": tp + fn,
            }
        return {
            "accuracy": round(correct / total, 4) if total else 0.0,
            "samples": total,
            "classes": list(CLASSES),
            "confusion": confusion,
            "per_class": per_class,
            "errors": errors,
            "seed_examples": len(self._seed_examples),
            "user_examples": len(self._user_examples),
            "method": METHOD,
        }


__all__ = [
    "CLASSES",
    "METHOD",
    "StyleAnalyzer",
    "coerce_examples",
    "percentages_from_probabilities",
]
