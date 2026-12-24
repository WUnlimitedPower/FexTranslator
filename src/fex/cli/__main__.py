"""Allow ``python -m fex.cli`` (used by the source ``fex`` wrapper)."""

from __future__ import annotations

from .main import main

if __name__ == "__main__":
    raise SystemExit(main())
