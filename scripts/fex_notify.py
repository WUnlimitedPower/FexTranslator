#!/usr/bin/env python3
"""Deprecated alias for ``scripts/report_to_owner.py``.

The old notification helper is kept only so existing agent notes keep working.
It still sends only text that the calling agent wrote; it does not observe
commands, files or tests.  New reports must use ``report_to_owner.py`` with an
explicit agent identity.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import report_to_owner  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    print(
        "note: fex_notify.py is deprecated; use scripts/report_to_owner.py --agent \"Agent Name\"",
        file=sys.stderr,
    )
    return report_to_owner.main(argv)


if __name__ == "__main__":
    sys.exit(main())
