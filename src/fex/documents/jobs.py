"""Long-document translation jobs: batching, checkpoints, pause and resume."""

from __future__ import annotations

import inspect
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

from fex.core.contracts import ProgressEvent, TranslationOptions
from fex.core.errors import DocumentError, JobError, ValidationError
from fex.documents.checkpoint import (
    checkpoint_matches,
    checkpoint_path,
    default_jobs_dir,
    job_id_for,
    new_checkpoint,
    read_checkpoint,
    remove_checkpoint,
    save_checkpoint,
)
from fex.documents.model import (
    FAILED,
    JOB_COMPLETED,
    JOB_PARTIAL,
    JOB_PAUSED,
    SKIPPED,
    TRANSLATED,
    Document,
    DocumentJobResult,
    DocumentUnit,
)
from fex.documents.util import ensure_private_dir, file_sha256
from fex.documents.formats.base import FormatHandler
from fex.pipeline.segmenter import split_sentences_with_seps

DEFAULT_BATCH_UNITS = 64


# --------------------------------------------------------------------------- service
def resolve_translate_callable(service: Any) -> Any:
    fn = getattr(service, "translate", None)
    if callable(fn):
        return fn
    if callable(service):
        return service
    raise ValidationError(
        "A service with a .translate() method, or a translate callable, is required."
    )


def extract_translation_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, Mapping):
        for key in ("translation", "text", "translated", "output", "result"):
            value = result.get(key)
            if isinstance(value, str):
                return value
    for attr in ("translation", "text", "translated", "output"):
        value = getattr(result, attr, None)
        if isinstance(value, str):
            return value
    raise TypeError(
        "translate callable must return a string or an object with .translation/.text"
    )


def call_translate(
    fn: Any, text: str, options: TranslationOptions, style: str
) -> str:
    kwargs: dict[str, Any] = {}
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        signature = None
    if signature is not None:
        parameters = signature.parameters
        has_varkw = any(p.kind == p.VAR_KEYWORD for p in parameters.values())
        names = set(parameters)
        if "options" in names or has_varkw:
            kwargs["options"] = options
        if "save_history" in names or has_varkw:
            kwargs["save_history"] = False
        if "style" in names or has_varkw:
            kwargs["style"] = style
        result = fn(text, **kwargs)
    else:
        try:
            result = fn(text, options=options, save_history=False)
        except TypeError:
            result = fn(text)
    return extract_translation_text(result)


