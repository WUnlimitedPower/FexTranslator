"""The Fex Translator eleven-stage pipeline.

Stages are explicit and individually timed:

1. input validation
2. segmentation
3. pre-translation normalization
4. terminology / entity protection
5. local machine translation
6. placeholder restoration
7. Persian normalization
8. conversational style rewriting
9. style classification
10. quality assessment
11. final output generation

The pipeline is deterministic and has no network dependency.  The GUI, CLI and
API all reach it through ``fex.app.service.FexService``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from fex.core.contracts import (
    GlossaryEntry,
    ProgressCallback,
    ProgressEvent,
    ProtectionReport,
    ProtectedItem,
    QualityResult,
    RewriteChange,
    SegmentResult,
    StyleResult,
    TranslationOptions,
    TranslationResult,
)
from fex.core.errors import EngineError, TranslationError, ValidationError
from fex.pipeline.cache import TranslationCache, effective_batch_size
from fex.pipeline.segmenter import (
    Unit,
    assemble_units,
    result_segments,
    segment_text,
)

TOKEN_STYLES = ("brackets", "braces", "angle")
_TOKEN_RE = re.compile(r"\[\[FEX_\d+\]\]|\{\{FEX_\d+\}\}|⟦FEX_\d+⟧")


def _count_words(text: str) -> int:
    return len(re.findall(r"[\w\u0600-\u06FF]+(?:['’\-][\w\u0600-\u06FF]+)*", text or "", re.UNICODE))


def _clean_english(text: str) -> str:
    """Conservative pre-translation cleanup: never change semantics."""
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse runs of spaces/tabs inside a line, but keep indentation.
    # Keep internal spacing (it may be alignment or indentation) and only
    # remove trailing spaces at line ends.
    return "\n".join(line.rstrip(" \t") for line in text.split("\n"))


@dataclass
class _Prepared:
    unit: Unit
    protected: Any
    protector: Any = None
    raw: str = ""
    translated: str = ""
    cache_key: str = ""
    report: ProtectionReport = field(default_factory=ProtectionReport)
    cache_hit: bool = False
    source_has_protection: bool = False


class TranslationPipeline:
    def __init__(
        self,
        engine_manager: Any,
        *,
        cache: TranslationCache | None = None,
        settings: Mapping[str, Any] | None = None,
        style_analyzer: Any = None,
        rewriter: Any = None,
        quality_checker: Any = None,
    ) -> None:
        self.engine_manager = engine_manager
        self.cache = cache or TranslationCache()
        self.settings = dict(settings or {})
        self._style_analyzer = style_analyzer
        self._rewriter = rewriter
        self._quality_checker = quality_checker

    # ------------------------------------------------------------ lazy deps
    def _protector(self, token_style: str, glossary: Sequence[GlossaryEntry], options: TranslationOptions) -> Any:
        from fex.language.terminology import TermProtector

        try:
            return TermProtector(
                glossary=list(glossary),
                protect_names=bool(options.protect_names),
                protect_numbers=bool(options.protect_numbers),
                token_style=token_style,
            )
        except TypeError:
            return TermProtector(list(glossary))

    def _analyzer(self, options: TranslationOptions) -> Any:
        if self._style_analyzer is None:
            from fex.language.style import StyleAnalyzer

            self._style_analyzer = StyleAnalyzer()
        return self._style_analyzer

    def _rewrite_engine(self) -> Any:
        if self._rewriter is None:
            from fex.language.style import PersianRewriter

            self._rewriter = PersianRewriter()
        return self._rewriter

    def _quality(self) -> Any:
        if self._quality_checker is None:
            from fex.language.quality import QualityChecker

            self._quality_checker = QualityChecker()
        return self._quality_checker

    def _normalize(self, text: str, options: TranslationOptions) -> str:
        if not options.normalize_persian:
            return text
        from fex.language.normalization import normalize_persian

        try:
            return normalize_persian(text)
        except TypeError:
            return normalize_persian(text, None)

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _emit(
        progress: ProgressCallback | None,
        stage: str,
        current: int = 0,
        total: int = 0,
        message: str = "",
        done: bool = False,
        **payload: Any,
    ) -> None:
        if progress is None:
            return
        try:
            progress(
                ProgressEvent(
                    stage=stage,
                    current=current,
                    total=total,
                    message=message,
                    done=done,
                    payload=payload,
                )
            )
        except Exception:
            pass

    @staticmethod
    def _merge_reports(reports: Iterable[ProtectionReport]) -> ProtectionReport:
        merged = ProtectionReport()
        offset = 0
        for report in reports:
            merged.missing.extend(x for x in report.missing if x not in merged.missing)
            merged.duplicated.extend(x for x in report.duplicated if x not in merged.duplicated)
            merged.corrupted.extend(x for x in report.corrupted if x not in merged.corrupted)
            merged.unexpected.extend(x for x in report.unexpected if x not in merged.unexpected)
            merged.repaired.extend(x for x in report.repaired if x not in merged.repaired)
            for warning in report.warnings:
                if warning not in merged.warnings:
                    merged.warnings.append(warning)
            for item in report.items:
                merged.items.append(
                    ProtectedItem(
                        token=item.token,
                        original=item.original,
                        kind=item.kind,
                        index=offset + item.index,
                        note=item.note,
                    )
                )
            offset += len(report.items)
        merged.ok = not (merged.missing or merged.duplicated or merged.corrupted or merged.unexpected)
        return merged

    def _restore_or_fail(
        self,
        protector: Any,
        protected: Any,
        raw: str,
        options: TranslationOptions,
    ) -> tuple[str, ProtectionReport]:
        normalized = self._normalize(raw, options)
        try:
            restored, report = protector.restore(protected, normalized)
        except TypeError:
            restored, report = protector.restore(protected, raw)
        return restored, report

    def _fallback_split_translate(
        self,
        source: str,
        protected: Any,
        options: TranslationOptions,
        engine_translate: Callable[[str], str],
        glossary: Sequence[GlossaryEntry],
    ) -> tuple[str, ProtectionReport]:
        """Translate around placeholders; identifiers are reinserted by us."""
        text = protected.text
        items = list(protected.items)
        by_token = {item.token: item for item in items}
        pieces = re.split(r"(\[\[FEX_\d+\]\]|\{\{FEX_\d+\}\}|⟦FEX_\d+⟧)", text)
        out: list[str] = []
        report = ProtectionReport(token_style=getattr(protected, "token_style", "brackets"))
        report.items = [
            ProtectedItem(token=i.token, original=i.original, kind=i.kind, index=i.index)
            for i in items
        ]
        for piece in pieces:
            if not piece:
                continue
            item = by_token.get(piece)
            if item is not None:
                out.append(item.original)
                continue
            if not piece.strip():
                out.append(piece)
                continue
            chunk = engine_translate(piece)
            chunk = self._normalize(chunk, options)
            out.append(chunk)
        report.ok = True
        report.warnings.append("Placeholder tokens were damaged by the engine; translated around protected spans.")
        return "".join(out), report

    def _translate_prepared(
        self,
        prepared: list[_Prepared],
        options: TranslationOptions,
        glossary: Sequence[GlossaryEntry],
        progress: ProgressCallback | None,
        warnings: list[str],
    ) -> None:
        """Stage 5 + 6: batch engine calls, validate and restore placeholders."""
        engine = self.engine_manager
        engine_name = getattr(getattr(engine, "status", lambda: None)(), "name", "") or options.engine
        if not engine_name:
            engine_name = options.engine
        salt = f"{options.engine}|{getattr(engine, 'name', '')}"

        # Cache lookup, per protected segment.
        pending: list[_Prepared] = []
        for item in prepared:
            key = TranslationCache.make_key(
                item.protected.text,
                engine=str(engine_name),
                threads=options.cpu_threads,
                salt=salt,
            )
            item.cache_key = key
            cached = self.cache.get(key) if options.cache else None
            if cached is not None:
                try:
                    _, report = self._restore_or_fail(
                        item.protector, item.protected, cached, options
                    )
                except Exception:
                    report = ProtectionReport(ok=False)
                if report.ok:
                    item.raw = cached
                    item.cache_hit = True
                    pending.append(item)
                    continue
            pending.append(item)

        misses = [p for p in pending if not p.cache_hit]
        total = len(misses)
        if total:
            batch_size, low_memory = effective_batch_size(
                options.batch_size,
                ram_warning_mb=int(self.settings.get("performance", {}).get("ram_warning_mb", 600)),
                low_memory_batch_size=int(
                    self.settings.get("performance", {}).get("low_memory_batch_size", 1)
                ),
            )
            if low_memory:
                warnings.append(
                    "Available memory is low: translation batch size was reduced automatically."
                )
            done = 0
            for start in range(0, total, max(1, batch_size)):
                batch = misses[start : start + max(1, batch_size)]
                texts = [p.protected.text for p in batch]
                results: list[str] | None = None
                try:
                    results = list(engine.translate_batch(texts, options))
                except EngineError:
                    results = None
                except Exception as exc:  # engine manager may raise its own error
                    raise TranslationError(f"Translation engine failed: {exc}") from exc
                if results is None or len(results) != len(batch):
                    # Fall back to individual calls; never shift translations
                    # onto the wrong segment.
                    results = []
                    for p in batch:
                        try:
                            results.append(engine.translate(p.protected.text, options))
                        except Exception as exc:
                            raise TranslationError(
                                f"Translation engine failed on segment {p.unit.index}: {exc}"
                            ) from exc
                for p, raw in zip(batch, results):
                    p.raw = str(raw or "")
                done += len(batch)
                self._emit(
                    progress,
                    "translate",
                    done,
                    total,
                    f"Translated {done}/{total} segments",
                )

        # Validate and restore each segment; retry with alternate token styles
        # or split around placeholders when tokens were damaged.
        for p in pending:
            if not p.raw:
                # An empty engine result would silently delete content; keep
                # source and let the quality checker flag it.
                p.translated = p.unit.source
                p.report = ProtectionReport(ok=False, warnings=["Engine returned an empty translation."])
                continue
            if p.cache_hit:
                try:
                    restored, report = self._restore_or_fail(
                        p.protector, p.protected, p.raw, options
                    )
                except Exception:
                    restored, report = p.unit.source, ProtectionReport(ok=False)
                p.translated = restored
                p.report = report
                continue

            protector = p.protector
            restored, report = self._restore_or_fail(protector, p.protected, p.raw, options)
            if report.ok:
                p.translated = restored
                p.report = report
                if options.cache and p.cache_key:
                    self.cache.put(p.cache_key, p.raw)
                continue

            # Retry with alternative token styles.
            success = False
            for style in TOKEN_STYLES:
                if style == getattr(p.protected, "token_style", "brackets"):
                    continue
                alt_protector = self._protector(style, glossary, options)
                alt_protected = alt_protector.protect(p.unit.source)
                try:
                    alt_raw = engine.translate(alt_protected.text, options)
                    alt_restored, alt_report = self._restore_or_fail(
                        alt_protector, alt_protected, alt_raw, options
                    )
                except Exception:
                    continue
                if alt_report.ok:
                    p.translated = alt_restored
                    p.report = alt_report
                    success = True
                    break
            if success:
                continue

            # Final fallback: translate around protected spans, then
            # reinsert exact identifiers ourselves.
            def _tr(chunk: str) -> str:
                return engine.translate(chunk, options)

            try:
                text, fallback_report = self._fallback_split_translate(
                    p.unit.source, p.protected, options, _tr, glossary
                )
            except Exception as exc:
                raise TranslationError(
                    f"Could not preserve protected identifiers in segment {p.unit.index}: {exc}"
                ) from exc
            p.translated = text
            p.report = fallback_report
            warnings.append(
                f"Segment {p.unit.index + 1}: protected identifiers were preserved via split translation."
            )

    # ---------------------------------------------------------------- main
    def translate(
        self,
        text: str,
        options: TranslationOptions | None = None,
        *,
        progress: ProgressCallback | None = None,
        glossary: Sequence[GlossaryEntry] | None = None,
    ) -> TranslationResult:
        started = time.perf_counter()
        timings: dict[str, float] = {}
        options = options or TranslationOptions()
        glossary_entries = list(glossary or [])
        warnings: list[str] = []

        # 1. Input validation.
        t = time.perf_counter()
        if text is None:
            raise ValidationError("Input text is empty.")
        if not isinstance(text, str):
            text = str(text)
        if "\x00" in text:
            raise ValidationError("Input contains a NUL byte and cannot be translated safely.")
        if not text.strip():
            raise ValidationError("Input text is empty. Paste some English text first.")
        if len(text) > options.max_input_length:
            raise ValidationError(
                f"Input is {len(text):,} characters; the configured maximum is "
                f"{options.max_input_length:,}. Increase the maximum in Settings or split the document."
            )
        timings["validate_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "validate", 1, 1, "Input validated")

        # 2. Segmentation.
        t = time.perf_counter()
        units: list[Unit] = segment_text(
            text,
            max_chars=options.segment_max_chars,
            sentence_segmentation=bool(
                self.settings.get("translation", {}).get("sentence_segmentation", True)
            ),
            preserve_markdown=bool(options.preserve_formatting),
        )
        translatable_units = [u for u in units if u.translatable]
        if not translatable_units:
            raise ValidationError("No translatable text was found in the input.")
        timings["segment_ms"] = (time.perf_counter() - t) * 1000
        total_segments = len(translatable_units)
        self._emit(progress, "segment", total_segments, total_segments, f"Split into {total_segments} segments")

        # 3. Pre-translation normalization.
        t = time.perf_counter()
        for unit in units:
            if unit.translatable:
                unit.source = _clean_english(unit.source)
        timings["pre_normalize_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "pre_normalize", total_segments, total_segments, "English text normalized")

        # 4. Terminology / entity protection.
        t = time.perf_counter()
        prepared: list[_Prepared] = []
        for unit in translatable_units:
            protector = self._protector("brackets", glossary_entries, options)
            protected = protector.protect(unit.source)
            p = _Prepared(unit=unit, protected=protected, protector=protector)
            p.source_has_protection = bool(getattr(protected, "items", []))
            prepared.append(p)
        timings["protect_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "protect", total_segments, total_segments, "Names, numbers and placeholders protected")

        # 5 + 6. Local MT and placeholder restoration.
        t = time.perf_counter()
        self._translate_prepared(prepared, options, glossary_entries, progress, warnings)
        timings["translate_restore_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "restore", total_segments, total_segments, "Placeholders restored and verified")

        aggregate_protection = self._merge_reports(p.report for p in prepared)
        protected_terms: list[str] = []
        for p in prepared:
            for item in getattr(p.protected, "items", []):
                if item.original not in protected_terms:
                    protected_terms.append(item.original)
        for entry in glossary_entries:
            if entry.target and entry.target not in protected_terms:
                protected_terms.append(entry.target)
        # Longest first so the rewriter can skip compound terms before parts.
        protected_terms.sort(key=len, reverse=True)

        # 7 + 8. Persian normalization and style rewriting per segment.
        t = time.perf_counter()
        rewriter = self._rewrite_engine() if options.rewrite else None
        rewrite_changes: list[RewriteChange] = []
        translated: dict[int, str] = {}
        for p in prepared:
            final = p.translated
            # Ensure content is never silently dropped.
            if not final.strip():
                final = p.unit.source
                warnings.append(f"Segment {p.unit.index + 1} was empty after translation; source kept.")
            if rewriter is not None:
                try:
                    rewrite_result = rewriter.rewrite(
                        final, style=options.style, protected_terms=protected_terms
                    )
                    if getattr(rewrite_result, "text", None):
                        final = rewrite_result.text
                    for change in getattr(rewrite_result, "changes", []) or []:
                        rewrite_changes.append(change)
                except TypeError:
                    try:
                        final = rewriter.rewrite(final, options.style).text
                    except Exception as exc:
                        warnings.append(f"Style rewriting skipped: {exc}")
                except Exception as exc:
                    warnings.append(f"Style rewriting skipped: {exc}")
            translated[p.unit.index] = final
        timings["normalize_rewrite_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "rewrite", total_segments, total_segments, "Persian naturalized")

        # 11a. Assemble final output.
        t = time.perf_counter()
        final_text = assemble_units(units, translated)
        timings["assemble_ms"] = (time.perf_counter() - t) * 1000

        # 9. Independent style classification.
        t = time.perf_counter()
        style_result: StyleResult | None = None
        try:
            style_result = self._analyzer(options).analyze(final_text)
        except Exception as exc:
            warnings.append(f"Style analysis unavailable: {exc}")
        timings["style_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "analyze_style", 1, 1, "Style analysed")

        # 10. Independent quality assessment.
        t = time.perf_counter()
        quality: QualityResult | None = None
        if options.quality_check:
            try:
                quality = self._quality().check(
                    text,
                    final_text,
                    style=options.style,
                    protection=aggregate_protection,
                    threshold_accept=options.accept_threshold,
                    threshold_review=options.review_threshold,
                    glossary=glossary_entries,
                )
            except TypeError:
                try:
                    quality = self._quality().check(
                        text, final_text, style=options.style, protection=aggregate_protection
                    )
                except Exception as exc:
                    warnings.append(f"Quality assessment unavailable: {exc}")
            except Exception as exc:
                warnings.append(f"Quality assessment unavailable: {exc}")
        timings["quality_ms"] = (time.perf_counter() - t) * 1000
        self._emit(progress, "quality", 1, 1, "Quality assessed")

        # Segment records.
        seg_results = result_segments(units, translated)
        by_index = {p.unit.index: p for p in prepared}
        for seg in seg_results:
            p = by_index.get(seg.index)
            if p is not None:
                seg.protected_count = len(getattr(p.protected, "items", []))
                seg.cache_hit = p.cache_hit
        if aggregate_protection.warnings:
            warnings.extend(w for w in aggregate_protection.warnings if w not in warnings)

        # 11b. Final result.
        duration_ms = (time.perf_counter() - started) * 1000
        timings["total_ms"] = duration_ms
        counts = {
            "source_words": _count_words(text),
            "source_chars": len(text),
            "target_words": _count_words(final_text),
            "target_chars": len(final_text),
            "segments": total_segments,
            "protected": len(aggregate_protection.items),
        }
        engine_info = None
        try:
            engine_info = self.engine_manager.status()
        except Exception:
            engine_info = None
        engine_name = getattr(engine_info, "name", "") or options.engine
        engine_display = getattr(engine_info, "display_name", "") or engine_name
        result = TranslationResult(
            source=text,
            translation=final_text,
            style=options.style,
            engine=engine_name,
            engine_display_name=engine_display,
            duration_ms=round(duration_ms, 2),
            timings_ms={k: round(v, 3) for k, v in timings.items()},
            counts=counts,
            style_analysis=style_result,
            quality=quality,
            protection=aggregate_protection,
            segments=seg_results,
            cache_hit=bool(seg_results) and all(s.cache_hit for s in seg_results),
            rewritten=bool(rewrite_changes),
            rewrite_changes=rewrite_changes,
            warnings=warnings,
            options=options.to_dict(),
        )
        self._emit(progress, "done", 1, 1, "Translation complete", done=True)
        return result
