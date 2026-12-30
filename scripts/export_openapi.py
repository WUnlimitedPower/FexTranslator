#!/usr/bin/env python3
"""Export the OpenAPI document from the real FastAPI application.

The generated ``docs/openapi.json`` is committed and checked by
``tests/test_openapi_export.py`` so it cannot drift from the implementation.

Usage::

    .venv/bin/python scripts/export_openapi.py
    .venv/bin/python scripts/export_openapi.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from fex.api.server import create_app  # noqa: E402
from fex.core.paths import AppPaths  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "openapi.json"


def build_spec() -> dict:
    with tempfile.TemporaryDirectory(prefix="fex-openapi-") as tmp:
        app = create_app(paths=AppPaths.for_root(Path(tmp)))
        return app.openapi()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export Fex Translator's OpenAPI document")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="fail if the file is out of date")
    args = parser.parse_args(argv)
    spec = build_spec()
    rendered = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    if args.check:
        current = args.out.read_text("utf-8") if args.out.is_file() else ""
        if current != rendered:
            print(f"{args.out} is out of date; run scripts/export_openapi.py", file=sys.stderr)
            return 1
        print(f"{args.out} is up to date")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(rendered, "utf-8")
    print(f"wrote {args.out} ({len(spec['paths'])} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