def _translate_unit(
    fn: Any,
    unit: DocumentUnit,
    options: TranslationOptions | None,
    style: str,
) -> str:
    max_chars = int(getattr(options, "max_input_length", 20000) or 20000)
    chunks = [unit.source]
    if len(unit.source) > max_chars:
        chunks = _split_long_text(unit.source, max(1000, min(max_chars // 2, 8000)))
    outputs = [call_translate(fn, chunk, options, style) for chunk in chunks]
    if len(outputs) == 1:
        translated = outputs[0]
    else:
        translated = " ".join(part.strip() for part in outputs if part and part.strip())
    if not isinstance(translated, str) or not translated.strip():
        raise ValueError("translation was empty")
    return translated


def _split_long_text(text: str, max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    pieces: list[str] = []
    for sentence, _ in split_sentences_with_seps(text):
        if not sentence:
            continue
        if len(sentence) <= max_chars:
            pieces.append(sentence)
            continue
        remaining = sentence
        while len(remaining) > max_chars:
            window = remaining[:max_chars]
            cut = window.rfind(" ")
            if cut <= 0:
                cut = max_chars
            pieces.append(remaining[:cut].strip())
            remaining = remaining[cut:].strip()
        if remaining:
            pieces.append(remaining)
    for piece in pieces or [text]:
        if current and len(current) + 1 + len(piece) > max_chars:
            chunks.append(current)
            current = piece
        else:
            current = piece if not current else f"{current} {piece}"
    if current:
        chunks.append(current)
    return chunks or [text]


# --------------------------------------------------------------------------- progress
def _emit(progress: Any, event: ProgressEvent) -> None:
    if progress is None:
        return
    try:
        emitter = getattr(progress, "emit", None)
        if callable(emitter):
            emitter(event)
            return
        if callable(progress):
            progress(event)
    except Exception:
        # UI progress must never break a translation job.
        pass


def pause_requested(should_pause: Any) -> bool:
    if should_pause is None:
        return False
    if isinstance(should_pause, bool):
        return should_pause
    try:
        is_set = getattr(should_pause, "is_set", None)
        if callable(is_set):
            return bool(is_set())
    except Exception:
        return False
    if callable(should_pause):
        try:
            return bool(should_pause())
        except Exception:
            return False
    return False


def _batch_units(options_source: Any) -> int:
    value: Any = None
    if isinstance(options_source, Mapping):
        for key in ("document_batch_size", "units_per_batch", "checkpoint_every"):
            if options_source.get(key) is not None:
                value = options_source.get(key)
                break
    if value is None:
        value = os.environ.get("FEX_DOCUMENT_BATCH_UNITS")
    try:
        return max(1, int(value)) if value is not None else DEFAULT_BATCH_UNITS
    except (TypeError, ValueError):
        return DEFAULT_BATCH_UNITS


# --------------------------------------------------------------------------- job
def run_document_job(
    *,
    document: Document,
    handler: FormatHandler,
    service: Any,
    input_path: str | Path,
    output_path: str | Path,
    style: str,
    options: TranslationOptions | None,
    options_source: Any = None,
    progress: Any = None,
    should_pause: Any = None,
    resume: bool = True,
    checkpoint_dir: str | Path | None = None,
    allow_partial: bool = False,
) -> DocumentJobResult:
    started = time.perf_counter()
    input_path = Path(input_path)
    output_path = Path(output_path)
    jobs_dir = ensure_private_dir(
        Path(checkpoint_dir) if checkpoint_dir is not None else default_jobs_dir(service)
    )
    job_id = job_id_for(input_path)
    ckpt_path = checkpoint_path(jobs_dir, job_id)
    source_hash = document.source_hash or file_sha256(input_path)
    try:
        stat = input_path.stat()
        input_size = int(stat.st_size)
        input_mtime_ns = int(stat.st_mtime_ns)
    except OSError:
        input_size = 0
        input_mtime_ns = 0

    units = document.units
    translatable = [u for u in units if u.translatable]
    total_units = len(units)
    translatable_total = len(translatable)
    if translatable_total == 0 and total_units == 0:
        # A valid document may contain only preserved/structural content; that
        # is a no-op export.  A completely empty document is an error.
        raise DocumentError(f"No translatable text was found in {input_path}.")

    fn = resolve_translate_callable(service)
    batch_units = _batch_units(options_source)
    warnings: list[str] = list(document.warnings)

    def add_warning(message: str) -> None:
        if message not in warnings:
            warnings.append(message)

    # ----------------------------------------------------------- checkpoints
    previous = read_checkpoint(ckpt_path) if resume else None
    if resume and ckpt_path.exists() and previous is None:
        add_warning("Existing checkpoint was unreadable and has been ignored.")
    previous_status = ""
    input_changed = False
    restored = 0
    resumed = False
    if previous:
        previous_status = str(previous.get("status") or "")
        if checkpoint_matches(
            previous,
            job_id=job_id,
            input_sha256=source_hash,
            format_name=document.format,
            style=style,
            total_units=total_units,
            translatable_units=translatable_total,
        ):
            translations = previous.get("translations", {})
            for raw_index, text in translations.items():
                try:
                    index = int(raw_index)
                except (TypeError, ValueError):
                    continue
                if not (0 <= index < len(units)) or not isinstance(text, str):
                    continue
                unit = units[index]
                if not unit.translatable or not text.strip():
                    continue
                unit.translated = text
                unit.status = TRANSLATED
                unit.error = ""
                restored += 1
            # A matching checkpoint counts as a resume even when it had no
            # completed units yet (e.g. paused before the first unit).
            resumed = True
        else:
            if previous.get("input_sha256") not in (None, source_hash):
                input_changed = True
            add_warning(
                "Existing checkpoint did not match this input/style and was discarded."
            )

    payload = new_checkpoint(
        job_id=job_id,
        format_name=document.format,
        input_path=str(input_path),
        input_sha256=source_hash,
        input_size=input_size,
        input_mtime_ns=input_mtime_ns,
        output_path=str(output_path),
        style=style,
        total_units=total_units,
        translatable_units=translatable_total,
        options=_options_summary(options),
    )
    if previous and previous.get("created_at"):
        payload["created_at"] = previous["created_at"]
    payload["status"] = "running"

    def counts() -> dict[str, int]:
        translated_count = 0
        skipped_count = 0
        failed_count = 0
        pending_count = 0
        for unit in units:
            if unit.status == TRANSLATED:
                translated_count += 1
            elif unit.status == FAILED:
                failed_count += 1
            elif not unit.translatable or unit.status == SKIPPED:
                skipped_count += 1
            else:
                pending_count += 1
        return {
            "translated": translated_count,
            "skipped": skipped_count,
            "failed": failed_count,
            "pending": pending_count,
        }

    def save(status: str) -> None:
        snapshot = counts()
        payload["status"] = status
        payload["total_units"] = total_units
        payload["translatable_units"] = translatable_total
        payload["translations"] = {
            str(unit.index): unit.translated
            for unit in units
            if unit.translatable and unit.status == TRANSLATED and unit.translated != ""
        }
        payload["failed"] = {
            str(unit.index): unit.error or "translation failed"
            for unit in units
            if unit.status == FAILED
        }
        payload["warnings"] = list(warnings)
        payload["counts"] = snapshot
        try:
            save_checkpoint(ckpt_path, payload)
        except OSError as exc:
            raise JobError(f"Could not write checkpoint {ckpt_path}: {exc}") from exc

    def emit(
        stage: str,
        message: str,
        *,
        done: bool = False,
        **extra: Any,
    ) -> None:
        snapshot = counts()
        event = ProgressEvent(
            stage=stage,
            current=snapshot["translated"],
            total=translatable_total,
            message=message,
            done=done,
            payload={
                "job_id": job_id,
                "format": document.format,
                "status": payload.get("status", ""),
                "translated_units": snapshot["translated"],
                "total_units": total_units,
                "translatable_units": translatable_total,
                "failed_units": snapshot["failed"],
                "paused": payload.get("status") == JOB_PAUSED,
                "resumed": resumed,
                **extra,
            },
        )
        _emit(progress, event)

    save("running")
    emit(
        "load",
        f"Prepared {translatable_total} translatable unit(s) from {document.format.upper()}",
        resumed=resumed,
        restored_units=restored,
    )

    # ---------------------------------------------------------------- translate
    processed_since_save = 0
    paused = False
    try:
        for unit in units:
            if not unit.translatable or unit.status in (TRANSLATED, SKIPPED):
                continue
            if pause_requested(should_pause):
                paused = True
                break
            try:
                translated = _translate_unit(fn, unit, options, style)
            except Exception as exc:  # engine errors are recorded per unit
                unit.status = FAILED
                unit.error = f"{type(exc).__name__}: {exc}"
            else:
                unit.translated = translated
                unit.status = TRANSLATED
                unit.error = ""
            processed_since_save += 1
            snapshot = counts()
            emit(
                "translate",
                f"Translated {snapshot['translated']}/{translatable_total} unit(s)",
                unit_index=unit.index,
                failed_units=snapshot["failed"],
            )
            if processed_since_save >= batch_units:
                save("running")
                processed_since_save = 0
                emit("checkpoint", "Checkpoint saved")
    except BaseException:
        try:
            save("interrupted")
        except Exception:
            pass
        emit("interrupted", "Document translation interrupted; checkpoint kept for resume")
        raise

    snapshot = counts()

    # ------------------------------------------------------------------- paused
    if paused:
        save(JOB_PAUSED)
        partial_exported = False
        output_written = False
        if allow_partial:
            emit("export", "Writing partial document")
            try:
                atomic_render(handler, document, output_path, partial=True)
            except Exception as exc:
                raise _export_error(document, output_path, exc) from exc
            partial_exported = True
            output_written = True
            add_warning(
                "Partial export written; pending units kept in their original language."
            )
        emit("paused", "Translation paused; checkpoint kept for resume", paused=True)
        return _result(
            job_id=job_id,
            document=document,
            input_path=input_path,
            output_path=output_path,
            status=JOB_PAUSED,
            snapshot=counts(),
            total_units=total_units,
            translatable_total=translatable_total,
            partial_exported=partial_exported,
            output_written=output_written,
            paused=True,
            resumed=resumed,
            restored=restored,
            checkpoint_path=ckpt_path,
            checkpoint_removed=False,
            input_changed=input_changed,
            previous_status=previous_status,
            jobs_dir=jobs_dir,
            warnings=warnings,
            started=started,
        )

    # ------------------------------------------------------------ failures etc.
    has_failures = snapshot["failed"] > 0
    if has_failures and not allow_partial:
        if processed_since_save > 0:
            save("incomplete")
        else:
            save("incomplete")
        add_warning(
            f"{snapshot['failed']} unit(s) failed; checkpoint kept for resume."
        )
        emit("error", "Document translation finished with failed units")
        error = DocumentError(
            f"Document translation incomplete: {snapshot['failed']} of "
            f"{translatable_total} unit(s) failed (job {job_id}). "
            "Fix the engine and retry with resume=True, or pass allow_partial=True."
        )
        error.job_id = job_id  # type: ignore[attr-defined]
        error.checkpoint_path = str(ckpt_path)  # type: ignore[attr-defined]
        raise error

    if processed_since_save > 0 or has_failures:
        save("incomplete" if has_failures else "running")

    # ------------------------------------------------------------------ export
    emit("export", f"Writing {document.format.upper()} output")
    try:
        atomic_render(handler, document, output_path, partial=has_failures)
    except Exception as exc:
        try:
            save("failed")
        except Exception:
            pass
        emit("error", "Could not write output document")
        raise _export_error(document, output_path, exc) from exc

    if has_failures:
        status = JOB_PARTIAL
        add_warning(
            f"{snapshot['failed']} unit(s) failed; partial output kept untranslated "
            "units in the original language."
        )
        checkpoint_kept = True
    else:
        status = JOB_COMPLETED
        checkpoint_kept = False
        remove_checkpoint(ckpt_path)
    emit(
        "done",
        "Document translated" if status == JOB_COMPLETED else "Partial document translated",
        done=True,
        output_written=True,
    )
    return _result(
        job_id=job_id,
        document=document,
        input_path=input_path,
        output_path=output_path,
        status=status,
        snapshot=counts(),
        total_units=total_units,
        translatable_total=translatable_total,
        partial_exported=has_failures,
        output_written=True,
        paused=False,
        resumed=resumed,
        restored=restored,
        checkpoint_path=ckpt_path if checkpoint_kept else None,
        checkpoint_removed=not checkpoint_kept,
        input_changed=input_changed,
        previous_status=previous_status,
        jobs_dir=jobs_dir,
        warnings=warnings,
        started=started,
    )


# --------------------------------------------------------------------------- helpers
def _options_summary(options: TranslationOptions | None) -> dict[str, Any]:
    if options is None:
        return {}
    try:
        data = options.to_dict()
    except Exception:
        return {}
    return {
        key: data.get(key)
        for key in (
            "style", "engine", "use_glossary", "protect_names",
            "protect_numbers", "normalize_persian", "rewrite", "quality_check",
            "preserve_formatting", "context",
        )
        if key in data
    }


def _export_error(document: Document, output_path: Path, exc: Exception) -> DocumentError:
    if isinstance(exc, DocumentError):
        return exc
    return DocumentError(
        f"Could not write {document.format.upper()} to {output_path}: {exc}"
    )


def atomic_render(
    handler: FormatHandler,
    document: Document,
    output_path: str | Path,
    *,
    partial: bool,
) -> None:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=target.suffix or ".tmp",
        dir=str(target.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        handler.render(document, tmp_path, partial=partial)
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _result(
    *,
    job_id: str,
    document: Document,
    input_path: Path,
    output_path: Path,
    status: str,
    snapshot: dict[str, int],
    total_units: int,
    translatable_total: int,
    partial_exported: bool,
    output_written: bool,
    paused: bool,
    resumed: bool,
    restored: int,
    checkpoint_path: Path,
    checkpoint_removed: bool,
    input_changed: bool,
    previous_status: str,
    jobs_dir: Path,
    warnings: list[str],
    started: float,
) -> DocumentJobResult:
    failed_details = {
        str(unit.index): unit.error or "translation failed"
        for unit in document.units
        if unit.status == FAILED
    }
    kept_path = None if checkpoint_removed else str(checkpoint_path)
    return DocumentJobResult(
        job_id=job_id,
        input_path=str(input_path),
        output_path=str(output_path),
        format=document.format,
        status=status,
        total_units=total_units,
        translatable_units=translatable_total,
        translated_units=snapshot["translated"],
        skipped_units=snapshot["skipped"],
        failed_units=snapshot["failed"],
        pending_units=snapshot["pending"],
        partial_exported=partial_exported,
        output_written=output_written,
        paused=paused,
        resumed=resumed,
        resumed_from=restored,
        checkpoint_path=kept_path,
        failed_details=failed_details,
        warnings=list(warnings),
        duration_ms=(time.perf_counter() - started) * 1000.0,
        resume_state={
            "resumed": resumed,
            "restored_units": restored,
            "input_changed": input_changed,
            "previous_status": previous_status,
            "checkpoint_path": kept_path,
            "checkpoint_removed": checkpoint_removed,
            "checkpoint_dir": str(jobs_dir),
        },
        metadata=dict(document.metadata),
    )
