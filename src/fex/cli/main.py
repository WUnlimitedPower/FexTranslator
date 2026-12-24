"""``fex`` command-line interface.

The parser is built with :mod:`argparse` only, so ``fex --help`` works even when
optional integration modules (documents, Telegram, FastAPI) are unavailable.
Every command returns an integer exit code: 0 success, 1 runtime failure,
2 invalid usage/input.  JSON output is UTF-8 and stable for automation.
"""

from __future__ import annotations

import argparse
import getpass
import inspect
import json
import os
import re
import sys
import traceback
from argparse import BooleanOptionalAction
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from fex.core.errors import FexError, ValidationError
from fex.version import APP_NAME, APP_VERSION

_BOT_TOKEN_RE = re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b")
_SECRET_KEYS = {
    "token",
    "bot_token",
    "telegram_token",
    "token_path",
    "token_file",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "private_key",
    "credentials",
}


class UsageError(Exception):
    """Invalid command-line usage (exit code 2)."""


# ---------------------------------------------------------------------------
# Small output / value helpers
# ---------------------------------------------------------------------------


def _redact(text: Any) -> str:
    return _BOT_TOKEN_RE.sub("[redacted]", str(text if text is not None else ""))


def _configure_stdio() -> None:
    """Best-effort UTF-8 stdio so Persian text is never mangled by a locale."""
    for stream in (sys.stdout, sys.stderr, sys.stdin):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _jsonable(to_dict())
        except Exception:
            pass
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _jsonable(model_dump())
        except Exception:
            pass
    if is_dataclass(value):
        return _jsonable(asdict(value))
    return value


