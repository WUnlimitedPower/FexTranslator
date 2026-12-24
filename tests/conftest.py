"""Shared pytest setup.

Qt GUI tests run offscreen by default so they are deterministic on headless
CI and do not steal focus from the developer's desktop.  Set
``QT_QPA_PLATFORM=xcb`` explicitly to run them against the real display.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
