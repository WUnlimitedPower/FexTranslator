"""Durable, private job checkpoints for long document translations."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from fex.documents.util import atomic_write_json, ensure_private_dir
from fex.core.paths import AppPaths

CHECKPOINT_SCHEMA = 1
CHECKPOINT_VERSION = 1
JOB_PREFIX = "doc-"


def default_jobs_dir(service: Any = None) -> Path:
    """Locate the jobs directory, preferring a service's own ``AppPaths``."""
    paths = getattr(service, "paths", None)
    jobs = getattr(paths, "jobs_dir", None)
    if jobs is not None:
        return Path(jobs)
    return AppPaths.default().jobs_dir


def job_id_for(path: str | Path) -> str:
    """Stable id for an input file (independent of style/output/options)."""
    try:
        resolved = str(Path(path).expanduser().resolve())
    except OSError:
        resolved = str(Path(path).expanduser().absolute())
    digest = hashlib.sha256(resolved.encode("utf-8", errors="replace")).hexdigest()
    return f"{JOB_PREFIX}{digest[:16]}"


def checkpoint_path(checkpoint_dir: str | Path, job_id: str) -> Path:
    safe = "".join(ch for ch in job_id if ch.isalnum() or ch in "-_.")
    return Path(checkpoint_dir) / f"{safe}.json"


def new_checkpoint(
    *,
    job_id: str,
    format_name: str,
    input_path: str,
    input_sha256: str,
    input_size: int,
    input_mtime_ns: int,
    output_path: str,
    style: str,
    total_units: int,
    translatable_units: int,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = _now()
    return {
        "schema": CHECKPOINT_SCHEMA,
        "version": CHECKPOINT_VERSION,
        "job_id": job_id,
        "format": format_name,
        "input_path": input_path,
        "input_sha256": input_sha256,
        "input_size": int(input_size),
        "input_mtime_ns": int(input_mtime_ns),
        "output_path": output_path,
        "style": style,
        "options": options or {},
        "total_units": int(total_units),
        "translatable_units": int(translatable_units),
        "status": "running",
        "created_at": now,
        "updated_at": now,
        "translations": {},
        "failed": {},
        "warnings": [],
    }


def read_checkpoint(path: str | Path) -> dict[str, Any] | None:
    """Read a checkpoint; return ``None`` when missing or malformed."""
    file_path = Path(path)
    if not file_path.is_file():
        return None
    try:
        with open(file_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != CHECKPOINT_SCHEMA:
        return None
    if not isinstance(data.get("translations"), dict):
        data["translations"] = {}
    if not isinstance(data.get("failed"), dict):
        data["failed"] = {}
    return data


def checkpoint_matches(
    checkpoint: dict[str, Any] | None,
    *,
    job_id: str,
    input_sha256: str,
    format_name: str,
    style: str,
    total_units: int,
    translatable_units: int | None = None,
) -> bool:
    if not checkpoint:
        return False
    if checkpoint.get("job_id") != job_id:
        return False
    if checkpoint.get("input_sha256") != input_sha256:
        return False
    if checkpoint.get("format") != format_name:
        return False
    if checkpoint.get("style") != style:
        return False
    if int(checkpoint.get("total_units", -1)) != int(total_units):
        return False
    if translatable_units is not None:
        previous = checkpoint.get("translatable_units")
        if previous is not None and int(previous) != int(translatable_units):
            return False
    return True


def save_checkpoint(path: str | Path, payload: dict[str, Any]) -> Path:
    """Atomically persist a checkpoint with mode 0600."""
    payload = dict(payload)
    payload["updated_at"] = _now()
    target = Path(path)
    ensure_private_dir(target.parent, 0o700)
    atomic_write_json(target, payload, mode=0o600)
    return target


def remove_checkpoint(path: str | Path) -> bool:
    try:
        Path(path).unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