def _to_dict(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return _jsonable(dict(value))
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _jsonable(to_dict())
        except Exception:
            pass
    return _jsonable(value)


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _secret_key(key: Any) -> bool:
    clean = str(key).strip().lower().replace("-", "_")
    if clean in _SECRET_KEYS:
        return True
    return clean.endswith(("_token", "_secret", "_password", "_api_key", "_private_key"))


def _safe_public(value: Any) -> Any:
    """Recursively drop credential-like keys from status/report objects."""
    if isinstance(value, Mapping):
        return {
            key: _safe_public(item)
            for key, item in value.items()
            if not _secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [_safe_public(item) for item in value]
    return value


def _print_json(data: Any, stream: Any = None) -> None:
    target = stream or sys.stdout
    target.write(
        json.dumps(_jsonable(data), ensure_ascii=False, indent=2, default=str) + "\n"
    )


def _write_stdout_text(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")


def _eprint(message: Any) -> None:
    sys.stderr.write(_redact(message) + "\n")


def _one_line(text: Any, limit: int = 240) -> str:
    collapsed = " ".join(str(text if text is not None else "").split())
    if len(collapsed) > limit:
        return collapsed[: limit - 1] + "…"
    return collapsed


def _call_supported(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call *func* passing only keyword arguments its signature accepts."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return func(*args, **kwargs)
    parameters = signature.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return func(*args, **kwargs)
    accepted = {
        name: value
        for name, value in kwargs.items()
        if name in parameters
        and parameters[name].kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return func(*args, **accepted)


def _result_translation(result: Any) -> str:
    if isinstance(result, str):
        return result
    value = _get(result, "translation", None)
    if value is None:
        value = _get(result, "text", "")
    return str(value if value is not None else "")


def _read_stdin() -> str:
    try:
        return sys.stdin.read()
    except (OSError, ValueError):
        return ""


def _stdin_has_data() -> bool:
    try:
        if sys.stdin.isatty():
            return False
    except Exception:
        return False
    return True


def _read_input_text(path: str | None) -> tuple[str, Path | None]:
    """Read text from ``--input`` / stdin; returns ``(text, source_path)``."""
    if path in (None, "-"):
        return _read_stdin(), None
    source = Path(path).expanduser()
    if not source.is_file():
        raise UsageError(f"Input file does not exist: {source}")
    return source.read_text(encoding="utf-8-sig"), source


def _settings_value(service: Any, dotted: str, default: Any = None) -> Any:
    settings = getattr(service, "settings", None)
    if settings is None:
        return default
    try:
        value = settings.get(dotted, default)
    except Exception:
        return default
    return default if value is None else value


def _document_translator() -> Callable[..., Any] | None:
    try:
        from fex.documents.api import translate_document  # type: ignore
    except Exception:
        return None
    return translate_document if callable(translate_document) else None


def _engine_available(service: Any) -> tuple[bool, str]:
    """Return ``(available, detail)`` from the service status when possible."""
    try:
        status = _to_dict(service.status())
    except Exception as exc:
        return False, f"status failed: {exc}"
    if not isinstance(status, Mapping):
        return False, "status unavailable"
    engine = status.get("engine")
    if isinstance(engine, Mapping):
        available = bool(engine.get("available"))
        name = engine.get("display_name") or engine.get("name") or "engine"
        detail = str(engine.get("error") or engine.get("detail") or name)
        return available, detail
    if engine is None:
        return False, "no engine status"
    available = bool(getattr(engine, "available", False))
    detail = str(getattr(engine, "error", "") or getattr(engine, "display_name", "engine"))
    return available, detail


# ---------------------------------------------------------------------------
# Human-readable renderers
# ---------------------------------------------------------------------------


def _human_history(records: Sequence[Any]) -> None:
    if not records:
        print("No history records.")
        return
    for record in records:
        quality = _get(record, "quality_status", "") or "-"
        score = _get(record, "quality_score", None)
        score_text = f" ({float(score):.0f})" if score is not None else ""
        print(
            f"#{_get(record, 'id', '?')}  {_get(record, 'created_at', '')}  "
            f"style={_get(record, 'style', '')}  engine={_get(record, 'engine', '')}  "
            f"quality={quality}{score_text}  {float(_get(record, 'duration_ms', 0) or 0):.0f} ms"
        )
        print(f"  source: {_one_line(_get(record, 'source', ''))}")
        print(f"  translation: {_one_line(_get(record, 'translation', ''))}")


def _human_glossary(records: Sequence[Any]) -> None:
    if not records:
        print("No glossary entries.")
        return
    for entry in records:
        flags = [
            f"preserve={'yes' if _get(entry, 'preserve', False) else 'no'}",
            f"case={'yes' if _get(entry, 'case_sensitive', False) else 'no'}",
            f"enabled={'yes' if _get(entry, 'enabled', True) else 'no'}",
        ]
        category = _get(entry, "category", "")
        if category:
            flags.append(f"category={category}")
        print(
            f"[{_get(entry, 'id', '?')}] {_get(entry, 'source', '')} -> "
            f"{_get(entry, 'target', '')}  ({', '.join(flags)})"
        )
        notes = _get(entry, "notes", "")
        if notes:
            print(f"     notes: {_one_line(notes)}")


def _human_style(result: Any) -> None:
    percentages = _get(result, "percentages", {}) or {}
    dominant = _get(result, "dominant", "neutral")
    confidence = float(_get(result, "confidence", 0.0) or 0.0)
    print(f"Dominant style: {dominant}  (confidence {confidence * 100:.1f}%)")
    for label in ("conversational", "neutral", "formal"):
        if label in percentages:
            print(f"  {label}: {float(percentages[label]):.1f}%")
    method = _get(result, "method", "")
    if method:
        print(f"Method: {method}")
    sample_size = _get(result, "sample_size", 0)
    if sample_size:
        print(f"Sample size: {sample_size}")
    expressions = _get(result, "detected_expressions", []) or []
    if expressions:
        print("Detected expressions:")
        for expression in expressions[:20]:
            print(
                f"  - {_get(expression, 'text', '')} ({_get(expression, 'style', '')})"
            )


def _human_quality(result: Any) -> None:
    score = float(_get(result, "score", 0.0) or 0.0)
    status = _get(result, "status", "")
    print(f"Score: {score:.1f}/100  ({status})")
    summary = _get(result, "summary", "")
    if summary:
        print(summary)
    issues = _get(result, "issues", []) or []
    if not issues:
        print("No issues found.")
        return
    print("Issues:")
    for issue in issues:
        severity = _get(issue, "severity", "warning")
        code = _get(issue, "code", "")
        message = _get(issue, "message", "")
        suggestion = _get(issue, "suggestion", "")
        line = f"  [{severity}] {code}: {message}"
        if suggestion:
            line += f" — {suggestion}"
        print(_one_line(line, limit=500))


def _format_bytes(value: Any) -> str:
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024.0:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} PB"


def _human_status(data: Any, service: Any) -> None:
    data = data or {}
    print(f"{_get(data, 'app', APP_NAME)} {_get(data, 'version', APP_VERSION)}")
    engine = _get(data, "engine", {}) or {}
    if isinstance(engine, Mapping):
        name = engine.get("display_name") or engine.get("name") or "unknown"
        state = engine.get("state") or ("ready" if engine.get("available") else "unavailable")
        error = engine.get("error") or ""
        print(f"Engine: {name} ({state}){(' — ' + str(error)) if error else ''}")
    else:
        print(f"Engine: {engine}")
    retention = _settings_value(service, "history.retention", None)
    suffix = f" (retention {retention})" if retention is not None else ""
    print(f"History: {_get(data, 'history_count', 0)} records{suffix}")
    print(f"Glossary: {_get(data, 'glossary_count', 0)} terms")
    database = _get(data, "database", {}) or {}
    if isinstance(database, Mapping):
        db_path = database.get("path", "")
        size = _format_bytes(database.get("size_bytes", 0))
        schema = database.get("schema_version", "?")
        print(f"Database: {db_path} (schema {schema}, {size})")
    cache = _get(data, "cache", {}) or {}
    if isinstance(cache, Mapping) and cache:
        print(
            f"Cache: {cache.get('entries', 0)} entries, "
            f"{cache.get('hits', 0)} hits / {cache.get('misses', 0)} misses"
        )
    telegram = _get(data, "telegram", {}) or {}
    if isinstance(telegram, Mapping) and telegram:
        configured = telegram.get("configured", telegram.get("token_configured"))
        if configured is None:
            configured = bool(telegram.get("enabled", False))
        print(f"Telegram: {'configured' if configured else 'not configured'}")
    else:
        print("Telegram: not available")
    if _get(data, "offline", True):
        print("Mode: offline (network is used only for optional Telegram reporting)")


def _human_metrics(data: Any) -> None:
    data = data or {}
    print(f"{_get(data, 'app', APP_NAME)} metrics")
    engine = _get(data, "engine", {}) or {}
    if isinstance(engine, Mapping) and engine:
        print(
            f"Engine: {engine.get('display_name') or engine.get('name') or 'unknown'} "
            f"({'available' if engine.get('available') else 'unavailable'})"
        )
    cache = _get(data, "cache", {}) or {}
    if isinstance(cache, Mapping) and cache:
        print(
            f"Cache: {cache.get('entries', 0)} entries, "
            f"{cache.get('hits', 0)} hits / {cache.get('misses', 0)} misses"
        )
    stats = _get(data, "stats", {}) or {}
    if isinstance(stats, Mapping) and stats:
        print(
            f"Stats: {stats.get('translations', 0)} translations, "
            f"{stats.get('words', 0)} words, {stats.get('chars', 0)} chars, "
            f"{stats.get('segments', 0)} segments"
        )
        print(
            f"Time: {float(stats.get('duration_ms', 0) or 0):.0f} ms total, "
            f"{float(stats.get('avg_duration_ms', 0) or 0):.1f} ms average"
        )
    process = _get(data, "process", {}) or {}
    if isinstance(process, Mapping) and process:
        rss = process.get("rss_mb")
        print(f"Process: pid {process.get('pid')}  RSS {rss if rss is not None else 'N/A'} MB")
    recent = _get(data, "recent_activity", []) or []
    if recent:
        print("Recent activity:")
        for activity in recent[:10]:
            print(
                f"  - {_get(activity, 'created_at', '')}  {_get(activity, 'message', '')}"
            )


def _human_style_train(result: Any) -> None:
    example = _get(result, "example", None)
    retrained = _get(result, "retrained", None)
    if example is not None:
        print(
            f"Added style example #{_get(example, 'id', '?')} "
            f"({_get(example, 'label', '')}): {_one_line(_get(example, 'text', ''))}"
        )
    if retrained is not None:
        print(f"Retrained: {'yes' if retrained else 'no'}")
    evaluation = _get(result, "evaluation", None)
    if evaluation:
        print("Evaluation: " + json.dumps(_jsonable(evaluation), ensure_ascii=False))


def _human_mapping(data: Any, indent: int = 0) -> None:
    prefix = "  " * indent
    if isinstance(data, Mapping):
        if not data:
            print(prefix + "(empty)")
            return
        for key, value in data.items():
            if isinstance(value, Mapping):
                print(f"{prefix}{key}:")
                _human_mapping(value, indent + 1)
            elif isinstance(value, (list, tuple)):
                print(f"{prefix}{key}: {json.dumps(_jsonable(value), ensure_ascii=False)}")
            else:
                print(f"{prefix}{key}: {value}")
    else:
        print(prefix + str(data))


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Print stable, machine-readable JSON.",
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fex",
        description=(
            "Fex Translator — private, offline English→Persian translation. "
            "User data stays in the local SQLite database; only optional Telegram "
            "reporting uses the network."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"{APP_NAME} {APP_VERSION}"
    )
    parser.add_argument(
        "--json",
        dest="json_global",
        action="store_true",
        default=False,
        help="Print JSON (may also be passed after the command).",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    common = _common_parent()

    # -- translate ---------------------------------------------------------
    p = sub.add_parser(
        "translate",
        parents=[common],
        help="Translate English text or TXT/document files to Persian.",
        description=(
            "Translate text from arguments, stdin, --input FILE, or file arguments. "
            "Existing file arguments are translated to '<name>.fa.<ext>' unless "
            "--output is given. Non-TXT files use fex.documents.api when available."
        ),
    )
    p.add_argument("items", nargs="*", metavar="TEXT|FILE")
    p.add_argument("-i", "--input", dest="input_path", metavar="FILE")
    p.add_argument("-s", "--style", default=None, help="Style preset (natural, conversational, formal, ...).")
    p.add_argument("-o", "--output", dest="output_path", metavar="FILE")
    p.add_argument("--no-history", action="store_true", help="Do not save this translation to history.")
    p.add_argument("--no-cache", action="store_true", help="Bypass the in-memory translation cache.")
    p.add_argument("--engine", default=None, help="Engine name (auto, localtranslate, argos).")
    p.add_argument("--threads", type=int, default=None, help="CPU thread count override.")

    # -- analyze-style -----------------------------------------------------
    p = sub.add_parser("analyze-style", parents=[common], help="Analyse Persian text style.")
    p.add_argument("items", nargs="*", metavar="TEXT")
    p.add_argument("-i", "--input", dest="input_path", metavar="FILE")

    # -- rewrite -----------------------------------------------------------
    p = sub.add_parser("rewrite", parents=[common], help="Rewrite Persian text in a style preset.")
    p.add_argument("items", nargs="*", metavar="TEXT")
    p.add_argument("-i", "--input", dest="input_path", metavar="FILE")
    p.add_argument("-s", "--style", default="natural")
    p.add_argument("-o", "--output", dest="output_path", metavar="FILE")

    # -- check-quality -----------------------------------------------------
    p = sub.add_parser("check-quality", parents=[common], help="Score an English→Persian translation.")
    p.add_argument("source", nargs="?", metavar="SOURCE")
    p.add_argument("translation", nargs="?", metavar="TRANSLATION")
    p.add_argument("--source-file", metavar="FILE")
    p.add_argument("--translation-file", metavar="FILE")
    p.add_argument("-s", "--style", default="natural")

    # -- status / metrics --------------------------------------------------
    sub.add_parser("status", parents=[common], help="Show engine, database and history status.")
    sub.add_parser("metrics", parents=[common], help="Show local usage and resource metrics.")

    # -- history -----------------------------------------------------------
    p = sub.add_parser(
        "history",
        parents=[common],
        help="List, search, count, delete or clear translation history.",
        description="Actions: list (default), search QUERY, count, delete ID, clear, apply-retention.",
    )
    p.add_argument("items", nargs="*", metavar="ACTION|ID|QUERY")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--search", "-s", default=None, help="Filter source/translation/engine text.")

    # -- glossary ----------------------------------------------------------
    p = sub.add_parser(
        "glossary",
        parents=[common],
        help="Manage terminology (CRUD, search, JSON/CSV import/export).",
        description=(
            "Actions: list (default), add SOURCE [TARGET], update ID, delete ID, "
            "search QUERY, count, seed, clear, import FILE, export [FILE]."
        ),
    )
    p.add_argument("items", nargs="*", metavar="ACTION|ARG")
    p.add_argument("--search", "-s", default=None)
    p.add_argument("--category", default=None)
    p.add_argument("--enabled-only", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--source", default=None)
    p.add_argument("--target", default=None)
    p.add_argument("--preserve", action=BooleanOptionalAction, default=None)
    p.add_argument("--case-sensitive", dest="case_sensitive", action=BooleanOptionalAction, default=None)
    p.add_argument("--enabled", action=BooleanOptionalAction, default=None)
    p.add_argument("--notes", default=None)
    p.add_argument("--replace", action="store_true", help="Replace existing entries on import.")
    p.add_argument("--format", choices=["auto", "json", "csv"], default="auto")
    p.add_argument("-o", "--output", dest="output_path", metavar="FILE")

    # -- style training/evaluation ----------------------------------------
    p = sub.add_parser(
        "style-train",
        parents=[common],
        help="Add a labelled Persian style example or retrain from stored examples.",
        description="With TEXT/--input adds an example; without input retrains the analyzer.",
    )
    p.add_argument("items", nargs="*", metavar="TEXT")
    p.add_argument("-i", "--input", dest="input_path", metavar="FILE")
    p.add_argument(
        "-l",
        "--label",
        choices=["colloquial", "neutral", "formal"],
        default="colloquial",
    )
    sub.add_parser("style-eval", parents=[common], help="Evaluate the style analyzer on its examples.")

    # -- doctor / serve ----------------------------------------------------
    sub.add_parser("doctor", parents=[common], help="Check installation, database and engine health.")
    p = sub.add_parser("serve", parents=[common], help="Run the local FastAPI server on 127.0.0.1.")
    p.add_argument("--host", default="127.0.0.1", help="Loopback host only (127.0.0.1 or localhost).")
    p.add_argument("--port", type=int, default=None, help="Port (default 8765 or settings api.port).")
    p.add_argument(
        "--log-level",
        default="info",
        choices=["critical", "error", "warning", "info", "debug", "trace"],
    )
    p.add_argument("--no-access-log", action="store_true")

    # -- telegram ----------------------------------------------------------
    p = sub.add_parser(
        "telegram",
        parents=[common],
        help="Optional Telegram status/testing/configuration (token is never printed).",
        description="Actions: status (default), test, configure, queue MESSAGE, start, stop.",
    )
    p.add_argument("items", nargs="*", metavar="ACTION")
    p.add_argument("--message", default=None)
    p.add_argument("--category", default="test")

    # -- settings backup / clear ------------------------------------------
    p = sub.add_parser(
        "export",
        aliases=["export-settings"],
        parents=[common],
        help="Export settings + glossary (+ optional history) as a JSON backup.",
    )
    p.add_argument("-o", "--output", dest="output_path", metavar="FILE")
    p.add_argument("--include-history", action="store_true")
    p.add_argument("--include-style-examples", action="store_true")
    p.add_argument("--include-corrections", action="store_true")

    p = sub.add_parser(
        "import",
        aliases=["import-settings"],
        parents=[common],
        help="Import a JSON backup produced by 'fex export'.",
    )
    p.add_argument("path", metavar="BACKUP.json")
    p.add_argument("--no-settings", action="store_true")
    p.add_argument("--no-glossary", action="store_true")
    p.add_argument("--history", "--include-history", dest="include_history", action="store_true")
    p.add_argument("--replace-glossary", action="store_true")
    p.add_argument("--replace-history", action="store_true")

    p = sub.add_parser("backup", parents=[common], help="Create a consistent SQLite database backup.")
    p.add_argument("-o", "--output", dest="output_path", metavar="FILE")

    p = sub.add_parser("restore", parents=[common], help="Restore a SQLite database backup (requires --yes).")
    p.add_argument("path", metavar="BACKUP.db")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("clear-data", parents=[common], help="Clear all local application data (requires --yes).")
    p.add_argument("--keep-settings", action="store_true")
    p.add_argument("--yes", action="store_true")

    return parser


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def _cmd_translate(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    if args.threads is not None and args.threads < 1:
        raise UsageError("--threads must be a positive integer.")
    if args.input_path and args.items:
        raise UsageError("Use either --input or positional text/files, not both.")

    options: dict[str, Any] = {}
    if args.engine:
        options["engine"] = args.engine
    if args.threads is not None:
        options["cpu_threads"] = args.threads
    if args.no_history:
        options["history"] = False
    if args.no_cache:
        options["cache"] = False
    options_payload = options or None

    files: list[Path] = []
    text: str | None = None
    input_file: Path | None = None
    if args.input_path:
        if args.input_path == "-":
            text = _read_stdin()
        else:
            input_file = Path(args.input_path).expanduser()
            if not input_file.is_file():
                raise UsageError(f"Input file does not exist: {input_file}")
            if input_file.suffix.lower() != ".txt" and _document_translator() is not None:
                files = [input_file]
            else:
                text = input_file.read_text(encoding="utf-8-sig")
    elif args.items:
        candidates = [Path(item).expanduser() for item in args.items]
        existing = [candidate.is_file() for candidate in candidates]
        if all(existing):
            files = candidates
        elif any(existing):
            raise UsageError("Cannot mix file paths and literal text in one translate call.")
        else:
            text = " ".join(args.items)
    else:
        text = _read_stdin()

    if files:
        return _translate_files(service, args, files, as_json)
    assert text is not None
    result = _call_supported(
        service.translate,
        text,
        style=args.style,
        options=options_payload,
        save_history=not args.no_history,
        use_cache=not args.no_cache,
    )
    translation = _result_translation(result)
    if args.output_path:
        output = Path(args.output_path).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(translation, encoding="utf-8")
    if as_json:
        _print_json(_to_dict(result))
    elif not args.output_path:
        _write_stdout_text(translation)
    return 0


def _translate_files(
    service: Any, args: argparse.Namespace, files: Sequence[Path], as_json: bool
) -> int:
    if args.output_path:
        target = Path(args.output_path).expanduser()
        if len(files) > 1:
            if target.exists() and not target.is_dir():
                raise UsageError("--output must be a directory when translating multiple files.")
            target.mkdir(parents=True, exist_ok=True)
            outputs = [target / _default_output_name(path) for path in files]
        else:
            if target.exists() and target.is_dir():
                outputs = [target / _default_output_name(files[0])]
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                outputs = [target]
    else:
        outputs = [path.with_name(_default_output_name(path)) for path in files]

    options: dict[str, Any] = {}
    if args.engine:
        options["engine"] = args.engine
    if args.threads is not None:
        options["cpu_threads"] = args.threads
    if args.no_history:
        options["history"] = False
    if args.no_cache:
        options["cache"] = False
    options_payload = options or None
    style = args.style or _settings_value(service, "translation.default_style", "natural")

    document_translator = _document_translator()
    results: list[Any] = []
    for input_path, output_path in zip(files, outputs):
        if input_path.suffix.lower() != ".txt" and document_translator is not None:
            document_result = _call_supported(
                document_translator,
                input_path,
                output_path,
                service,
                style=style,
                options=options_payload,
            )
            entry = _file_result_entry(
                input_path, output_path, "document", _to_dict(document_result)
            )
            results.append(entry)
        else:
            text = input_path.read_text(encoding="utf-8-sig")
            result = _call_supported(
                service.translate,
                text,
                style=args.style,
                options=options_payload,
                save_history=not args.no_history,
                use_cache=not args.no_cache,
            )
            output_path.write_text(_result_translation(result), encoding="utf-8")
            results.append(
                _file_result_entry(input_path, output_path, "text", _to_dict(result))
            )
        if not as_json:
            print(output_path)
    if as_json:
        _print_json(results[0] if len(results) == 1 else results)
    return 0


def _default_output_name(path: Path) -> str:
    return f"{path.stem}.fa{path.suffix}"


def _file_result_entry(
    input_path: Path, output_path: Path, kind: str, result: Any
) -> dict[str, Any]:
    """Flatten the result fields so automation can read ``translation`` directly."""
    entry: dict[str, Any] = dict(result) if isinstance(result, Mapping) else {"result": result}
    entry["input"] = str(input_path)
    entry["output"] = str(output_path)
    entry["kind"] = kind
    entry["result"] = result
    return entry


def _read_text_command(args: argparse.Namespace, *, join_items: bool = True) -> str:
    if getattr(args, "input_path", None):
        text, _source = _read_input_text(args.input_path)
        return text
    items = list(getattr(args, "items", []) or [])
    if items:
        return " ".join(items) if join_items else str(items[0])
    return _read_stdin()


def _cmd_analyze_style(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    text = _read_text_command(args)
    result = service.analyze_style(text)
    if as_json:
        _print_json(_to_dict(result))
    else:
        _human_style(result)
    return 0


def _cmd_rewrite(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    text = _read_text_command(args)
    result = _call_supported(service.rewrite, text, style=args.style)
    rewritten = _get(result, "text", "")
    if args.output_path:
        output = Path(args.output_path).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(str(rewritten), encoding="utf-8")
    if as_json:
        _print_json(_to_dict(result))
    else:
        if not args.output_path:
            _write_stdout_text(str(rewritten))
        for warning in _get(result, "warnings", []) or []:
            _eprint(f"warning: {warning}")
    return 0


def _cmd_check_quality(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    source = args.source
    if args.source_file:
        source = _read_input_text(args.source_file)[0]
    translation = args.translation
    if args.translation_file:
        translation = _read_input_text(args.translation_file)[0]
    if translation is None:
        stdin_text = _read_stdin()
        if stdin_text.strip():
            if source is None:
                source, translation = "", stdin_text
            else:
                translation = stdin_text
        elif source is not None:
            source, translation = "", source
        else:
            raise UsageError("Provide SOURCE and TRANSLATION, files, or pipe the translation on stdin.")
    if source is None:
        source = ""
    result = _call_supported(
        service.check_quality,
        source,
        translation,
        style=args.style,
        protection=None,
        options=None,
    )
    if as_json:
        _print_json(_to_dict(result))
    else:
        _human_quality(result)
    return 0


def _cmd_status(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    status = _safe_public(_to_dict(service.status()))
    if as_json:
        _print_json(status)
    else:
        _human_status(status, service)
    return 0


def _cmd_metrics(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    metrics = _safe_public(_to_dict(service.metrics()))
    if as_json:
        _print_json(metrics)
    else:
        _human_metrics(metrics)
    return 0


# ------------------------------------------------------------------ history


def _history_repo(service: Any) -> Any:
    history = getattr(service, "history", None)
    if history is None:
        raise FexError("History storage is not available.")
    return history


def _cmd_history(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    history = _history_repo(service)
    items = list(args.items or [])
    action = items[0] if items else "list"
    rest = items[1:]
    if args.limit < 0 or args.offset < 0:
        raise UsageError("--limit and --offset must be non-negative.")

    if action in {"list", "search", "find"}:
        query = " ".join(rest) if action in {"search", "find"} else args.search
        if action in {"search", "find"} and not query:
            query = args.search
        records = history.list(limit=args.limit, offset=args.offset, search=query)
        if as_json:
            _print_json([_to_dict(record) for record in records])
        else:
            _human_history(records)
        return 0
    if action == "count":
        count = int(history.count())
        if as_json:
            _print_json({"count": count})
        else:
            print(count)
        return 0
    if action == "delete":
        if not rest:
            raise UsageError("history delete requires an ID.")
        try:
            ident = int(rest[0])
        except ValueError as exc:
            raise UsageError("History ID must be an integer.") from exc
        deleted = bool(history.delete(ident))
        if as_json:
            _print_json({"id": ident, "deleted": deleted})
        else:
            print(f"Deleted history record {ident}." if deleted else f"History record {ident} was not found.")
        return 0 if deleted else 1
    if action == "clear":
        deleted = int(history.clear())
        if as_json:
            _print_json({"deleted": deleted})
        else:
            print(f"Cleared {deleted} history record{'s' if deleted != 1 else ''}.")
        return 0
    if action in {"apply-retention", "trim", "enforce"}:
        deleted = 0
        if hasattr(service, "apply_history_retention"):
            deleted = int(service.apply_history_retention() or 0)
        else:
            deleted = int(history.enforce_retention())
        payload = {
            "deleted": deleted,
            "retention": _settings_value(service, "history.retention", None),
            "count": int(history.count()),
        }
        if as_json:
            _print_json(payload)
        else:
            print(
                f"Applied retention ({payload['retention']}); deleted {deleted}; "
                f"{payload['count']} record(s) remain."
            )
        return 0
    raise UsageError(
        "Unknown history action. Use list, search QUERY, count, delete ID, clear or apply-retention."
    )


# ----------------------------------------------------------------- glossary


def _glossary_repo(service: Any) -> Any:
    glossary = getattr(service, "glossary", None)
    if glossary is None:
        raise FexError("Glossary storage is not available.")
    return glossary


def _glossary_int(value: Any, label: str = "ID") -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise UsageError(f"{label} must be an integer.") from exc


def _detect_format(path: Path, requested: str) -> str:
    if requested in {"json", "csv"}:
        return requested
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".json":
        return "json"
    try:
        head = path.read_text(encoding="utf-8-sig").lstrip()[:1]
    except OSError:
        return "json"
    return "json" if head in ("[", "{") else "csv"


def _cmd_glossary(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    glossary = _glossary_repo(service)
    items = list(args.items or [])
    action = items[0] if items else "list"
    rest = items[1:]

    if action == "list":
        records = glossary.list(
            category=args.category,
            enabled_only=args.enabled_only,
            query=args.search,
            limit=args.limit,
        )
        if as_json:
            _print_json([_to_dict(record) for record in records])
        else:
            _human_glossary(records)
        return 0
    if action in {"search", "find"}:
        query = " ".join(rest) if rest else args.search
        if not query:
            raise UsageError("glossary search requires a query.")
        records = glossary.search(query, limit=args.limit)
        if as_json:
            _print_json([_to_dict(record) for record in records])
        else:
            _human_glossary(records)
        return 0
    if action == "count":
        count = int(glossary.count(enabled_only=args.enabled_only))
        if as_json:
            _print_json({"count": count})
        else:
            print(count)
        return 0
    if action in {"add", "create"}:
        source = rest[0] if rest else args.source
        target = rest[1] if len(rest) > 1 else args.target
        if not source:
            raise UsageError("glossary add requires a source term.")
        entry = glossary.add(
            source,
            target or "",
            preserve=bool(args.preserve),
            case_sensitive=bool(args.case_sensitive),
            category=args.category or "",
            notes=args.notes or "",
            enabled=True if args.enabled is None else bool(args.enabled),
        )
        if as_json:
            _print_json(_to_dict(entry))
        else:
            _human_glossary([entry])
        return 0
    if action in {"update", "edit"}:
        if not rest:
            raise UsageError("glossary update requires an ID.")
        ident = _glossary_int(rest[0])
        values: dict[str, Any] = {}
        if args.source is not None:
            values["source"] = args.source
        if args.target is not None:
            values["target"] = args.target
        if args.preserve is not None:
            values["preserve"] = bool(args.preserve)
        if args.case_sensitive is not None:
            values["case_sensitive"] = bool(args.case_sensitive)
        if args.category is not None:
            values["category"] = args.category
        if args.notes is not None:
            values["notes"] = args.notes
        if args.enabled is not None:
            values["enabled"] = bool(args.enabled)
        if not values:
            raise UsageError("glossary update needs at least one field to change.")
        entry = glossary.update(ident, **values)
        if as_json:
            _print_json(_to_dict(entry))
        else:
            _human_glossary([entry])
        return 0
    if action == "delete":
        if not rest:
            raise UsageError("glossary delete requires an ID.")
        ident = _glossary_int(rest[0])
        deleted = bool(glossary.delete(ident))
        if as_json:
            _print_json({"id": ident, "deleted": deleted})
        else:
            print(f"Deleted glossary entry {ident}." if deleted else f"Glossary entry {ident} was not found.")
        return 0 if deleted else 1
    if action == "clear":
        deleted = int(glossary.clear())
        if as_json:
            _print_json({"deleted": deleted})
        else:
            print(f"Cleared {deleted} glossary entr{'y' if deleted == 1 else 'ies'}.")
        return 0
    if action == "seed":
        added = int(glossary.seed_defaults())
        payload = {"added": added, "count": int(glossary.count())}
        if as_json:
            _print_json(payload)
        else:
            print(f"Seeded {added} default glossary entr{'y' if added == 1 else 'ies'}; {payload['count']} total.")
        return 0
    if action in {"import", "load"}:
        if not rest:
            raise UsageError("glossary import requires a JSON or CSV path.")
        path = Path(rest[0]).expanduser()
        if not path.is_file():
            raise UsageError(f"Import file does not exist: {path}")
        fmt = _detect_format(path, args.format)
        report = (
            glossary.import_csv(path, replace=args.replace)
            if fmt == "csv"
            else glossary.import_json(path, replace=args.replace)
        )
        if as_json:
            _print_json({"format": fmt, "path": str(path), **report})
        else:
            print(
                f"Imported {report.get('imported', 0)} {fmt.upper()} entries "
                f"({report.get('created', 0)} created, {report.get('updated', 0)} updated, "
                f"{report.get('skipped', 0)} skipped)."
            )
        return 0
    if action == "export":
        output = Path(args.output_path).expanduser() if args.output_path else None
        fmt = args.format
        if fmt == "auto":
            fmt = "csv" if output is not None and output.suffix.lower() == ".csv" else "json"
        records = glossary.export_records(
            category=args.category, enabled_only=args.enabled_only
        )
        if output is not None:
            if fmt == "csv":
                glossary.export_csv(
                    output, category=args.category, enabled_only=args.enabled_only
                )
            else:
                glossary.export_json(
                    output, category=args.category, enabled_only=args.enabled_only
                )
            payload = {
                "format": fmt,
                "output": str(output),
                "count": len(records),
            }
            if as_json:
                _print_json(payload)
            else:
                print(f"Exported {len(records)} glossary entries to {output}")
            return 0
        if fmt == "csv":
            sys.stdout.write(
                glossary.export_csv(
                    None, category=args.category, enabled_only=args.enabled_only
                )
            )
        else:
            _print_json(records)
        return 0
    raise UsageError(
        "Unknown glossary action. Use list, add, update, delete, search, count, seed, clear, import or export."
    )


# -------------------------------------------------------------- style training


def _cmd_style_train(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    text: str | None = None
    if args.input_path:
        text, _source = _read_input_text(args.input_path)
    elif args.items:
        text = " ".join(args.items)
    elif _stdin_has_data():
        candidate = _read_stdin()
        text = candidate if candidate.strip() else None
    if text is not None:
        if not hasattr(service, "add_style_example"):
            raise FexError("This service does not support style example training.")
        result = service.add_style_example(text, args.label)
        if as_json:
            _print_json(_to_dict(result))
        else:
            _human_style_train(result)
        return 0
    if not hasattr(service, "retrain_style"):
        raise FexError("This service does not support style retraining.")
    result = service.retrain_style()
    if as_json:
        _print_json(_to_dict(result))
    else:
        _human_style_train(result if isinstance(result, Mapping) else {"evaluation": result})
    return 0


def _cmd_style_eval(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    if not hasattr(service, "evaluate_style"):
        raise FexError("This service does not support style evaluation.")
    result = service.evaluate_style()
    if as_json:
        _print_json(_to_dict(result))
    else:
        _human_mapping(_to_dict(result) if not isinstance(result, Mapping) else result)
    return 0


# -------------------------------------------------------------------- doctor


def _cmd_doctor(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, *, required: bool = True) -> None:
        checks.append(
            {"name": name, "ok": bool(ok), "required": bool(required), "detail": _redact(detail)}
        )

    py_ok = sys.version_info >= (3, 11)
    add("python", py_ok, sys.version.split()[0] + ("" if py_ok else " (3.11+ required)"))

    db = getattr(service, "db", None)
    paths = getattr(service, "paths", None) or getattr(db, "paths", None)
    data_dir = getattr(paths, "data_dir", None) if paths is not None else None
    if data_dir is not None:
        data_path = Path(data_dir)
        writable = data_path.is_dir() and os.access(data_path, os.W_OK)
        add("data_dir", writable, f"{data_path} ({'writable' if writable else 'not writable'})")
    else:
        add("data_dir", True, "path object not exposed by service", required=False)

    if db is None:
        add("database", False, "database handle unavailable")
    else:
        try:
            integrity = str(db.integrity_check())
        except Exception as exc:
            integrity = f"error: {exc}"
        db_ok = integrity == "ok"
        try:
            schema = db.schema_version
            if callable(schema):
                schema = schema()
        except Exception:
            schema = "?"
        add("database", db_ok, f"{integrity}; schema {schema}; {getattr(db, 'path', '')}")
        if hasattr(db, "journal_mode"):
            try:
                add("journal", db.journal_mode() in {"wal", "delete", "truncate", "persist", "memory", "off"}, db.journal_mode(), required=False)
            except Exception as exc:
                add("journal", False, f"error: {exc}", required=False)

    try:
        retention = int(_settings_value(service, "history.retention", -99))
        add(
            "settings",
            retention in (0, 10, 25, 50, 100, -1),
            f"history retention = {retention}",
        )
    except Exception as exc:
        add("settings", False, f"error: {exc}")

    available, engine_detail = _engine_available(service)
    add("engine", available, engine_detail)

    telegram = getattr(service, "telegram", None)
    if telegram is None:
        add("telegram", True, "not available (optional)", required=False)
    else:
        try:
            status = _safe_public(_to_dict(telegram.status()))
            configured = bool(
                _get(status, "configured", _get(status, "token_configured", False))
            )
            add("telegram", True, f"{'configured' if configured else 'not configured'} (optional)", required=False)
        except Exception as exc:
            add("telegram", True, f"status failed: {exc} (optional)", required=False)

    healthy = all(check["ok"] for check in checks if check["required"])
    payload = {"healthy": healthy, "checks": checks}
    if as_json:
        _print_json(payload)
    else:
        for check in checks:
            if check["ok"]:
                marker = " OK "
            else:
                marker = "FAIL" if check["required"] else "WARN"
            print(f"[{marker}] {check['name']}: {check['detail']}")
        print("All required checks passed." if healthy else "Some required checks failed.")
    return 0 if healthy else 1


# --------------------------------------------------------------------- serve


def _cmd_serve(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    host = str(args.host or "127.0.0.1").strip().lower()
    if host not in {"127.0.0.1", "localhost"}:
        raise UsageError("The API is loopback-only; --host must be 127.0.0.1.")
    port = args.port
    if port is None:
        try:
            port = int(_settings_value(service, "api.port", 8765))
        except (TypeError, ValueError):
            port = 8765
    if not (1 <= int(port) <= 65535):
        raise UsageError("--port must be between 1 and 65535.")
    try:
        from fex.api.server import create_app
    except Exception as exc:
        raise FexError(f"The API server extras are not available: {exc}") from exc
    app = create_app(service=service)
    try:
        import uvicorn
    except Exception as exc:
        raise FexError(f"uvicorn is required for 'fex serve': {exc}") from exc
    if not as_json:
        _eprint(f"Serving {APP_NAME} API on http://127.0.0.1:{port} (docs: /docs, API: /openapi.json)")
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(port),
        log_level=args.log_level,
        access_log=not args.no_access_log,
    )
    return 0


# ------------------------------------------------------------------ telegram


def _telegram_action(args: argparse.Namespace) -> str:
    items = list(args.items or [])
    return items[0] if items else "status"


def _telegram_failed(result: Any) -> bool:
    if isinstance(result, Mapping):
        for key in ("ok", "success", "connected", "configured"):
            if key in result and result[key] is False:
                return True
    return False


def _cmd_telegram(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    action = _telegram_action(args)
    rest = list(args.items or [])[1:]
    telegram = getattr(service, "telegram", None)
    if telegram is None:
        if action == "status":
            payload = {"available": False, "configured": False}
            if as_json:
                _print_json(payload)
            else:
                print("Telegram integration is not available.")
            return 0
        raise FexError("Telegram integration is not available.")

    if action == "status":
        result = _safe_public(_to_dict(telegram.status()))
        if as_json:
            _print_json(result)
        else:
            _human_mapping(result)
        return 0
    if action == "test":
        result = _safe_public(_to_dict(telegram.test_connection()))
        failed = _telegram_failed(result)
        if as_json:
            _print_json(result)
        else:
            _human_mapping(result)
        return 1 if failed else 0
    if action in {"configure", "configure-token", "token"}:
        token = getpass.getpass("Telegram bot token (input hidden): ").strip()
        if not token:
            raise UsageError("No token entered.")
        result = telegram.configure_token(token)
        payload: Any = _safe_public(_to_dict(result))
        if not payload:
            payload = {"configured": True}
        if as_json:
            _print_json(payload)
        else:
            print("Telegram token stored securely (0600).")
        return 0
    if action in {"queue", "queue-notification"}:
        message = args.message
        if message is None and rest:
            message = " ".join(rest)
        if not message:
            raise UsageError("telegram queue requires --message TEXT.")
        result = telegram.queue_notification(message, args.category)
        payload = _safe_public(_to_dict(result)) or {"queued": True}
        if as_json:
            _print_json(payload)
        else:
            print("Notification queued.")
        return 0
    if action in {"start", "start-reporter"}:
        result = telegram.start_reporter()
        payload = _safe_public(_to_dict(result)) if result is not None else {"started": True}
        if as_json:
            _print_json(payload)
        else:
            print("Telegram reporter started.")
        return 0
    if action in {"stop", "stop-reporter"}:
        result = telegram.stop_reporter()
        payload = _safe_public(_to_dict(result)) if result is not None else {"stopped": True}
        if as_json:
            _print_json(payload)
        else:
            print("Telegram reporter stopped.")
        return 0
    raise UsageError("Unknown telegram action. Use status, test, configure, queue, start or stop.")


# ---------------------------------------------------------- backup / settings


def _cmd_export(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    from fex.storage.backup import export_backup, write_backup_file

    payload = export_backup(
        service,
        include_history=args.include_history,
        include_style_examples=args.include_style_examples,
        include_corrections=args.include_corrections,
    )
    output = Path(args.output_path).expanduser() if args.output_path else None
    if output is None:
        _print_json(payload)
        return 0
    write_backup_file(output, payload)
    report = {
        "output": str(output),
        "counts": payload.get("counts", {}),
        "settings": "settings" in payload,
        "history": bool(args.include_history),
    }
    if as_json:
        _print_json(report)
    else:
        print(f"Exported backup to {output}")
    return 0


def _cmd_import(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    from fex.storage.backup import import_backup

    import_settings = not args.no_settings
    import_glossary = not args.no_glossary
    if not (import_settings or import_glossary or args.include_history):
        raise UsageError("Nothing to import: settings, glossary and history are all disabled.")
    path = Path(args.path).expanduser()
    if not path.is_file():
        raise UsageError(f"Backup file does not exist: {path}")
    report = import_backup(
        service,
        path,
        import_settings=import_settings,
        import_glossary=import_glossary,
        import_history=args.include_history,
        replace_glossary=args.replace_glossary,
        replace_history=args.replace_history,
    )
    if as_json:
        _print_json({"path": str(path), **report})
    else:
        glossary_report = report.get("glossary") or {}
        settings_text = "settings restored" if report.get("settings") else "settings unchanged"
        glossary_text = (
            f"{glossary_report.get('imported', 0)} glossary entries imported"
            if glossary_report
            else "glossary unchanged"
        )
        print(f"Imported {path}: {settings_text}; {glossary_text}.")
    return 0


def _cmd_backup(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    from fex.storage.backup import backup_database

    target = backup_database(service, args.output_path)
    if as_json:
        _print_json({"backup": str(target)})
    else:
        print(target)
    return 0


def _cmd_restore(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    from fex.storage.backup import restore_database

    if not args.yes:
        raise UsageError("restore replaces the database; pass --yes to confirm.")
    source = Path(args.path).expanduser()
    restore_database(service, source)
    payload = {"restored": str(source)}
    if as_json:
        _print_json(payload)
    else:
        print(f"Restored database from {source}")
    return 0


def _cmd_clear_data(service: Any, args: argparse.Namespace, as_json: bool) -> int:
    if not args.yes:
        raise UsageError("clear-data deletes local data; pass --yes to confirm.")
    result: Any
    if hasattr(service, "clear_application_data"):
        result = service.clear_application_data(keep_settings=args.keep_settings)
    else:
        from fex.storage.backup import clear_data

        result = clear_data(service, keep_settings=args.keep_settings)
    payload = _to_dict(result) or {}
    if as_json:
        _print_json({"settings_kept": bool(args.keep_settings), **(payload if isinstance(payload, Mapping) else {"result": payload})})
    else:
        print(
            "All local data cleared"
            + (" (settings kept)." if args.keep_settings else " including settings.")
        )
    return 0


# ---------------------------------------------------------------------------
# Dispatch / entry point
# ---------------------------------------------------------------------------


_DISPATCH: dict[str, Callable[[Any, argparse.Namespace, bool], int]] = {
    "translate": _cmd_translate,
    "analyze-style": _cmd_analyze_style,
    "rewrite": _cmd_rewrite,
    "check-quality": _cmd_check_quality,
    "status": _cmd_status,
    "metrics": _cmd_metrics,
    "history": _cmd_history,
    "glossary": _cmd_glossary,
    "style-train": _cmd_style_train,
    "style-eval": _cmd_style_eval,
    "doctor": _cmd_doctor,
    "serve": _cmd_serve,
    "telegram": _cmd_telegram,
    "export": _cmd_export,
    "export-settings": _cmd_export,
    "import": _cmd_import,
    "import-settings": _cmd_import,
    "backup": _cmd_backup,
    "restore": _cmd_restore,
    "clear-data": _cmd_clear_data,
}


def _create_service() -> Any:
    from fex.app.service import FexService

    return FexService()


def _close_service(service: Any) -> None:
    try:
        if hasattr(service, "shutdown"):
            service.shutdown()
        elif hasattr(service, "db") and hasattr(service.db, "close"):
            service.db.close()
    except Exception:
        pass


def main(argv: Sequence[str] | None = None, service: Any = None) -> int:
    """Run one CLI command and return its exit code (0/1/2)."""
    _configure_stdio()
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:  # --help / --version / argparse usage errors
        try:
            return int(exc.code or 0)
        except (TypeError, ValueError):
            return 0

    command = getattr(args, "command", None)
    if not command:
        parser.print_help()
        return 0
    as_json = bool(getattr(args, "json", False) or getattr(args, "json_global", False))
    handler = _DISPATCH.get(command)
    if handler is None:
        _eprint(f"fex: error: unknown command {command!r}")
        return 2

    owned_service = False
    try:
        if service is None:
            service = _create_service()
            owned_service = True
        return int(handler(service, args, as_json) or 0)
    except UsageError as exc:
        _eprint(f"fex: error: {exc}")
        return 2
    except ValidationError as exc:
        _eprint(f"fex: error: {exc}")
        return 2
    except FexError as exc:
        _eprint(f"fex: error: {exc}")
        return 1
    except KeyboardInterrupt:
        _eprint("fex: interrupted")
        return 1
    except BrokenPipeError:
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        if os.environ.get("FEX_DEBUG"):
            traceback.print_exc()
        _eprint(f"fex: error: {exc or type(exc).__name__}")
        return 1
    finally:
        if owned_service:
            _close_service(service)


__all__ = ["main", "build_parser", "UsageError"]
